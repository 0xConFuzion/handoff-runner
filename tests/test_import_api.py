"""Flask API tests for task importers.

The app reads its paths at import time, so the fixture patches ``config`` before
importing ``app`` and removes the module afterwards to keep other tests isolated.
"""
from __future__ import annotations

import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest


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

    app_module.store.set_settings(
        {
            "handoff_dir": str(tmp_path / "handoffs"),
            "workdir": str(tmp_path),
            "engine": "preview",
        }
    )
    with app_module.app.test_client() as test_client:
        yield test_client, app_module, tmp_path
    sys.modules.pop("app", None)


def test_preview_endpoint_returns_tasks(client):
    test_client, _app, _tmp_path = client
    response = test_client.post(
        "/api/importers/markdown-tasks/preview",
        json={
            "content": "# Plan\n\n- [ ] One\n  Body\n- [ ] Two\n",
            "source_name": "plan.md",
        },
    )
    assert response.status_code == 200
    data = response.get_json()
    assert data["mode"] == "checkbox"
    assert [task["title"] for task in data["tasks"]] == ["One", "Two"]
    assert data["source"]["hash"]


def test_add_endpoint_writes_files_and_returns_queue(client):
    test_client, _app, tmp_path = client
    content = "- [ ] First task\n  Do it.\n- [ ] Second task\n"
    preview = test_client.post(
        "/api/importers/markdown-tasks/preview",
        json={"content": content, "source_name": "plan.md"},
    ).get_json()
    response = test_client.post(
        "/api/importers/markdown-tasks/add",
        json={
            "content": content,
            "source_name": "plan.md",
            "source_hash": preview["source"]["hash"],
            "preview_hash": preview["preview_hash"],
            "indexes": [0, 1],
            "mode": "auto",
            "enabled": True,
        },
    )
    assert response.status_code == 200
    data = response.get_json()
    assert [item["filename"] for item in data["added"]] == [
        "plan-01-First-task.md",
        "plan-02-Second-task.md",
    ]
    assert len(data["files"]) == 2
    handoffs = tmp_path / "handoffs"
    assert (handoffs / "plan-01-First-task.md").is_file()
    assert "Do it." in (handoffs / "plan-01-First-task.md").read_text(encoding="utf-8")


def test_add_endpoint_can_add_paused(client):
    test_client, _app, _tmp_path = client
    content = "- [ ] Task\n"
    preview = test_client.post(
        "/api/importers/markdown-tasks/preview",
        json={"content": content},
    ).get_json()
    response = test_client.post(
        "/api/importers/markdown-tasks/add",
        json={
            "content": content,
            "source_hash": preview["source"]["hash"],
            "preview_hash": preview["preview_hash"],
            "indexes": [0],
            "enabled": False,
        },
    )
    assert response.status_code == 200
    assert response.get_json()["files"][0]["enabled"] is False


def test_add_endpoint_rejects_stale_preview(client):
    test_client, _app, _tmp_path = client
    response = test_client.post(
        "/api/importers/markdown-tasks/add",
        json={
            "content": "- [ ] Task\n",
            "source_hash": "stale",
            "indexes": [0],
        },
    )
    assert response.status_code == 409


def test_preview_rejects_unknown_mode_and_non_object_payload(client):
    test_client, _app, _tmp_path = client
    response = test_client.post(
        "/api/importers/markdown-tasks/preview",
        json={"content": "- [ ] Task\n", "mode": "whatever"},
    )
    assert response.status_code == 400
    response = test_client.post(
        "/api/importers/markdown-tasks/preview",
        json=["not", "an", "object"],
    )
    assert response.status_code == 400


def test_add_rejects_non_boolean_options_and_fractional_indexes(client):
    test_client, _app, _tmp_path = client
    content = "- [ ] Task\n"
    preview = test_client.post(
        "/api/importers/markdown-tasks/preview",
        json={"content": content},
    ).get_json()
    base = {
        "content": content,
        "source_hash": preview["source"]["hash"],
        "preview_hash": preview["preview_hash"],
        "indexes": [0],
    }
    response = test_client.post(
        "/api/importers/markdown-tasks/add",
        json={**base, "enabled": "false"},
    )
    assert response.status_code == 400
    response = test_client.post(
        "/api/importers/markdown-tasks/add",
        json={**base, "include_completed": "true"},
    )
    assert response.status_code == 400
    response = test_client.post(
        "/api/importers/markdown-tasks/add",
        json={**base, "indexes": [0.5]},
    )
    assert response.status_code == 400


def test_add_requires_preview_fingerprint(client):
    test_client, _app, _tmp_path = client
    content = "- [ ] Task\n"
    preview = test_client.post(
        "/api/importers/markdown-tasks/preview",
        json={"content": content},
    ).get_json()
    response = test_client.post(
        "/api/importers/markdown-tasks/add",
        json={
            "content": content,
            "source_hash": preview["source"]["hash"],
            "indexes": [0],
        },
    )
    assert response.status_code == 409


def test_add_rejects_preview_hash_when_mode_changed(client):
    test_client, _app, _tmp_path = client
    content = "- [ ] Task\n"
    preview = test_client.post(
        "/api/importers/markdown-tasks/preview",
        json={"content": content, "mode": "auto"},
    ).get_json()
    response = test_client.post(
        "/api/importers/markdown-tasks/add",
        json={
            "content": content,
            "source_hash": preview["source"]["hash"],
            "preview_hash": preview["preview_hash"],
            "indexes": [0],
            "mode": "document",
        },
    )
    assert response.status_code == 409


def test_fetch_rejects_malformed_url_as_json(client):
    test_client, _app, _tmp_path = client
    response = test_client.post(
        "/api/importers/markdown-tasks/fetch",
        json={"url": "http://[::1"},
    )
    assert response.status_code == 400
    assert response.is_json
    assert "url" in response.get_json()["error"].lower()


def test_disabled_importer_is_rejected(client):
    test_client, app_module, _tmp_path = client
    app_module.store.set_settings({"plugin.markdown-tasks.enabled": "0"})
    response = test_client.post(
        "/api/importers/markdown-tasks/preview",
        json={"content": "- [ ] Task\n"},
    )
    assert response.status_code == 403


def test_unknown_importer_is_rejected(client):
    test_client, _app, _tmp_path = client
    response = test_client.post(
        "/api/importers/not-a-plugin/preview",
        json={"content": "- [ ] Task\n"},
    )
    assert response.status_code == 404


def test_fetch_endpoint_blocks_private_urls_by_default(client):
    test_client, _app, _tmp_path = client
    response = test_client.post(
        "/api/importers/markdown-tasks/fetch",
        json={"url": "http://127.0.0.1:9/plan.md"},
    )
    assert response.status_code == 400
    assert "private" in response.get_json()["error"].lower()


def test_fetch_endpoint_allows_private_urls_when_configured(client):
    test_client, app_module, _tmp_path = client
    app_module.store.set_settings({"plugin.markdown-tasks.allow_private_urls": "1"})
    body = b"# Remote plan\n\n- [ ] Remote task\n"

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/markdown; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        response = test_client.post(
            "/api/importers/markdown-tasks/fetch",
            json={"url": f"http://127.0.0.1:{server.server_address[1]}/plan.md"},
        )
    finally:
        server.shutdown()
        server.server_close()
    assert response.status_code == 200
    data = response.get_json()
    assert data["source_name"] == "plan.md"
    assert data["content"] == body.decode()
