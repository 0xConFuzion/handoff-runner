"""Snapshot a working directory before the runner modifies it.

Backups live under ``data/backups/`` as gzipped tarballs and contain a copy of
the working directory plus a small ``.handoff-backup.json`` manifest.  Legacy
uncompressed snapshot directories are still listed, restored, and deleted.
The copy preserves symlinks and skips well-known dependency/cache folders and
app-managed data so a restore does not waste time or disk on reproducible
artifacts.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Iterable

# Reproducible folders that are rarely worth backing up.
SKIP_NAMES = {
    ".venv",
    "venv",
    "env",
    "node_modules",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".cache",
    ".tox",
}

MANIFEST_NAME = ".handoff-backup.json"
ARCHIVE_SUFFIX = ".tar.gz"


class BackupError(RuntimeError):
    """The working directory could not be snapshotted or restored."""


def _timestamp() -> str:
    return datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")


def timestamp_slug() -> str:
    """A filesystem-safe timestamp used to group one run's backups."""
    return _timestamp()


def _is_within(path: Path, root: Path) -> bool:
    return path == root or path.is_relative_to(root)


def _excluded(path: Path, exclude_roots: set[Path]) -> bool:
    return any(_is_within(path, root) for root in exclude_roots)


def _archive_tree(
    archive: tarfile.TarFile,
    source: Path,
    *,
    skip_root: Path,
    exclude_roots: set[Path],
) -> tuple[int, int, list[str]]:
    """Add *source* to *archive*, returning (files, bytes, errors).

    Directory paths are resolved once when they are pushed onto the stack;
    regular files are archived without an extra ``resolve()`` per entry.
    """
    errors: list[str] = []
    file_count = 0
    byte_count = 0
    stack: list[tuple[Path, str]] = [(source, "")]

    while stack:
        current, arc_base = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError as exc:
            errors.append(f"{current}: {exc}")
            continue

        for entry in entries:
            if entry.name in SKIP_NAMES:
                continue
            source_path = Path(entry.path)
            arcname = f"{arc_base}/{entry.name}" if arc_base else entry.name
            try:
                if entry.is_symlink():
                    archive.add(source_path, arcname=arcname, recursive=False)
                    file_count += 1
                elif entry.is_dir(follow_symlinks=False):
                    try:
                        resolved = source_path.resolve()
                    except (OSError, RuntimeError):
                        resolved = source_path
                    # Never recurse into the backup folder itself (it can sit
                    # inside the working directory) or app-managed data.
                    if _is_within(resolved, skip_root):
                        continue
                    if _excluded(resolved, exclude_roots):
                        continue
                    archive.add(source_path, arcname=arcname, recursive=False)
                    stack.append((source_path, arcname))
                elif entry.is_file(follow_symlinks=False):
                    archive.add(source_path, arcname=arcname, recursive=False)
                    file_count += 1
                    byte_count += entry.stat(follow_symlinks=False).st_size
                # Sockets, FIFOs, and devices are intentionally skipped.
            except OSError as exc:
                errors.append(f"{source_path}: {exc}")
    return file_count, byte_count, errors


