"""Snapshot a working directory before the runner modifies it.

Backups live under ``data/backups/run-<id>-<timestamp>/`` and contain a copy of
the working directory plus a small ``.handoff-backup.json`` manifest.  The copy
preserves symlinks and skips only well-known dependency/cache folders so a
restore does not waste time or disk on reproducible artifacts.
"""
from __future__ import annotations

import json
import os
import shutil
from datetime import datetime
from pathlib import Path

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


class BackupError(RuntimeError):
    """The working directory could not be snapshotted."""


def _timestamp() -> str:
    return datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")


def timestamp_slug() -> str:
    """A filesystem-safe timestamp used to group one run's backups."""
    return _timestamp()


def _copy_tree(
    source: Path,
    destination: Path,
    *,
    skip_root: Path,
) -> tuple[int, int, list[str]]:
    """Copy *source* into *destination*, returning (files, bytes, errors)."""
    errors: list[str] = []
    file_count = 0
    byte_count = 0
    stack: list[tuple[Path, Path]] = [(source, destination)]

    while stack:
        current, target = stack.pop()
        try:
            target.mkdir(parents=True, exist_ok=True)
            entries = list(os.scandir(current))
        except OSError as exc:
            errors.append(f"{current}: {exc}")
            continue

        for entry in entries:
            if entry.name in SKIP_NAMES:
                continue
            source_path = Path(entry.path)
            target_path = target / entry.name
            try:
                # Never recurse into the backup folder itself (it can sit
                # inside the working directory).
                try:
                    resolves_to_backup = source_path.resolve() == skip_root
                except (OSError, RuntimeError):
                    resolves_to_backup = False
                if resolves_to_backup:
                    continue
                if entry.is_symlink():
                    os.symlink(os.readlink(source_path), target_path)
                    file_count += 1
                elif entry.is_dir(follow_symlinks=False):
                    stack.append((source_path, target_path))
                elif entry.is_file(follow_symlinks=False):
                    shutil.copy2(source_path, target_path, follow_symlinks=False)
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
) -> dict:
    """Copy *workdir* into a new folder under *backups_dir*.

    Pass *label* (a relative path such as ``run-000001/01-step``) to control the
    snapshot folder.  Raises :class:`BackupError` only when nothing could be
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

    timestamp = timestamp or _timestamp()
    if label:
        label_path = Path(label)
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
            f"run-{run_id:06d}-{timestamp}"
            if run_id is not None
            else f"manual-{timestamp}"
        )
        destination = root / label
    suffix = 2
    while destination.exists():
        destination = destination.with_name(f"{destination.name}-{suffix}")
        suffix += 1

    try:
        destination.mkdir(parents=True)
    except OSError as exc:
        raise BackupError(f"Could not create the backup folder: {exc}") from exc

    file_count, byte_count, errors = _copy_tree(
        source, destination, skip_root=root
    )

    info = {
        "path": str(destination),
        "workdir": str(source),
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "run_id": run_id,
        "file_count": file_count,
        "bytes": byte_count,
        "errors": errors[:50],
    }
    if errors:
        info["error_count"] = len(errors)
    try:
        (destination / MANIFEST_NAME).write_text(
            json.dumps(info, indent=2) + "\n", encoding="utf-8"
        )
    except OSError as exc:
        errors.append(f"manifest: {exc}")

    if file_count == 0 and errors:
        raise BackupError(f"Could not back up {source}: {errors[0]}")
    return info
