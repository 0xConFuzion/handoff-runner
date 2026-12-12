"""Paths, defaults, and CLI detection for Handoff Runner."""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
BASE_DIR = PACKAGE_DIR.parent
HANDOFFS_DIR = BASE_DIR / "handoffs"
DATA_DIR = BASE_DIR / "data"
BACKUPS_DIR = DATA_DIR / "backups"
MODELS_DIR = BASE_DIR / "models"
TOOLS_DIR = DATA_DIR / "tools"
DB_PATH = DATA_DIR / "app.db"

APP_NAME = "Handoff Runner"
VERSION = "1.7.0"

#: Overrides the default working directory for a fresh install. The Docker
#: compose files set it to the bind-mounted project folder (``/workspace``).
ENV_WORKDIR = "HANDOFF_WORKDIR"

# Known autonomous coding CLIs, in order of preference.
CLI_PRESETS = [
    ("opencode", "OpenCode", "opencode run --auto {content}"),
    ("claude", "Claude Code", "claude -p {content}"),
    ("codex", "Codex", "codex exec {content}"),
    ("aider", "Aider", "aider --message {content}"),
]

PREVIEW_TEMPLATE = "cat {file}"

DEFAULT_LOCAL_SYSTEM_PROMPT = (
    "You are an autonomous coding agent executing a handoff document. "
    "Read the handoff carefully, then carry out its instructions in the "
    "current working directory. Be concise and report what you changed."
)


_DISCOVERY_CACHE_SECONDS = 5.0
_cli_cache: tuple[float, list[dict]] | None = None
_llama_binary_cache: dict[tuple[str, str, str, str], tuple[float, str]] = {}


def detect_clis() -> list[dict]:
    """Return installed CLI runners (no subprocess calls, just PATH lookup)."""
    global _cli_cache
    now = time.monotonic()
    if _cli_cache is not None and now - _cli_cache[0] < _DISCOVERY_CACHE_SECONDS:
        return [dict(item) for item in _cli_cache[1]]
    found = _detect_clis_uncached()
    _cli_cache = (now, found)
    return [dict(item) for item in found]


def _detect_clis_uncached() -> list[dict]:
    found: list[dict] = []
    for command, label, preset in CLI_PRESETS:
        path = shutil.which(command)
        if path:
            found.append(
                {
                    "command": command,
                    "label": label,
                    "path": path,
                    "preset": preset,
                }
            )
    return found


def find_llama_binary(configured: str = "") -> str:
    key = (configured, str(TOOLS_DIR), str(BASE_DIR), str(Path.home()))
    now = time.monotonic()
    cached = _llama_binary_cache.get(key)
    if cached is not None and now - cached[0] < _DISCOVERY_CACHE_SECONDS:
        return cached[1]
    found = _find_llama_binary_uncached(configured)
    _llama_binary_cache[key] = (now, found)
    return found


def _find_llama_binary_uncached(configured: str) -> str:
    if configured and Path(configured).expanduser().is_file():
        return str(Path(configured).expanduser())
    for name in ("llama-server", "llama-server.exe", "server"):
        found = shutil.which(name)
        if found:
            return found
    # Managed downloads installed by the app.
    tools = TOOLS_DIR / "llama.cpp"
    if tools.is_dir():
        for manifest in tools.glob("*/install.json"):
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
                binary = Path(str(data.get("binary") or ""))
            except (OSError, ValueError):
                continue
            if binary.is_file():
                return str(binary)
        for binary in tools.glob("*/payload/**/llama-server"):
            if binary.is_file():
                return str(binary)
    # Common build locations from source checkouts.
    for relative in (
        BASE_DIR / "vendor" / "llama.cpp" / "build" / "bin" / "llama-server",
        Path.home() / "llama.cpp" / "build" / "bin" / "llama-server",
        Path.home() / "llama.cpp" / "build" / "Release" / "llama-server",
    ):
        if relative.is_file():
            return str(relative)
    return ""


def default_workdir() -> str:
    """The working directory a fresh install starts with.

    ``HANDOFF_WORKDIR`` lets a deployment point the default at a mounted
    project folder (the Docker compose files set it to ``/workspace``).
    Without it the checkout root is used.
    """
    value = os.environ.get(ENV_WORKDIR, "").strip()
    if not value:
        return str(BASE_DIR)
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = BASE_DIR / path
    return str(path.resolve())


