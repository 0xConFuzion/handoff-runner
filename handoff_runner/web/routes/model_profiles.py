"""Model profile CRUD routes."""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from handoff_runner import model_profiles
from handoff_runner.web import helpers

bp = Blueprint("model_profiles", __name__)


@bp.get("/api/model-profiles")
def api_model_profiles():
    return jsonify(model_profiles.load())


@bp.post("/api/model-profiles")
def api_model_profiles_save():
    data = request.get_json(silent=True) or {}
    name = data.get("name") if isinstance(data, dict) else None
    if not isinstance(name, str) or not name.strip():
        return helpers.error("Profile name is required and must be non-empty.")
    settings = data.get("profile")
    if not isinstance(settings, dict):
        return helpers.error("Profile data must be an object.")

    errors = model_profiles.save(name.strip(), settings)
    result = model_profiles.load()
    if errors:
        result["errors"] = errors
    return jsonify(result)


@bp.delete("/api/model-profiles/<name>")
def api_model_profiles_delete(name: str):
    if not model_profiles.delete(name):
        return helpers.error("Profile not found.", 404)
    return jsonify(model_profiles.load())
