"""Starting, stopping, and streaming runner runs."""
from __future__ import annotations

import json
import queue
from pathlib import Path
from typing import Any

from flask import Blueprint, Response, jsonify, request, stream_with_context

from handoff_runner import sandbox
from handoff_runner.runner import RunnerError
from handoff_runner.web import deps, helpers

bp = Blueprint("runs", __name__)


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
        snapshot = deps.manager.start(names, helpers.run_options())
    except RunnerError as exc:
        return helpers.error(str(exc))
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
    by_id = {item["id"]: item for item in run["items"]}
    failed_children: dict[int, int] = {}
    for item in run["items"]:
        if item["parent_id"] is not None and item["status"] == "failed":
            failed_children[item["parent_id"]] = failed_children.get(item["parent_id"], 0) + 1

    filenames: list[str] = []
    only_steps: dict[str, dict[str, str]] = {}
    for item_id in dict.fromkeys(item_ids):
        item = by_id.get(item_id)
        if item is None:
            return helpers.error(f"Run item {item_id} was not found.", 404)
        if item["status"] != "failed":
            continue
        filename = item["filename"]
        if whole or item["parent_id"] is None:
            if item["parent_id"] is None and failed_children.get(item["id"]):
                # The container failed because its children did; those are
                # retried through their own ids.
                continue
            if filename not in filenames:
                filenames.append(filename)
            continue
        step_key = str(item.get("step_key") or "")
        if not step_key:
            # Runs created before step keys existed can still retry one step by
            # its 1-based index; the file may have changed since, hence the
            # warning the runner logs when the index no longer matches.
            step_index = int(item.get("step_index") or 0)
            if step_index > 0:
                only_steps.setdefault(filename, {})[f"#{step_index}"] = str(
                    item.get("model") or ""
                )
            elif filename not in filenames:
                filenames.append(filename)
            continue
        only_steps.setdefault(filename, {})[step_key] = str(item.get("model") or "")

    # A whole-file retry supersedes step retries for the same file.
    for filename in filenames:
        only_steps.pop(filename, None)
    filenames.extend(name for name in only_steps if name not in filenames)
    if not filenames:
        return helpers.error("No failed items to retry.")

    try:
        snapshot = deps.manager.start(
            filenames,
            helpers.run_options(),
            only_steps=only_steps or None,
        )
    except RunnerError as exc:
        return helpers.error(str(exc))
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


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
