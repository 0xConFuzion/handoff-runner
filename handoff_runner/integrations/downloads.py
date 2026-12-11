"""Streaming downloads and safe archive extraction.

The app deliberately avoids extra dependencies, so this module uses urllib and
the standard archive libraries. Downloads are resumable via .part files, are
hashed while writing, and can be cancelled between chunks.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import tarfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

from handoff_runner.permissions import clamp_archive_mode

USER_AGENT = "HandoffRunner/1.4"
CHUNK_SIZE = 1024 * 512


class DownloadError(RuntimeError):
    """A download or extraction failed."""


class DownloadCancelled(DownloadError):
    """The user cancelled a download."""


def _publish(callback: Callable[[dict[str, Any]], None] | None, **payload: Any) -> None:
    if callback:
        try:
            callback(payload)
        except Exception:
            # Progress reporting must never break the transfer.
            pass


def _existing_parent(path: Path) -> Path:
    candidate = path
    while not candidate.exists() and candidate != candidate.parent:
        candidate = candidate.parent
    return candidate


def free_bytes(path: Path) -> int:
    try:
        return int(shutil.disk_usage(_existing_parent(path)).free)
    except OSError:
        return 0


def check_disk_space(path: Path, required: int | None, margin: float = 1.05) -> None:
    if not required or required <= 0:
        return
    free = free_bytes(path)
    if free and required * margin > free:
        raise DownloadError(
            "Not enough disk space: need about "
            f"{required * margin / (1024 ** 3):.1f} GB, "
            f"only {free / (1024 ** 3):.1f} GB free."
        )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_file(
    url: str,
    destination: str | Path,
    *,
    expected_size: int | None = None,
    expected_sha256: str | None = None,
    label: str = "",
    progress: Callable[[dict[str, Any]], None] | None = None,
    cancel_event: Any | None = None,
    timeout: int = 60,
    max_attempts: int = 2,
) -> dict[str, Any]:
    """Download *url* to *destination* with resume and checksum verification.

    The destination's sibling ``<name>.part`` is used while downloading. If a
    partial file exists and the server supports Range, the transfer resumes. The
    hash is calculated over the resumed file, not only the new bytes.
    """
    dest = Path(destination).expanduser()
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    if dest.exists() and dest.is_file():
        existing_size = dest.stat().st_size
        if expected_size and existing_size == expected_size:
            if expected_sha256 and _sha256_file(dest).lower() != expected_sha256.lower():
                raise DownloadError("Existing file checksum does not match.")
            return {"path": str(dest), "bytes": existing_size, "sha256": expected_sha256, "resumed": False, "skipped": True}
        if not (expected_size and existing_size == expected_size):
            raise DownloadError(f"{dest.name} already exists with a different size.")

    # The total is needed before the first byte so the UI can show a bar.
    if expected_size and not part.exists():
        check_disk_space(dest, expected_size)

    last_error: Exception | None = None
    for attempt in range(max_attempts + 1):
        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelled("Download cancelled.")
        offset = part.stat().st_size if part.exists() else 0
        if expected_size and offset > expected_size:
            part.unlink(missing_ok=True)
            offset = 0
        digest = hashlib.sha256()
        if offset:
            with part.open("rb") as handle:
                for chunk in iter(lambda: handle.read(CHUNK_SIZE), b""):
                    digest.update(chunk)

        headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        request = urllib.request.Request(url, headers=headers)
        started = time.monotonic()
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                status = getattr(response, "status", 200)
                content_length = response.headers.get("Content-Length")
                content_range = response.headers.get("Content-Range")
                total: int | None = None
                if content_range and "/" in content_range:
                    try:
                        total = int(content_range.rsplit("/", 1)[1])
                    except ValueError:
                        total = None
                if total is None and content_length:
                    try:
                        total = offset + int(content_length) if status == 206 else int(content_length)
                    except ValueError:
                        total = expected_size
                if expected_size:
                    total = expected_size
                if status == 200 and offset:
                    # The server ignored Range; restart cleanly.
                    offset = 0
                    digest = hashlib.sha256()
                elif status not in (200, 206):
                    raise DownloadError(f"Server returned HTTP {status}.")
                if total and not offset:
                    check_disk_space(dest, total)
                mode = "ab" if offset and status == 206 else "wb"
                received = offset
                with part.open(mode) as handle:
                    while True:
                        if cancel_event is not None and cancel_event.is_set():
                            raise DownloadCancelled("Download cancelled.")
                        chunk = response.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        handle.write(chunk)
                        digest.update(chunk)
                        received += len(chunk)
                        elapsed = max(0.001, time.monotonic() - started)
                        speed = (received - offset) / elapsed
                        percent = round((received / total) * 100, 1) if total else None
                        _publish(
                            progress,
                            state="downloading",
                            label=label,
                            bytes=received,
                            total=total,
                            percent=percent,
                            speed=round(speed),
                            eta=round((total - received) / speed) if total and speed else None,
                        )
                break
        except DownloadCancelled:
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
            if attempt >= max_attempts:
                raise DownloadError(f"Download failed: {exc}") from exc
            # Try again; the partial file lets the next request resume.
            time.sleep(min(3.0, 0.5 * (attempt + 1)))
        except DownloadError:
            raise

    if not part.exists():
        raise DownloadError("Download produced no data.")
    actual_size = part.stat().st_size
    if expected_size and actual_size != expected_size:
        raise DownloadError(
            f"Download is incomplete: expected {expected_size} bytes, got {actual_size}."
        )
    actual_hash = digest.hexdigest()
    if expected_sha256 and actual_hash.lower() != expected_sha256.lower():
        raise DownloadError("Downloaded file checksum does not match the published SHA-256.")
    _publish(
        progress,
        state="verifying",
        label=label,
        bytes=actual_size,
        total=expected_size or actual_size,
        percent=100.0,
        speed=0,
        eta=0,
    )
    os.replace(part, dest)
    return {
        "path": str(dest),
        "bytes": actual_size,
        "sha256": actual_hash,
        "resumed": bool(offset),
        "skipped": False,
    }


def _safe_member_name(name: str) -> Path:
    path = Path(name)
    if path.is_absolute() or any(part == ".." for part in path.parts):
        raise DownloadError(f"Unsafe archive path: {name}")
    return path


def safe_extract(
    archive: str | Path,
    destination: str | Path,
    *,
    max_bytes: int = 4 * 1024 ** 3,
    cancel_event: Any | None = None,
) -> list[str]:
    """Extract a tar.gz/zip archive without allowing path escapes or links.

    With *cancel_event*, extraction stops as soon as the event is set (checked
    before every member and between 512 KB chunks) and raises
    :class:`DownloadCancelled`; partially extracted files remain in
    *destination* for the caller to clean up.
    """
    source = Path(archive)
    target = Path(destination)
    target.mkdir(parents=True, exist_ok=True)
    extracted: list[str] = []
    total = 0

    def _check_cancel() -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelled("Extraction cancelled.")

    if tarfile.is_tarfile(source):
        with tarfile.open(source, "r:*") as tar:
            for member in tar.getmembers():
                _check_cancel()
                relative = _safe_member_name(member.name)
                if member.isdir():
                    (target / relative).mkdir(parents=True, exist_ok=True)
                    try:
                        clamped_mode = clamp_archive_mode(member.mode or 0o755, is_dir=True)
                        os.chmod(target / relative, clamped_mode)
                    except OSError:
                        pass
                    continue
                if member.issym():
                    out = target / relative
                    link_target = (out.parent / member.linkname).resolve()
                    try:
                        link_target.relative_to(target.resolve())
                    except ValueError as exc:
                        raise DownloadError(f"Unsafe archive symlink: {member.name} -> {member.linkname}") from exc
                    out.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        if out.is_symlink() or out.exists():
                            out.unlink()
                        out.symlink_to(member.linkname)
                    except OSError:
                        pass
                    extracted.append(str(out))
                    continue
                if member.islnk():
                    out = target / relative
                    link_target = (target / _safe_member_name(member.linkname)).resolve()
                    try:
                        link_target.relative_to(target.resolve())
                    except ValueError as exc:
                        raise DownloadError(f"Unsafe archive hardlink: {member.name}") from exc
                    out.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        if link_target.is_file():
                            if out.exists():
                                out.unlink()
                            os.link(link_target, out)
                            extracted.append(str(out))
                    except OSError:
                        pass
                    continue
                if not member.isfile():
                    continue
                total += int(member.size or 0)
                if total > max_bytes:
                    raise DownloadError("Archive expands beyond the allowed size.")
                out = target / relative
                out.parent.mkdir(parents=True, exist_ok=True)
                source_file = tar.extractfile(member)
                if source_file is None:
                    continue
                with source_file, out.open("wb") as handle:
                    while True:
                        _check_cancel()
                        chunk = source_file.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        handle.write(chunk)
                try:
                    clamped_mode = clamp_archive_mode(member.mode or 0o644, is_dir=False)
                    os.chmod(out, clamped_mode)
                except OSError:
                    pass
                extracted.append(str(out))
    elif zipfile.is_zipfile(source):
        with zipfile.ZipFile(source) as archive:
            for info in archive.infolist():
                _check_cancel()
                relative = _safe_member_name(info.filename)
                if info.is_dir():
                    (target / relative).mkdir(parents=True, exist_ok=True)
                    continue
                total += int(info.file_size or 0)
                if total > max_bytes:
                    raise DownloadError("Archive expands beyond the allowed size.")
                out = target / relative
                out.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source_file, out.open("wb") as handle:
                    while True:
                        _check_cancel()
                        chunk = source_file.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        handle.write(chunk)
                try:
                    mode = (info.external_attr >> 16) & 0o777
                    clamped_mode = clamp_archive_mode(mode or 0o644, is_dir=False)
                    os.chmod(out, clamped_mode)
                except OSError:
                    pass
                extracted.append(str(out))
    else:
        raise DownloadError("Unsupported archive format.")
    return extracted


def find_file(root: str | Path, names: set[str]) -> Path | None:
    root = Path(root)
    for path in root.rglob("*"):
        if path.is_file() and path.name.lower() in names:
            return path
    return None
