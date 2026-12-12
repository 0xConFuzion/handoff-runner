"""Workspace repository import: URLs, safety, temp backups, clone, restore."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
import zipfile
from pathlib import Path

import pytest

from handoff_runner import backup, config
from handoff_runner.integrations import repo_import

GIT = shutil.which("git")
pytestmark = pytest.mark.skipif(GIT is None, reason="git is required")


@pytest.fixture()
def app_dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "HANDOFFS_DIR", tmp_path / "handoffs")
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    monkeypatch.setattr(config, "TOOLS_DIR", tmp_path / "data" / "tools")
    monkeypatch.setattr(config, "BACKUPS_DIR", tmp_path / "data" / "backups")
    return tmp_path


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def _source_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "source"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "initial")
    return repo


def _bare(tmp_path: Path) -> Path:
    bare = tmp_path / "repo.git"
    subprocess.run(
        ["git", "clone", "-q", "--bare", str(_source_repo(tmp_path)), str(bare)],
        check=True,
        capture_output=True,
    )
    return bare


# -- URLs --------------------------------------------------------------------
def test_parse_https_github_url():
    parsed = repo_import.parse_repo_url("https://github.com/owner/repo.git")
    assert parsed["host"] == "github.com"
    assert parsed["owner"] == "owner"
    assert parsed["repo"] == "repo"
    assert parsed["local"] is False


def test_parse_scp_style_github_url():
    parsed = repo_import.parse_repo_url("git@github.com:owner/repo.git")
    assert parsed["host"] == "github.com"
    assert parsed["owner"] == "owner"
    assert parsed["repo"] == "repo"


def test_parse_rejects_embedded_credentials():
    with pytest.raises(repo_import.RepoImportError, match="credentials"):
        repo_import.parse_repo_url("https://user:pass@github.com/owner/repo")


def test_parse_rejects_empty_url():
    with pytest.raises(repo_import.RepoImportError):
        repo_import.parse_repo_url("  ")


def test_parse_file_url(tmp_path):
    parsed = repo_import.parse_repo_url(f"file://{tmp_path}")
    assert parsed["local"] is True
    assert parsed["host"] == ""


# -- names and targets -------------------------------------------------------
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("my repo!", "my-repo"),
        ("../evil", "evil"),
        ("", "repo"),
        ("--flag", "flag"),
    ],
)
def test_safe_repo_name(raw, expected):
    assert repo_import.safe_repo_name(raw) == expected


def test_resolve_target_stays_inside_the_workspace(app_dirs):
    target = repo_import.resolve_target(app_dirs, "repo")
    assert target == (app_dirs / "repo").resolve()


def test_resolve_target_refuses_the_data_folder(app_dirs):
    with pytest.raises(repo_import.RepoImportError, match="inside"):
        repo_import.resolve_target(app_dirs, "data")


def test_resolve_target_refuses_a_missing_workspace(app_dirs):
    with pytest.raises(repo_import.RepoImportError, match="does not exist"):
        repo_import.resolve_target(app_dirs / "missing", "repo")


def test_workspace_root_survives_a_workdir_inside_it(app_dirs):
    root = app_dirs / "workspace"
    root.mkdir()
    nested = root / "repo"
    assert repo_import.workspace_root(
        nested, {"workspace_root": str(root)}
    ) == root.resolve()


def test_workspace_root_resets_when_the_workdir_moves_outside(app_dirs):
    stored = app_dirs / "workspace"
    stored.mkdir()
    outside = app_dirs / "elsewhere"
    assert repo_import.workspace_root(
        outside, {"workspace_root": str(stored)}
    ) == outside.resolve()


# -- temp backups ------------------------------------------------------------
def _workspace_with_noise(tmp_path: Path) -> Path:
    target = tmp_path / "workspace" / "repo"
    target.mkdir(parents=True)
    (target / "keep.txt").write_text("keep\n", encoding="utf-8")
    for name in ("tmp", "temp", ".tmp", "__pycache__", ".cache", "node_modules"):
        folder = target / name
        folder.mkdir()
        (folder / "noise.bin").write_text("noise\n", encoding="utf-8")
    return target


def test_temp_backup_skips_tmp_and_cache_files(app_dirs):
    target = _workspace_with_noise(app_dirs)
    manifest = repo_import.create_temp_backup(target)

    assert manifest["target"] == str(target)
    with zipfile.ZipFile(manifest["path"]) as archive:
        names = archive.namelist()
    assert "keep.txt" in names
    for skipped in ("tmp", "temp", ".tmp", "__pycache__", ".cache", "node_modules"):
        assert not any(name.startswith(skipped + "/") for name in names)


def test_temp_backup_listing_and_delete(app_dirs):
    target = _workspace_with_noise(app_dirs)
    manifest = repo_import.create_temp_backup(target)
    entries = repo_import.list_temp_backups()
    assert [entry["path"] for entry in entries] == [manifest["path"]]
    assert entries[0]["target"] == str(target)
    repo_import.delete_temp_backup(manifest["path"])
    assert repo_import.list_temp_backups() == []


def test_prune_temp_backups_keeps_recent_and_drops_old(app_dirs):
    target = _workspace_with_noise(app_dirs)
    old = repo_import.create_temp_backup(target)
    recent = repo_import.create_temp_backup(target)
    stale = time.time() - 4 * 24 * 3600
    os.utime(old["path"], (stale, stale))

    assert repo_import.prune_temp_backups() == 1
    remaining = [entry["path"] for entry in repo_import.list_temp_backups()]
    assert remaining == [recent["path"]]


def test_delete_rejects_a_path_outside_the_temp_root(app_dirs, tmp_path):
    outside = tmp_path / "outside.zip"
    outside.write_bytes(b"x")
    with pytest.raises(repo_import.RepoImportError, match="Unknown"):
        repo_import.delete_temp_backup(str(outside))


def test_restore_brings_the_backup_back(app_dirs):
    target = app_dirs / "workspace" / "repo"
    target.mkdir(parents=True)
    (target / "old.txt").write_text("old\n", encoding="utf-8")
    manifest = repo_import.create_temp_backup(target)

    repo_import.clear_directory(target)
    (target / "changed.txt").write_text("changed\n", encoding="utf-8")
    result = repo_import.restore_temp_backup(
        manifest["path"], app_dirs
    )

    assert result["target"] == str(target)
    assert (target / "old.txt").read_text(encoding="utf-8") == "old\n"
    assert not (target / "changed.txt").exists()
    assert result["safety_backup"], "the pre-restore state is backed up too"


def test_restore_rejects_a_manifest_without_a_target(app_dirs):
    root = repo_import.backup_root()
    root.mkdir(parents=True)
    archive = root / "empty-target.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("file.txt", "x")
    Path(str(archive) + ".json").write_text(
        json.dumps({"target": ""}), encoding="utf-8"
    )
    with pytest.raises(repo_import.RepoImportError, match="no recorded target"):
        repo_import.restore_temp_backup(archive.name, app_dirs)


# -- clone -------------------------------------------------------------------
def test_clone_from_a_local_repository(app_dirs, tmp_path):
    bare = _bare(tmp_path)
    destination = tmp_path / "clone"
    repo_import.clone_repository(f"file://{bare}", destination)
    assert (destination / "README.md").read_text(encoding="utf-8") == "hello\n"


def _fake_git(tmp_path: Path, monkeypatch, *, exit_code: int = 0):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    argv_log = tmp_path / "argv.log"
    env_log = tmp_path / "env.log"
    script = bin_dir / "git"
    script.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> '{argv_log}'\n"
        f"env >> '{env_log}'\n"
        'last=""\n'
        'is_clone=0\n'
        'for arg in "$@"; do last="$arg"; [ "$arg" = "clone" ] && is_clone=1; done\n'
        'if [ "$is_clone" = "1" ]; then mkdir -p "$last"; fi\n'
        f'if [ {exit_code} != 0 ]; then\n'
        '  echo "fatal: could not read Password for \'https://x-access-token:$GIT_IMPORT_TOKEN@github.com\'"\n'
        'fi\n'
        f'exit {exit_code}\n',
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    return argv_log, env_log


def test_clone_never_puts_the_token_in_argv(tmp_path, monkeypatch):
    argv_log, env_log = _fake_git(tmp_path, monkeypatch)
    repo_import.clone_repository(
        "https://github.com/owner/repo.git",
        tmp_path / "clone",
        host="github.com",
        token="ghp_SECRET",
    )
    argv = argv_log.read_text(encoding="utf-8")
    env = env_log.read_text(encoding="utf-8")
    assert "ghp_SECRET" not in argv
    assert "credential.helper" in argv
    assert "GIT_IMPORT_TOKEN=ghp_SECRET" in env


def test_clone_without_token_skips_the_credential_helper(tmp_path, monkeypatch):
    argv_log, env_log = _fake_git(tmp_path, monkeypatch)
    repo_import.clone_repository(
        "https://example.com/owner/repo.git",
        tmp_path / "clone",
        host="example.com",
        token="ghp_SECRET",
    )
    assert "credential.helper" not in argv_log.read_text(encoding="utf-8")
    assert "GIT_IMPORT_TOKEN" not in env_log.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/owner/repo.git",
        "git://github.com/owner/repo.git",
    ],
)
def test_clone_refuses_the_token_over_an_insecure_url(
    tmp_path, monkeypatch, url
):
    argv_log, _env_log = _fake_git(tmp_path, monkeypatch)
    with pytest.raises(repo_import.RepoImportError, match="insecure URL"):
        repo_import.clone_repository(
            url,
            tmp_path / "clone",
            host="github.com",
            token="ghp_SECRET",
        )
    assert not argv_log.exists()


def test_clone_does_not_send_the_token_to_a_lookalike_host(tmp_path, monkeypatch):
    argv_log, env_log = _fake_git(tmp_path, monkeypatch)
    repo_import.clone_repository(
        "https://github.com.evil.test/owner/repo.git",
        tmp_path / "clone",
        host="github.com",
        token="ghp_SECRET",
    )
    assert "credential.helper" not in argv_log.read_text(encoding="utf-8")
    assert "GIT_IMPORT_TOKEN" not in env_log.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "url",
    [
        "git@github.com:owner/repo.git",
        "ssh://git@github.com/owner/repo.git",
    ],
)
def test_ssh_clone_without_a_client_or_key_gives_a_clear_error(
    tmp_path, monkeypatch, url
):
    argv_log, _env_log = _fake_git(tmp_path, monkeypatch)
    monkeypatch.setattr(repo_import, "_ssh_available", lambda: False)

    with pytest.raises(repo_import.RepoImportError, match="SSH client and key"):
        repo_import.clone_repository(
            url,
            tmp_path / "clone",
            host="github.com",
        )

    assert not argv_log.exists()


def test_clone_errors_are_redacted(tmp_path, monkeypatch):
    _fake_git(tmp_path, monkeypatch, exit_code=1)
    with pytest.raises(repo_import.RepoImportError) as caught:
        repo_import.clone_repository(
            "https://github.com/owner/repo.git",
            tmp_path / "clone",
            host="github.com",
            token="ghp_SECRET",
        )
    message = str(caught.value)
    assert "ghp_SECRET" not in message
    assert "***" in message


# -- import round trip -------------------------------------------------------
def test_import_replaces_the_target_and_keeps_a_backup(app_dirs, tmp_path):
    bare = _bare(tmp_path)
    target = app_dirs / "repo"
    target.mkdir()
    (target / "old.txt").write_text("old\n", encoding="utf-8")

    result = repo_import.import_repository(app_dirs, f"file://{bare}")

    assert result["target"] == str(target)
    assert (target / "README.md").read_text(encoding="utf-8") == "hello\n"
    assert not (target / "old.txt").exists()
    manifest = json.loads(
        Path(str(result["backup"]["path"]) + ".json").read_text(encoding="utf-8")
    )
    assert manifest["target"] == str(target)
    with zipfile.ZipFile(result["backup"]["path"]) as archive:
        assert "old.txt" in archive.namelist()


def _incomplete_manifest(target: Path, reason: str = "import") -> dict:
    return {
        "path": str(Path(target).parent / "incomplete.zip"),
        "target": str(target),
        "created_at": "2026-12-12T00:00:00+00:00",
        "file_count": 1,
        "bytes": 1,
        "errors": ["readme.txt: permission denied"],
        "error_count": 1,
        "reason": reason,
    }


def test_import_aborts_before_clearing_when_the_backup_is_incomplete(
    app_dirs, tmp_path, monkeypatch
):
    bare = _bare(tmp_path)
    target = app_dirs / "repo"
    target.mkdir()
    (target / "old.txt").write_text("old\n", encoding="utf-8")
    monkeypatch.setattr(
        repo_import,
        "create_temp_backup",
        lambda target, *, reason="import": _incomplete_manifest(target, reason),
    )

    with pytest.raises(repo_import.RepoImportError, match="incomplete"):
        repo_import.import_repository(app_dirs, f"file://{bare}")

    assert (target / "old.txt").read_text(encoding="utf-8") == "old\n"
    assert not (target / "README.md").exists()


def test_restore_aborts_when_the_pre_restore_backup_is_incomplete(
    app_dirs, tmp_path, monkeypatch
):
    target = app_dirs / "workspace" / "repo"
    target.mkdir(parents=True)
    (target / "old.txt").write_text("old\n", encoding="utf-8")
    manifest = repo_import.create_temp_backup(target)
    (target / "old.txt").unlink()
    (target / "changed.txt").write_text("changed\n", encoding="utf-8")
    monkeypatch.setattr(
        repo_import,
        "create_temp_backup",
        lambda target, *, reason="import": _incomplete_manifest(target, reason),
    )

    with pytest.raises(repo_import.RepoImportError, match="incomplete"):
        repo_import.restore_temp_backup(manifest["path"], app_dirs)

    assert (target / "changed.txt").read_text(encoding="utf-8") == "changed\n"
    assert not (target / "old.txt").exists()


def test_restore_aborts_when_cancelled_before_clearing(app_dirs):
    target = app_dirs / "workspace" / "repo"
    target.mkdir(parents=True)
    (target / "old.txt").write_text("old\n", encoding="utf-8")
    manifest = repo_import.create_temp_backup(target)
    (target / "old.txt").unlink()
    (target / "changed.txt").write_text("changed\n", encoding="utf-8")
    cancel = threading.Event()
    cancel.set()

    with pytest.raises(repo_import.RepoImportCancelled, match="cancelled"):
        repo_import.restore_temp_backup(
            manifest["path"], app_dirs, cancel_event=cancel
        )

    assert (target / "changed.txt").read_text(encoding="utf-8") == "changed\n"
    assert not (target / "old.txt").exists()
