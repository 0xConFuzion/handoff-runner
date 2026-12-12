"""Plugin listing, reload, enable, config, and action routes."""
from __future__ import annotations

import logging
import traceback
from flask import Blueprint, jsonify, request

from handoff_runner.web import deps, helpers

bp = Blueprint("plugins", __name__)


@bp.get("/api/plugins")
def api_plugins():
    return jsonify({"plugins": helpers._plugin_descriptors(), "errors": deps.registry.errors})


@bp.post("/api/plugins/reload")
def api_plugins_reload():
    # Reloading imports plugin code into this privileged process.  It is an
    # administrator operation (session required) and is paused while a run is
    # active so the running agents cannot be steered by a fresh import.
    conflict = helpers.run_conflict()
    if conflict:
        return conflict
    deps.reload_plugins()
    return jsonify({"plugins": helpers._plugin_descriptors(), "errors": deps.registry.errors})


@bp.post("/api/plugins/<plugin_id>/enable")
def api_plugin_enable(plugin_id: str):
    conflict = helpers.run_conflict()
    if conflict:
        return conflict
    descriptor = next(
        (item for item in deps.registry.descriptors if item["id"] == plugin_id), None
    )
    if descriptor is None:
        return helpers.error("Plugin not found.", 404)
    if descriptor.get("builtin"):
        return helpers.error("Built-in providers are always enabled.")
    enabled = bool((request.get_json(silent=True) or {}).get("enabled"))
    if plugin_id == "plan-then-code":
        deps.store.set_settings({"plan_then_code": "1" if enabled else "0"})
    else:
        deps.store.set_settings(
            {f"plugin.{plugin_id}.enabled": "1" if enabled else "0"}
        )
    deps.apply_service_state()
    return jsonify(
        {
            "plugins": helpers._plugin_descriptors(),
            "settings": helpers.public_settings(),
            "errors": deps.registry.errors,
        }
    )


@bp.post("/api/plugins/<plugin_id>/config")
def api_plugin_config(plugin_id: str):
    conflict = helpers.run_conflict()
    if conflict:
        return conflict
    descriptor = next(
        (item for item in deps.registry.descriptors if item["id"] == plugin_id), None
    )
    if descriptor is None:
        return helpers.error("Plugin not found.", 404)
    if descriptor.get("builtin"):
        return helpers.error("Built-in provider settings are edited in Settings.")
    
    # Check if the plugin is enabled
    settings = helpers.raw_settings()
    if not deps.registry.is_enabled(plugin_id, settings):
        return helpers.error("Plugin is disabled. Enable it first.", 400)
        
    body = request.get_json(silent=True) or {}
    updates: dict[str, str] = {}
    current = helpers.raw_settings()
    for field in descriptor.get("config_schema", []):
        key = str(field.get("key") or "")
        if not key or key not in body:
            continue
        value = body.get(key)
        setting_key = deps.registry.setting_key(plugin_id, key)
        if field.get("type") == "switch":
            updates[setting_key] = "1" if bool(value) else "0"
            continue
        if field.get("type") == "secret":
            if value is None or str(value) == "":
                continue
            updates[setting_key] = str(value).strip()
            continue
        if field.get("type") == "number":
            try:
                number = float(value)
            except (TypeError, ValueError):
                return helpers.error(f"{field.get('label') or key} must be a number.")
            updates[setting_key] = str(int(number)) if number.is_integer() else str(number)
            continue
        updates[setting_key] = str(value or "").strip()
    if descriptor.get("kind") == "service":
        service = deps.registry.service(plugin_id)
        if service is not None:
            prospective = dict(current)
            prospective.update(updates)
            try:
                service.validate(deps.registry.config_for(plugin_id, prospective))
            except ValueError as exc:
                logging.error("Plugin validation error: %s", exc)
                logging.error("Traceback: %s", traceback.format_exc())
                return helpers.error("Invalid plugin configuration.")
    deps.store.set_settings(updates)
    return jsonify(
        {
            "plugins": helpers._plugin_descriptors(),
            "settings": helpers.public_settings(),
            "errors": deps.registry.errors,
        }
    )


@bp.post("/api/plugins/<plugin_id>/action")
def api_plugin_action(plugin_id: str):
    conflict = helpers.run_conflict()
    if conflict:
        return conflict
    provider = deps.registry.provider(plugin_id)
    service = deps.registry.service(plugin_id) if provider is None else None
    if provider is None and service is None:
        return helpers.error("Plugin not found.", 404)
    action_id = str((request.get_json(silent=True) or {}).get("action") or "")
    try:
        if service is not None:
            options = deps.registry.config_for(plugin_id, helpers.raw_settings())
            result = service.action(action_id, options)
        else:
            result = provider.action(action_id, helpers.raw_settings())
    except Exception as exc:  # noqa: BLE001
        logging.error("Plugin action error: %s", exc)
        logging.error("Traceback: %s", traceback.format_exc())
        return helpers.error("Plugin action failed.")
    return jsonify({"result": result})
