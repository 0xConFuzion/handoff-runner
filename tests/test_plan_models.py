"""Separate plan/code models: settings persistence and local validation."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from handoff_runner.providers.local_llama import LocalLlamaProvider
from handoff_runner.web import helpers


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
    from tests.auth_util import authenticate

    with app_module.app.test_client() as test_client:
        authenticate(test_client, app_module)
        yield test_client, app_module, tmp_path
    sys.modules.pop("app", None)


def test_plan_model_settings_persist_and_reach_run_options(api_client):
    client, app_module, _tmp_path = api_client

    response = client.post(
        "/api/settings",
        json={
            "local_plan_model": "/models/planner.gguf",
            "api_plan_model": "small-planner",
            "opencode_plan_model": "opencode-go/fast",
            "cli_plan_model": "fast-model",
        },
    )
    assert response.status_code == 200

    saved = app_module.store.get_settings()
    assert saved["local_plan_model"] == "/models/planner.gguf"
    assert saved["api_plan_model"] == "small-planner"
    assert saved["opencode_plan_model"] == "opencode-go/fast"
    assert saved["cli_plan_model"] == "fast-model"

    options = helpers.run_options()
    assert options["local_plan_model"] == "/models/planner.gguf"
    assert options["api_plan_model"] == "small-planner"
    assert options["opencode_plan_model"] == "opencode-go/fast"
    assert options["cli_plan_model"] == "fast-model"


def test_plan_model_defaults_to_blank(api_client):
    _client, _app_module, _tmp_path = api_client
    options = helpers.run_options()
    for key in (
        "local_plan_model",
        "api_plan_model",
        "opencode_plan_model",
        "cli_plan_model",
    ):
        assert options[key] == ""


def test_local_provider_rejects_missing_plan_model(tmp_path):
    binary = tmp_path / "llama-server"
    binary.write_text("#!/bin/sh\n", encoding="utf-8")
    model = tmp_path / "coder.gguf"
    model.write_text("gguf", encoding="utf-8")
    provider = LocalLlamaProvider()

    with pytest.raises(ValueError, match="plan model"):
        provider.validate(
            {
                "llama_binary": str(binary),
                "model_path": str(model),
                "local_plan_model": str(tmp_path / "planner.gguf"),
            }
        )

    planner = tmp_path / "planner.gguf"
    planner.write_text("gguf", encoding="utf-8")
    provider.validate(
        {
            "llama_binary": str(binary),
            "model_path": str(model),
            "local_plan_model": str(planner),
        }
    )