def create_backup(
    workdir: str | Path,
    backups_dir: str | Path,
    *,
    run_id: int | None = None,
    timestamp: str | None = None,
    label: str | None = None,
    exclude_paths: Iterable[str | Path] = (),
) -> dict:
    """Archive *workdir* into a new ``.tar.gz`` under *backups_dir*.

    Pass *label* (a relative path such as ``run-000001/01-step``) to control the
    archive name.  Raises :class:`BackupError` only when nothing could be
    written.  Per-file copy problems are returned in ``errors`` so the caller
    can log them and keep the run going.
    """
    source = Path(workdir).expanduser().resolve()
    if not source.is_dir():
        raise BackupError(f"Working directory does not exist: {source}")

    root = Path(backups_dir).expanduser().resolve()
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise BackupError(f"Could not create the backup folder: {exc}") from exc

    exclude_roots: set[Path] = set()
    for candidate in exclude_paths:
        try:
            exclude_roots.add(Path(candidate).expanduser().resolve())
        except (OSError, RuntimeError):
            continue

    timestamp = timestamp or _timestamp()
    if label:
        archive_label = str(label)
        if not archive_label.endswith(ARCHIVE_SUFFIX):
            archive_label += ARCHIVE_SUFFIX
        label_path = Path(archive_label)
        if (
            label_path.is_absolute()
            or label_path == Path(".")
            or any(part in {"", ".."} for part in label_path.parts)
        ):
            raise BackupError("Invalid backup folder name.")
        destination = root / label_path
        try:
            destination.resolve().relative_to(root)
        except ValueError as exc:
            raise BackupError("Backup folder is outside the backup root.") from exc
        if destination.resolve() == root:
            raise BackupError("Invalid backup folder name.")
    else:
        label = (
            f"run-{run_id:06d}-{timestamp}{ARCHIVE_SUFFIX}"
            if run_id is not None
            else f"manual-{timestamp}{ARCHIVE_SUFFIX}"
        )
        destination = root / label

    stem = destination.name[: -len(ARCHIVE_SUFFIX)]
    suffix = 2
    while destination.exists():
        destination = destination.with_name(f"{stem}-{suffix}{ARCHIVE_SUFFIX}")
        suffix += 1

    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise BackupError(f"Could not create the backup folder: {exc}") from exc

    created_at = datetime.now().astimezone().isoformat(timespec="seconds")
    info = {
        "path": str(destination),
        "workdir": str(source),
        "created_at": created_at,
        "run_id": run_id,
        "file_count": 0,
        "bytes": 0,
        "errors": [],
        "compressed": True,
        "format": "tar.gz",
    }

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}-",
        suffix=".tmp",
        dir=destination.parent,
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        with tarfile.open(
            temporary, mode="w:gz", compresslevel=6
        ) as archive:
            file_count, byte_count, errors = _archive_tree(
                archive,
                source,
                skip_root=root,
                exclude_roots=exclude_roots,
            )
            info.update(
                {
                    "file_count": file_count,
                    "bytes": byte_count,
                    "errors": errors[:50],
                }
            )
            if errors:
                info["error_count"] = len(errors)
            manifest = json.dumps(info, indent=2).encode("utf-8") + b"\n"
            member = tarfile.TarInfo(MANIFEST_NAME)
            member.size = len(manifest)
            member.mode = 0o644
            member.mtime = int(datetime.now().timestamp())
            archive.addfile(member, io.BytesIO(manifest))
        if file_count == 0 and errors:
            raise BackupError(f"Could not back up {source}: {errors[0]}")
        os.replace(temporary, destination)
    except Exception:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    info["archive_bytes"] = destination.stat().st_size
    return info


def _directory_size(path: Path) -> tuple[int, int]:
    files = 0
    total = 0
    for current, _dirs, names in os.walk(path):
        current_path = Path(current)
        for name in names:
            try:
                stat = (current_path / name).lstat()
            except OSError:
                continue
            files += 1
            total += stat.st_size
    return files, total


def list_backups(backups_dir: str | Path) -> list[dict]:
    """List archive and legacy directory snapshots newest-path-first."""
    root = Path(backups_dir).expanduser().resolve()
    if not root.is_dir():
        return []

    entries: list[dict] = []
    for current, dirs, names in os.walk(root):
        current_path = Path(current)
        if current_path != root and MANIFEST_NAME in names:
            files, size = _directory_size(current_path)
            entries.append(
                {
                    "path": str(current_path),
                    "name": current_path.name,
                    "relative": str(current_path.relative_to(root)),
                    "kind": "directory",
                    "files": files,
                    "bytes": size,
                }
            )
            dirs[:] = []
            continue
        for name in names:
            if not name.endswith(ARCHIVE_SUFFIX):
                continue
            path = current_path / name
            try:
                size = path.stat().st_size
            except OSError:
                continue
            entries.append(
                {
                    "path": str(path),
                    "name": name,
                    "relative": str(path.relative_to(root)),
                    "kind": "archive",
                    "files": 1,
                    "bytes": size,
                }
            )
    entries.sort(key=lambda entry: entry["relative"], reverse=True)
    return entries


def backup_stats(backups_dir: str | Path) -> dict:
    """Return the counts and sizes shown by ``GET /api/system``."""
    entries = list_backups(backups_dir)
    return {
        "files": sum(entry["files"] for entry in entries),
        "bytes": sum(entry["bytes"] for entry in entries),
        "runs": len(entries),
        "archives": sum(1 for entry in entries if entry["kind"] == "archive"),
        "legacy": sum(1 for entry in entries if entry["kind"] == "directory"),
    }


def _resolve_backup(path: str | Path, backups_dir: str | Path | None) -> Path:
    target = Path(path).expanduser().resolve()
    if backups_dir is not None:
        root = Path(backups_dir).expanduser().resolve()
        if not _is_within(target, root):
            raise BackupError("Backup is outside the backup root.")
    return target


