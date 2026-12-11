"""Unit and API tests for zip backups, listing, retention, delete, and restore."""
from __future__ import annotations

import io
import json
import os
import stat
import sys
import tarfile
import time
import zipfile
from pathlib import Path

import pytest

from handoff_runner.backup import (
    ARCHIVE_SUFFIX,
    MANIFEST_NAME,
    BackupError,
    backup_stats,
    create_backup,
    delete_backup,
    list_backup_runs,
    list_backups,
    prune_backups,
    restore_backup,
)

from auth_util import authenticate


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


def _create(
    work: Path,
    backups: Path,
    label: str,
    *,
    run_id: int | None = None,
) -> dict:
    return create_backup(
        work,
        backups,
        run_id=run_id,
        label=label,
        exclude_paths=(work / "data", work / "models"),
    )


def test_create_backup_writes_zip_with_manifest_and_exclusions(tmp_path):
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
    assert info["format"] == "zip"
    assert info["archive_bytes"] == archive_path.stat().st_size
    assert info["file_count"] == 4
    assert info["errors"] == []
    assert not archive_path.with_name(archive_path.name + ".tmp").exists()

    with zipfile.ZipFile(archive_path) as archive:
        names = set(archive.namelist())
        manifest = json.loads(archive.read(MANIFEST_NAME))
        run_sh = archive.getinfo("run.sh")

    assert "keep.txt" in names
    assert "src/app.py" in names
    assert "src/" in names
    assert "run.sh" in names
    assert ".git/HEAD" in names
    assert MANIFEST_NAME in names
    assert manifest["format"] == "zip"
    assert not any(
        name.startswith(("data", "models", ".venv", "__pycache__"))
        for name in names
    )
    assert run_sh.external_attr >> 16 & 0o111


def test_zip_counts_come_from_central_directory_and_bad_zip_is_flagged(tmp_path):
    work = _make_workdir(tmp_path)
    backups = tmp_path / "backups"
    info = _create(work, backups, "run-000008-20261206/01-step")
    bad = backups / "run-000008-20261206" / "02-bad.zip"
    bad.write_bytes(b"this is not a zip file")

    entries = list_backups(backups)
    by_name = {entry["name"]: entry for entry in entries}
    # The central directory also counts the manifest member.
    assert by_name[Path(info["path"]).name]["files"] == info["file_count"] + 1
    assert by_name[Path(info["path"]).name]["format"] == "zip"
    assert by_name["02-bad.zip"]["files"] == 1
    assert by_name["02-bad.zip"].get("error")

    stats = backup_stats(backups)
    assert stats["zips"] == 2
    assert stats["tarballs"] == 0
    assert stats["legacy"] == 0


