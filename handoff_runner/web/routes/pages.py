"""HTML pages."""
from __future__ import annotations

import sqlite3

from flask import Blueprint, jsonify, render_template, request

from handoff_runner import config
from handoff_runner.web import auth, deps

bp = Blueprint("pages", __name__)


@bp.get("/healthz")
def healthz():
    """Liveness probe for containers.

    Minimal and unauthenticated on purpose: it must stay reachable from a
    container healthcheck without a browser session. It never reports a
    failure for an optional component, so a stopped llama-server or an
    unmounted sensor tree still leaves the app ``ok``. Only the queue
    database is essential.
    """
    payload = {"ok": True, "version": config.VERSION}
    try:
        connection = deps.store.connect()
        try:
            connection.execute("SELECT 1").fetchone()
        finally:
            connection.close()
        payload["db"] = "ok"
    except sqlite3.Error:
        payload["db"] = "unavailable"
        payload["ok"] = False
    try:
        llama = deps.manager.llama.status()
        payload["llama"] = llama.get("state") or "unknown"
    except Exception:  # noqa: BLE001 - health must answer even mid-shutdown
        payload["llama"] = "unknown"
    return jsonify(payload), (200 if payload["ok"] else 503)


@bp.get("/")
def index():
    # Signed-in operators get the app; everyone else (including any process
    # that can reach loopback) gets an explanation page that carries no
    # session material and exposes no API.
    if deps.control.validate_session(request.cookies.get(auth.COOKIE_NAME)):
        return render_template("index.html", version=config.VERSION)
    return render_template("first-run.html", version=config.VERSION, error="")
