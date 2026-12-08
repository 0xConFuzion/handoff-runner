"""Handoff Runner — a local web app for running markdown handoffs in order."""
from __future__ import annotations

import argparse
import atexit
import threading
import webbrowser

from flask import Flask

from handoff_runner import config
from handoff_runner.web import deps
from handoff_runner.web.constants import MAX_REQUEST_BYTES
from handoff_runner.web.helpers import raw_settings, resolve_dir

from handoff_runner.web.routes import (
    backups,
    files,
    history,
    importers,
    installer,
    model_sources,
    models,
    pages,
    plugins,
    queue,
    runs,
    settings,
    system,
)

BLUEPRINTS = (
    pages,
    system,
    files,
    queue,
    runs,
    history,
    settings,
    plugins,
    importers,
    model_sources,
    models,
    installer,
    backups,
)


def _create_app() -> Flask:
    application = Flask(__name__)
    application.json.sort_keys = False
    application.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES
    for module in BLUEPRINTS:
        application.register_blueprint(module.bp)
    return application


deps.initialize()
atexit.register(deps.shutdown)

# Re-export the singletons so tests, fixtures, and monkeypatches can keep
# using ``app.store`` / ``app.manager`` exactly as before the split.
store = deps.store
registry = deps.registry
manager = deps.manager
model_downloads = deps.model_downloads
installer_lock = deps.installer_lock
installer_state = deps.installer_state
installer_cancel = deps.installer_cancel

app = _create_app()

_MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

@app.before_request
def _guard_request():
    from flask import request, jsonify
    # Host allowlist (DNS rebinding). Allow localhost/127.0.0.1 and the bound host.
    host = (request.host or "").split(":")[0].lower()
    allowed_hosts = {"127.0.0.1", "localhost", "::1", ""}
    if host and host not in allowed_hosts:
        return jsonify({"error": "Forbidden host."}), 400
    if request.method in _MUTATING_METHODS and request.path.startswith("/api/"):
        # Reject the CSRF-capable "simple" content types; JSON is required for
        # bodies, while bodyless calls (rescan, stop, cancel, ...) stay allowed.
        ct = (request.content_type or "").lower()
        if ct.startswith(("application/x-www-form-urlencoded", "multipart/form-data", "text/plain")):
            return jsonify({"error": "Expected Content-Type: application/json."}), 415
        # Origin / Sec-Fetch-Site check (best-effort; allow same-origin and no Origin)
        origin = request.headers.get("Origin")
        if origin:
            from urllib.parse import urlparse
            ohost = (urlparse(origin).hostname or "").lower()
            if ohost and ohost not in {"127.0.0.1", "localhost", "::1"}:
                return jsonify({"error": "Forbidden origin."}), 403
        sec = request.headers.get("Sec-Fetch-Site")
        if sec and sec not in {"same-origin", "same-site", "none"}:
            return jsonify({"error": "Forbidden origin."}), 403
    return None

@app.after_request
def _security_headers(response):
    from flask import request
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
    # strip server version
    return response

@app.errorhandler(404)
def _api_404(error):
    from flask import request, jsonify
    if request.path.startswith('/api/'):
        return jsonify({'error': 'Not found.'}), 404
    return error

@app.errorhandler(405)
def _api_405(error):
    from flask import request, jsonify
    if request.path.startswith('/api/'):
        return jsonify({'error': 'Method not allowed.'}), 405
    return error


# -- entry point ----------------------------------------------------------
def main() -> None:
    parser = argparse.ArgumentParser(description="Run markdown handoffs in order.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-open", action="store_true", help="Don't open a browser.")
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}"
    print(f"\n  Handoff Runner {config.VERSION}")
    print(f"  {url}\n")
    print(f"  Handoffs: {resolve_dir(raw_settings()['handoff_dir'])}")
    print(f"  Engine:   {raw_settings()['engine']}\n")

    if not args.no_open:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    try:
        app.run(
            host=args.host,
            port=args.port,
            debug=False,
            use_reloader=False,
            threaded=True,
        )
    finally:
        deps.shutdown()


if __name__ == "__main__":
    main()
