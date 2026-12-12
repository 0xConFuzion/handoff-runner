"""Test that API endpoints don't leak exception details."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest


@pytest.fixture()
def api_client(tmp_path, monkeypatch):
    monkeypatch.setattr("handoff_runner.config.DATA_DIR", tmp_path / "data")
    monkeypatch.setattr("handoff_runner.config.DB_PATH", tmp_path / "data" / "app.db")
    monkeypatch.setattr("handoff_runner.config.HANDOFFS_DIR", tmp_path / "handoffs")
    monkeypatch.setattr("handoff_runner.config.MODELS_DIR", tmp_path / "models")
    monkeypatch.setattr("handoff_runner.config.BACKUPS_DIR", tmp_path / "data" / "backups")
    monkeypatch.setattr("handoff_runner.config.TOOLS_DIR", tmp_path / "data" / "tools")

    sys.modules.pop("app", None)
    import app as app_module
    monkeypatch.setattr(app_module.registry, "plugins_dir", tmp_path / "plugins")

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


def test_model_source_api_does_not_leak_exception_details(api_client):
    """Test that model source APIs return generic error messages."""
    client, _app_module, tmp_path = api_client
    
    # Test with invalid parameters to trigger an exception
    response = client.post("/api/model-sources/huggingface/download", json={
        "repo_id": "invalid",
        "filename": "invalid"
    })
    
    # Should return an error but with generic message
    assert response.status_code in [400, 500]
    payload = response.get_json()
    error_message = str(payload.get("error", ""))
    
    # Should not contain exception details
    assert "Traceback" not in error_message
    assert "File" not in error_message
    assert "line" not in error_message.lower()


def test_plugin_api_does_not_leak_exception_details(api_client):
    """Test that plugin APIs return generic error messages."""
    client, _app_module, tmp_path = api_client
    
    # Test plugin configuration validation error handling
    response = client.post("/api/plugins/config", json={
        "plugin_id": "nonexistent",
        "config": {"invalid": "config"}
    })
    
    # Should return an error but with generic message
    assert response.status_code in [400, 404, 500]
    payload = response.get_json()
    error_message = str(payload.get("error", ""))
    
    # Should not contain exception details
    assert "Traceback" not in error_message
    assert "File" not in error_message
    assert "line" not in error_message.lower()


def test_disabled_plugin_config_returns_400(api_client):
    """Test that configuring a disabled plugin returns 400."""
    client, app_module, tmp_path = api_client
    
    # Try to configure a non-existent plugin (should return 404)
    response = client.post("/api/plugins/nonexistent/config", json={})
    assert response.status_code == 404

    # Create a simple plugin with a config schema
    plugin_dir = tmp_path / "plugins" / "test-plugin"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    
    # Write plugin manifest
    manifest_content = {
        "id": "test-plugin",
        "name": "Test Plugin",
        "version": "1.0.0",
        "kind": "service",
        "description": "A test plugin",
        "api_version": 1,
        "entry": "plugin.py",
        "config_schema": [
            {
                "key": "test_setting",
                "label": "Test Setting",
                "type": "text",
                "default": ""
            }
        ]
    }
    
    import json
    (plugin_dir / "plugin.json").write_text(json.dumps(manifest_content))
    
    # Create a minimal plugin.py file
    plugin_py_content = '''
class TestService:
    id = "test-plugin"
    name = "Test Plugin"
    version = "1.0.0"
    description = "A test plugin"
    
    config_schema = [
        {
            "key": "test_setting",
            "label": "Test Setting",
            "type": "text",
            "default": ""
        }
    ]
    
    def status(self, config):
        return {"running": True}
        
    def validate(self, config):
        pass
        
    def action(self, action_id, config):
        return {}

SERVICE = TestService()
'''
    (plugin_dir / "plugin.py").write_text(plugin_py_content)
    
    # Reload plugins to detect our test plugin
    response = client.post("/api/plugins/reload")
    assert response.status_code == 200
    
    # First disable the plugin
    response = client.post("/api/plugins/test-plugin/enable", json={"enabled": False})
    assert response.status_code == 200
    
    # Try to configure the disabled plugin - should return 400
    response = client.post("/api/plugins/test-plugin/config", json={"test_setting": "value"})
    assert response.status_code == 400
    payload = response.get_json()
    assert "disabled" in payload.get("error", "").lower()


def test_run_api_does_not_leak_exception_details(api_client):
    """Test that run APIs return generic error messages."""
    client, _app_module, tmp_path = api_client
    
    # Test run start error handling (empty queue)
    response = client.post("/api/run/start", json={"filenames": []})
    
    # Should return an error but with generic message
    assert response.status_code in [400, 500]
    payload = response.get_json()
    error_message = str(payload.get("error", ""))
    
    # Should not contain exception details
    assert "Traceback" not in error_message
    assert "File" not in error_message
    assert "line" not in error_message.lower()