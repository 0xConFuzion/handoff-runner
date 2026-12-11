"""Flask API tests for the generic model source routes.

The app reads its paths at import time, so the fixture patches ``config``
before importing ``app`` and removes the module afterwards. The real bundled
plugins are loaded (Hugging Face enabled by default, ModelScope disabled),
which lets the tests cover enabled, disabled, unknown, and error paths.
"""
from __future__ import annotations

import sys

import pytest

from handoff_runner.plugin_api import ModelSourceError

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


def test_lists_only_enabled_sources(client):
    test_client, _app, _tmp = client
    data = test_client.get("/api/model-sources").get_json()
    ids = [source["id"] for source in data["sources"]]
    assert "huggingface" in ids
    assert "modelscope" not in ids
    assert data["download"]["state"] == "idle"


def test_search_passes_query_and_plugin_config(client, monkeypatch):
    test_client, app_module, _tmp = client
    source = app_module.registry.model_source("huggingface")
    calls = []

    def fake_search(query="", sort="downloads", skip=0, limit=30, config=None):
        calls.append({"query": query, "sort": sort, "skip": skip, "limit": limit, "config": config})
        return {"models": [{"id": "acme/m"}], "has_more": False}

    monkeypatch.setattr(source, "search", fake_search)
    app_module.store.set_settings({"plugin.huggingface.token": "secret-token"})

    response = test_client.get(
        "/api/model-sources/huggingface/search?q=qwen&sort=likes&skip=30&limit=15"
    )

    assert response.status_code == 200
    assert response.get_json()["models"] == [{"id": "acme/m"}]
    assert calls == [
        {
            "query": "qwen",
            "sort": "likes",
            "skip": 30,
            "limit": 15,
            "config": {"token": "secret-token"},
        }
    ]


def test_disabled_source_returns_409(client):
    test_client, _app, _tmp = client
    response = test_client.get("/api/model-sources/modelscope/search")
    assert response.status_code == 409
    assert response.get_json() == {"error": "This model source is disabled."}


def test_unknown_source_returns_404(client):
    test_client, _app, _tmp = client
    assert test_client.get("/api/model-sources/nope/search").status_code == 404
    assert test_client.get("/api/model-sources/nope/models/a/b").status_code == 404


def test_plugin_error_maps_to_502(client, monkeypatch):
    test_client, app_module, _tmp = client
    source = app_module.registry.model_source("huggingface")

    def fail(*args, **kwargs):
        raise ModelSourceError("rate limited")

    monkeypatch.setattr(source, "search", fail)
    monkeypatch.setattr(source, "model_detail", fail)

    for path in (
        "/api/model-sources/huggingface/search",
        "/api/model-sources/huggingface/models/acme/model",
    ):
        response = test_client.get(path)
        assert response.status_code == 502
        assert response.get_json() == {"error": "rate limited"}


def test_detail_returns_plugin_payload(client, monkeypatch):
    test_client, app_module, _tmp = client
    source = app_module.registry.model_source("huggingface")
    monkeypatch.setattr(
        source,
        "model_detail",
        lambda repo_id, config=None: {"id": repo_id, "files": [], "recommended": None},
    )
    response = test_client.get("/api/model-sources/huggingface/models/acme/model")
    assert response.status_code == 200
    assert response.get_json()["id"] == "acme/model"


def test_download_requires_repo_and_file(client):
    test_client, _app, _tmp = client
    response = test_client.post("/api/model-sources/huggingface/download", json={})
    assert response.status_code == 400


def test_download_starts_manager_with_source(client, monkeypatch):
    test_client, app_module, _tmp = client
    captured = {}

    def fake_start(source, repo_id, filename, models_dir, config=None):
        captured.update(
            {
                "source": source,
                "repo_id": repo_id,
                "filename": filename,
                "models_dir": models_dir,
                "config": config,
            }
        )
        return {"state": "resolving", "repo": repo_id, "file": filename}

    monkeypatch.setattr(app_module.model_downloads, "start", fake_start)
    response = test_client.post(
        "/api/model-sources/huggingface/download",
        json={"repo_id": "acme/repo", "filename": "model.gguf"},
    )

    assert response.status_code == 202
    assert response.get_json()["state"] == "resolving"
    assert captured["source"] is app_module.registry.model_source("huggingface")
    assert captured["repo_id"] == "acme/repo"
    assert captured["filename"] == "model.gguf"
    assert captured["models_dir"] == (_tmp / "models")


def test_download_rejects_plan_with_invalid_filename(client, monkeypatch):
    test_client, app_module, _tmp = client
    source = app_module.registry.model_source("huggingface")
    monkeypatch.setattr(
        source,
        "download_plan",
        lambda repo_id, filename, config=None: [
            {
                "url": "https://example.com/x",
                "filename": "../evil.gguf",
                "size": 1,
                "sha256": None,
                "primary": True,
            }
        ],
    )

    response = test_client.post(
        "/api/model-sources/huggingface/download",
        json={"repo_id": "acme/repo", "filename": "model.gguf"},
    )

    assert response.status_code == 400
    assert response.get_json()["error"] == "Could not start model download."


def test_status_and_cancel_work_while_disabled(client):
    test_client, _app, _tmp = client
    # Status stays reachable so an in-flight download can be inspected...
    assert test_client.get("/api/model-sources/modelscope/download/status").status_code == 200
    # ...and cancel reports the idle state as a conflict, not a 404.
    response = test_client.post("/api/model-sources/modelscope/download/cancel")
    assert response.status_code == 409


def test_no_sources_keeps_routes_alive(client, monkeypatch):
    test_client, app_module, _tmp = client
    monkeypatch.setattr(app_module.registry, "model_sources", {})

    data = test_client.get("/api/model-sources").get_json()

    assert data["sources"] == []
    assert test_client.get("/api/model-sources/huggingface/search").status_code == 404
    # The rest of the app is unaffected.
    assert test_client.get("/api/state").status_code == 200


def test_secret_token_is_masked_in_plugin_descriptors(client):
    test_client, app_module, _tmp = client
    app_module.store.set_settings({"plugin.huggingface.token": "super-secret"})

    plugins = test_client.get("/api/plugins").get_json()["plugins"]
    descriptor = next(plugin for plugin in plugins if plugin["id"] == "huggingface")

    assert descriptor["kind"] == "model_source"
    assert descriptor["config"]["token"] == ""
    assert descriptor["config"]["token__set"] is True
