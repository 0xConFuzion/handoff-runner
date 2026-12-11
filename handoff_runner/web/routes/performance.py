"""Performance history API (live summary, series, runs, models, export)."""
from __future__ import annotations

import json

from flask import Blueprint, Response, jsonify, request

from handoff_runner.performance.collector import perf_enabled
from handoff_runner.web import deps, helpers

bp = Blueprint("performance", __name__)

_OFF_MESSAGE = "Performance tracking is off."


def _state():
    """Return ``(enabled, collector)`` without creating anything."""
    enabled = perf_enabled(helpers.raw_settings())
    return enabled, (deps.performance if enabled else None)


def _unavailable(enabled: bool, payload: dict):
    if not enabled:
        return jsonify({"enabled": False, **payload})
    return jsonify(
        {
            "enabled": True,
            "running": False,
            "error": "The sampler is not running. Save the performance setting again to restart it.",
            **payload,
        }
    )


@bp.get("/api/performance/summary")
def api_performance_summary():
    enabled, collector = _state()
    if collector is None:
        return _unavailable(enabled, {})
    return jsonify({"enabled": True, **collector.summary()})


@bp.get("/api/performance/series")
def api_performance_series():
    enabled, collector = _state()
    if collector is None:
        return _unavailable(enabled, {"series": None})
    seconds = _int_arg("seconds", 900, 60, 7 * 86400)
    points = _int_arg("points", 60, 3, 240)
    return jsonify({"enabled": True, "series": collector.perf.series(seconds, points)})


@bp.get("/api/performance/history")
def api_performance_history():
    enabled, collector = _state()
    if collector is None:
        return _unavailable(enabled, {"runs": []})
    days = _int_arg("days", 14, 1, 3650)
    limit = _int_arg("limit", 50, 1, 500)
    return jsonify({"enabled": True, "runs": collector.history(days, limit)})


@bp.get("/api/performance/models")
def api_performance_models():
    enabled, collector = _state()
    if collector is None:
        return _unavailable(enabled, {"models": []})
    days = _int_arg("days", 30, 1, 3650)
    return jsonify({"enabled": True, "models": collector.models(days)})


@bp.post("/api/performance/reset")
def api_performance_reset():
    enabled, collector = _state()
    if collector is None:
        return helpers.error(_OFF_MESSAGE, 409)
    collector.reset()
    return jsonify({"ok": True, "summary": collector.summary()})


@bp.get("/api/performance/export")
def api_performance_export():
    enabled, collector = _state()
    if collector is None:
        return helpers.error(_OFF_MESSAGE, 409)
    body = json.dumps(collector.export(), indent=2, sort_keys=True, default=str)
    return Response(
        body,
        mimetype="application/json",
        headers={
            "Content-Disposition": 'attachment; filename="handoff-performance.json"'
        },
    )


def _int_arg(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(request.args.get(name, default))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, value))
