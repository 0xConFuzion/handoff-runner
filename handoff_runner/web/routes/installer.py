"""llama.cpp installer options, install, status, and cancel routes."""
from __future__ import annotations

import threading
from datetime import datetime
from typing import Any

from flask import Blueprint, jsonify, request

from handoff_runner.integrations import llama_installer
from handoff_runner.integrations.downloads import DownloadCancelled
from handoff_runner.web import deps, helpers
from handoff_runner.web.installer_state import (
    _install_is_current,
    _installer_progress,
    _installer_snapshot,
    _update_installer,
)

bp = Blueprint("installer", __name__)


def _run_install(variant: str, generation: int) -> None:
    def progress(payload: dict[str, Any]) -> None:
        # Only the current generation may publish installer state.
        if _install_is_current(generation):
            _installer_progress(payload)

    try:
        progress(
            {
                "state": "resolving",
                "message": "Resolving the latest llama.cpp release…",
                "label": "llama.cpp",
            }
        )
        manifest = llama_installer.install_variant(
            variant,
            progress=progress,
            cancel_event=deps.installer_cancel,
            force=True,
        )
        # A delayed completion of a replaced operation must not update
        # settings, stop the running model, or publish "done".
        if not _install_is_current(generation):
            return
        deps.store.set_settings(
            {
                "llama_binary": manifest["binary"],
                "llama_gpu_layers": "0" if variant == "cpu" else "99",
                "llama_variant": variant,
                "llama_tag": manifest.get("tag", ""),
            }
        )
        deps.manager.llama.stop()
        llama_installer.detect_gpu(force=True)
        progress(
            {
                "state": "done",
                "label": manifest.get("label") or variant,
                "variant": variant,
                "tag": manifest.get("tag") or "",
                "percent": 100,
                "bytes": manifest.get("bytes") or 0,
                "total": manifest.get("bytes") or 0,
                "binary": manifest["binary"],
                "verification": manifest.get("verification") or {},
                "message": "llama.cpp installed. Save settings to review the selected binary.",
            }
        )
    except DownloadCancelled:
        progress(
            {
                "state": "cancelled",
                "message": "Install cancelled. Partial download data is kept for resume.",
            }
        )
    except llama_installer.InstallerError as exc:
        progress({"state": "error", "message": str(exc)})
    except Exception as exc:
        progress({"state": "error", "message": f"Install failed: {exc}"})


@bp.get("/api/llama/install-options")
def api_llama_install_options():
    try:
        return jsonify(
            llama_installer.install_options(force=request.args.get("refresh") == "1")
        )
    except llama_installer.InstallerError as exc:
        return helpers.error(str(exc), 502)


@bp.get("/api/llama/install/status")
def api_llama_install_status():
    return jsonify(_installer_snapshot())


@bp.post("/api/llama/install")
def api_llama_install():
    data = request.get_json(silent=True) or {}
    variant = str(data.get("variant") or "").strip()
    if not variant:
        return helpers.error("Choose a llama.cpp variant to install.")
    with deps.installer_lock:
        # "cancelling" counts as active: the previous worker is still
        # unwinding its archive and extraction directory, so a replacement
        # must wait until it reaches a terminal state.
        if deps.installer_state.get("state") in {
            "resolving",
            "downloading",
            "extracting",
            "verifying",
            "cancelling",
        }:
            return helpers.error("A llama.cpp install is already in progress.", 409)
        # Reserve the state atomically so two requests cannot both start.
        # The previous worker is done by now, so the shared cancel event is
        # safe to reset for the new generation.
        deps.installer_generation += 1
        generation = deps.installer_generation
        deps.installer_cancel.clear()
        deps.installer_state.update(
            state="resolving",
            label="llama.cpp",
            variant=variant,
            tag="",
            bytes=0,
            total=0,
            percent=0,
            speed=0,
            eta=None,
            message="Starting install…",
            binary="",
            started_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        )
    deps.manager.publish("llama_install", _installer_snapshot())
    threading.Thread(
        target=_run_install, args=(variant, generation), daemon=True, name="llama-install"
    ).start()
    return jsonify(_installer_snapshot()), 202


@bp.post("/api/llama/install/cancel")
def api_llama_install_cancel():
    with deps.installer_lock:
        active = deps.installer_state.get("state") in {
            "resolving",
            "downloading",
            "extracting",
            "verifying",
            "cancelling",
        }
    if not active:
        return helpers.error("No llama.cpp install is in progress.", 409)
    deps.installer_cancel.set()
    _update_installer(state="cancelling", message="Cancelling install…")
    return jsonify(_installer_snapshot()), 202