def test_zip_preserves_symlinks_empty_dirs_and_executable_modes(tmp_path):
    work = _make_workdir(tmp_path)
    (work / "empty").mkdir()
    os.symlink("keep.txt", work / "link.txt")
    backups = tmp_path / "backups"
    info = _create(work, backups, "run-000009-20261206/01-step")

    with zipfile.ZipFile(info["path"]) as archive:
        link_info = archive.getinfo("link.txt")
        assert stat.S_ISLNK(link_info.external_attr >> 16)
        assert archive.read("link.txt").decode() == "keep.txt"
        assert archive.getinfo("empty/").is_dir()

    destination = tmp_path / "restored"
    result = restore_backup(info["path"], destination, backups_dir=backups)

    assert result["kind"] == "archive"
    assert result["format"] == "zip"
    assert (destination / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert (destination / "run.sh").stat().st_mode & 0o111
    assert (destination / "empty").is_dir()
    assert (destination / "link.txt").is_symlink()
    assert os.readlink(destination / "link.txt") == "keep.txt"


def test_zip_restore_overwrites_symlink_with_regular_file(tmp_path):
    backups = tmp_path / "backups"
    source = tmp_path / "source"
    _write(source / "file.txt", "from archive")
    info = _create(source, backups, "run-000010-20261206/01-step")

    destination = tmp_path / "restore-target"
    destination.mkdir()
    _write(destination / "other.txt", "outside target")
    os.symlink(destination / "other.txt", destination / "file.txt")

    restore_backup(info["path"], destination, backups_dir=backups)

    assert not (destination / "file.txt").is_symlink()
    assert (destination / "file.txt").read_text(encoding="utf-8") == "from archive"
    assert (destination / "other.txt").read_text(encoding="utf-8") == "outside target"


def test_zip_restore_rejects_path_traversal_and_absolute_members(tmp_path):
    for name in ("../escaped.txt", "/absolute.txt"):
        archive_path = tmp_path / f"bad-{abs(hash(name))}.zip"
        with zipfile.ZipFile(archive_path, "w") as archive:
            archive.writestr(name, b"evil")
        destination = tmp_path / "destination"
        with pytest.raises(BackupError):
            restore_backup(archive_path, destination)
        assert not (tmp_path / "escaped.txt").exists()
        assert not Path("/absolute.txt").exists()


def test_zip_restore_rejects_escaping_symlink_target(tmp_path):
    archive_path = tmp_path / "link-escape.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        info = zipfile.ZipInfo("link")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, "../../outside")

    destination = tmp_path / "destination"
    with pytest.raises(BackupError):
        restore_backup(archive_path, destination)
    assert not (destination / "link").exists()
    assert not (tmp_path / "outside").exists()


def test_restore_legacy_tar_archive_still_works(tmp_path):
    archive_path = tmp_path / "backups" / "run-legacy" / "01-old.tar.gz"
    archive_path.parent.mkdir(parents=True)
    with tarfile.open(archive_path, mode="w:gz") as archive:
        payload = b"legacy"
        member = tarfile.TarInfo("old.txt")
        member.size = len(payload)
        member.mode = 0o644
        archive.addfile(member, io.BytesIO(payload))
        script = b"#!/bin/sh\n"
        run = tarfile.TarInfo("run.sh")
        run.size = len(script)
        run.mode = 0o755
        archive.addfile(run, io.BytesIO(script))

    destination = tmp_path / "restored-tar"
    result = restore_backup(
        archive_path, destination, backups_dir=tmp_path / "backups"
    )

    assert result["kind"] == "archive"
    assert result["format"] == "tar.gz"
    assert (destination / "old.txt").read_text(encoding="utf-8") == "legacy"
    assert (destination / "run.sh").stat().st_mode & 0o111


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
    assert result["format"] == "directory"
    assert (destination / "old.txt").read_text(encoding="utf-8") == "old"
    assert (destination / "run.sh").stat().st_mode & 0o111


def test_restore_rejects_tar_path_traversal(tmp_path):
    archive_path = tmp_path / "bad.tar.gz"
    with tarfile.open(archive_path, mode="w:gz") as archive:
        payload = b"evil"
        member = tarfile.TarInfo("../escaped.txt")
        member.size = len(payload)
        archive.addfile(member, io.BytesIO(payload))

    with pytest.raises(BackupError):
        restore_backup(archive_path, tmp_path / "destination")

    assert not (tmp_path / "escaped.txt").exists()


def test_delete_backup_rejects_symlink_escape_and_protects_root(tmp_path):
    backups = tmp_path / "backups"
    backups.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    _write(outside / "keep.txt", "keep")
    (backups / "escape").symlink_to(outside, target_is_directory=True)

    with pytest.raises(BackupError):
        delete_backup(backups / "escape", backups_dir=backups)
    assert outside.is_dir()
    with pytest.raises(BackupError):
        delete_backup(backups, backups_dir=backups)
    assert backups.is_dir()


def test_delete_backup_removes_archive_and_prunes_empty_run(tmp_path):
    work = _make_workdir(tmp_path)
    backups = tmp_path / "backups"
    info = _create(work, backups, "run-000011-20261206/01-step")
    archive_path = Path(info["path"])
    run_dir = archive_path.parent

    assert delete_backup(archive_path, backups_dir=backups) is True
    assert not archive_path.exists()
    assert not run_dir.exists()


def test_list_backup_runs_groups_run_and_restore_folders(tmp_path):
    work = _make_workdir(tmp_path)
    backups = tmp_path / "backups"
    _create(
        work,
        backups,
        "run-000012-20261205-143000/01-survey",
        run_id=12,
    )
    _create(
        work,
        backups,
        "run-000012-20261205-143000/02-plan",
        run_id=12,
    )
    _create(work, backups, "restore-20261205-150000/pre-restore")
    loose = create_backup(work, backups, label="manual-snapshot")

    runs = list_backup_runs(backups)
    by_name = {run["name"]: run for run in runs}
    assert by_name["run-000012-20261205-143000"]["run_id"] == 12
    assert by_name["run-000012-20261205-143000"]["snapshot_count"] == 2
    assert by_name["run-000012-20261205-143000"]["created_at"].startswith(
        "2026-12-05T14:30:00"
    )
    assert by_name["restore-20261205-150000"]["run_id"] is None
    assert by_name["."]["loose"] is True
    assert Path(loose["path"]).name == "manual-snapshot.zip"


def test_prune_keep_all_and_keep_last_with_protect(tmp_path):
    work = _make_workdir(tmp_path)
    backups = tmp_path / "backups"
    for index in (1, 2, 3):
        _create(
            work,
            backups,
            f"run-00000{index}-2026120{index}-120000/01-step",
            run_id=index,
        )

    report = prune_backups(backups, "keep_all", max_backups=1)
    assert report["deleted"] == []
    assert len(list_backup_runs(backups)) == 3

    oldest = backups / "run-000001-20261201-120000"
    report = prune_backups(
        backups,
        "keep_last",
        max_backups=1,
        protect=(oldest,),
    )
    remaining = {run["name"] for run in list_backup_runs(backups)}
    assert remaining == {
        "run-000001-20261201-120000",
        "run-000003-20261203-120000",
    }
    assert report["runs_removed"] == 1
    assert oldest.is_dir()


def test_prune_keep_days_and_removes_empty_run_folders(tmp_path):
    work = _make_workdir(tmp_path)
    backups = tmp_path / "backups"
    old = _create(work, backups, "run-000001-20260101-000000/01-old")
    recent = _create(work, backups, "run-000002-20261206-000000/01-new")
    ten_days_ago = time.time() - 10 * 86400
    os.utime(old["path"], (ten_days_ago, ten_days_ago))

    report = prune_backups(backups, "keep_days", max_days=5)

    assert not Path(old["path"]).exists()
    assert not Path(old["path"]).parent.exists()
    assert Path(recent["path"]).exists()
    assert report["runs_removed"] == 1
    assert report["bytes"] > 0


# -- API --------------------------------------------------------------------


@pytest.fixture()
def api_client(tmp_path, monkeypatch):
    from handoff_runner import config

    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data" / "app.db")
    monkeypatch.setattr(config, "HANDOFFS_DIR", tmp_path / "handoffs")
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    monkeypatch.setattr(config, "BACKUPS_DIR", tmp_path / "data" / "backups")
    monkeypatch.setattr(config, "TOOLS_DIR", tmp_path / "data" / "tools")

    sys.modules.pop("app", None)
    import app as app_module

    app_module.store.set_settings(
        {
            "handoff_dir": str(tmp_path / "handoffs"),
            "workdir": str(tmp_path),
            "engine": "preview",
        }
    )
    with app_module.app.test_client() as test_client:
        authenticate(test_client, app_module)
        yield test_client, app_module, tmp_path
    sys.modules.pop("app", None)


def test_backups_api_lists_runs_and_totals(api_client):
    client, app_module, tmp_path = api_client
    work = _make_workdir(tmp_path)
    backups = app_module.config.BACKUPS_DIR
    info = _create(work, backups, "run-000012-20261205-143000/01-survey")

    response = client.get("/api/backups")
    assert response.status_code == 200
    data = response.get_json()
    assert data["policy"] == {
        "mode": "keep_all",
        "max_backups": 0,
        "max_days": 0,
    }
    assert data["totals"]["runs"] == 1
    assert data["totals"]["snapshots"] == 1
    assert data["totals"]["files"] == info["file_count"] + 1
    assert data["runs"][0]["run_id"] == 12
    assert data["runs"][0]["snapshots"][0]["format"] == "zip"


def test_delete_api_selected_snapshots_then_whole_run(api_client):
    client, app_module, tmp_path = api_client
    work = _make_workdir(tmp_path)
    backups = app_module.config.BACKUPS_DIR
    first = _create(work, backups, "run-000013-20261205-143000/01-step")
    _create(work, backups, "run-000013-20261205-143000/02-step")
    run = "run-000013-20261205-143000"

    response = client.delete(
        f"/api/backups/{run}", json={"snapshots": ["01-step.zip"]}
    )
    assert response.status_code == 200
    data = response.get_json()
    assert data["deleted"] == [f"{run}/01-step.zip"]
    assert data["run_removed"] is False
    assert not Path(first["path"]).exists()
    assert (backups / run).is_dir()

    response = client.delete(f"/api/backups/{run}")
    assert response.status_code == 200
    data = response.get_json()
    assert data["run_removed"] is True
    assert not (backups / run).exists()
    assert data["backups"]["totals"]["runs"] == 0


def test_delete_api_can_remove_loose_root_snapshot_but_not_root(api_client):
    client, app_module, tmp_path = api_client
    work = _make_workdir(tmp_path)
    backups = app_module.config.BACKUPS_DIR
    info = create_backup(work, backups, label="manual-snapshot")
    assert Path(info["path"]).parent == backups

    response = client.delete(
        "/api/backups/.", json={"snapshots": ["manual-snapshot.zip"]}
    )
    assert response.status_code == 200
    assert response.get_json()["deleted"] == ["manual-snapshot.zip"]
    assert not Path(info["path"]).exists()

    response = client.delete("/api/backups/.")
    assert response.status_code == 400
    assert backups.exists()


def test_delete_api_rejects_traversal_and_unknown_snapshot(api_client):
    client, app_module, _tmp_path = api_client
    response = client.delete("/api/backups/../outside")
    assert response.status_code == 400
    response = client.delete(
        "/api/backups/run-000001-20261205-143000",
        json={"snapshots": ["../../etc/passwd"]},
    )
    assert response.status_code == 400


def test_retention_settings_validation_and_immediate_prune(api_client):
    client, app_module, tmp_path = api_client
    work = _make_workdir(tmp_path)
    backups = app_module.config.BACKUPS_DIR
    for index in (1, 2, 3):
        _create(
            work,
            backups,
            f"run-00000{index}-2026120{index}-120000/01-step",
            run_id=index,
        )

    response = client.post(
        "/api/settings",
        json={"backup_retention_mode": "keep_last", "max_backups": 0},
    )
    assert response.status_code == 400
    response = client.post(
        "/api/settings",
        json={"backup_retention_mode": "keep_days", "backup_retention_days": 0},
    )
    assert response.status_code == 400

    response = client.post(
        "/api/settings",
        json={"backup_retention_mode": "keep_last", "max_backups": 1},
    )
    assert response.status_code == 200
    assert app_module.store.get_settings()["backup_retention_mode"] == "keep_last"
    remaining = {run["name"] for run in list_backup_runs(backups)}
    assert remaining == {"run-000003-20261203-120000"}


def test_restore_api_requires_confirmation_and_saved_workdir(api_client):
    client, app_module, tmp_path = api_client
    work = tmp_path / "saved-workdir"
    work.mkdir()
    _write(work / "change.txt", "original")
    backups = app_module.config.BACKUPS_DIR
    info = _create(work, backups, "run-000020-20261206/01-step")
    run = "run-000020-20261206"
    _write(work / "change.txt", "changed")

    response = client.post(
        f"/api/backups/{run}/restore",
        json={"snapshot": Path(info["path"]).name},
    )
    assert response.status_code == 400
    assert (work / "change.txt").read_text(encoding="utf-8") == "changed"

    app_module.store.set_settings({"workdir": str(work)})
    app_module.manager._state = "running"
    try:
        response = client.post(
            f"/api/backups/{run}/restore",
            json={"snapshot": Path(info["path"]).name, "confirm": True},
        )
        assert response.status_code == 409
    finally:
        app_module.manager._state = "idle"

    response = client.post(
        f"/api/backups/{run}/restore",
        json={"snapshot": Path(info["path"]).name, "confirm": True},
    )
    assert response.status_code == 200
    data = response.get_json()
    assert data["restored"]["format"] == "zip"
    assert data["pre_restore"]["format"] == "zip"
    assert Path(data["pre_restore"]["path"]).is_file()
    assert Path(data["pre_restore"]["path"]).parent.name.startswith("restore-")
    assert (work / "change.txt").read_text(encoding="utf-8") == "original"


def test_restore_backup_clamps_file_modes(tmp_path):
    """Restored files with unsafe modes must be clamped to safe values."""
    # Create a backup with files that have unsafe modes
    workdir = tmp_path / "workdir"
    workdir.mkdir()

    # Create files with unsafe modes
    (workdir / "unsafe_file.txt").write_text("test content")
    os.chmod(workdir / "unsafe_file.txt", 0o7777)

    (workdir / "unsafe_dir").mkdir()
    (workdir / "unsafe_dir" / "nested.txt").write_text("nested content")
    os.chmod(workdir / "unsafe_dir", 0o7777)
    os.chmod(workdir / "unsafe_dir" / "nested.txt", 0o7777)

    # Create backup
    backups_dir = tmp_path / "backups"
    info = create_backup(workdir, backups_dir)
    archive_path = Path(info["path"])

    # Restore to a new location
    restore_dir = tmp_path / "restored"
    restore_backup(archive_path, restore_dir)

    # Check that file modes are clamped to 0o644 (but preserve executable bits)
    file_stat = (restore_dir / "unsafe_file.txt").stat()
    file_mode = stat.S_IMODE(file_stat.st_mode)
    assert file_mode == 0o755, f"File mode should be 0o755 (preserving executable bits from 0o7777), got {oct(file_mode)}"

    # Check that directory modes are clamped to 0o755
    dir_stat = restore_dir.stat()
    dir_mode = stat.S_IMODE(dir_stat.st_mode)
    assert dir_mode == 0o755, f"Directory mode should be 0o755, got {oct(dir_mode)}"

    # Check that nested file modes are also clamped
    nested_stat = (restore_dir / "unsafe_dir" / "nested.txt").stat()
    nested_mode = stat.S_IMODE(nested_stat.st_mode)
    assert nested_mode == 0o755, f"Nested file mode should be 0o755 (preserving executable bits from 0o7777), got {oct(nested_mode)}"


def test_restore_backup_clamps_non_executable_file_modes(tmp_path):
    """Restored files with non-executable unsafe modes must be clamped to 0o644."""
    # Create a backup with files that have non-executable unsafe modes
    workdir = tmp_path / "workdir"
    workdir.mkdir()

    # Create files with non-executable unsafe modes (group/world write)
    (workdir / "unsafe_file.txt").write_text("test content")
    os.chmod(workdir / "unsafe_file.txt", 0o666)  # Non-executable but with group/world write

    (workdir / "unsafe_dir").mkdir()
    (workdir / "unsafe_dir" / "nested.txt").write_text("nested content")
    os.chmod(workdir / "unsafe_dir", 0o777)  # Directory with unsafe mode
    os.chmod(workdir / "unsafe_dir" / "nested.txt", 0o666)  # Non-executable with group/world write

    # Create backup
    backups_dir = tmp_path / "backups"
    info = create_backup(workdir, backups_dir)
    archive_path = Path(info["path"])

    # Restore to a new location
    restore_dir = tmp_path / "restored"
    restore_backup(archive_path, restore_dir)

    # Check that file modes are clamped to 0o644 (no execute bits, no group/world write)
    file_stat = (restore_dir / "unsafe_file.txt").stat()
    file_mode = stat.S_IMODE(file_stat.st_mode)
    assert file_mode == 0o644, f"File mode should be 0o644, got {oct(file_mode)}"

    # Check that directory modes are clamped to 0o755
    dir_stat = restore_dir.stat()
    dir_mode = stat.S_IMODE(dir_stat.st_mode)
    assert dir_mode == 0o755, f"Directory mode should be 0o755, got {oct(dir_mode)}"

    # Check that nested file modes are also clamped to 0o644
    nested_stat = (restore_dir / "unsafe_dir" / "nested.txt").stat()
    nested_mode = stat.S_IMODE(nested_stat.st_mode)
    assert nested_mode == 0o644, f"Nested file mode should be 0o644, got {oct(nested_mode)}"
