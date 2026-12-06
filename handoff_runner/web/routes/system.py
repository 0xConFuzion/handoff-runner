"""Global state, system information, and request-size errors."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from flask import Blueprint, jsonify

from handoff_runner import config, sandbox
from handoff_runner.integrations import llama_installer
from handoff_runner.web import helpers
from handoff_runner.web.installer_state import _installer_snapshot

bp = Blueprint("system", __name__)


@bp.get("/api/state")
def api_state():
    return jsonify(helpers.state_payload())


def _directory_stats(path: Path) -> dict[str, Any]:
    total = 0
    files = 0
    if path.is_dir():
        try:
            for entry in path.rglob("*"):
                if entry.is_file():
                    try:
                        total += entry.stat().st_size
                        files += 1
                    except OSError:
                        continue
        except OSError:
            pass
    return {"files": files, "bytes": total}


@bp.get("/api/system")
def api_system():
    backups = config.BACKUPS_DIR
    backup_dirs = 0
    if backups.is_dir():
        try:
            backup_dirs = sum(1 for entry in backups.iterdir() if entry.is_dir())
        except OSError:
            backup_dirs = 0
    return jsonify(
        {
            "version": config.VERSION,
            "paths": {
                "base": str(config.BASE_DIR),
                "data": str(config.DATA_DIR),
                "backups": str(backups),
            },
            "sandbox": {"available": sandbox.bwrap_available()},
            "gpu": llama_installer.detect_gpu(),
            "installer": _installer_snapshot(),
            "backups": {**_directory_stats(backups), "runs": backup_dirs},
        }
    )


@bp.app_errorhandler(413)
def request_too_large(_exc):
    return helpers.error("Request body is too large.", 413)
