"""Global state, system information, and request-size errors."""
from __future__ import annotations

from flask import Blueprint, jsonify

from handoff_runner import backup, config, sandbox
from handoff_runner.integrations import llama_installer
from handoff_runner.web import helpers
from handoff_runner.web.installer_state import _installer_snapshot

bp = Blueprint("system", __name__)


@bp.get("/api/state")
def api_state():
    return jsonify(helpers.state_payload())


@bp.get("/api/system")
def api_system():
    backups = config.BACKUPS_DIR
    return jsonify(
        {
            "version": config.VERSION,
            "paths": {
                "base": str(config.BASE_DIR),
                "data": str(config.DATA_DIR),
                "backups": str(backups),
            },
            "sandbox": {
                "available": sandbox.bwrap_available(),
                "container": sandbox.in_container(),
            },
            "gpu": llama_installer.detect_gpu(),
            "installer": _installer_snapshot(),
            "backups": backup.backup_stats(backups),
        }
    )


@bp.app_errorhandler(413)
def request_too_large(_exc):
    return helpers.error("Request body is too large.", 413)
