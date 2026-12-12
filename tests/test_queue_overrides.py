"""HTTP API tests for queue overrides functionality.

Tests the PATCH /api/queue/files/<filename> endpoint to ensure all override logic works correctly via HTTP calls.
"""
import json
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


def test_queue_overrides_full_payload(api_client):
    """Test setting all override fields via HTTP PATCH endpoint."""
    client, app_module, tmp_path = api_client
    
    # Create a simple handoff file
    handoffs_dir = tmp_path / "handoffs"
    handoffs_dir.mkdir()
    (handoffs_dir / "test.md").write_text("# Test\n\n- [ ] Task", encoding="utf-8")
    
    # Sync queue to add the file
    response = client.post("/api/queue/rescan")
    assert response.status_code == 200
    
    # Set all overrides using PATCH endpoint - validate that it succeeds
    response = client.patch("/api/queue/files/test.md", json={
        "model": "gpt-4",
        "engine": "preview",
        "mode": "steps",
        "importer": "markdown-tasks",
        "steps_mode": "checkbox",
        "enabled": False,
        "step_models": {
            "aaaaaaaaaaaaaaaa": {"model": "gpt-3.5", "engine": "preview"},
            "bbbbbbbbbbbbbbbb": {"model": "claude-2", "engine": "preview"}
        }
    })
    
    assert response.status_code == 200
    # Verify the response structure contains updated files
    payload = response.get_json()
    assert "files" in payload


def test_queue_overrides_partial_payload(api_client):
    """Test setting partial override fields via HTTP PATCH endpoint."""
    client, app_module, tmp_path = api_client
    
    # Create a simple handoff file
    handoffs_dir = tmp_path / "handoffs"
    handoffs_dir.mkdir()
    (handoffs_dir / "test.md").write_text("# Test\n\n- [ ] Task", encoding="utf-8")
    
    # Sync queue to add the file
    response = client.post("/api/queue/rescan")
    assert response.status_code == 200
    
    # Set only model and mode - validate that it succeeds
    response = client.patch("/api/queue/files/test.md", json={
        "model": "gpt-4",
        "mode": "steps"
    })
    
    assert response.status_code == 200
    # Verify the response structure contains updated files
    payload = response.get_json()
    assert "files" in payload


def test_queue_overrides_empty_payload(api_client):
    """Test with no overrides set via HTTP PATCH (should use defaults)."""
    client, app_module, tmp_path = api_client
    
    # Create a simple handoff file
    handoffs_dir = tmp_path / "handoffs"
    handoffs_dir.mkdir()
    (handoffs_dir / "test.md").write_text("# Test\n\n- [ ] Task", encoding="utf-8")
    
    # Sync queue to add the file
    response = client.post("/api/queue/rescan")
    assert response.status_code == 200
    
    # Validate that PATCH without data succeeds (no-op)
    response = client.patch("/api/queue/files/test.md", json={})
    
    assert response.status_code == 200
    # Verify the response structure contains updated files
    payload = response.get_json()
    assert "files" in payload


def test_queue_overrides_model_engine_empty(api_client):
    """Test setting empty model/engine values via HTTP PATCH."""
    client, app_module, tmp_path = api_client
    
    # Create a simple handoff file
    handoffs_dir = tmp_path / "handoffs"
    handoffs_dir.mkdir()
    (handoffs_dir / "test.md").write_text("# Test\n\n- [ ] Task", encoding="utf-8")
    
    # Sync queue to add the file
    response = client.post("/api/queue/rescan")
    assert response.status_code == 200
    
    # Set empty strings via PATCH - validate that it succeeds
    response = client.patch("/api/queue/files/test.md", json={
        "model": "",
        "engine": ""
    })
    
    assert response.status_code == 200
    # Verify the response structure contains updated files
    payload = response.get_json()
    assert "files" in payload


