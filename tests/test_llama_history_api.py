"""API coverage for llama.cpp issue findings in run history."""
from __future__ import annotations

import sys

import pytest

from handoff_runner.store import now_iso


@pytest.fixture()
def api_client(tmp_path, monkeypatch):
    monkeypatch.setattr("handoff_runner.config.DATA_DIR", tmp_path / "data")
    monkeypatch.setattr("handoff_runner.config.DB_PATH", tmp_path / "data" / "app.db")
    monkeypatch.setattr("handoff_runner.config.HANDOFFS_DIR", tmp_path / "handoffs")
    monkeypatch.setattr("handoff_runner.config.MODELS_DIR", tmp_path / "models")
    monkeypatch.setattr(
        "handoff_runner.config.BACKUPS_DIR", tmp_path / "data" / "backups"
    )
    monkeypatch.setattr("handoff_runner.config.TOOLS_DIR", tmp_path / "data" / "tools")

    sys.modules.pop("app", None)
    import app as app_module

    app_module.store.set_settings(
        {
            "handoff_dir": str(tmp_path / "handoffs"),
            "workdir": str(tmp_path),
            "engine": "preview",
        }
    )
    from tests.auth_util import authenticate

    with app_module.app.test_client() as test_client:
        authenticate(test_client, app_module)
        yield test_client, app_module, tmp_path
    sys.modules.pop("app", None)


def test_history_detail_reports_llama_issues(api_client):
    client, app_module, tmp_path = api_client
    run_id, items = app_module.store.create_run(
        "Local llama.cpp",
        str(tmp_path),
        ["one.md"],
        started_at=now_iso(),
    )
    item = items[0]
    app_module.store.add_logs(
        [
            (run_id, item["id"], now_iso(), "llama", "llama_model_loader: loaded"),
            (
                run_id,
                item["id"],
                now_iso(),
                "llama",
                "CUDA error: illegal memory access",
            ),
            (run_id, item["id"], now_iso(), "stdout", "plain output"),
        ]
    )

    response = client.get(f"/api/history/{run_id}?lazy=1")

    assert response.status_code == 200
    run = response.get_json()["run"]
    assert run["logs"] == []  # lazy response still carries no log payload
    issues = run["llama_issues"]
    assert len(issues) == 1
    assert issues[0]["category"] == "gpu"
    assert issues[0]["severity"] == "error"
    assert set(issues[0]) == {"severity", "category", "message", "line"}


def test_history_detail_without_llama_logs_has_empty_issues(api_client):
    client, app_module, tmp_path = api_client
    run_id, _items = app_module.store.create_run(
        "Preview",
        str(tmp_path),
        ["one.md"],
        started_at=now_iso(),
    )

    response = client.get(f"/api/history/{run_id}")

    assert response.status_code == 200
    assert response.get_json()["run"]["llama_issues"] == []
