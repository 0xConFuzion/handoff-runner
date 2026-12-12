"""Run history read and delete routes."""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from handoff_runner.llama_log_analysis import analyze_llama_logs
from handoff_runner.web import deps, helpers

bp = Blueprint("history", __name__)


def _llama_issues(run_id: int) -> list[dict]:
    """Best-effort issue scan over the run's stored llama.cpp output."""
    try:
        logs = deps.store.get_stream_logs(run_id, "llama")
        return analyze_llama_logs(logs)
    except Exception:  # noqa: BLE001 - analysis must never fail the request
        return []


@bp.get("/api/history")
def api_history():
    try:
        limit = min(max(int(request.args.get("limit", 100)), 1), 500)
    except ValueError:
        limit = 100
    return jsonify({"runs": deps.store.list_runs(limit)})


@bp.get("/api/history/<int:run_id>")
def api_history_detail(run_id: int):
    lazy = request.args.get("lazy") == "1"
    run = deps.store.get_run(run_id, include_logs=not lazy)
    if run is None:
        return helpers.error("Run not found.", 404)
    run["llama_issues"] = _llama_issues(run_id)
    return jsonify({"run": run})


@bp.get("/api/history/<int:run_id>/items/<int:item_id>/logs")
def api_history_item_logs(run_id: int, item_id: int):
    if deps.store.get_run_item(run_id, item_id) is None:
        return helpers.error("Item not found.", 404)
    return jsonify(
        {
            "run_id": run_id,
            "item_id": item_id,
            "logs": deps.store.get_item_logs(run_id, item_id),
        }
    )


@bp.delete("/api/history/<int:run_id>")
def api_history_delete(run_id: int):
    snapshot = deps.manager.snapshot()
    active = (
        snapshot.get("run")
        if snapshot.get("state") in {"running", "stopping"}
        else None
    )
    if active and active.get("id") == run_id:
        return helpers.error("Stop the current run before deleting it.", 409)
    if deps.store.delete_run(run_id):
        return jsonify({"ok": True})
    return helpers.error("Run not found.", 404)


@bp.delete("/api/history")
def api_history_clear():
    if deps.manager.is_running:
        return helpers.error("Stop the current run before clearing history.", 409)
    deps.store.clear_history()
    return jsonify({"ok": True})
