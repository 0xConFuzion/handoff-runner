"""Task importer preview, add, and URL fetch routes."""
from __future__ import annotations

from typing import Any

from flask import Blueprint, current_app, jsonify, request
from werkzeug.exceptions import RequestEntityTooLarge

from handoff_runner import task_import
from handoff_runner.web import deps, helpers
from handoff_runner.web.constants import MAX_REQUEST_BYTES

bp = Blueprint("importers", __name__)


def _enabled_importer(plugin_id: str):
    descriptor = next(
        (
            item
            for item in deps.registry.descriptors
            if item.get("id") == plugin_id and item.get("kind") == "importer"
        ),
        None,
    )
    if descriptor is None or not descriptor.get("healthy"):
        return None, helpers.error("Importer plugin not found.", 404)
    importer = deps.registry.importer(plugin_id)
    if importer is None:
        return None, helpers.error("Importer plugin not found.", 404)
    if not deps.registry.is_enabled(plugin_id, helpers.raw_settings()):
        return None, helpers.error("Importer plugin is disabled.", 403)
    return importer, None


def _importer_config(plugin_id: str) -> dict[str, Any]:
    return deps.registry.config_for(plugin_id, helpers.raw_settings())


def _importer_json() -> dict[str, Any]:
    if (
        request.content_length is not None
        and request.content_length > MAX_REQUEST_BYTES
    ):
        raise task_import.TaskImportTooLarge("Request body is too large.")
    try:
        data = request.get_json(silent=True) or {}
    except RequestEntityTooLarge as exc:
        raise task_import.TaskImportTooLarge("Request body is too large.") from exc
    if not isinstance(data, dict):
        raise task_import.TaskImportError("Expected a JSON object.")
    return data


def _optional_bool(data: dict[str, Any], key: str, default: bool) -> bool:
    value = data.get(key)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise task_import.TaskImportError(f"{key} must be true or false.")
    return value


@bp.post("/api/importers/<plugin_id>/preview")
def api_importer_preview(plugin_id: str):
    importer, problem = _enabled_importer(plugin_id)
    if problem:
        return problem
    try:
        data = _importer_json()
        mode = task_import.validate_mode(data.get("mode"))
        source = task_import.source_from_payload(data)
        result = task_import.preview(
            importer,
            _importer_config(plugin_id),
            source,
            mode=mode,
        )
    except task_import.TaskImportError as exc:
        return helpers.error(str(exc), exc.status)
    except Exception:  # noqa: BLE001 - return JSON instead of Flask's HTML 500
        current_app.logger.exception("Importer preview failed")
        return helpers.error("The import preview failed. Check the server log.", 500)
    return jsonify(result)


@bp.post("/api/importers/<plugin_id>/add")
def api_importer_add(plugin_id: str):
    importer, problem = _enabled_importer(plugin_id)
    if problem:
        return problem
    try:
        data = _importer_json()
        config = _importer_config(plugin_id)
        include_completed = _optional_bool(
            data,
            "include_completed",
            task_import.truthy(config.get("include_completed")),
        )
        enabled = _optional_bool(
            data,
            "enabled",
            not task_import.truthy(config.get("add_disabled")),
        )
        github_readonly = _optional_bool(data, "github_readonly", False)
        mode = task_import.validate_mode(data.get("mode"))
        source_hash = data.get("source_hash")
        preview_hash = data.get("preview_hash")
        if source_hash is not None and not isinstance(source_hash, str):
            raise task_import.TaskImportError("source_hash must be text.")
        if preview_hash is not None and not isinstance(preview_hash, str):
            raise task_import.TaskImportError("preview_hash must be text.")
        source = task_import.source_from_payload(data)
        added = task_import.add(
            importer,
            config,
            deps.store,
            helpers.resolve_dir(helpers.raw_settings()["handoff_dir"]),
            source,
            indexes=data.get("indexes") or [],
            source_hash=source_hash or "",
            preview_hash=preview_hash or "",
            mode=mode,
            enabled=enabled,
            include_completed=include_completed,
            github_readonly=github_readonly,
        )
    except task_import.TaskImportError as exc:
        return helpers.error(str(exc), exc.status)
    except Exception:  # noqa: BLE001 - return JSON instead of Flask's HTML 500
        current_app.logger.exception("Importer add failed")
        return helpers.error("The import failed. Check the server log.", 500)
    try:
        files = helpers.queue_payload()
    except Exception:  # noqa: BLE001 - files are committed; do not imply they are not
        current_app.logger.exception("Queue refresh after import failed")
        return jsonify(
            {
                "added": added,
                "files": None,
                "warning": "Tasks were added, but the queue could not be refreshed.",
            }
        )
    return jsonify({"added": added, "files": files})


@bp.post("/api/importers/<plugin_id>/add-substeps")
def api_importer_add_substeps(plugin_id: str):
    importer, problem = _enabled_importer(plugin_id)
    if problem:
        return problem
    try:
        data = _importer_json()
        config = _importer_config(plugin_id)
        include_completed = _optional_bool(
            data,
            "include_completed",
            task_import.truthy(config.get("include_completed")),
        )
        github_readonly = _optional_bool(data, "github_readonly", False)
        mode = task_import.validate_mode(data.get("mode"))
        source_hash = data.get("source_hash")
        preview_hash = data.get("preview_hash")
        if source_hash is not None and not isinstance(source_hash, str):
            raise task_import.TaskImportError("source_hash must be text.")
        if preview_hash is not None and not isinstance(preview_hash, str):
            raise task_import.TaskImportError("preview_hash must be text.")
        source = task_import.source_from_payload(data)
        added = task_import.add_substeps(
            importer,
            config,
            deps.store,
            helpers.resolve_dir(helpers.raw_settings()["handoff_dir"]),
            source,
            indexes=data.get("indexes") or [],
            source_hash=source_hash or "",
            preview_hash=preview_hash or "",
            mode=mode,
            include_completed=include_completed,
            github_readonly=github_readonly,
        )
    except task_import.TaskImportError as exc:
        return helpers.error(str(exc), exc.status)
    except Exception:  # noqa: BLE001 - return JSON instead of Flask's HTML 500
        current_app.logger.exception("Importer add-substeps failed")
        return helpers.error(
            "The combined import failed. Check the server log.", 500
        )
    try:
        files = helpers.queue_payload()
    except Exception:  # noqa: BLE001 - files are committed; do not imply they are not
        current_app.logger.exception("Queue refresh after import failed")
        return jsonify(
            {
                "added": [added],
                "files": None,
                "warning": "The handoff was added, but the queue could not be refreshed.",
            }
        )
    return jsonify({"added": [added], "files": files})


@bp.post("/api/importers/<plugin_id>/fetch")
def api_importer_fetch(plugin_id: str):
    importer, problem = _enabled_importer(plugin_id)
    if problem:
        return problem
    try:
        data = _importer_json()
        config = _importer_config(plugin_id)
        url = data.get("url")
        if not isinstance(url, str):
            raise task_import.TaskImportError("URL must be text.")
        source = task_import.fetch_url(
            url,
            allow_private=task_import.truthy(config.get("allow_private_urls")),
        )
    except task_import.TaskImportError as exc:
        return helpers.error(str(exc), exc.status)
    except Exception:  # noqa: BLE001 - return JSON instead of Flask's HTML 500
        current_app.logger.exception("Importer URL fetch failed")
        return helpers.error("The URL could not be loaded. Check the server log.", 500)
    return jsonify(
        {
            "content": source.text,
            "source_name": source.name,
            "hash": source.hash,
            "bytes": source.bytes,
        }
    )
