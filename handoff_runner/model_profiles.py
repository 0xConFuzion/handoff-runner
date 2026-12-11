"""Per-machine model profiles loaded from a gitignored JSON file.

A profile is a named set of engine and model settings (paths, context, GPU
layers, extra args, plan models). The file lives under ``data/`` by default,
which is ignored by git, so a checkout can be shared between machines without
leaking anyone's local model paths.

The file may name an ``active`` profile. When its content changes, the app
copies that profile's settings into the settings table on the next start; UI
edits then last until the file changes again.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from handoff_runner import config
from handoff_runner.web.settings_schema import NUMERIC_SETTINGS

logger = logging.getLogger(__name__)

# Engine and model settings a profile may define. Workspace, safety, and
# secret settings are deliberately excluded.
PROFILE_KEYS = frozenset(
    {
        "engine",
        "cli_model",
        "cli_plan_model",
        "opencode_binary",
        "opencode_model",
        "opencode_plan_model",
        "opencode_agent",
        "opencode_plan_agent",
        "llama_binary",
        "model_path",
        "local_plan_model",
        "models_dir",
        "llama_port",
        "llama_ctx",
        "llama_gpu_layers",
        "llama_threads",
        "llama_extra_args",
        "local_system_prompt",
        "local_temperature",
        "local_max_tokens",
        "api_base_url",
        "api_model",
        "api_plan_model",
        "api_system_prompt",
        "api_temperature",
        "api_max_tokens",
    }
)

APPLIED_MARKER = "model_profile_applied"


def path() -> Path:
    """Where the profile file lives, resolved against the current data dir."""
    override = os.environ.get("HANDOFF_MODEL_PROFILES")
    if override:
        return Path(override).expanduser()
    return Path(config.DATA_DIR) / "model-profiles.json"


def _digest(target: Path) -> str:
    try:
        return hashlib.sha256(target.read_bytes()).hexdigest()[:16]
    except OSError:
        return ""


def _text_value(name: str, key: str, value: Any, errors: list[str]) -> str | None:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        errors.append(f"{name}.{key}: expected text or a number")
        return None
    if key in NUMERIC_SETTINGS:
        low, high = NUMERIC_SETTINGS[key]
        try:
            number = float(text)
        except (TypeError, ValueError):
            errors.append(f"{name}.{key}: expected a number")
            return None
        if not low <= number <= high:
            errors.append(f"{name}.{key}: must be between {low} and {high}")
            return None
    return text


def _clean_settings(name: str, raw: dict, errors: list[str]) -> dict[str, str]:
    settings: dict[str, str] = {}
    for key, value in raw.items():
        if key not in PROFILE_KEYS:
            errors.append(f"{name}.{key}: unknown setting ignored")
            continue
        if value is None:
            continue
        text = _text_value(name, key, value, errors)
        if text is not None:
            settings[str(key)] = text
    return settings


def load(target: Path | None = None) -> dict[str, Any]:
    """Read the profile file, tolerating missing files and bad entries."""
    target = Path(target) if target is not None else path()
    result: dict[str, Any] = {
        "path": str(target),
        "active": "",
        "profiles": {},
        "errors": [],
    }
    try:
        raw = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return result
    except OSError:
        # Keep filesystem details (paths, errno text) out of the API response.
        logger.exception("could not read the model profile file")
        result["errors"].append("could not read the profile file")
        return result
    try:
        data = json.loads(raw)
    except ValueError:
        logger.exception("invalid JSON in the model profile file")
        result["errors"].append("invalid JSON")
        return result
    if not isinstance(data, dict):
        result["errors"].append("the profile file must contain a JSON object")
        return result

    active = data.get("active")
    if isinstance(active, str) and active.strip():
        result["active"] = active.strip()

    profiles = data.get("profiles")
    if profiles is None:
        profiles = {}
    if not isinstance(profiles, dict):
        result["errors"].append("`profiles` must be an object")
        return result

    for name, entry in profiles.items():
        label_name = str(name)
        if not re.fullmatch(r"[\w .@+-]{1,64}", label_name):
            result["errors"].append(f"{label_name}: invalid profile name")
            continue
        if not isinstance(entry, dict):
            result["errors"].append(f"{label_name}: profile must be an object")
            continue
        raw_settings = entry.get("settings")
        if raw_settings is None:
            raw_settings = {
                key: value
                for key, value in entry.items()
                if key not in {"label", "engine"}
            }
        if not isinstance(raw_settings, dict):
            result["errors"].append(f"{label_name}: `settings` must be an object")
            continue
        settings = _clean_settings(label_name, raw_settings, result["errors"])
        engine = entry.get("engine") or settings.pop("engine", "")
        engine = str(engine or "").strip()
        label = str(entry.get("label") or label_name).strip() or label_name
        result["profiles"][label_name] = {
            "label": label,
            "engine": engine,
            "settings": settings,
        }

    if result["active"] and result["active"] not in result["profiles"]:
        result["errors"].append(
            f"active profile `{result['active']}` is not defined"
        )
        result["active"] = ""

    return result


def _write(profiles: dict[str, Any], active: str) -> str | None:
    """Write the profile file, returning an error message on failure."""
    try:
        target = path()
        target.parent.mkdir(parents=True, exist_ok=True)
        save_data = {"active": active, "profiles": profiles}
        target.write_text(
            json.dumps(save_data, indent=2) + "\n", encoding="utf-8"
        )
    except OSError:
        logger.exception("could not write the model profile file")
        return "Failed to write profile file"
    return None


def save(name: str, data: dict[str, Any]) -> list[str]:
    """Create or update a profile, returning validation warnings and errors."""
    if not isinstance(name, str) or not name.strip():
        return ["Profile name must be non-empty"]
    name = name.strip()
    if not re.fullmatch(r"[\w .@+-]{1,64}", name):
        return ["Invalid profile name"]
    if not isinstance(data, dict):
        return ["Profile data must be an object"]

    raw_settings = data.get("settings", {})
    if not isinstance(raw_settings, dict):
        return ["Settings must be an object"]

    errors: list[str] = []
    settings = _clean_settings(name, raw_settings, errors)
    engine = data.get("engine") or settings.pop("engine", "")
    if engine and not isinstance(engine, str):
        errors.append("Engine must be text")
        engine = ""
    label = str(data.get("label") or name).strip() or name

    current = load()
    profiles = dict(current["profiles"])
    profiles[name] = {
        "label": label,
        "engine": str(engine or "").strip(),
        "settings": settings,
    }
    failure = _write(profiles, current["active"])
    if failure:
        errors.append(failure)
    return errors


def delete(name: str) -> bool:
    """Delete a profile, returning whether it existed."""
    if not isinstance(name, str) or not name.strip():
        return False
    name = name.strip()

    current = load()
    profiles = dict(current["profiles"])
    if name not in profiles:
        return False

    del profiles[name]
    active = current["active"] if current["active"] != name else ""
    return _write(profiles, active) is None


def applied_signature(data: dict[str, Any]) -> str:
    """Identify the active profile and the file content that produced it."""
    name = str(data.get("active") or "")
    if not name:
        return ""
    return f"{name}:{_digest(Path(str(data.get('path') or '')))}"


def apply_active_profile(store: Any, registry: Any | None = None) -> str | None:
    """Copy the active profile into settings once per file version.

    Returns the applied profile name, or ``None`` when the file has no active
    profile, the profile is unknown, or it was already applied.
    """
    data = load()
    name = str(data.get("active") or "")
    if not name:
        return None
    profile = data["profiles"].get(name)
    if not profile:
        return None
    engine = str(profile.get("engine") or "")
    if engine and registry is not None and registry.provider(engine) is None:
        return None
    signature = applied_signature(data)
    if str(store.get_settings().get(APPLIED_MARKER) or "") == signature:
        return None
    values = dict(profile.get("settings") or {})
    if engine:
        values["engine"] = engine
    values[APPLIED_MARKER] = signature
    store.set_settings(values)
    return name
