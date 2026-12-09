"""HTML pages."""
from __future__ import annotations

from flask import Blueprint, render_template, request

from handoff_runner import config
from handoff_runner.web import auth, deps

bp = Blueprint("pages", __name__)


@bp.get("/")
def index():
    # Signed-in operators get the app; everyone else (including any process
    # that can reach loopback) gets an explanation page that carries no
    # session material and exposes no API.
    if deps.control.validate_session(request.cookies.get(auth.COOKIE_NAME)):
        return render_template("index.html", version=config.VERSION)
    return render_template("first-run.html", version=config.VERSION, error="")
