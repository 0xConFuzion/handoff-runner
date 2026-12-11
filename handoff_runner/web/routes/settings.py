"""Reading and saving application settings."""
from __future__ import annotations

import logging
import traceback
from pathlib import Path

from flask import Blueprint, jsonify, request

from handoff_runner import backup, binary_policy, config, model_profiles, sandbox
from handoff_runner.engines import openai_api
from handoff_runner.web import deps, helpers
from handoff_runner.web.settings_schema import (
    ALLOWED_SETTINGS,
    BOOLEAN_SETTINGS,
    NUMERIC_SETTINGS,
)

bp = Blueprint("settings", __name__)


@bp.get("/api/settings")
def api_settings_get():
    return jsonify(
        {
            "settings": helpers.public_settings(),
            "detected": config.detect_clis(),
            "llama": deps.manager.llama.status(),
            "sandbox": {"available": sandbox.bwrap_available()},
        }
    )


@bp.get("/api/model-profiles")
def api_model_profiles():
    try:
        return jsonify(model_profiles.load())
    except Exception as exc:  # noqa: BLE001
        # Log the full exception for debugging
        logging.error("Failed to load model profiles: %s", exc)
        logging.error("Traceback: %s", traceback.format_exc())
        # Return a generic error message to the client
        return jsonify({
            "error": "Could not load model profiles.",
            "profiles": {},
            "active": ""
        }), 500


def _validate_helper_binary(key: str, value: str, current: dict[str, str]) -> Path | None:
    """Resolve a helper binary setting and enforce the trusted-binary policy.

    Returns the canonical path when the value resolves, or ``None`` when it
    resolves to nothing (kept as typed so the usual "not found" error fires
    later).  Raises :class:`binary_policy.UntrustedBinaryError` when the file
    lives under a folder the app controls (workdir, handoffs, data, backups,
    models, app root).
    """
    roots = binary_policy.app_untrusted_roots(
        workdir=str(current.get("workdir") or ""),
        handoff_dir=str(current.get("handoff_dir") or ""),
    )
    # The managed llama.cpp installer writes into the app data folder by
    # design, so that one subfolder is an explicit exception. OpenCode (and
    # any other helper) stays fully untrusted under the data root.
    allowed = (binary_policy.managed_llama_root(),) if key == "llama_binary" else ()
    return binary_policy.resolve_configured(
        value, roots, label=f"{key} binary", allowed_roots=allowed
    )


