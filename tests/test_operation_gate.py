"""The shared workdir operation gate between run starts and backup restores.

Covers fix plan step 6: initial starts, HTTP retries, service-driven
retries, and restores must all be serialized through one gate that lives
inside the manager (not in individual routes), and a restore must recheck
``is_running`` *under* the gate so a run that becomes active after an
earlier check cannot modify the workdir mid-extraction.
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

from handoff_runner import backup as backup_module
from handoff_runner.backup import create_backup
from handoff_runner.providers.preview import PreviewProvider
from handoff_runner.runner import RunnerConflict

from auth_util import authenticate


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

    handoffs = tmp_path / "handoffs"
    handoffs.mkdir(parents=True, exist_ok=True)
    app_module.store.set_settings(
        {"handoff_dir": str(handoffs), "workdir": str(tmp_path), "engine": "preview"}
    )
    with app_module.app.test_client() as test_client:
        authenticate(test_client, app_module)
        yield test_client, app_module, tmp_path
    sys.modules.pop("app", None)


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _backup(work: Path, backups: Path, label: str) -> dict:
    return create_backup(work, backups, label=label)


def _paused_restore(app_module, run_label: str, snapshot_name: str, monkeypatch):
    """Run the restore route in a background thread, paused inside
    ``create_backup`` (i.e. while the restore holds the operation gate).

    The background request needs its own authenticated test client because
    the fixture's client is busy and its cookie state is not thread-safe.
    Returns ``(release, result, worker)``.
    """
    in_extraction = threading.Event()
    release = threading.Event()
    real_create = backup_module.create_backup

    def paused_create(workdir, root, **kwargs):
        in_extraction.set()
        assert release.wait(10), "restore pause was not released"
        return real_create(workdir, root, **kwargs)

    monkeypatch.setattr(backup_module, "create_backup", paused_create)

    background = app_module.app.test_client()
    authenticate(background, app_module)
    result = {}

    def do_restore():
        result["response"] = background.post(
            f"/api/backups/{run_label}/restore",
            json={"snapshot": snapshot_name, "confirm": True},
        )

    worker = threading.Thread(target=do_restore)
    worker.start()
    assert in_extraction.wait(10), "restore never reached the extraction"
    return release, result, worker


def _failed_run(app_module, handoffs: Path, name: str, workdir: str) -> tuple[int, int]:
    _write(handoffs / name, f"# {name}\nOne task.\n")
    run_id, parents = app_module.store.create_run(
        template=name, workdir=workdir, filenames=[name]
    )
    item_id = parents[0]["id"]
    app_module.store.update_run_item(item_id, status="failed")
    return run_id, item_id


def _backup_folder(app_module, tmp_path: Path) -> tuple[Path, dict]:
    work = tmp_path / "saved-workdir"
    work.mkdir(exist_ok=True)
    _write(work / "change.txt", "original")
    info = _backup(work, app_module.config.BACKUPS_DIR, "run-000026-20261206/01-step")
    # The restore route extracts into the *saved* workdir setting.
    app_module.store.set_settings({"workdir": str(work)})
    _write(work / "change.txt", "changed")
    return work, info


# -- gate vs. every run-start path ------------------------------------------


def test_start_is_rejected_while_restore_is_extracting(api_client, monkeypatch):
    client, app_module, tmp_path = api_client
    _write(Path(app_module.config.HANDOFFS_DIR) / "a.md", "# A\nOne task.\n")
    _work, info = _backup_folder(app_module, tmp_path)

    release, result, worker = _paused_restore(
        app_module, "run-000026-20261206", Path(info["path"]).name, monkeypatch
    )
    try:
        response = client.post("/api/run/start", json={"filename": "a.md"})
        assert response.status_code == 409
        assert response.get_json()["error"] == "A backup restore is in progress."
        # No run may have started while the archive was being extracted.
        assert app_module.manager.snapshot()["state"] == "idle"
        assert app_module.store.last_run(include_logs=False) is None
    finally:
        release.set()
        worker.join(10)

    assert result["response"].status_code == 200
    assert (_work / "change.txt").read_text(encoding="utf-8") == "original"


def test_http_retry_is_rejected_while_restore_is_extracting(api_client, monkeypatch):
    client, app_module, tmp_path = api_client
    handoffs = Path(app_module.config.HANDOFFS_DIR)
    run_id, item_id = _failed_run(app_module, handoffs, "b.md", str(tmp_path))
    _work, info = _backup_folder(app_module, tmp_path)

    release, result, worker = _paused_restore(
        app_module, "run-000026-20261206", Path(info["path"]).name, monkeypatch
    )
    try:
        response = client.post(
            "/api/run/retry", json={"run_id": run_id, "item_ids": [item_id]}
        )
        assert response.status_code == 409
        assert (
            response.get_json()["error"]
            == "A run is in progress. Stop it before starting a new one."
        )
        assert app_module.manager.snapshot()["state"] == "idle"
    finally:
        release.set()
        worker.join(10)

    assert result["response"].status_code == 200
    retried = app_module.store.get_run(run_id, include_logs=False)
    # The retried run must be the original one: no second run was created.
    assert retried["id"] == run_id
    assert app_module.store.last_run(include_logs=False)["id"] == run_id


def test_service_retry_is_rejected_while_restore_is_extracting(api_client, monkeypatch):
    client, app_module, tmp_path = api_client
    handoffs = Path(app_module.config.HANDOFFS_DIR)
    run_id, item_id = _failed_run(app_module, handoffs, "c.md", str(tmp_path))
    _work, info = _backup_folder(app_module, tmp_path)

    release, result, worker = _paused_restore(
        app_module, "run-000026-20261206", Path(info["path"]).name, monkeypatch
    )
    try:
        # Service plugins reach this exact path through ctx.retry_failed.
        with pytest.raises(RunnerConflict, match="A backup restore is in progress"):
            app_module.deps._service_retry_failed(run_id, [item_id])
        assert app_module.manager.snapshot()["state"] == "idle"
    finally:
        release.set()
        worker.join(10)

    assert result["response"].status_code == 200
    assert app_module.store.last_run(include_logs=False)["id"] == run_id


# -- restore side of the gate -------------------------------------------------


def test_restore_rejects_a_running_run(api_client, monkeypatch):
    client, app_module, tmp_path = api_client
    handoffs = Path(app_module.config.HANDOFFS_DIR)
    _write(handoffs / "d.md", "# D\nOne task.\n")

    # Hold a *real* run active inside its provider call so the restore is
    # rejected against a run that the worker thread is actually executing.
    active = threading.Event()
    release = threading.Event()
    real_run = PreviewProvider.run

    def blocked_run(provider, ctx, *, system_prompt="", capture=None, read_only=False):
        active.set()
        assert release.wait(10), "run pause was not released"
        return real_run(
            provider,
            ctx,
            system_prompt=system_prompt,
            capture=capture,
            read_only=read_only,
        )

    monkeypatch.setattr(PreviewProvider, "run", blocked_run)

    response = client.post("/api/run/start", json={"filename": "d.md"})
    assert response.status_code == 202
    assert active.wait(10), "run never became active"
    try:
        work, info = _backup_folder(app_module, tmp_path)
        restore_response = client.post(
            "/api/backups/run-000026-20261206/restore",
            json={"snapshot": Path(info["path"]).name, "confirm": True},
        )
        assert restore_response.status_code == 409
        assert (
            restore_response.get_json()["error"]
            == "A run is in progress. Stop it before restoring."
        )
        # Nothing may have been extracted while the run was active.
        assert (work / "change.txt").read_text(encoding="utf-8") == "changed"
    finally:
        release.set()

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if app_module.manager.snapshot()["state"] == "idle":
            break
        time.sleep(0.01)
    assert app_module.manager.snapshot()["state"] == "idle"


def test_restore_rejects_a_concurrent_restore(api_client, monkeypatch):
    client, app_module, tmp_path = api_client
    _work, info = _backup_folder(app_module, tmp_path)

    release, result, worker = _paused_restore(
        app_module, "run-000026-20261206", Path(info["path"]).name, monkeypatch
    )
    try:
        response = client.post(
            "/api/backups/run-000026-20261206/restore",
            json={"snapshot": Path(info["path"]).name, "confirm": True},
        )
        assert response.status_code == 409
        assert response.get_json()["error"] == "A run is in progress. Stop it before restoring."
    finally:
        release.set()
        worker.join(10)

    assert result["response"].status_code == 200


def test_restore_gate_rechecks_running_state_under_the_gate(api_client):
    """The plan's TOCTOU: a run that becomes active after the caller's own
    earlier is_running check must still be caught, because the recheck
    happens *under* the gate."""
    _client, app_module, _tmp = api_client
    manager = app_module.manager
    try:
        manager._state = "running"
        with pytest.raises(
            RunnerConflict, match="Stop the active run before restoring"
        ):
            with manager.restore_gate():
                pass
    finally:
        manager._state = "idle"
    # The rejected gate must not be left held: a later restore can proceed.
    with manager.restore_gate():
        assert not manager.is_running
