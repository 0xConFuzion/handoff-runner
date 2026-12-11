"""Flask API tests for background-task listing, output, and stop routes.

The app reads its paths at import time, so the fixture patches ``config`` before
importing ``app`` and removes the module afterwards to keep other tests isolated.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from auth_util import authenticate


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

    handoffs = tmp_path / "handoffs"
    handoffs.mkdir(parents=True, exist_ok=True)
    app_module.store.set_settings(
        {"handoff_dir": str(handoffs), "workdir": str(tmp_path), "engine": "preview"}
    )
    with app_module.app.test_client() as test_client:
        authenticate(test_client, app_module)
        yield test_client, app_module, tmp_path
    sys.modules.pop("app", None)


def _seed_task(app_module, tmp_path: Path, output: str = "hello\n"):
    store = app_module.store
    run_id, _items = store.create_run("t", str(tmp_path), ["a.md"])
    log_path = tmp_path / "task.log"
    log_path.write_text(output, encoding="utf-8")
    task = store.create_task(
        {
            "id": "task-demo",
            "run_id": run_id,
            "item_id": None,
            "title": "demo task",
            "command": "echo hi",
            "status": "success",
            "created_at": "2026-01-01T00:00:00+00:00",
            "output_path": str(log_path),
            "output_bytes": len(output),
        }
    )
    return run_id, task


def test_task_list_hides_internal_fields(client):
    test_client, app_module, tmp_path = client
    run_id, _task = _seed_task(app_module, tmp_path)

    response = test_client.get(f"/api/runs/{run_id}/tasks")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["run_id"] == run_id
    task = payload["tasks"][0]
    assert task["id"] == "task-demo"
    assert task["title"] == "demo task"
    assert task["status"] == "success"
    for internal in ("pid", "pgid", "output_path", "command", "process_start"):
        assert internal not in task


def test_task_list_unknown_run_is_404(client):
    test_client, _app_module, _tmp = client
    response = test_client.get("/api/runs/9999/tasks")
    assert response.status_code == 404


def test_task_output_supports_offset_and_reports_size(client):
    test_client, app_module, tmp_path = client
    run_id, _task = _seed_task(app_module, tmp_path, output="abcdef")

    response = test_client.get(
        f"/api/runs/{run_id}/tasks/task-demo/output?offset=2&limit=3"
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["text"] == "cde"
    assert payload["offset"] == 2
    assert payload["next_offset"] == 5
    assert payload["size"] == 6
    assert payload["truncated"] is True


def test_task_output_wrong_run_is_404(client):
    test_client, app_module, tmp_path = client
    _run_id, _task = _seed_task(app_module, tmp_path)
    other_run, _ = app_module.store.create_run("t2", str(tmp_path), ["b.md"])

    response = test_client.get(
        f"/api/runs/{other_run}/tasks/task-demo/output"
    )
    assert response.status_code == 404


def test_history_detail_hides_internal_task_fields(client):
    test_client, app_module, tmp_path = client
    run_id, _task = _seed_task(app_module, tmp_path)

    response = test_client.get(f"/api/history/{run_id}")
    assert response.status_code == 200
    task = response.get_json()["run"]["tasks"][0]
    assert "output_path" not in task
    assert "pid" not in task


def test_stop_unknown_task_is_404(client):
    test_client, app_module, tmp_path = client
    run_id, _task = _seed_task(app_module, tmp_path)
    response = test_client.post(f"/api/runs/{run_id}/tasks/missing/stop")
    assert response.status_code == 404


def test_stop_inactive_run_task_is_conflict(client):
    test_client, app_module, tmp_path = client
    run_id, _task = _seed_task(app_module, tmp_path)
    # No run is active in the manager, so it refuses to signal anything.
    response = test_client.post(f"/api/runs/{run_id}/tasks/task-demo/stop")
    assert response.status_code == 409
