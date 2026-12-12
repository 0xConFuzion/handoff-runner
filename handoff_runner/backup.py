"""Snapshot a working directory before the runner modifies it.

Backups live under ``data/backups/`` as deflated ``.zip`` archives and contain
a copy of the working directory plus a small ``.handoff-backup.json``
manifest.  Legacy ``.tar.gz`` archives and uncompressed snapshot directories
are still listed, restored, and deleted.  The copy preserves symlinks and Unix
modes, skips well-known dependency/cache folders, and skips app-managed data
so a restore does not waste time or disk on reproducible artifacts.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import tarfile
import tempfile
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable

from handoff_runner.permissions import clamp_archive_mode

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
ARCHIVE_SUFFIX = ".zip"
LEGACY_ARCHIVE_SUFFIXES = (".tar.gz",)
_RUN_NAME_RE = re.compile(r"^run-(\d+)-(\d{8}-\d{6})$")
_RESTORE_NAME_RE = re.compile(r"^restore-(\d{8}-\d{6})$")
_STAMP_FORMAT = "%Y%m%d-%H%M%S"


class BackupError(RuntimeError):
    """The working directory could not be snapshotted or restored."""


def _timestamp() -> str:
    return datetime.now().astimezone().strftime(_STAMP_FORMAT)


def timestamp_slug() -> str:
    """A filesystem-safe timestamp used to group one run's backups."""
    return _timestamp()


def _is_within(path: Path, root: Path) -> bool:
    return path == root or path.is_relative_to(root)


def _excluded(path: Path, exclude_roots: set[Path]) -> bool:
    return any(_is_within(path, root) for root in exclude_roots)


def _iso_from_timestamp(stamp: str) -> str | None:
    try:
        parsed = datetime.strptime(stamp, _STAMP_FORMAT)
    except ValueError:
        return None
    return parsed.astimezone().isoformat(timespec="seconds")


def _iso_from_mtime(value: float) -> str:
    return datetime.fromtimestamp(value).astimezone().isoformat(timespec="seconds")


def _is_legacy_archive(name: str) -> bool:
    return any(name.endswith(suffix) for suffix in LEGACY_ARCHIVE_SUFFIXES)


def _is_archive(name: str) -> bool:
    return name.endswith(ARCHIVE_SUFFIX) or _is_legacy_archive(name)


def _zip_member_count(path: Path) -> tuple[int, bool]:
    """Return (non-directory member count, readable) from the central dir."""
    try:
        with zipfile.ZipFile(path) as archive:
            return sum(1 for info in archive.infolist() if not info.is_dir()), True
    except (zipfile.BadZipFile, OSError):
        return 1, False


def _zip_info(name: str, mode: int, *, is_dir: bool = False) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name if not is_dir or name.endswith("/") else name + "/")
    info.create_system = 3  # Unix, so external_attr carries the mode.
    info.external_attr = (mode & 0xFFFF) << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    year, month, day, hour, minute, second = datetime.now().timetuple()[:6]
    if year < 1980:  # zipfile cannot encode timestamps before DOS epoch.
        year, month, day = 1980, 1, 1
    info.date_time = (year, month, day, hour, minute, second)
    return info