def default_settings() -> dict[str, str]:
    installed = {cli["command"]: cli for cli in detect_clis()}
    if "opencode" in installed:
        template = installed["opencode"]["preset"]
        engine = "opencode"
    elif "claude" in installed:
        template = installed["claude"]["preset"]
        engine = "cli"
    elif "codex" in installed:
        template = installed["codex"]["preset"]
        engine = "cli"
    elif "aider" in installed:
        template = installed["aider"]["preset"]
        engine = "cli"
    else:
        template = PREVIEW_TEMPLATE
        engine = "cli"

    return {
        "handoff_dir": str(HANDOFFS_DIR),
        "workdir": default_workdir(),
        "engine": engine,
        # Custom CLI engine
        "command_template": template,
        "cli_model": "",
        "cli_plan_model": "",
        # OpenCode engine
        "opencode_binary": installed.get("opencode", {}).get("path", "opencode"),
        "opencode_model": "",
        "opencode_plan_model": "",
        "opencode_agent": "",
        "opencode_plan_agent": "plan",
        "opencode_auto": "1",
        "opencode_attach_file": "0",
        # llama.cpp engine
        "llama_binary": find_llama_binary(),
        "models_dir": str(MODELS_DIR),
        "model_path": "",
        "local_plan_model": "",
        "llama_port": "8090",
        "llama_ctx": "8192",
        "llama_gpu_layers": "auto",
        "llama_threads": "",
        "llama_extra_args": "",
        "local_system_prompt": DEFAULT_LOCAL_SYSTEM_PROMPT,
        "local_temperature": "0.3",
        "local_max_tokens": "4096",
        "llama_variant": "",
        "llama_tag": "",
        "llama_log_history": "1",
        "llama_log_max_lines": "5000",
        # Existing OpenAI-compatible local API (LM Studio, Ollama, vLLM, …)
        "api_base_url": "http://127.0.0.1:1234",
        "api_model": "",
        "api_plan_model": "",
        "api_key": "",
        "api_system_prompt": DEFAULT_LOCAL_SYSTEM_PROMPT,
        "api_temperature": "0.3",
        "api_max_tokens": "4096",
        # Local agent tool loop
        "local_max_steps": "25",
        "tool_approval_mode": "auto_safe",
        "live_output_detail": "normal",
        "opencode_live_output": "0",
        # Shared run behaviour
        "per_file_timeout": "1800",
        "stop_on_failure": "1",
        "backup_before_run": "1",
        "backup_per_substep": "1",
        "sandbox_runs": "1",
        "plan_then_code": "0",
        "enable_step_models": "0",
        "step_models_all_engines": "0",
        "history_retention_runs": "0",
        "backup_retention_mode": "keep_all",
        "max_backups": "0",
        "backup_retention_days": "0",
        # Performance tracking (opt-in)
        "perf_enabled": "0",
        "perf_sample_seconds": "5",
        "perf_history_days": "14",
        "perf_max_mb": "512",
        "perf_track_ai": "1",
        "perf_track_gpu": "1",
        "perf_track_power": "1",
        "perf_track_temps": "1",
        "perf_track_disk_io": "1",
    }


# Stored settings carry their one-way migration history in the
# ``settings_version`` key; bump SETTINGS_VERSION for every new step.
SETTINGS_VERSION = 3

# The OpenCode command template as used by the generic CLI engine before
# the first-class opencode provider existed.
OPENCODE_CLI_TEMPLATE = next(
    preset for command, _label, preset in CLI_PRESETS if command == "opencode"
)


def _settings_version(values: dict[str, str]) -> int:
    try:
        return max(int(str(values.get("settings_version") or "0")), 0)
    except ValueError:
        return 0


def migrate_settings(values: dict[str, str]) -> dict[str, str]:
    """Return the one-way settings migrations that still need to apply.

    v1 -> v2 promotes installs that ran OpenCode through the generic CLI
    engine (``engine=cli`` with the OpenCode command template) to the
    first-class ``engine=opencode`` provider with the plan-then-code
    workflow enabled.

    v2 -> v3 moves an untouched working directory to ``HANDOFF_WORKDIR``
    when a deployment sets one (Docker's bind-mounted project folder). A
    path the operator chose is never changed, and a target that does not
    exist yet is left for a later start or a manual Settings change.

    The returned mapping is ready to pass to ``Store.set_settings`` and is
    empty when nothing applies.
    """
    changes: dict[str, str] = {}
    version = _settings_version(values)
    if version < 2:
        template = str(values.get("command_template") or "").strip()
        if values.get("engine") == "cli" and template == OPENCODE_CLI_TEMPLATE:
            changes["engine"] = "opencode"
            changes["plan_then_code"] = "1"
            changes["settings_version"] = str(SETTINGS_VERSION)
    if version < 3:
        current = str(values.get("workdir") or "")
        workdir = default_workdir()
        if (
            current
            and Path(current).resolve() == BASE_DIR
            and workdir != str(BASE_DIR)
            and Path(workdir).is_dir()
        ):
            changes["workdir"] = workdir
            changes["settings_version"] = str(SETTINGS_VERSION)
    return changes
