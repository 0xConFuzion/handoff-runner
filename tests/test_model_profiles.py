"""Per-machine model profiles: parsing, startup application, and API."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from handoff_runner import config, model_profiles
from handoff_runner.store import Store

MINIMAL = {
    "active": "small",
    "profiles": {
        "small": {
            "label": "Small",
            "engine": "local",
            "settings": {
                "model_path": "/models/coder.gguf",
                "local_plan_model": "/models/planner.gguf",
                "llama_ctx": 16384,
                "llama_gpu_layers": 99,
            },
        },
        "remote": {
            "engine": "api",
            "api_base_url": "http://127.0.0.1:1234",
            "api_model": "qwen3-coder",
        },
    },
}


class FakeRegistry:
    def __init__(self, engines: set[str]) -> None:
        self.engines = engines

    def provider(self, provider_id: str):
        return object() if provider_id in self.engines else None


@pytest.fixture()
def profile_file(tmp_path, monkeypatch):
    monkeypatch.delenv("HANDOFF_MODEL_PROFILES", raising=False)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    return tmp_path / "model-profiles.json"


@pytest.fixture()
def store(tmp_path):
    return Store(tmp_path / "app.db")


def _write(target: Path, data: dict) -> None:
    target.write_text(json.dumps(data), encoding="utf-8")


def test_missing_file_is_empty(profile_file):
    data = model_profiles.load()

    assert data["active"] == ""
    assert data["profiles"] == {}
    assert data["errors"] == []


def test_load_normalises_numbers_booleans_and_unknown_keys(profile_file):
    _write(
        profile_file,
        {
            "active": "mixed",
            "profiles": {
                "mixed": {
                    "engine": "local",
                    "settings": {
                        "llama_ctx": 8192,
                        "llama_gpu_layers": 99,
                        "llama_extra_args": " -fa on ",
                        "local_plan_model": None,
                        "api_key": "secret",
                        "nonsense": "x",
                    },
                }
            },
        },
    )

    data = model_profiles.load()
    settings = data["profiles"]["mixed"]["settings"]

    assert settings["llama_ctx"] == "8192"
    assert settings["llama_gpu_layers"] == "99"
    assert settings["llama_extra_args"] == "-fa on"
    assert "local_plan_model" not in settings
    assert "api_key" not in settings
    assert any("api_key" in message for message in data["errors"])
    assert any("nonsense" in message for message in data["errors"])


def test_invalid_json_is_reported(profile_file):
    profile_file.write_text("{not json", encoding="utf-8")

    data = model_profiles.load()

    assert data["profiles"] == {}
    assert data["errors"] and "invalid JSON" in data["errors"][0]


def test_undefined_active_profile_is_cleared(profile_file):
    _write(profile_file, {"active": "ghost", "profiles": {"real": {"settings": {}}}})

    data = model_profiles.load()

    assert data["active"] == ""
    assert any("ghost" in message for message in data["errors"])


def test_active_profile_is_applied_once(profile_file, store):
    _write(profile_file, MINIMAL)
    registry = FakeRegistry({"local", "api"})

    assert model_profiles.apply_active_profile(store, registry) == "small"

    settings = store.get_settings()
    assert settings["engine"] == "local"
    assert settings["model_path"] == "/models/coder.gguf"
    assert settings["local_plan_model"] == "/models/planner.gguf"
    assert settings[model_profiles.APPLIED_MARKER]

    assert model_profiles.apply_active_profile(store, registry) is None


def test_editing_the_file_reapplies_the_active_profile(profile_file, store):
    _write(profile_file, MINIMAL)
    registry = FakeRegistry({"local", "api"})
    model_profiles.apply_active_profile(store, registry)

    changed = json.loads(profile_file.read_text(encoding="utf-8"))
    changed["profiles"]["small"]["settings"]["model_path"] = "/models/other.gguf"
    _write(profile_file, changed)

    assert model_profiles.apply_active_profile(store, registry) == "small"
    assert store.get_settings()["model_path"] == "/models/other.gguf"


def test_unknown_engine_is_not_applied(profile_file, store):
    _write(profile_file, MINIMAL)
    registry = FakeRegistry({"api"})

    assert model_profiles.apply_active_profile(store, registry) is None
    assert "model_path" not in store.get_settings()


def test_flat_profile_shorthand(profile_file):
    _write(
        profile_file,
        {
            "profiles": {
                "flat": {"engine": "cli", "cli_model": "fast", "cli_plan_model": "tiny"}
            }
        },
    )

    profile = model_profiles.load()["profiles"]["flat"]

    assert profile["engine"] == "cli"
    assert profile["settings"] == {"cli_model": "fast", "cli_plan_model": "tiny"}


def test_save_profile_validation(profile_file):
    assert "Profile name must be non-empty" in model_profiles.save("", {})
    assert "Invalid profile name" in model_profiles.save("invalid/name", {})
    assert "Profile data must be an object" in model_profiles.save("test", "not a dict")
    assert model_profiles.save("test", {"engine": "local", "settings": {}}) == []


def test_save_profile_with_settings(profile_file):
    _write(profile_file, MINIMAL)

    errors = model_profiles.save(
        "new_profile",
        {
            "engine": "local",
            "settings": {"model_path": "/models/new.gguf", "llama_ctx": 8192},
        },
    )
    assert errors == []

    data = model_profiles.load()
    assert "new_profile" in data["profiles"]
    assert data["profiles"]["new_profile"]["engine"] == "local"
    assert data["profiles"]["new_profile"]["settings"] == {
        "model_path": "/models/new.gguf",
        "llama_ctx": "8192",
    }
    # Existing profiles are preserved.
    assert {"small", "remote"} <= set(data["profiles"])


def test_save_profile_drops_unknown_settings(profile_file):
    _write(profile_file, MINIMAL)
    errors = model_profiles.save(
        "strict", {"settings": {"llama_port": 8080, "not_a_setting": 1}}
    )
    assert any("unknown setting ignored" in error for error in errors)
    settings = model_profiles.load()["profiles"]["strict"]["settings"]
    assert settings == {"llama_port": "8080"}


def test_load_hides_filesystem_details(profile_file, monkeypatch):
    def boom(self, encoding=None):
        raise OSError(13, "Permission denied", "/secret/path/model-profiles.json")

    monkeypatch.setattr(Path, "read_text", boom)
    data = model_profiles.load()
    assert data["errors"] == ["could not read the profile file"]
    assert "/secret" not in " ".join(data["errors"])


def test_save_hides_write_errors(profile_file, monkeypatch):
    def boom(self, *args, **kwargs):
        raise OSError(28, "No space left on device", "/secret/path")

    monkeypatch.setattr(Path, "write_text", boom)
    errors = model_profiles.save("test", {"engine": "local", "settings": {}})
    assert errors == ["Failed to write profile file"]
    assert "/secret" not in " ".join(errors)


def test_delete_profile(profile_file):
    _write(profile_file, MINIMAL)

    assert model_profiles.delete("small") is True
    data = model_profiles.load()
    assert "small" not in data["profiles"]
    assert "remote" in data["profiles"]
    assert data["active"] == ""  # deleting the active profile clears it

    assert model_profiles.delete("nonexistent") is False


@pytest.fixture()
def api_client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data" / "app.db")
    monkeypatch.setattr(config, "HANDOFFS_DIR", tmp_path / "handoffs")
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    monkeypatch.setattr(config, "BACKUPS_DIR", tmp_path / "data" / "backups")
    monkeypatch.setattr(config, "TOOLS_DIR", tmp_path / "data" / "tools")
    monkeypatch.delenv("HANDOFF_MODEL_PROFILES", raising=False)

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


def test_api_exposes_profiles(api_client):
    client, _app_module, tmp_path = api_client
    target = tmp_path / "data" / "model-profiles.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    _write(target, MINIMAL)

    response = client.get("/api/model-profiles")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["active"] == "small"
    assert set(payload["profiles"]) == {"small", "remote"}
    assert payload["profiles"]["small"]["engine"] == "local"


def test_api_model_profiles_crud(api_client):
    client, _app_module, _tmp_path = api_client

    response = client.post(
        "/api/model-profiles",
        json={
            "name": "test_profile",
            "profile": {"engine": "local", "settings": {"model_path": "/models/test.gguf"}},
        },
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["profiles"]["test_profile"]["engine"] == "local"

    response = client.post(
        "/api/model-profiles",
        json={
            "name": "test_profile",
            "profile": {
                "engine": "api",
                "settings": {
                    "api_base_url": "http://localhost:1234",
                    "api_model": "test-model",
                },
            },
        },
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["profiles"]["test_profile"]["engine"] == "api"
    assert (
        payload["profiles"]["test_profile"]["settings"]["api_base_url"]
        == "http://localhost:1234"
    )

    response = client.delete("/api/model-profiles/test_profile")
    assert response.status_code == 200
    assert "test_profile" not in response.get_json()["profiles"]


def test_profiles_are_not_committed_but_the_example_is():
    root = Path(__file__).resolve().parents[1]
    ignore = (root / ".gitignore").read_text(encoding="utf-8")

    assert "data/model-profiles.json" in ignore
    assert (root / "docs" / "model-profiles.example.json").is_file()


def test_model_profiles_api_does_not_leak_exception_details(api_client):
    """Test that the model profiles API returns generic error messages."""
    client, _app_module, tmp_path = api_client
    # Create an invalid model profiles file to trigger an error
    target = tmp_path / "data" / "model-profiles.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("{invalid json", encoding="utf-8")

    response = client.get("/api/model-profiles")

    # Should return 200 with errors in the payload (not 500)
    assert response.status_code == 200
    payload = response.get_json()

    # Should contain error message about invalid JSON
    assert "errors" in payload
    assert len(payload["errors"]) > 0
    assert "invalid JSON" in payload["errors"][0]

    # Should not contain traceback or sensitive details
    error_messages = " ".join(payload["errors"])
    assert "Traceback" not in error_messages
    # JSON parsing errors legitimately contain "line" as part of the error message
    # but should not contain filesystem paths or other sensitive information
    assert "/" not in error_messages  # No filesystem paths
    assert "File" not in error_messages