@bp.post("/api/settings")
def api_settings_save():
    conflict = helpers.run_conflict()
    if conflict:
        return conflict
    try:
        data = request.get_json(silent=False)
    except Exception:  # noqa: BLE001
        return helpers.error("Expected a JSON object.")
    if data is None:
        raw = request.get_data(cache=True, as_text=True)
        if raw.strip() == "":
            data = {}
        else:
            return helpers.error("Expected a JSON object.")
    if not isinstance(data, dict):
        return helpers.error("Expected a settings object.")

    current = helpers.raw_settings()
    updated: dict[str, str] = {}
    allowed = set(ALLOWED_SETTINGS) | deps.registry.config_keys()
    secret_keys = deps.registry.secret_keys()
    for key, value in data.items():
        if key not in allowed:
            continue
        if key in secret_keys and isinstance(value, str) and not value.strip() and current.get(key):
            continue
        if key == "api_key" and isinstance(value, str) and not value.strip() and current.get("api_key"):
            # An empty field in the UI means "keep the stored key".
            continue
        if key in BOOLEAN_SETTINGS:
            updated[key] = "1" if bool(value) else "0"
            continue
        if key in NUMERIC_SETTINGS:
            low, high = NUMERIC_SETTINGS[key]
            try:
                number = float(value)
            except (TypeError, ValueError):
                return helpers.error(f"{key} must be a number.")
            if not low <= number <= high:
                return helpers.error(f"{key} must be between {low} and {high}.")
            updated[key] = str(int(number)) if number.is_integer() else str(number)
            continue
        if not isinstance(value, str):
            return helpers.error(f"{key} must be text.")
        if len(value) > 20000:
            return helpers.error(f"{key} is too long.")
        updated[key] = value.strip()

    if "engine" in updated and not deps.registry.provider(updated["engine"]):
        return helpers.error("Unknown engine.")

    if "tool_approval_mode" in updated and updated["tool_approval_mode"] not in {
        "auto_safe",
        "always",
        "never",
    }:
        return helpers.error(
            "tool_approval_mode must be one of: auto_safe, always, never."
        )

    if "live_output_detail" in updated and updated["live_output_detail"] not in {
        "quiet",
        "normal",
        "verbose",
    }:
        return helpers.error(
            "live_output_detail must be one of: quiet, normal, verbose."
        )

    if "handoff_dir" in updated:
        try:
            updated["handoff_dir"] = str(helpers.resolve_dir(updated["handoff_dir"]))
        except OSError as exc:
            return helpers.safe_error(exc, message="Could not use that handoff folder.")
        if Path(updated["handoff_dir"]) == Path(Path(updated["handoff_dir"]).anchor):
            return helpers.error("The filesystem root cannot be used as a handoff folder.")
    if "models_dir" in updated:
        try:
            updated["models_dir"] = str(helpers.resolve_dir(updated["models_dir"]))
        except OSError as exc:
            return helpers.safe_error(exc, message="Could not use that models folder.")
        if Path(updated["models_dir"]) == Path(Path(updated["models_dir"]).anchor):
            return helpers.error("The filesystem root cannot be used as a models folder.")
    if "workdir" in updated:
        workdir = Path(updated["workdir"]).expanduser()
        if not workdir.is_absolute():
            workdir = config.BASE_DIR / workdir
        workdir = workdir.resolve()
        if not workdir.is_dir():
            return helpers.error(f"Working directory does not exist: {workdir}")
        if workdir == Path(workdir.anchor):
            return helpers.error("The filesystem root cannot be used as a working directory.")
        updated["workdir"] = str(workdir)

    # Helper binaries are executed by this privileged process, so a value
    # that resolves into an agent-writable or app-controlled folder is
    # refused outright (the sandbox-to-control-API escape).
    for key in ("opencode_binary", "llama_binary"):
        if key not in updated or not updated[key]:
            continue
        try:
            resolved = _validate_helper_binary(key, updated[key], current)
        except binary_policy.UntrustedBinaryError as exc:
            logging.error("Untrusted binary error: %s", exc)
            logging.error("Traceback: %s", traceback.format_exc())
            return helpers.error("Could not validate helper binary.")
        if resolved is None:
            continue  # stays as typed; runtime fails with "not found"
        if key == "llama_binary" and not resolved.is_file():
            return helpers.error(f"llama-server not found at: {resolved}")
        updated[key] = str(resolved)
    if "model_path" in updated and updated["model_path"]:
        model = Path(updated["model_path"]).expanduser()
        if not model.is_file():
            return helpers.error(f"Model file not found: {model}")
        updated["model_path"] = str(model.resolve())
    if "llama_extra_args" in updated and updated["llama_extra_args"]:
        import shlex as _shlex
        from handoff_runner.engines.llamacpp import validate_extra_args
        try:
            tokens = _shlex.split(updated["llama_extra_args"])
        except ValueError as exc:
            return helpers.safe_error(exc, message="Could not parse extra llama.cpp arguments.")
        blocked = validate_extra_args(tokens)
        if blocked:
            return helpers.error(
                "These extra arguments are not allowed: " + ", ".join(blocked)
            )

    if "opencode_model" in updated:
        model = updated["opencode_model"]
        if model and "/" not in model:
            return helpers.error("OpenCode models use the form provider/model.")
    if "api_base_url" in updated and updated["api_base_url"]:
        try:
            updated["api_base_url"] = openai_api.normalize_base_url(updated["api_base_url"])
        except openai_api.LlamaError as exc:
            return helpers.safe_error(exc, message="Could not normalize API base URL.")

    retention_mode = updated.get(
        "backup_retention_mode", current.get("backup_retention_mode") or "keep_all"
    )
    if retention_mode not in {"keep_all", "keep_last", "keep_days"}:
        return helpers.error("Unknown backup retention mode.")
    if retention_mode == "keep_last":
        try:
            max_backups = int(updated.get("max_backups", current.get("max_backups") or 0))
        except (TypeError, ValueError):
            max_backups = 0
        if max_backups < 1:
            return helpers.error("Keep last N runs requires max_backups of at least 1.")
    if retention_mode == "keep_days":
        try:
            max_days = int(
                updated.get(
                    "backup_retention_days",
                    current.get("backup_retention_days") or 0,
                )
            )
        except (TypeError, ValueError):
            max_days = 0
        if max_days < 1:
            return helpers.error(
                "Keep snapshots for N days requires backup_retention_days of at least 1."
            )

    llama_changed = any(
        key in updated
        for key in ("llama_binary", "model_path", "llama_port", "llama_ctx")
    ) and any(
        updated.get(key, current.get(key)) != current.get(key)
        for key in ("llama_binary", "model_path", "llama_port", "llama_ctx")
    )
    if llama_changed:
        deps.manager.llama.stop()

    deps.store.set_settings(updated)
    if any(key.startswith("perf_") for key in updated):
        deps.apply_performance_state()
    if "handoff_dir" in updated or "workdir" in updated:
        deps.store.sync_queue(helpers.resolve_dir(helpers.raw_settings()["handoff_dir"]))
    if not deps.manager.is_running:
        try:
            backup.prune_backups_from_settings(
                config.BACKUPS_DIR, helpers.raw_settings()
            )
        except Exception:  # noqa: BLE001 - retention must not fail a save
            pass

    return jsonify(
        {
            "settings": helpers.public_settings(),
            "files": helpers.queue_payload(),
            "detected": config.detect_clis(),
            "llama": deps.manager.llama.status(),
            "sandbox": {"available": sandbox.bwrap_available()},
        }
    )
