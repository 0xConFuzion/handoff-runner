"""Queue ordering and enable/disable routes."""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from handoff_runner.web import deps, helpers

bp = Blueprint("queue", __name__)


@bp.post("/api/queue/order")
def api_queue_order():
    data = request.get_json(silent=True) or {}
    order = data.get("order")
    if not isinstance(order, list) or not all(isinstance(name, str) for name in order):
        return helpers.error("Expected an ordered list of filenames.")
    deps.store.set_order(order)
    return jsonify({"files": helpers.queue_payload()})


@bp.post("/api/queue/toggle")
def api_queue_toggle():
    data = request.get_json(silent=True) or {}
    filename = str(data.get("filename") or "")
    if not filename:
        return helpers.error("Missing filename.")
    deps.store.set_enabled(filename, bool(data.get("enabled")))
    return jsonify({"files": helpers.queue_payload()})


@bp.post("/api/queue/rescan")
def api_queue_rescan():
    return jsonify({"files": helpers.queue_payload()})
