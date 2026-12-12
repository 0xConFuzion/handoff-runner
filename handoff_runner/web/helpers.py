"""Helpers shared by the Flask route modules."""
from __future__ import annotations

import logging
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any

from flask import jsonify

from handoff_runner import config, sandbox
from handoff_runner.integrations import llama_installer
from handoff_runner.plugin_registry import is_secret_field
from handoff_runner.store import iso_from_mtime
from handoff_runner.web import deps
from handoff_runner.web.installer_state import _installer_snapshot
from handoff_runner.web.settings_schema import BOOLEAN_SETTINGS, NUMERIC_SETTINGS


def raw_settings() -> dict[str, str]:
    values = config.default_settings()
    values.update(deps.store.get_settings())
    if not values.get("llama_binary"):
        detected = config.find_llama_binary()
        if detected:
            values["llama_binary"] = detected
    return values


def public_settings() -> dict[str, Any]:
    raw = raw_settings()
    result: dict[str, Any] = dict(raw)
    result["api_key_set"] = bool(raw.get("api_key"))
    result["api_key"] = ""
    for key in deps.registry.secret_keys():
        if result.get(key):
            result[key] = ""
            result[key + "__set"] = True
    for key in BOOLEAN_SETTINGS:
        result[key] = raw.get(key, "0") in {"1", "true", "True", "on"}
    for key, (low, high) in NUMERIC_SETTINGS.items():
        try:
            value = float(raw.get(key, "0"))
            result[key] = int(value) if value.is_integer() else value
        except (TypeError, ValueError):
            result[key] = low
    provider = deps.registry.provider(str(raw.get("engine") or ""))
    result["model_supported"] = bool(getattr(provider, "model_key", "") or "")
    return result


def resolve_dir(value: str, *, create: bool = True) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = config.BASE_DIR / path
    path = path.resolve()
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


_FILE_TITLE_CACHE: dict[tuple[str, int, int], str] = {}


def file_title(path: Path) -> str:
    try:
        stat = path.stat()
    except OSError:
        return path.stem
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    cached = _FILE_TITLE_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        head = path.read_text(encoding="utf-8", errors="replace")[:4000]
    except OSError:
        return path.stem
    title = path.stem
    for line in head.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#"):
            line = line.lstrip("#").strip()
        if line:
            title = line[:120]
            break
    if len(_FILE_TITLE_CACHE) > 4096:
        _FILE_TITLE_CACHE.clear()
    _FILE_TITLE_CACHE[key] = title
    return title


def queue_payload() -> list[dict]:
    settings = raw_settings()
    directory = resolve_dir(settings["handoff_dir"])
    rows = deps.store.sync_queue(directory)
    latest = deps.store.latest_item_by_filename()
    entries: list[dict] = []
    for row in rows:
        try:
            path = sandbox.ensure_inside(
                sandbox.safe_join(directory, row["filename"]),
                directory,
                label="Handoff",
            )
            stat = path.stat()
            last = latest.get(row["filename"])
            changed_since_run = None
            if last and last.get("finished_at"):
                try:
                    finished = datetime.fromisoformat(str(last["finished_at"]))
                    changed_since_run = stat.st_mtime > finished.timestamp()
                except ValueError:
                    changed_since_run = None
            entries.append(
                {
                    "filename": row["filename"],
                    "position": row["position"],
                    "enabled": row["enabled"],
                    "mode": row["mode"],
                    "steps_importer": row["steps_importer"],
                    "steps_mode": row["steps_mode"],
                    "model": row["model"],
                    "model_engine": row["model_engine"],
                    "step_models": row["step_models"],
                    "github_readonly": row["github_readonly"],
                    "title": file_title(path),
                    "size": stat.st_size,
                    "modified": iso_from_mtime(stat.st_mtime),
                    "exists": True,
                    "last_run": (
                        {
                            "run_id": last.get("run_id"),
                            "status": last.get("status"),
                            "note": last.get("note"),
                            "finished_at": last.get("finished_at"),
                        }
                        if last
                        else None
                    ),
                    "changed_since_run": changed_since_run,
                }
            )
        except (OSError, sandbox.AccessError):
            continue
    return entries


