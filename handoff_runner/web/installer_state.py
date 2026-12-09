"""Shared llama.cpp installer state used by the system and installer routes."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from handoff_runner.web import deps


def _installer_snapshot() -> dict[str, Any]:
    with deps.installer_lock:
        return dict(deps.installer_state)


def _install_is_current(generation: int) -> bool:
    """Whether *generation* still owns the installer state."""
    with deps.installer_lock:
        return deps.installer_generation == generation


def _update_installer(**updates: Any) -> dict[str, Any]:
    with deps.installer_lock:
        deps.installer_state.update(updates)
        deps.installer_state["updated_at"] = (
            datetime.now().astimezone().isoformat(timespec="seconds")
        )
        snapshot = dict(deps.installer_state)
    deps.manager.publish("llama_install", snapshot)
    return snapshot


def _installer_progress(payload: dict[str, Any]) -> None:
    allowed = {
        "state",
        "label",
        "variant",
        "tag",
        "bytes",
        "total",
        "percent",
        "speed",
        "eta",
        "message",
        "binary",
        "verification",
    }
    _update_installer(
        **{key: value for key, value in payload.items() if key in allowed}
    )
