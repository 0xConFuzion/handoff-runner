"""End-to-end test for settings schema - ensuring each key appears once and form renders correctly."""

from handoff_runner.web.settings_schema import SETTINGS_SCHEMA, ALLOWED_SETTINGS


def test_settings_schema_unique_keys():
    """Every allowed key appears exactly once in the schema."""
    keys = [field["key"] for field in SETTINGS_SCHEMA]

    assert len(keys) == len(set(keys)), "Schema contains duplicate keys"

    schema_keys = set(keys)
    allowed_keys = set(ALLOWED_SETTINGS)
    assert schema_keys == allowed_keys, (
        "Schema and ALLOWED_SETTINGS do not match: "
        f"schema={len(schema_keys)} keys, allowed={len(allowed_keys)} keys"
    )

    core_fields = [
        "handoff_dir", "workdir", "engine", "models_dir",
        "llama_port", "llama_ctx", "llama_gpu_layers", "llama_threads",
        "local_temperature", "local_max_tokens", "api_base_url",
        "api_model", "api_key", "stop_on_failure",
    ]
    missing = [key for key in core_fields if key not in schema_keys]
    assert not missing, f"Missing core fields: {missing}"


def test_settings_form_renders_all_keys():
    """Test that the settings form would render one field per allowed key."""
    # This test ensures we have a 1:1 mapping between schema keys and form fields
    from handoff_runner.web.settings_schema import SETTINGS_SCHEMA, ALLOWED_SETTINGS
    
    # Get all keys from schema
    schema_keys = {field["key"] for field in SETTINGS_SCHEMA}
    
    # Get all allowed settings
    allowed_keys = set(ALLOWED_SETTINGS)
    
    # They should be identical
    assert schema_keys == allowed_keys, (
        f"Schema keys ({len(schema_keys)}) don't match allowed keys ({len(allowed_keys)}): "
        f"missing={allowed_keys - schema_keys}, extra={schema_keys - allowed_keys}"
    )
    
    # Ensure no duplicates in schema
    assert len(SETTINGS_SCHEMA) == len(set(field["key"] for field in SETTINGS_SCHEMA)), (
        "Duplicate keys found in settings schema"
    )


def test_settings_form_field_structure():
    """Test that each field in the schema has required properties."""
    required_fields = ["key", "type", "section", "label"]
    
    for field in SETTINGS_SCHEMA:
        for required_field in required_fields:
            assert required_field in field, (
                f"Field missing required field '{required_field}': {field}"
            )
            
        # Check that select fields have options
        if field.get("type") == "select":
            assert "options" in field and field["options"] is not None, (
                f"Select field '{field['key']}' missing options"
            )


def test_settings_sections():
    """Test that only known sections are used."""
    expected_sections = {"general", "model", "backup", "performance"}
    schema_sections = {field["section"] for field in SETTINGS_SCHEMA}
    assert schema_sections.issubset(expected_sections), (
        f"Invalid sections found: {schema_sections - expected_sections}"
    )


def test_settings_schema_comprehensive():
    """Comprehensive test to ensure schema is complete and valid."""
    # Test all keys are present
    required_keys = [
        "handoff_dir", "workdir", "engine", "models_dir",
        "llama_port", "llama_ctx", "llama_gpu_layers", "llama_threads",
        "local_temperature", "local_max_tokens", "api_base_url",
        "api_model", "api_key", "stop_on_failure",
        "backup_before_run", "backup_per_substep", 
        "perf_enabled", "perf_sample_seconds"
    ]
    
    schema_keys = {field["key"] for field in SETTINGS_SCHEMA}
    
    for key in required_keys:
        assert key in schema_keys, f"Required key '{key}' missing from schema"
        
    # Test that all keys are unique
    all_keys = [field["key"] for field in SETTINGS_SCHEMA]
    assert len(all_keys) == len(set(all_keys)), "Duplicate keys found in settings schema"


if __name__ == "__main__":
    # Run tests directly if called as script
    test_settings_schema_unique_keys()
    test_settings_form_renders_all_keys()
    test_settings_form_field_structure()
    test_settings_sections()
    test_settings_schema_comprehensive()
    print("All e2e tests passed!")