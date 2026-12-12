"""Flask API tests for workspace repository import, restore, and backups.

The app reads its paths at import time, so the fixture patches ``config``
before importing ``app`` and removes the module afterwards to keep other tests
isolated. Git runs against a local bare repository.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from auth_util import authenticate

GIT = shutil.which("git")
pytestmark = pytest.mark.skipif(GIT is None, reason="git is required")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from handoff_runner import config

    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data" / "app.db")
    monkeypatch.setattr(config, "HANDOFFS_DIR", tmp_path / "handoffs")
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    monkeypatch.setattr(config, "BACKUPS_DIR", tmp_path / "data" / "backups")
    monkeypatch.setattr(config, "TOOLS_DIR", tmp_path / "data" / "tools")

    sys.modules.pop("app", None)
    import app as app_module

    (tmp_path / "handoffs").mkdir(parents=True, exist_ok=True)
    app_module.store.set_settings(
        {
            "handoff_dir": str(tmp_path / "handoffs"),
            "workdir": str(tmp_path / "workspace"),
            "engine": "preview",
        }
    )
    (tmp_path / "workspace").mkdir()
    with app_module.app.test_client() as test_client:
        authenticate(test_client, app_module)
        yield test_client, app_module, tmp_path
    sys.modules.pop("app", None)


def _bare_repo(tmp_path: Path, name: str = "repo") -> Path:
    source = tmp_path / f"{name}-source"
    source.mkdir()
    _git(source, "init", "-q", "-b", "main")
    _git(source, "config", "user.email", "test@example.com")
    _git(source, "config", "user.name", "Test")
    (source / "README.md").write_text("hello\n", encoding="utf-8")
    _git(source, "add", ".")
    _git(source, "commit", "-q", "-m", "initial")
    bare = tmp_path / f"{name}.git"
    subprocess.run(
        ["git", "clone", "-q", "--bare", str(source), str(bare)],
        check=True,
        capture_output=True,
    )
    return bare


def _status(test_client):
    return test_client.get("/api/workspace/import").get_json()


def _wait_terminal(test_client, timeout: float = 60.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        data = _status(test_client)
        if data["state"] in {"done", "error", "cancelled"}:
            return data
        time.sleep(0.05)
    raise AssertionError(f"workspace job did not finish: {_status(test_client)}")


def test_status_starts_idle(client):
    test_client, _app, _tmp_path = client
    data = _status(test_client)
    assert data["state"] == "idle"
    assert data["backups"] == []
    assert data["retention_days"] == 3


def test_import_rejects_an_invalid_url(client):
    test_client, _app, _tmp_path = client
    response = test_client.post("/api/workspace/import", json={"url": ""})
    assert response.status_code == 400
    response = test_client.post(
        "/api/workspace/import", json={"url": "https://user:pw@github.com/o/r"}
    )
    assert response.status_code == 400


def test_import_clones_switches_workdir_and_backs_up(client):
    test_client, app_module, tmp_path = client
    bare = _bare_repo(tmp_path)
    target = tmp_path / "workspace" / "repo"
    target.mkdir()
    (target / "old.txt").write_text("old\n", encoding="utf-8")

    response = test_client.post(
        "/api/workspace/import", json={"url": f"file://{bare}"}
    )
    assert response.status_code == 202

    data = _wait_terminal(test_client)
    assert data["state"] == "done", data
    assert (target / "README.md").read_text(encoding="utf-8") == "hello\n"
    assert not (target / "old.txt").exists()
    assert app_module.store.get_settings()["workdir"] == str(target)
    assert len(data["backups"]) == 1
    assert data["backups"][0]["restorable"] is True


def test_restore_undoes_the_import(client):
    test_client, _app, tmp_path = client
    bare = _bare_repo(tmp_path)
    target = tmp_path / "workspace" / "repo"
    target.mkdir()
    (target / "old.txt").write_text("old\n", encoding="utf-8")
    test_client.post("/api/workspace/import", json={"url": f"file://{bare}"})
    data = _wait_terminal(test_client)
    assert data["state"] == "done", data
    archive = data["backups"][0]["path"]

    response = test_client.post(
        "/api/workspace/import/restore", json={"path": archive}
    )
    assert response.status_code == 202
    data = _wait_terminal(test_client)
    assert data["state"] == "done", data
    assert (target / "old.txt").read_text(encoding="utf-8") == "old\n"


def test_delete_rejects_an_unknown_backup(client):
    test_client, _app, _tmp_path = client
    response = test_client.post(
        "/api/workspace/import/delete", json={"path": "/not/a/backup.zip"}
    )
    assert response.status_code == 400


def test_cancel_during_restore_reports_cancelled(client, monkeypatch):
    test_client, _app, tmp_path = client
    from handoff_runner.integrations import repo_import

    started = threading.Event()
    release = threading.Event()

    def slow_restore(path, root, *, cancel_event=None):
        started.set()
        release.wait(5)
        if cancel_event is not None and cancel_event.is_set():
            raise repo_import.RepoImportCancelled("cancelled")
        return {"target": str(root)}

    monkeypatch.setattr(repo_import, "restore_temp_backup", slow_restore)

    response = test_client.post(
        "/api/workspace/import/restore", json={"path": "whatever.zip"}
    )
    assert response.status_code == 202
    assert started.wait(5)

    cancel = test_client.post("/api/workspace/import/cancel", json={})
    assert cancel.status_code == 202
    release.set()

    data = _wait_terminal(test_client)
    assert data["state"] == "cancelled"
    assert data["message"] == "Restore cancelled."


def test_settings_api_accepts_the_workspace_root(client):
    test_client, app_module, tmp_path = client
    root = tmp_path / "custom-root"
    root.mkdir()

    response = test_client.post("/api/settings", json={"workspace_root": str(root)})

    assert response.status_code == 200
    assert app_module.store.get_settings()["workspace_root"] == str(root)


def test_second_import_stays_in_the_workspace_root_and_restore_still_works(client):
    test_client, app_module, tmp_path = client
    alpha = _bare_repo(tmp_path, "alpha")
    beta = _bare_repo(tmp_path, "beta")
    root = tmp_path / "workspace"
    first = root / "alpha"
    first.mkdir(parents=True)
    (first / "keep.txt").write_text("keep\n", encoding="utf-8")

    test_client.post("/api/workspace/import", json={"url": f"file://{alpha}"})
    data = _wait_terminal(test_client)
    assert data["state"] == "done", data
    assert app_module.store.get_settings()["workdir"] == str(first)

    # The workdir is now the alpha repo; the second import must land beside
    # it in the workspace root, not inside it.
    test_client.post("/api/workspace/import", json={"url": f"file://{beta}"})
    data = _wait_terminal(test_client)
    assert data["state"] == "done", data
    second = root / "beta"
    assert second.is_dir()
    assert not (first / "beta").exists()
    assert app_module.store.get_settings()["workdir"] == str(second)
    assert app_module.store.get_settings()["workspace_root"] == str(root)

    # The first import's backup still restores although the workdir moved.
    archive = next(
        entry["path"] for entry in data["backups"] if entry.get("target") == str(first)
    )
    response = test_client.post(
        "/api/workspace/import/restore", json={"path": archive}
    )
    assert response.status_code == 202
    data = _wait_terminal(test_client)
    assert data["state"] == "done", data
    assert (first / "keep.txt").read_text(encoding="utf-8") == "keep\n"
