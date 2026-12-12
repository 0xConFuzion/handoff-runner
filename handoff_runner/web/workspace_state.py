"""Shared workspace repository import state used by the workspace routes."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from handoff_runner.web import deps

ACTIVE_STATES = {"cloning", "backing-up", "clearing", "restoring", "cancelling"}


def workspace_snapshot() -> dict[str, Any]:
    with deps.workspace_lock:
        return dict(deps.workspace_state)


def workspace_is_current(generation: int) -> bool:
    """Whether *generation* still owns the workspace import state."""
    with deps.workspace_lock:
        return deps.workspace_generation == generation


def update_workspace(**updates: Any) -> dict[str, Any]:
    with deps.workspace_lock:
        deps.workspace_state.update(updates)
        deps.workspace_state["updated_at"] = (
            datetime.now().astimezone().isoformat(timespec="seconds")
        )
        snapshot = dict(deps.workspace_state)
    deps.manager.publish("workspace_import", snapshot)
    return snapshot


def workspace_progress(generation: int, payload: dict[str, Any]) -> None:
    """Publish a progress payload, but only for the current generation."""
    if not workspace_is_current(generation):
        return
    updates: dict[str, Any] = {}
    if payload.get("stage"):
        updates["state"] = str(payload["stage"])
    for key in ("message", "percent"):
        if key in payload:
            updates[key] = payload[key]
    if updates:
        update_workspace(**updates)
