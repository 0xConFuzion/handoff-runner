"""Validation schema for the settings API."""
from __future__ import annotations

ALLOWED_SETTINGS = {
    "handoff_dir",
    "workdir",
    "engine",
    "command_template",
    "opencode_binary",
    "opencode_model",
    "opencode_agent",
    "opencode_plan_agent",
    "opencode_auto",
    "opencode_attach_file",
    "llama_binary",
    "models_dir",
    "model_path",
    "llama_port",
    "llama_ctx",
    "llama_gpu_layers",
    "llama_threads",
    "llama_extra_args",
    "local_system_prompt",
    "local_temperature",
    "local_max_tokens",
    "llama_variant",
    "llama_tag",
    "api_base_url",
    "api_model",
    "api_key",
    "api_system_prompt",
    "api_temperature",
    "api_max_tokens",
    "per_file_timeout",
    "stop_on_failure",
    "backup_before_run",
    "sandbox_runs",
    "plan_then_code",
}

BOOLEAN_SETTINGS = {
    "opencode_auto",
    "opencode_attach_file",
    "stop_on_failure",
    "backup_before_run",
    "sandbox_runs",
    "plan_then_code",
}

NUMERIC_SETTINGS = {
    "llama_port": (1, 65535),
    "llama_ctx": (0, 4_000_000),
    "local_max_tokens": (-1, 4_000_000),
    "local_temperature": (0.0, 2.0),
    "api_temperature": (0.0, 2.0),
    "api_max_tokens": (-1, 4_000_000),
    "per_file_timeout": (0, 86_400),
}