def delete_backup(
    path: str | Path, *, backups_dir: str | Path | None = None
) -> bool:
    """Delete an archive or legacy snapshot, pruning empty run folders."""
    target = _resolve_backup(path, backups_dir)
    if target.is_symlink() or target.is_file():
        try:
            target.unlink()
        except OSError as exc:
            raise BackupError(f"Could not delete the backup: {exc}") from exc
    elif target.is_dir():
        try:
            shutil.rmtree(target)
        except OSError as exc:
            raise BackupError(f"Could not delete the backup: {exc}") from exc
    else:
        return False

    if backups_dir is not None:
        root = Path(backups_dir).expanduser().resolve()
        parent = target.parent
        while parent != root and _is_within(parent, root):
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent
    return True


def _safe_target(destination: Path, member_name: str) -> Path:
    target = (destination / member_name).resolve()
    if not target.is_relative_to(destination) or target == destination:
        raise BackupError(f"Unsafe archive member: {member_name}")
    return target


def _validated_members(
    archive: tarfile.TarFile, destination: Path
) -> list[tarfile.TarInfo]:
    members = []
    for member in archive.getmembers():
        name = member.name
        parts = Path(name).parts
        if not name or Path(name).is_absolute() or ".." in parts:
            raise BackupError(f"Unsafe archive member: {name}")
        target = _safe_target(destination, name)
        if member.issym():
            link = Path(member.linkname)
            link_target = (
                link.resolve()
                if link.is_absolute()
                else (target.parent / link).resolve()
            )
            if not link_target.is_relative_to(destination):
                raise BackupError(f"Unsafe archive link: {name}")
        elif member.islnk():
            _safe_target(destination, member.linkname)
        members.append(member)
    return members


def _extract_manually(
    archive: tarfile.TarFile,
    members: list[tarfile.TarInfo],
    destination: Path,
) -> None:
    """Fallback extraction for Python versions without ``data_filter``."""
    for member in members:
        target = _safe_target(destination, member.name)
        target.parent.mkdir(parents=True, exist_ok=True)
        if member.isdir():
            target.mkdir(parents=True, exist_ok=True)
            os.chmod(target, member.mode & 0o777)
        elif member.issym():
            if target.is_symlink() or target.exists():
                target.unlink()
            os.symlink(member.linkname, target)
        elif member.islnk():
            source = _safe_target(destination, member.linkname)
            if target.is_symlink() or target.exists():
                target.unlink()
            os.link(source, target)
        elif member.isfile():
            extracted = archive.extractfile(member)
            if extracted is None:
                continue
            with target.open("wb") as handle:
                shutil.copyfileobj(extracted, handle)
            os.chmod(target, member.mode & 0o777)


def _extract_archive(archive_path: Path, destination: Path) -> None:
    destination = destination.expanduser().resolve()
    try:
        destination.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise BackupError(f"Could not create the working directory: {exc}") from exc

    try:
        with tarfile.open(archive_path, mode="r:gz") as archive:
            members = _validated_members(archive, destination)
            if hasattr(tarfile, "data_filter"):
                try:
                    archive.extractall(
                        destination, members=members, filter="data"
                    )
                except TypeError:  # pragma: no cover - pre-backport Python
                    _extract_manually(archive, members, destination)
            else:  # pragma: no cover - exercised on older Python 3.10 builds
                _extract_manually(archive, members, destination)
    except BackupError:
        raise
    except (OSError, tarfile.TarError) as exc:
        raise BackupError(f"Could not restore the backup: {exc}") from exc


def restore_backup(
    path: str | Path,
    workdir: str | Path,
    *,
    backups_dir: str | Path | None = None,
) -> dict:
    """Restore an archive or legacy uncompressed snapshot over *workdir*."""
    target = _resolve_backup(path, backups_dir)
    if not target.exists():
        raise BackupError(f"Backup not found: {target}")
    destination = Path(workdir).expanduser().resolve()

    if target.is_file() and target.name.endswith(ARCHIVE_SUFFIX):
        _extract_archive(target, destination)
        kind = "archive"
    elif target.is_dir():
        try:
            destination.mkdir(parents=True, exist_ok=True)
            shutil.copytree(
                target,
                destination,
                dirs_exist_ok=True,
                symlinks=True,
                copy_function=shutil.copy2,
            )
        except OSError as exc:
            raise BackupError(f"Could not restore the backup: {exc}") from exc
        kind = "directory"
    else:
        raise BackupError(f"Unsupported backup: {target}")

    return {
        "path": str(target),
        "workdir": str(destination),
        "kind": kind,
    }