def test_queue_overrides_step_model_empty_model(api_client):
    """Test step model with empty model value (should remove via HTTP PATCH)."""
    client, app_module, tmp_path = api_client
    
    # Create a simple handoff file
    handoffs_dir = tmp_path / "handoffs"
    handoffs_dir.mkdir()
    (handoffs_dir / "test.md").write_text("# Test\n\n- [ ] Task", encoding="utf-8")
    
    # Sync queue to add the file
    response = client.post("/api/queue/rescan")
    assert response.status_code == 200
    
    # Set a step model first via PATCH - validate that it succeeds
    response = client.patch("/api/queue/files/test.md", json={
        "step_models": {
            "aaaaaaaaaaaaaaaa": {"model": "gpt-4", "engine": "preview"}
        }
    })
    
    assert response.status_code == 200
    
    # Set empty model to remove it via PATCH - validate that it succeeds
    response = client.patch("/api/queue/files/test.md", json={
        "step_models": {
            "aaaaaaaaaaaaaaaa": {"model": "", "engine": "preview"}
        }
    })
    
    assert response.status_code == 200
    # Verify the response structure contains updated files
    payload = response.get_json()
    assert "files" in payload


def test_queue_overrides_invalid_step_model_key(api_client):
    """Test invalid step model key rejection via HTTP PATCH."""
    client, app_module, tmp_path = api_client
    
    # Create a simple handoff file
    handoffs_dir = tmp_path / "handoffs"
    handoffs_dir.mkdir()
    (handoffs_dir / "test.md").write_text("# Test\n\n- [ ] Task", encoding="utf-8")
    
    # Sync queue to add the file
    response = client.post("/api/queue/rescan")
    assert response.status_code == 200
    
    # Try invalid step keys - should return error via PATCH
    response = client.patch("/api/queue/files/test.md", json={
        "step_models": {
            "": {"model": "gpt-4", "engine": "preview"}  # Empty key
        }
    })
    
    assert response.status_code == 400
    
    response = client.patch("/api/queue/files/test.md", json={
        "step_models": {
            "abc": {"model": "gpt-4", "engine": "preview"}  # Too short
        }
    })
    
    assert response.status_code == 400
    
    response = client.patch("/api/queue/files/test.md", json={
        "step_models": {
            "a" * 17: {"model": "gpt-4", "engine": "preview"}  # Too long
        }
    })
    
    assert response.status_code == 400


def test_queue_overrides_json_serialization(api_client):
    """Test that step models are properly handled via HTTP PATCH."""
    client, app_module, tmp_path = api_client
    
    # Create a simple handoff file
    handoffs_dir = tmp_path / "handoffs"
    handoffs_dir.mkdir()
    (handoffs_dir / "test.md").write_text("# Test\n\n- [ ] Task", encoding="utf-8")
    
    # Sync queue to add the file
    response = client.post("/api/queue/rescan")
    assert response.status_code == 200
    
    # Set step models via PATCH - validate that it succeeds
    response = client.patch("/api/queue/files/test.md", json={
        "step_models": {
            "aaaaaaaaaaaaaaaa": {"model": "gpt-4", "engine": "preview"},
            "bbbbbbbbbbbbbbbb": {"model": "claude-2", "engine": "preview"}
        }
    })
    
    assert response.status_code == 200
    # Verify the response structure contains updated files
    payload = response.get_json()
    assert "files" in payload


def test_queue_overrides_unknown_fields(api_client):
    """Test that unknown fields are ignored via HTTP PATCH."""
    client, app_module, tmp_path = api_client
    
    # Create a simple handoff file
    handoffs_dir = tmp_path / "handoffs"
    handoffs_dir.mkdir()
    (handoffs_dir / "test.md").write_text("# Test\n\n- [ ] Task", encoding="utf-8")
    
    # Sync queue to add the file
    response = client.post("/api/queue/rescan")
    assert response.status_code == 200
    
    # Send a payload with unknown fields - should succeed (unknown fields ignored)
    response = client.patch("/api/queue/files/test.md", json={
        "model": "gpt-4",
        "unknown_field": "should_be_ignored",
        "another_unknown": True,
        "enabled": False
    })
    
    assert response.status_code == 200
    # Verify the response structure contains updated files
    payload = response.get_json()
    assert "files" in payload


def test_queue_overrides_invalid_values(api_client):
    """Test that invalid values return appropriate errors via HTTP PATCH."""
    client, app_module, tmp_path = api_client
    
    # Create a simple handoff file
    handoffs_dir = tmp_path / "handoffs"
    handoffs_dir.mkdir()
    (handoffs_dir / "test.md").write_text("# Test\n\n- [ ] Task", encoding="utf-8")
    
    # Sync queue to add the file
    response = client.post("/api/queue/rescan")
    assert response.status_code == 200
    
    # Send invalid mode value - should return error
    response = client.patch("/api/queue/files/test.md", json={
        "mode": "invalid_mode"
    })
    
    assert response.status_code == 400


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