"""Unit tests for compressed backups, listing, deletion, and restore."""
from __future__ import annotations

import io
import tarfile
from pathlib import Path

import pytest

from handoff_runner.backup import (
    ARCHIVE_SUFFIX,
    MANIFEST_NAME,
    BackupError,
    backup_stats,
    create_backup,
    delete_backup,
    list_backups,
    restore_backup,
)


def _write(path: Path, text: str, mode: int | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if mode is not None:
        path.chmod(mode)
    return path


def _make_workdir(tmp_path: Path) -> Path:
    work = tmp_path / "work"
    _write(work / "keep.txt", "keep")
    _write(work / "src" / "app.py", "print('ok')\n")
    _write(work / "run.sh", "#!/bin/sh\necho ok\n", 0o755)
    _write(work / "data" / "app.db", "not backed up")
    _write(work / "models" / "big.gguf", "not backed up")
    _write(work / ".venv" / "bin" / "python", "not backed up")
    _write(work / "__pycache__" / "cache.pyc", "not backed up")
    _write(work / ".git" / "HEAD", "ref: refs/heads/main\n")
    return work


def test_create_backup_writes_compressed_archive_with_exclusions(tmp_path):
    work = _make_workdir(tmp_path)
    backups = tmp_path / "backups"

    info = create_backup(
        work,
        backups,
        run_id=7,
        label="run-000007-20261206/01-step",
        exclude_paths=(work / "data", work / "models"),
    )

    archive_path = Path(info["path"])
    assert archive_path.name == f"01-step{ARCHIVE_SUFFIX}"
    assert archive_path.is_file()
    assert info["compressed"] is True
    assert info["format"] == "tar.gz"
    assert info["archive_bytes"] == archive_path.stat().st_size
    assert info["file_count"] == 4
    assert info["errors"] == []

    with tarfile.open(archive_path, mode="r:gz") as archive:
        names = set(archive.getnames())
        run_sh = archive.getmember("run.sh")

    assert "keep.txt" in names
    assert "src/app.py" in names
    assert "run.sh" in names
    assert ".git/HEAD" in names
    assert MANIFEST_NAME in names
    assert not any(name.startswith(("data", "models", ".venv", "__pycache__")) for name in names)
    assert run_sh.mode & 0o111


def test_list_backups_and_stats_cover_archives_and_legacy_directories(tmp_path):
    work = _make_workdir(tmp_path)
    backups = tmp_path / "backups"
    info = create_backup(
        work,
        backups,
        run_id=8,
        label="run-000008-20261206/01-step",
        exclude_paths=(work / "data", work / "models"),
    )

    legacy = backups / "run-000007-20261205" / "01-legacy"
    _write(legacy / MANIFEST_NAME, "{}\n")
    _write(legacy / "legacy.txt", "legacy")

    entries = list_backups(backups)
    by_kind = {entry["kind"]: entry for entry in entries}
    assert set(by_kind) == {"archive", "directory"}
    assert by_kind["archive"]["path"] == info["path"]
    assert by_kind["archive"]["bytes"] == Path(info["path"]).stat().st_size
    assert by_kind["directory"]["path"] == str(legacy)
    assert by_kind["directory"]["files"] == 2

    stats = backup_stats(backups)
    assert stats["runs"] == 2
    assert stats["archives"] == 1
    assert stats["legacy"] == 1
    assert stats["bytes"] == (
        Path(info["path"]).stat().st_size + by_kind["directory"]["bytes"]
    )


def test_delete_backup_removes_archives_and_prunes_empty_run_folders(tmp_path):
    work = _make_workdir(tmp_path)
    backups = tmp_path / "backups"
    info = create_backup(
        work,
        backups,
        run_id=9,
        label="run-000009-20261206/01-step",
        exclude_paths=(work / "data", work / "models"),
    )
    archive_path = Path(info["path"])
    run_dir = archive_path.parent
    assert run_dir.is_dir()

    assert delete_backup(archive_path, backups_dir=backups) is True
    assert not archive_path.exists()
    assert not run_dir.exists()


def test_restore_archive_preserves_contents_and_executable_mode(tmp_path):
    work = _make_workdir(tmp_path)
    backups = tmp_path / "backups"
    info = create_backup(
        work,
        backups,
        run_id=10,
        label="run-000010-20261206/01-step",
        exclude_paths=(work / "data", work / "models"),
    )

    destination = tmp_path / "restored"
    result = restore_backup(info["path"], destination, backups_dir=backups)

    assert result["kind"] == "archive"
    assert (destination / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert (destination / "src" / "app.py").read_text(encoding="utf-8") == "print('ok')\n"
    assert (destination / "run.sh").stat().st_mode & 0o111
    assert (destination / ".git" / "HEAD").is_file()
    assert not (destination / "data").exists()
    assert not (destination / "models").exists()


def test_restore_legacy_directory_snapshot(tmp_path):
    legacy = tmp_path / "backups" / "run-legacy" / "01-old"
    _write(legacy / MANIFEST_NAME, "{}\n")
    _write(legacy / "old.txt", "old")
    _write(legacy / "run.sh", "#!/bin/sh\n", 0o755)

    destination = tmp_path / "restored-legacy"
    result = restore_backup(
        legacy, destination, backups_dir=tmp_path / "backups"
    )

    assert result["kind"] == "directory"
    assert (destination / "old.txt").read_text(encoding="utf-8") == "old"
    assert (destination / "run.sh").stat().st_mode & 0o111


def test_restore_rejects_path_traversal(tmp_path):
    archive_path = tmp_path / "bad.tar.gz"
    with tarfile.open(archive_path, mode="w:gz") as archive:
        payload = b"evil"
        member = tarfile.TarInfo("../escaped.txt")
        member.size = len(payload)
        archive.addfile(member, io.BytesIO(payload))

    with pytest.raises(BackupError):
        restore_backup(archive_path, tmp_path / "destination")

    assert not (tmp_path / "escaped.txt").exists()
