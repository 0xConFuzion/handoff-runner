"""Starting, stopping, and streaming runner runs."""
from __future__ import annotations

import json
import logging
import queue
import traceback
from pathlib import Path
from typing import Any

from flask import Blueprint, Response, jsonify, request, stream_with_context

from handoff_runner import sandbox
from handoff_runner.runner import (
    RunnerConflict,
    RunnerError,
    select_retry_items,
)
from handoff_runner.tasks import TaskError
from handoff_runner.web import deps, helpers

bp = Blueprint("runs", __name__)

# One run may not fan out beyond this many handoffs (queue rows, not sub-steps).
MAX_RUN_ITEMS = 500


@bp.post("/api/run/start")
def api_run_start():
    data = request.get_json(silent=True) or {}
    settings = helpers.public_settings()
    directory = helpers.resolve_dir(settings["handoff_dir"])
    deps.store.sync_queue(directory)

    names = data.get("filenames")
    if names is None and data.get("filename"):
        names = [data["filename"]]
    if names is None:
        names = deps.store.enabled_filenames()
    if not isinstance(names, list) or not names:
        return helpers.error("The queue is empty. Add or enable at least one handoff.")
    if not all(isinstance(name, str) for name in names):
        return helpers.error("Invalid file list.")
    if isinstance(data.get("filenames"), str):
        return helpers.error("filenames must be a list.")
    # De-duplicate while preserving order, then cap the run size.
    names = list(dict.fromkeys(name for name in names if name))
    if not names:
        return helpers.error("The queue is empty. Add or enable at least one handoff.")
    if len(names) > MAX_RUN_ITEMS:
        return helpers.error(
            f"A run is limited to {MAX_RUN_ITEMS} handoffs; disable some queue rows first."
        )

    valid: set[str] = set()
    for entry in directory.iterdir():
        if not entry.is_file() or entry.suffix.lower() != ".md":
            continue
        try:
            sandbox.ensure_inside(
                sandbox.safe_join(directory, entry.name),
                directory,
                label="Handoff",
            )
        except sandbox.AccessError:
            continue
        valid.add(entry.name)
    missing = [name for name in names if Path(name).name != name or name not in valid]
    if missing:
        return helpers.error(f"Handoff file not found: {', '.join(missing[:3])}")

    try:
        # manager.start holds the workdir operation gate, so a backup
        # restore in progress is rejected here with a 409 as before.
        snapshot = deps.manager.start(names, helpers.run_options())
    except RunnerError as exc:
        return helpers.error(str(exc), 409)
    return jsonify(snapshot), 202


@bp.post("/api/run/retry")
def api_run_retry():
    """Retry failed run items, at step granularity when possible."""
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return helpers.error("Expected a JSON object.")
    run_id = data.get("run_id")
    item_ids = data.get("item_ids")
    whole = bool(data.get("whole"))
    if not isinstance(run_id, int) or isinstance(run_id, bool):
        return helpers.error("run_id is required.")
    if (
        not isinstance(item_ids, list)
        or not item_ids
        or not all(isinstance(value, int) and not isinstance(value, bool) for value in item_ids)
    ):
        return helpers.error("item_ids must be a non-empty list of integers.")
    if deps.manager.is_running:
        return helpers.error("A run is already in progress.", 409)

    run = deps.store.get_run(run_id, include_logs=False)
    if run is None:
        return helpers.error("Run not found.", 404)
    try:
        filenames, only_steps = select_retry_items(run, item_ids, whole)
    except ValueError as exc:
        status = 404 if str(exc).endswith("was not found.") else 400
        return helpers.error(str(exc), status)
    if not filenames:
        return helpers.error("No failed items to retry.")

    try:
        # A restore (or a run that slipped in after the is_running check
        # above) now conflicts through the operation gate inside
        # manager.start instead of starting during archive extraction.
        snapshot = deps.manager.start(
            filenames,
            helpers.run_options(),
            only_steps=only_steps or None,
        )
    except RunnerConflict as exc:
        logging.error("Runner conflict: %s", exc)
        logging.error("Traceback: %s", traceback.format_exc())
        return helpers.error("A run is in progress. Stop it before starting a new one.", 409)
    except RunnerError as exc:
        logging.error("Runner error: %s", exc)
        logging.error("Traceback: %s", traceback.format_exc())
        return helpers.error("Could not start the run.")
    return jsonify(snapshot), 202


@bp.post("/api/run/stop")
def api_run_stop():
    stopped = deps.manager.stop()
    if not stopped:
        return helpers.error("No run is in progress.", 409)
    return jsonify(deps.manager.snapshot())


@bp.post("/api/run/approval")
def api_run_approval():
    if not request.is_json:
        return helpers.error("Expected Content-Type: application/json.", 415)
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return helpers.error("Expected a JSON object.")
    approval_id = data.get("id")
    decision = data.get("decision")
    if not isinstance(approval_id, str) or not approval_id.strip():
        return helpers.error("id is required.")
    if decision not in {"allow", "allow_all_run", "deny"}:
        return helpers.error(
            "decision must be one of: allow, allow_all_run, deny."
        )
    if not deps.manager.decide_approval(approval_id, decision):
        return helpers.error("No matching approval request.", 409)
    return jsonify(deps.manager.snapshot())


@bp.get("/api/run/stream")
def api_run_stream():
    subscription = deps.manager.subscribe()
    if subscription is None:
        return helpers.error("Too many live connections. Close another tab.", 503)

    def events():
        try:
            yield _sse("snapshot", deps.manager.snapshot())
            while True:
                try:
                    message = subscription.get(timeout=15)
                except queue.Empty:
                    yield ": ping\n\n"
                    continue
                yield _sse(message["event"], message["data"])
        finally:
            deps.manager.unsubscribe(subscription)

    return Response(
        stream_with_context(events()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@bp.get("/api/runs/<int:run_id>/tasks")
def api_run_tasks(run_id: int):
    run = deps.store.get_run(run_id, include_logs=False)
    if run is None:
        return helpers.error("Run not found.", 404)
    tasks = deps.manager.list_background_tasks(run_id)
    return jsonify({"run_id": run_id, "tasks": tasks})


@bp.get("/api/runs/<int:run_id>/tasks/<task_id>/output")
def api_run_task_output(run_id: int, task_id: str):
    task = deps.store.get_task(task_id)
    if task is None or task.get("run_id") != run_id:
        return helpers.error("Task not found.", 404)
    try:
        offset = int(request.args.get("offset", 0))
        limit = int(request.args.get("limit", 200 * 1024))
    except (TypeError, ValueError):
        return helpers.error("offset and limit must be integers.")
    try:
        payload = deps.manager.background_task_output(
            task_id, offset=offset, limit=limit
        )
    except TaskError as exc:
        return helpers.error(str(exc), 404)
    return jsonify(payload)


@bp.post("/api/runs/<int:run_id>/tasks/<task_id>/stop")
def api_run_task_stop(run_id: int, task_id: str):
    task = deps.store.get_task(task_id)
    if task is None or task.get("run_id") != run_id:
        return helpers.error("Task not found.", 404)
    try:
        result = deps.manager.stop_background_task(task_id)
    except TaskError as exc:
        return helpers.error(str(exc), 409)
    return jsonify(result)


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"