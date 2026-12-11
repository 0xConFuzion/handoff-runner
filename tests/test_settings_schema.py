"""Tests for the data-driven settings schema."""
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


def test_settings_schema_fields_present():
    """Each entry carries the keys the renderer and validator rely on."""
    required_fields = ["key", "type", "section", "label"]
    for field in SETTINGS_SCHEMA:
        for required_field in required_fields:
            assert required_field in field, (
                f"Field missing required field '{required_field}': {field}"
            )


def test_settings_schema_sections():
    """Only known sections are used."""
    expected_sections = {"general", "model", "backup", "performance"}
    schema_sections = {field["section"] for field in SETTINGS_SCHEMA}
    assert schema_sections.issubset(expected_sections), (
        f"Invalid sections found: {schema_sections - expected_sections}"
    )


def test_tool_approval_mode_is_not_boolean():
    """A three-value setting must not be coerced to 0/1 on save."""
    field = next(
        field for field in SETTINGS_SCHEMA if field["key"] == "tool_approval_mode"
    )
    assert field["type"] != "boolean"
    assert field["options"] == ["auto_safe", "always", "never"]