def _archive_tree_zip(
    archive: zipfile.ZipFile,
    source: Path,
    *,
    skip_root: Path,
    exclude_roots: set[Path],
    skip_names: set[str] | None = None,
) -> tuple[int, int, list[str]]:
    """Add *source* to *archive*, returning (files, bytes, errors)."""
    errors: list[str] = []
    file_count = 0
    byte_count = 0
    skipped = SKIP_NAMES | set(skip_names or ())
    stack: list[tuple[Path, str]] = [(source, "")]

    while stack:
        current, arc_base = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError as exc:
            errors.append(f"{current}: {exc}")
            continue

        for entry in entries:
            if entry.name in skipped:
                continue
            source_path = Path(entry.path)
            arcname = f"{arc_base}/{entry.name}" if arc_base else entry.name
            try:
                if entry.is_symlink():
                    target = os.readlink(source_path)
                    mode = stat.S_IFLNK | stat.S_IMODE(os.lstat(source_path).st_mode)
                    archive.writestr(_zip_info(arcname, mode), target)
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
                    mode = stat.S_IFDIR | stat.S_IMODE(os.lstat(source_path).st_mode)
                    archive.writestr(_zip_info(arcname, mode, is_dir=True), b"")
                    stack.append((source_path, arcname))
                elif entry.is_file(follow_symlinks=False):
                    archive.write(source_path, arcname)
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
    skip_names: Iterable[str] | None = None,
) -> dict:
    """Archive *workdir* into a new ``.zip`` under *backups_dir*.

    Pass *label* (a relative path such as ``run-000001/01-step``) to control the
    archive name.  *skip_names* adds names to the default cache/vendor skip
    list.  Raises :class:`BackupError` only when nothing could be written.
    Per-file copy problems are returned in ``errors`` so the caller can log
    them and keep the run going.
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
    # Never back up the backup folder when it sits inside the working tree.
    exclude_roots.add(root)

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
        "format": ARCHIVE_SUFFIX.lstrip("."),
    }

    temporary = destination.with_name(destination.name + ".tmp")
    try:
        with zipfile.ZipFile(
            temporary, "w", zipfile.ZIP_DEFLATED, compresslevel=6
        ) as archive:
            file_count, byte_count, errors = _archive_tree_zip(
                archive,
                source,
                skip_root=root,
                exclude_roots=exclude_roots,
                skip_names=None if skip_names is None else set(skip_names),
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
            archive.writestr(_zip_info(MANIFEST_NAME, stat.S_IFREG | 0o644), manifest)
        if file_count == 0 and errors:
            raise BackupError(f"Could not back up {source}: {errors[0]}")
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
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
                stat_result = (current_path / name).lstat()
            except OSError:
                continue
            files += 1
            total += stat_result.st_size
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
            try:
                modified = _iso_from_mtime(current_path.stat().st_mtime)
            except OSError:
                modified = None
            entries.append(
                {
                    "path": str(current_path),
                    "name": current_path.name,
                    "relative": str(current_path.relative_to(root)),
                    "kind": "directory",
                    "format": "directory",
                    "files": files,
                    "bytes": size,
                    "modified_at": modified,
                }
            )
            dirs[:] = []
            continue
        for name in names:
            if not _is_archive(name):
                continue
            path = current_path / name
            try:
                stat_result = path.stat()
            except OSError:
                continue
            if name.endswith(ARCHIVE_SUFFIX):
                files, readable = _zip_member_count(path)
                entry_format = "zip"
            else:
                files, readable = 1, True
                entry_format = "tar.gz"
            entry = {
                "path": str(path),
                "name": name,
                "relative": str(path.relative_to(root)),
                "kind": "archive",
                "format": entry_format,
                "files": files,
                "bytes": stat_result.st_size,
                "modified_at": _iso_from_mtime(stat_result.st_mtime),
            }
            if not readable:
                entry["error"] = "Unreadable archive"
            entries.append(entry)
    entries.sort(key=lambda entry: entry["relative"], reverse=True)
    return entries


def _run_created_at(name: str, snapshots: list[dict]) -> tuple[str | None, int | None]:
    match = _RUN_NAME_RE.match(name)
    if match:
        created = _iso_from_timestamp(match.group(2))
        if created:
            return created, int(match.group(1))
        return None, int(match.group(1))
    match = _RESTORE_NAME_RE.match(name)
    if match:
        created = _iso_from_timestamp(match.group(1))
        if created:
            return created, None
        return None, None
    newest = max(
        (snap.get("modified_at") for snap in snapshots if snap.get("modified_at")),
        default=None,
    )
    return newest, None


def list_backup_runs(backups_dir: str | Path) -> list[dict]:
    """Group the flat snapshot listing into run folders for the UI."""
    root = Path(backups_dir).expanduser().resolve()
    entries = list_backups(root)
    groups: dict[str, dict] = {}

    for entry in entries:
        parts = Path(entry["relative"]).parts
        group_name = parts[0] if len(parts) > 1 else "."
        group = groups.get(group_name)
        if group is None:
            if group_name == ".":
                group_path = root
                loose = True
            else:
                group_path = root / group_name
                loose = False
            group = {
                "name": group_name,
                "path": str(group_path),
                "run_id": None,
                "created_at": None,
                "modified_at": None,
                "bytes": 0,
                "snapshot_count": 0,
                "files": 0,
                "snapshots": [],
                "loose": loose,
            }
            groups[group_name] = group
        snapshot = dict(entry)
        snapshot["relative"] = str(Path(group_name) / Path(entry["relative"]).name)
        group["snapshots"].append(snapshot)
        group["bytes"] += entry.get("bytes", 0)
        group["files"] += entry.get("files", 0)
        group["snapshot_count"] += 1
        modified = entry.get("modified_at")
        if modified and (group["modified_at"] is None or modified > group["modified_at"]):
            group["modified_at"] = modified

    runs: list[dict] = []
    for name, group in groups.items():
        created, run_id = _run_created_at(name, group["snapshots"])
        group["created_at"] = created or group["modified_at"]
        group["run_id"] = run_id
        group["snapshots"].sort(key=lambda snap: snap["name"])
        runs.append(group)

    runs.sort(
        key=lambda run: (run.get("created_at") or "", run["name"]), reverse=True
    )
    return runs


def backup_stats(backups_dir: str | Path) -> dict:
    """Return the counts and sizes shown by ``GET /api/system``."""
    runs = list_backup_runs(backups_dir)
    snapshots = [snap for run in runs for snap in run["snapshots"]]
    return {
        "files": sum(snap.get("files", 0) for snap in snapshots),
        "bytes": sum(snap.get("bytes", 0) for snap in snapshots),
        "runs": len(runs),
        "archives": sum(1 for snap in snapshots if snap["kind"] == "archive"),
        "zips": sum(1 for snap in snapshots if snap.get("format") == "zip"),
        "tarballs": sum(
            1 for snap in snapshots if snap.get("format") == "tar.gz"
        ),
        "legacy": sum(1 for snap in snapshots if snap["kind"] == "directory"),
    }


def _resolve_backup(path: str | Path, backups_dir: str | Path | None) -> Path:
    target = Path(path).expanduser().resolve()
    if backups_dir is not None:
        root = Path(backups_dir).expanduser().resolve()
        if not _is_within(target, root):
            raise BackupError("Backup is outside the backup root.")
        if target == root:
            raise BackupError("The backup root itself cannot be changed.")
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


def _protected(path: Path, protect: Iterable[str | Path]) -> bool:
    for candidate in protect:
        try:
            guard = Path(candidate).expanduser().resolve()
        except (OSError, RuntimeError):
            continue
        if _is_within(path, guard):
            return True
    return False


def prune_backups(
    backups_dir: str | Path,
    mode: str,
    *,
    max_backups: int = 0,
    max_days: int = 0,
    protect: Iterable[str | Path] = (),
) -> dict:
    """Apply a retention policy to recognized snapshots.

    ``keep_all`` never deletes anything. ``keep_last`` keeps the newest
    ``max_backups`` run groups. ``keep_days`` deletes snapshots older than
    ``max_days``. Paths in *protect* are never deleted, so the active run's
    backup folder survives post-run pruning.
    """
    report = {
        "mode": mode,
        "max_backups": max_backups,
        "max_days": max_days,
        "deleted": [],
        "bytes": 0,
        "runs_removed": 0,
    }
    root = Path(backups_dir).expanduser().resolve()
    if mode not in {"keep_all", "keep_last", "keep_days"} or not root.is_dir():
        return report
    if mode == "keep_all":
        return report

    protected = list(protect)
    runs = list_backup_runs(root)
    existing_run_paths = {
        Path(run["path"]) for run in runs if not run.get("loose")
    }

    def remove_snapshot(snapshot: dict, run: dict) -> None:
        path = Path(snapshot["path"])
        if run.get("loose"):
            if _protected(path, protected):
                return
        elif _protected(Path(run["path"]), protected):
            return
        try:
            deleted = delete_backup(path, backups_dir=root)
        except BackupError:
            return
        if deleted:
            report["deleted"].append(str(path))
            report["bytes"] += int(snapshot.get("bytes", 0) or 0)

    if mode == "keep_last":
        try:
            keep = max(0, int(max_backups))
        except (TypeError, ValueError):
            keep = 0
        for run in runs[keep:]:
            for snapshot in run["snapshots"]:
                remove_snapshot(snapshot, run)
    elif mode == "keep_days":
        try:
            days = max(0, int(max_days))
        except (TypeError, ValueError):
            days = 0
        cutoff = datetime.now().astimezone() - timedelta(days=days)
        for run in runs:
            for snapshot in run["snapshots"]:
                stamp = snapshot.get("modified_at")
                try:
                    modified = datetime.fromisoformat(stamp) if stamp else None
                except ValueError:
                    modified = None
                if modified is not None and modified >= cutoff:
                    continue
                remove_snapshot(snapshot, run)

    report["runs_removed"] = sum(
        1 for path in existing_run_paths if not path.exists()
    )
    return report


def prune_backups_from_settings(
    backups_dir: str | Path,
    settings: dict,
    *,
    protect: Iterable[str | Path] = (),
) -> dict:
    """Read the retention keys from a settings mapping and prune."""
    mode = str(settings.get("backup_retention_mode") or "keep_all")
    try:
        max_backups = int(settings.get("max_backups") or 0)
    except (TypeError, ValueError):
        max_backups = 0
    try:
        max_days = int(settings.get("backup_retention_days") or 0)
    except (TypeError, ValueError):
        max_days = 0
    return prune_backups(
        backups_dir,
        mode,
        max_backups=max_backups,
        max_days=max_days,
        protect=protect,
    )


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


def _zip_mode(info: zipfile.ZipInfo) -> int:
    return (info.external_attr >> 16) & 0xFFFF


def _validate_zip_member(info: zipfile.ZipInfo, destination: Path) -> Path:
    name = info.filename
    parts = Path(name).parts
    if (
        not name
        or name.startswith(("/", "\\"))
        or Path(name).is_absolute()
        or ".." in parts
    ):
        raise BackupError(f"Unsafe archive member: {name}")
    # Keep the lexical target for writing, but validate the resolved target so
    # an existing symlink in the destination cannot redirect writes outside it.
    target = destination.joinpath(*parts)
    resolved = target.resolve()
    if not resolved.is_relative_to(destination) or resolved == destination:
        raise BackupError(f"Unsafe archive member: {name}")
    return target


def _extract_zip(archive_path: Path, destination: Path) -> None:
    destination = destination.expanduser().resolve()
    try:
        destination.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise BackupError(f"Could not create the working directory: {exc}") from exc

    try:
        with zipfile.ZipFile(archive_path) as archive:
            for info in archive.infolist():
                target = _validate_zip_member(info, destination)
                mode = _zip_mode(info)
                if info.is_dir() or stat.S_ISDIR(mode):
                    target.mkdir(parents=True, exist_ok=True)
                    clamped_mode = clamp_archive_mode((mode & 0o7777) or 0o755, is_dir=True)
                    os.chmod(target, clamped_mode)
                    continue

                target.parent.mkdir(parents=True, exist_ok=True)
                if stat.S_ISLNK(mode):
                    link = archive.read(info).decode("utf-8", errors="surrogateescape")
                    link_path = Path(link)
                    link_target = (
                        link_path.resolve()
                        if link_path.is_absolute()
                        else (target.parent / link_path).resolve()
                    )
                    if not link_target.is_relative_to(destination):
                        raise BackupError(f"Unsafe archive link: {info.filename}")
                    if target.is_symlink() or target.exists():
                        target.unlink()
                    os.symlink(link, target)
                    continue

                if target.is_symlink() or target.is_file():
                    target.unlink()
                with archive.open(info) as source, target.open("wb") as handle:
                    shutil.copyfileobj(source, handle)
                if mode:
                    clamped_mode = clamp_archive_mode(mode & 0o7777, is_dir=False)
                    os.chmod(target, clamped_mode)
    except BackupError:
        raise
    except (OSError, zipfile.BadZipFile) as exc:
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
        _extract_zip(target, destination)
        kind = "archive"
        archive_format = "zip"
    elif target.is_file() and _is_legacy_archive(target.name):
        _extract_archive(target, destination)
        kind = "archive"
        archive_format = "tar.gz"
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
        archive_format = "directory"
    else:
        raise BackupError(f"Unsupported backup: {target}")

    return {
        "path": str(target),
        "workdir": str(destination),
        "kind": kind,
        "format": archive_format,
    }
