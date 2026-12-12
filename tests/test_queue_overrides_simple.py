"""Simple HTTP API tests for queue overrides functionality."""
import sys
from pathlib import Path

import pytest


@pytest.fixture()
def api_client(tmp_path, monkeypatch):
    """Create an API test client with temporary paths."""
    monkeypatch.setattr("handoff_runner.config.DATA_DIR", tmp_path / "data")
    monkeypatch.setattr("handoff_runner.config.DB_PATH", tmp_path / "data" / "app.db")
    monkeypatch.setattr("handoff_runner.config.HANDOFFS_DIR", tmp_path / "handoffs")
    monkeypatch.setattr("handoff_runner.config.MODELS_DIR", tmp_path / "models")
    monkeypatch.setattr("handoff_runner.config.BACKUPS_DIR", tmp_path / "data" / "backups")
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


def test_queue_overrides_basic_patch(api_client):
    """Test basic PATCH functionality."""
    client, app_module, tmp_path = api_client
    
    # Create a simple handoff file
    handoffs_dir = tmp_path / "handoffs"
    handoffs_dir.mkdir()
    (handoffs_dir / "test.md").write_text("# Test\n\n- [ ] Task", encoding="utf-8")
    
    # Sync queue to add the file
    response = client.post("/api/queue/rescan")
    assert response.status_code == 200
    
    # Set model via PATCH endpoint - this should work
    response = client.patch("/api/queue/files/test.md", json={
        "model": "gpt-4",
        "engine": "preview"
    })
    
    assert response.status_code == 200
    
    # Verify the patch worked by checking the response contains updated data
    payload = response.get_json()
    assert "files" in payload


def test_queue_overrides_404_unknown_file(api_client):
    """Test that PATCH on unknown file returns 404 via HTTP."""
    client, app_module, tmp_path = api_client
    
    # Try to patch a non-existent file
    response = client.patch("/api/queue/files/unknown.md", json={
        "model": "gpt-4"
    })
    
    assert response.status_code == 404
    payload = response.get_json()
    assert "Handoff not found in the queue" in str(payload.get("error", ""))