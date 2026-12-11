"""Unit tests for queue overrides functionality.

Tests the underlying store methods directly to ensure all override logic works correctly.
"""
import json
import sys

import pytest

from handoff_runner.store import Store


@pytest.fixture
def store(tmp_path):
    """Create a test store instance."""
    return Store(tmp_path / "app.db")


def test_queue_overrides_full_payload(store, tmp_path):
    """Test setting all override fields directly through store methods."""
    # Create a simple handoff file
    handoffs_dir = tmp_path / "handoffs"
    handoffs_dir.mkdir()
    (handoffs_dir / "test.md").write_text("# Test\n\n- [ ] Task", encoding="utf-8")
    
    # Sync queue to add the file
    store.sync_queue(handoffs_dir)
    
    # Set all overrides using store methods directly
    store.set_queue_model("test.md", "gpt-4", "openai")
    store.set_queue_mode("test.md", "steps", importer="markdown-tasks", steps_mode="checkbox")
    store.set_enabled("test.md", False)
    
    # Set step models 
    store.set_queue_step_model("test.md", "aaaaaaaaaaaaaaaa", "gpt-3.5", "openai")
    store.set_queue_step_model("test.md", "bbbbbbbbbbbbbbbb", "claude-2", "anthropic")
    
    # Retrieve and verify
    entry = store.get_queue_entry("test.md")
    assert entry["model"] == "gpt-4"
    assert entry["model_engine"] == "openai"
    assert entry["mode"] == "steps"
    assert entry["steps_importer"] == "markdown-tasks"
    assert entry["steps_mode"] == "checkbox"
    assert entry["enabled"] is False
    assert entry["step_models"] == {
        "aaaaaaaaaaaaaaaa": {"model": "gpt-3.5", "engine": "openai"},
        "bbbbbbbbbbbbbbbb": {"model": "claude-2", "engine": "anthropic"}
    }


def test_queue_overrides_partial_payload(store, tmp_path):
    """Test setting partial override fields."""
    # Create a simple handoff file
    handoffs_dir = tmp_path / "handoffs"
    handoffs_dir.mkdir()
    (handoffs_dir / "test.md").write_text("# Test\n\n- [ ] Task", encoding="utf-8")
    
    # Sync queue to add the file
    store.sync_queue(handoffs_dir)
    
    # Set only model and mode
    store.set_queue_model("test.md", "gpt-4")
    store.set_queue_mode("test.md", "steps")
    
    # Retrieve and verify
    entry = store.get_queue_entry("test.md")
    assert entry["model"] == "gpt-4"
    assert entry["mode"] == "steps"
    # Other fields should retain defaults
    assert entry["enabled"] is True  # default
    assert entry["model_engine"] == ""  # default


def test_queue_overrides_empty_payload(store, tmp_path):
    """Test with no overrides set (should use defaults)."""
    # Create a simple handoff file
    handoffs_dir = tmp_path / "handoffs"
    handoffs_dir.mkdir()
    (handoffs_dir / "test.md").write_text("# Test\n\n- [ ] Task", encoding="utf-8")
    
    # Sync queue to add the file
    store.sync_queue(handoffs_dir)
    
    # Retrieve and verify defaults
    entry = store.get_queue_entry("test.md")
    assert entry["model"] == ""
    assert entry["mode"] == "single"
    assert entry["enabled"] is True
    assert entry["step_models"] == {}


def test_queue_overrides_model_engine_empty(store, tmp_path):
    """Test setting empty model/engine values."""
    # Create a simple handoff file
    handoffs_dir = tmp_path / "handoffs"
    handoffs_dir.mkdir()
    (handoffs_dir / "test.md").write_text("# Test\n\n- [ ] Task", encoding="utf-8")
    
    # Sync queue to add the file
    store.sync_queue(handoffs_dir)
    
    # Set empty strings
    store.set_queue_model("test.md", "", "")
    
    # Retrieve and verify
    entry = store.get_queue_entry("test.md")
    assert entry["model"] == ""
    assert entry["model_engine"] == ""


def test_queue_overrides_step_model_empty_model(store, tmp_path):
    """Test step model with empty model value (should remove)."""
    # Create a simple handoff file
    handoffs_dir = tmp_path / "handoffs"
    handoffs_dir.mkdir()
    (handoffs_dir / "test.md").write_text("# Test\n\n- [ ] Task", encoding="utf-8")
    
    # Sync queue to add the file
    store.sync_queue(handoffs_dir)
    
    # Set a step model
    store.set_queue_step_model("test.md", "aaaaaaaaaaaaaaaa", "gpt-4", "openai")
    
    # Verify it was set
    entry = store.get_queue_entry("test.md")
    assert entry["step_models"] == {"aaaaaaaaaaaaaaaa": {"model": "gpt-4", "engine": "openai"}}
    
    # Set empty model to remove it
    store.set_queue_step_model("test.md", "aaaaaaaaaaaaaaaa", "", "openai")
    
    # Verify it was removed
    entry = store.get_queue_entry("test.md")
    assert entry["step_models"] == {}


def test_queue_overrides_invalid_step_model_key(store, tmp_path):
    """Test invalid step model key rejection."""
    # Create a simple handoff file
    handoffs_dir = tmp_path / "handoffs"
    handoffs_dir.mkdir()
    (handoffs_dir / "test.md").write_text("# Test\n\n- [ ] Task", encoding="utf-8")
    
    # Sync queue to add the file
    store.sync_queue(handoffs_dir)
    
    # Try invalid step keys - should raise ValueError
    with pytest.raises(ValueError):
        store.set_queue_step_model("test.md", "", "gpt-4", "openai")  # Empty key
        
    with pytest.raises(ValueError):
        store.set_queue_step_model("test.md", "abc", "gpt-4", "openai")  # Too short
        
    with pytest.raises(ValueError):
        store.set_queue_step_model("test.md", "a" * 17, "gpt-4", "openai")  # Too long


def test_queue_overrides_json_serialization(store, tmp_path):
    """Test that step models are properly serialized and deserialized."""
    # Create a simple handoff file
    handoffs_dir = tmp_path / "handoffs"
    handoffs_dir.mkdir()
    (handoffs_dir / "test.md").write_text("# Test\n\n- [ ] Task", encoding="utf-8")
    
    # Sync queue to add the file
    store.sync_queue(handoffs_dir)
    
    # Set step models with various formats
    store.set_queue_step_model("test.md", "aaaaaaaaaaaaaaaa", "gpt-4", "openai")
    store.set_queue_step_model("test.md", "bbbbbbbbbbbbbbbb", "claude-2", "anthropic")
    
    # Retrieve and verify the JSON serialization
    entry = store.get_queue_entry("test.md")
    step_models_json = json.dumps(entry["step_models"], sort_keys=True)
    expected = json.dumps({
        "aaaaaaaaaaaaaaaa": {"model": "gpt-4", "engine": "openai"},
        "bbbbbbbbbbbbbbbb": {"model": "claude-2", "engine": "anthropic"}
    }, sort_keys=True)
    
    assert step_models_json == expected