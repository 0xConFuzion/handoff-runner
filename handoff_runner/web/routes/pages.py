"""HTML pages."""
from __future__ import annotations

from flask import Blueprint, render_template

from handoff_runner import config

bp = Blueprint("pages", __name__)


@bp.get("/")
def index():
    return render_template("index.html", version=config.VERSION)
