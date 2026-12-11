"""Model source browsing and download routes.

Model sources are plugins: the core knows nothing about any particular
service. Every route degrades gracefully when a source is missing, disabled,
or unhealthy instead of taking the app down.
"""
from __future__ import annotations

import logging
import traceback
from flask import Blueprint, jsonify, request

from handoff_runner import config
from handoff_runner.plugin_api import ModelSourceError
from handoff_runner.web import deps, helpers

bp = Blueprint("model_sources", __name__)


def _descriptor(source_id: str) -> dict | None:
    return next(
        (item for item in deps.registry.descriptors if item["id"] == source_id), None
    )


def _resolve(source_id: str, *, require_enabled: bool = True):
    """Return ``(source, None)`` or ``(None, error_response)``."""
    source = deps.registry.model_source(source_id)
    if source is None:
        return None, helpers.error("Model source not found.", 404)
    if require_enabled and not deps.registry.is_enabled(source_id, helpers.raw_settings()):
        return None, helpers.error("This model source is disabled.", 409)
    return source, None


def _source_config(source_id: str) -> dict:
    return deps.registry.config_for(source_id, helpers.raw_settings())


@bp.get("/api/model-sources")
def api_model_sources():
    settings = helpers.raw_settings()
    sources = []
    for source_id, source in deps.registry.model_sources.items():
        if not deps.registry.is_enabled(source_id, settings):
            continue
        descriptor = _descriptor(source_id) or {}
        sources.append(
            {
                "id": source_id,
                "name": str(getattr(source, "name", source_id)),
                "description": str(getattr(source, "description", "")),
                "storage_subdir": str(getattr(source, "storage_subdir", "")),
                "config_schema": descriptor.get("config_schema", []),
            }
        )
    return jsonify({"sources": sources, "download": deps.model_downloads.status()})


@bp.get("/api/model-sources/<source_id>/search")
def api_model_source_search(source_id: str):
    source, error = _resolve(source_id)
    if error is not None:
        return error
    try:
        data = source.search(
            query=request.args.get("q", ""),
            sort=request.args.get("sort", "downloads"),
            skip=int(request.args.get("skip", "0") or 0),
            limit=int(request.args.get("limit", "30") or 30),
            config=_source_config(source_id),
        )
    except ModelSourceError as exc:
        return helpers.error(str(exc), 502)
    except (TypeError, ValueError):
        return helpers.error("Invalid search parameters.")
    return jsonify(data)


@bp.get("/api/model-sources/<source_id>/models/<path:repo_id>")
def api_model_source_detail(source_id: str, repo_id: str):
    source, error = _resolve(source_id)
    if error is not None:
        return error
    try:
        return jsonify(source.model_detail(repo_id, _source_config(source_id)))
    except ModelSourceError as exc:
        return helpers.error(str(exc), 502)


@bp.post("/api/model-sources/<source_id>/download")
def api_model_source_download(source_id: str):
    conflict = helpers.run_conflict()
    if conflict:
        return conflict
    source, error = _resolve(source_id)
    if error is not None:
        return error
    data = request.get_json(silent=True) or {}
    repo_id = str(data.get("repo_id") or "").strip()
    filename = str(data.get("filename") or "").strip()
    if not repo_id or not filename:
        return helpers.error("Choose a model file to download.")
    models_dir = helpers.resolve_dir(
        helpers.raw_settings().get("models_dir") or str(config.MODELS_DIR)
    )
    try:
        status = deps.model_downloads.start(
            source, repo_id, filename, models_dir, _source_config(source_id)
        )
    except ModelSourceError as exc:
        logging.error("Model source error: %s", exc)
        logging.error("Traceback: %s", traceback.format_exc())
        return helpers.error("Could not start model download.")
    return jsonify(status), 202


@bp.get("/api/model-sources/<source_id>/download/status")
def api_model_source_download_status(source_id: str):
    # Reachable while disabled: an in-flight download can still be inspected.
    _source, error = _resolve(source_id, require_enabled=False)
    if error is not None:
        return error
    return jsonify(deps.model_downloads.status())


@bp.post("/api/model-sources/<source_id>/download/cancel")
def api_model_source_download_cancel(source_id: str):
    conflict = helpers.run_conflict()
    if conflict:
        return conflict
    _source, error = _resolve(source_id, require_enabled=False)
    if error is not None:
        return error
    try:
        return jsonify(deps.model_downloads.cancel()), 202
    except ModelSourceError as exc:
        return helpers.error(str(exc), 409)
