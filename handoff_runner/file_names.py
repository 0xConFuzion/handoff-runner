"""Safe handoff filename helpers shared by the app and the importer service."""
from __future__ import annotations

import errno
import os
import re
import tempfile
from pathlib import Path


def sanitize_filename(name: str) -> str:
    name = Path(str(name or "")).name.strip()
    name = re.sub(r"[^A-Za-z0-9 ._()-]+", "-", name)
    name = re.sub(r"-{2,}", "-", name).strip(" .-")
    if not name:
        name = "handoff"
    if not name.lower().endswith(".md"):
        name += ".md"
    stem = Path(name).stem[:80]
    return stem + ".md"


def unique_path(directory: Path, filename: str) -> Path:
    candidate = directory / filename
    if not candidate.exists() and not candidate.is_symlink():
        return candidate
    stem = Path(filename).stem
    suffix = Path(filename).suffix or ".md"
    for index in range(2, 1000):
        candidate = directory / f"{stem} ({index}){suffix}"
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
    raise RuntimeError("Could not find a free filename.")


def write_text_unique(
    directory: Path,
    filename: str,
    content: str,
    *,
    encoding: str = "utf-8",
    mode: int = 0o644,
) -> Path:
    """Create a new file without ever replacing or following an existing path.

    ``unique_path`` is only a naming helper; two writers can still race for the
    same free name. This function uses ``O_CREAT | O_EXCL`` (and ``O_NOFOLLOW``
    where available) so the loser gets ``FileExistsError`` and tries the next
    suffix instead of clobbering a file or following a symlink.
    """
    directory = Path(directory)
    base = Path(filename)
    stem = base.stem
    suffix = base.suffix or ".md"
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{stem}-",
        suffix=".tmp",
        dir=directory,
    )
    temporary = Path(temporary)
    try:
        os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, "w", encoding=encoding, newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        for index in range(1, 1000):
            candidate = directory / (filename if index == 1 else f"{stem} ({index}){suffix}")
            try:
                # link() is an atomic no-replace publish. The .tmp file is not
                # discovered as a handoff, so readers never see partial content.
                os.link(temporary, candidate)
            except FileExistsError:
                continue
            except OSError as exc:
                if exc.errno in {errno.EPERM, errno.EOPNOTSUPP, errno.EXDEV}:
                    # Hard links are unavailable on some filesystems. Fall back
                    # to exclusive creation and remove the temporary file.
                    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
                    if hasattr(os, "O_NOFOLLOW"):
                        flags |= os.O_NOFOLLOW
                    try:
                        final_fd = os.open(candidate, flags, mode)
                    except FileExistsError:
                        continue
                    try:
                        with os.fdopen(final_fd, "w", encoding=encoding, newline="\n") as handle:
                            handle.write(content)
                            handle.flush()
                            os.fsync(handle.fileno())
                    except Exception:
                        try:
                            candidate.unlink()
                        except OSError:
                            pass
                        raise
                    return candidate
                raise
            return candidate
        raise RuntimeError("Could not find a free filename.")
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