def run_options() -> dict[str, Any]:
    settings = public_settings()
    raw = raw_settings()
    models_dir = str(raw.get("models_dir") or "").strip()
    models_path = Path(models_dir).expanduser() if models_dir else config.MODELS_DIR
    if models_dir and not models_path.is_absolute():
        models_path = config.BASE_DIR / models_path
    return {
        "engine": settings["engine"],
        "handoff_dir": settings["handoff_dir"],
        "workdir": settings["workdir"],
        "command_template": settings["command_template"],
        "cli_model": settings["cli_model"],
        "cli_plan_model": settings["cli_plan_model"],
        "per_file_timeout": settings["per_file_timeout"],
        "stop_on_failure": settings["stop_on_failure"],
        "backup_before_run": settings["backup_before_run"],
        "backup_per_substep": settings["backup_per_substep"],
        "sandbox_runs": settings["sandbox_runs"],
        "plan_then_code": settings["plan_then_code"],
        "enable_step_models": settings["enable_step_models"],
        "step_models_all_engines": settings["step_models_all_engines"],
        "backups_dir": str(config.BACKUPS_DIR),
        "data_dir": str(config.DATA_DIR),
        "models_dir": str(models_path),
        "opencode_binary": settings["opencode_binary"],
        "opencode_model": settings["opencode_model"],
        "opencode_plan_model": settings["opencode_plan_model"],
        "opencode_agent": settings["opencode_agent"],
        "opencode_plan_agent": settings["opencode_plan_agent"],
        "opencode_auto": settings["opencode_auto"],
        "opencode_attach_file": settings["opencode_attach_file"],
        "llama_binary": settings["llama_binary"],
        "model_path": settings["model_path"],
        "local_plan_model": settings["local_plan_model"],
        "llama_port": settings["llama_port"],
        "llama_ctx": settings["llama_ctx"],
        "llama_gpu_layers": settings["llama_gpu_layers"],
        "llama_threads": settings["llama_threads"],
        "llama_extra_args": settings["llama_extra_args"],
        "local_system_prompt": settings["local_system_prompt"],
        "local_temperature": settings["local_temperature"],
        "local_max_tokens": settings["local_max_tokens"],
        "api_base_url": settings["api_base_url"],
        "api_model": settings["api_model"],
        "api_plan_model": settings["api_plan_model"],
        "api_key": raw.get("api_key", ""),
        "api_system_prompt": settings["api_system_prompt"],
        "api_temperature": settings["api_temperature"],
        "api_max_tokens": settings["api_max_tokens"],
        "local_max_steps": settings["local_max_steps"],
        "tool_approval_mode": settings["tool_approval_mode"],
        "plugin_config": deps.registry.config_map(raw_settings()),
        "plugin_states": {
            descriptor["id"]: deps.registry.is_enabled(descriptor["id"], raw)
            for descriptor in deps.registry.descriptors
        },
    }


def state_payload() -> dict[str, Any]:
    settings = public_settings()
    return {
        "version": config.VERSION,
        "files": queue_payload(),
        "runner": deps.manager.snapshot(),
        "settings": settings,
        "detected": config.detect_clis(),
        "llama": deps.manager.llama.status(),
        "sandbox": {
            "available": sandbox.bwrap_available(),
            "container": sandbox.in_container(),
        },
        "gpu": llama_installer.detect_gpu(),
        "installer": _installer_snapshot(),
        "model_download": deps.model_downloads.status(),
        "plugins": _plugin_descriptors(),
        "paths": {
            "base": str(config.BASE_DIR),
            "data": str(config.DATA_DIR),
            "backups": str(config.BACKUPS_DIR),
        },
    }


def error(message: str, status: int = 400):
    return jsonify({"error": message}), status


def safe_error(exc: Exception, status: int = 500, message: str = "An error occurred."):
    """Return a generic error message to the client while logging the full exception."""
    logging.error("Exception: %s", exc)
    logging.error("Traceback: %s", traceback.format_exc())
    return error(message, status)


def run_conflict():
    """Return a 409 response while a run is active, else ``None``.

    Privileged mutations and helper launches (settings saves, plugin
    reload/enable/config/actions, the llama.cpp server, installs, model
    downloads, and OpenCode model refreshes) are paused during a run so the
    agents cannot be steered mid-flight.  Status, the stream, approvals, and
    stop keep working — the operator must still be able to supervise and
    abort an in-flight run.
    """
    if deps.manager.is_running:
        return error(
            "A run is in progress. Privileged changes and helper launches are "
            "paused until it finishes; status, stream, approvals, and stop "
            "still work.",
            409,
        )
    return None


def _plugin_descriptors() -> list[dict[str, Any]]:
    settings = raw_settings()
    descriptors = deps.registry.descriptors_for(settings)
    for descriptor in descriptors:
        plugin_config = deps.registry.config_for(descriptor["id"], settings)
        for field in descriptor.get("config_schema", []):
            if is_secret_field(field):
                key = str(field.get("key") or "")
                if key and plugin_config.get(key):
                    plugin_config[key] = ""
                    plugin_config[key + "__set"] = True
        descriptor["config"] = plugin_config
        if descriptor.get("kind") == "service":
            service = deps.registry.service(descriptor["id"])
            if service is not None:
                try:
                    descriptor["status"] = service.status(plugin_config)
                except Exception:  # noqa: BLE001 - status is diagnostics only
                    descriptor["status"] = None
        elif descriptor.get("kind") == "tool_source":
            # Purely local diagnostics: never start an MCP server just to
            # render the Plugins page.
            if str(plugin_config.get("command") or "").strip():
                transport = "stdio"
            elif str(plugin_config.get("url") or "").strip():
                transport = "HTTP · " + str(plugin_config.get("url"))
            else:
                transport = ""
            descriptor["status"] = {
                "configured": bool(transport),
                "transport": transport,
            }
    return descriptors
