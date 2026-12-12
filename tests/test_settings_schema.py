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


# The save path coerces anything in BOOLEAN_SETTINGS to "0"/"1" and validates
# anything in NUMERIC_SETTINGS as a bounded number. These are the exact sets
# the API accepted before the schema was introduced; a stray type would either
# reject a valid value ("auto", "", a mode name) or silently rewrite it.
LEGACY_NUMERIC = {
    "llama_port",
    "llama_ctx",
    "local_max_tokens",
    "local_temperature",
    "api_temperature",
    "api_max_tokens",
    "local_max_steps",
    "per_file_timeout",
    "history_retention_runs",
    "llama_log_max_lines",
    "max_backups",
    "backup_retention_days",
    "perf_sample_seconds",
    "perf_history_days",
    "perf_max_mb",
}

LEGACY_BOOLEAN = {
    "opencode_auto",
    "opencode_attach_file",
    "opencode_live_output",
    "stop_on_failure",
    "backup_before_run",
    "backup_per_substep",
    "sandbox_runs",
    "plan_then_code",
    "enable_step_models",
    "step_models_all_engines",
    "llama_log_history",
    "perf_enabled",
    "perf_track_ai",
    "perf_track_gpu",
    "perf_track_power",
    "perf_track_temps",
    "perf_track_disk_io",
}


def test_derived_settings_sets_match_legacy_api():
    from handoff_runner.web.settings_schema import BOOLEAN_SETTINGS, NUMERIC_SETTINGS

    assert set(NUMERIC_SETTINGS) == LEGACY_NUMERIC
    assert set(BOOLEAN_SETTINGS) == LEGACY_BOOLEAN


def test_enum_settings_render_as_selects():
    by_key = {field["key"]: field for field in SETTINGS_SCHEMA}
    assert by_key["tool_approval_mode"]["options"] == ["auto_safe", "always", "never"]
    assert by_key["live_output_detail"]["options"] == ["quiet", "normal", "verbose"]
    assert by_key["backup_retention_mode"]["options"] == [
        "keep_all",
        "keep_last",
        "keep_days",
    ]
    for key in ("tool_approval_mode", "live_output_detail", "backup_retention_mode"):
        assert by_key[key]["type"] not in {"boolean", "integer", "float"}


def test_settings_that_accept_free_text_are_strings():
    by_key = {field["key"]: field for field in SETTINGS_SCHEMA}
    # "auto" and empty are valid, so these must not be validated as numbers.
    assert by_key["llama_gpu_layers"]["type"] == "string"
    assert by_key["llama_threads"]["type"] == "string"

