"""Workspace repository import, status, cancel, restore, and backup routes."""
from __future__ import annotations

import logging
import threading
from datetime import datetime
from typing import Any

from flask import Blueprint, jsonify, request

from handoff_runner.integrations import repo_import
from handoff_runner.runner import RunnerConflict
from handoff_runner.web import deps, helpers
from handoff_runner.web.workspace_state import (
    ACTIVE_STATES,
    update_workspace,
    workspace_is_current,
    workspace_progress,
    workspace_snapshot,
)

bp = Blueprint("workspace", __name__)
logger = logging.getLogger(__name__)

MAX_URL_LENGTH = 2048


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _payload() -> dict[str, Any]:
    snapshot = workspace_snapshot()
    settings = helpers.raw_settings()
    workdir = helpers.resolve_dir(settings["workdir"])
    snapshot["backups"] = repo_import.list_temp_backups()
    snapshot["workdir"] = str(workdir)
    snapshot["workspace_root"] = str(repo_import.workspace_root(workdir, settings))
    snapshot["retention_days"] = repo_import.RETENTION_DAYS
    return snapshot


def _active() -> bool:
    with deps.workspace_lock:
        return deps.workspace_state.get("state") in ACTIVE_STATES


def _begin(state: str = "cloning", message: str = "Starting…", **updates: Any) -> int:
    """Reserve the state and the workdir gate; caller starts the worker."""
    deps.workspace_generation += 1
    generation = deps.workspace_generation
    deps.workspace_cancel.clear()
    deps.workspace_state.update(
        {
            "state": state,
            "message": message,
            "percent": 0,
            "error": "",
            "backup": None,
            "started_at": _now(),
            "finished_at": None,
            "url": "",
            "repo": "",
            "target": "",
            "branch": "",
            **updates,
        }
    )
    return generation


def _publish_start() -> None:
    deps.manager.publish("workspace_import", workspace_snapshot())


def _error(generation: int, message: str) -> None:
    if workspace_is_current(generation):
        update_workspace(
            state="error", error=message, message=message, finished_at=_now()
        )


def _run_import(parsed: dict, target, branch: str, generation: int, root) -> None:
    try:
        settings = deps.store.get_settings()
        plugin_config = deps.registry.config_for("mcp-github", settings) or {}
        result = repo_import.import_repository(
            target.parent,
            parsed["clone_url"],
            token=str(plugin_config.get("token") or ""),
            branch=branch,
            cancel_event=deps.workspace_cancel,
            progress=lambda payload: workspace_progress(generation, payload),
        )
        if not workspace_is_current(generation):
            return
        deps.store.set_settings(
            {"workdir": result["target"], "workspace_root": str(root)}
        )
        update_workspace(
            state="done",
            percent=100,
            target=result["target"],
            backup=result.get("backup") or None,
            message=f"Imported {result['repo']} into {result['target']}.",
            finished_at=_now(),
        )
    except repo_import.RepoImportCancelled:
        if workspace_is_current(generation):
            update_workspace(
                state="cancelled", message="Import cancelled.", finished_at=_now()
            )
    except repo_import.RepoImportError as exc:
        _error(generation, str(exc))
    except Exception:  # noqa: BLE001 - the worker must report, not crash
        logger.exception("Workspace import failed")
        _error(generation, "Import failed. Check the server log for details.")
    finally:
        deps.manager.end_workspace_operation()


def _run_restore(path: str, root: str, generation: int) -> None:
    try:
        result = repo_import.restore_temp_backup(
            path, root, cancel_event=deps.workspace_cancel
        )
        if not workspace_is_current(generation):
            return
        update_workspace(
            state="done",
            percent=100,
            target=result["target"],
            message=f"Restored {result['target']} from the backup.",
            finished_at=_now(),
        )
    except repo_import.RepoImportCancelled:
        if workspace_is_current(generation):
            update_workspace(
                state="cancelled", message="Restore cancelled.", finished_at=_now()
            )
    except repo_import.RepoImportError as exc:
        _error(generation, str(exc))
    except Exception:  # noqa: BLE001 - the worker must report, not crash
        logger.exception("Workspace restore failed")
        _error(generation, "Restore failed. Check the server log for details.")
    finally:
        deps.manager.end_workspace_operation()


@bp.get("/api/workspace/import")
def api_workspace_import_status():
    return jsonify(_payload())


@bp.post("/api/workspace/import")
def api_workspace_import():
    data = request.get_json(silent=True) or {}
    url = str(data.get("url") or "").strip()
    branch = str(data.get("branch") or "").strip()
    if len(url) > MAX_URL_LENGTH or len(branch) > 200:
        return helpers.error("The repository URL or branch is too long.")
    try:
        parsed = repo_import.parse_repo_url(url)
        settings = helpers.raw_settings()
        workdir = helpers.resolve_dir(settings["workdir"])
        root = repo_import.workspace_root(workdir, settings)
        target = repo_import.resolve_target(root, parsed["repo"])
    except repo_import.RepoImportError as exc:
        logger.warning("Workspace import rejected: %s", exc)
        return helpers.error("The repository request was rejected. Check the server log for details.", 400)

    with deps.workspace_lock:
        if deps.workspace_state.get("state") in ACTIVE_STATES:
            return helpers.error("A repository import is already in progress.", 409)
        try:
            deps.manager.begin_workspace_operation()
        except RunnerConflict as exc:
            return helpers.error(str(exc), 409)
        generation = _begin(
            url=parsed["clean_url"],
            repo=parsed["repo"],
            target=str(target),
            branch=branch,
        )
    _publish_start()
    threading.Thread(
        target=_run_import,
        args=(parsed, target, branch, generation, root),
        daemon=True,
        name="workspace-import",
    ).start()
    return jsonify(_payload()), 202


@bp.post("/api/workspace/import/cancel")
def api_workspace_import_cancel():
    if not _active():
        return helpers.error("No repository import is in progress.", 409)
    deps.workspace_cancel.set()
    update_workspace(state="cancelling", message="Cancelling import…")
    return jsonify(workspace_snapshot()), 202


@bp.post("/api/workspace/import/restore")
def api_workspace_import_restore():
    data = request.get_json(silent=True) or {}
    path = str(data.get("path") or "")
    settings = helpers.raw_settings()
    workdir = helpers.resolve_dir(settings["workdir"])
    root = repo_import.workspace_root(workdir, settings)
    with deps.workspace_lock:
        if deps.workspace_state.get("state") in ACTIVE_STATES:
            return helpers.error("A repository import is already in progress.", 409)
        try:
            deps.manager.begin_workspace_operation()
        except RunnerConflict as exc:
            return helpers.error(str(exc), 409)
        generation = _begin(
            state="restoring",
            message="Restoring the workspace backup…",
        )
    _publish_start()
    threading.Thread(
        target=_run_restore,
        args=(path, str(root), generation),
        daemon=True,
        name="workspace-restore",
    ).start()
    return jsonify(_payload()), 202


@bp.post("/api/workspace/import/delete")
def api_workspace_import_delete():
    data = request.get_json(silent=True) or {}
    if _active():
        return helpers.error("Wait for the workspace operation to finish.", 409)
    try:
        repo_import.delete_temp_backup(data.get("path"))
    except repo_import.RepoImportError as exc:
        logger.warning("Workspace backup delete rejected: %s", exc)
        return helpers.error("The backup could not be deleted.", 400)
    return jsonify({"backups": repo_import.list_temp_backups()})
