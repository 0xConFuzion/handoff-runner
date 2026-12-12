"""Handoff Runner — a local web app for running markdown handoffs in order."""
from __future__ import annotations

import argparse
import atexit
import threading
import webbrowser

from flask import Flask
from flask_compress import Compress

from handoff_runner import config
from handoff_runner.web import auth, deployment, deps
from handoff_runner.web.constants import MAX_REQUEST_BYTES
from handoff_runner.web.helpers import raw_settings, resolve_dir

from handoff_runner.web.routes import (
    backups,
    files,
    history,
    importers,
    installer,
    model_profiles,
    model_sources,
    models,
    pages,
    performance,
    plugins,
    queue,
    runs,
    settings,
    system,
)

BLUEPRINTS = (
    pages,
    performance,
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
    model_profiles,
)


def _create_app() -> Flask:
    application = Flask(__name__)
    application.json.sort_keys = False
    application.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES
    Compress(application)
    for module in BLUEPRINTS:
        application.register_blueprint(module.bp)
    
    # Add helper function to Jinja2 context so it's available in templates
    from handoff_runner.web import helpers
    @application.context_processor
    def inject_helpers():
        return dict(cache_busted_url=helpers.cache_busted_url)
    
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
control = deps.control

app = _create_app()

_MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

@app.before_request
def _guard_request():
    from flask import request, jsonify
    # Host allowlist (DNS rebinding / spoofed Host).  Loopback names always
    # pass; anything else must be explicitly approved for this deployment
    # (--allow-host or HANDOFF_ALLOWED_HOSTS).  Binding 0.0.0.0/:: alone
    # never widens the set.  Bracketed IPv6 is parsed correctly.
    host, _port = deployment.parse_host_header(request.host)
    if host and not deployment.is_allowed_host(host):
        return jsonify({"error": "Forbidden host."}), 400
    # Control-channel authentication. Every /api/* route — GET, mutating, and
    # the SSE stream — requires the operator's browser session, so a coding
    # agent that can reach loopback can neither read nor mutate the app and
    # cannot mint its own session (the only issuer is the one-time first-run
    # URL, which is single-use and never reaches agent-visible surfaces).
    if request.path.startswith("/api/"):
        if not control.validate_session(request.cookies.get(auth.COOKIE_NAME)):
            return (
                jsonify({
                    "error": "Authentication required. Open the first-run URL "
                             "printed in the terminal where the app started."
                }),
                401,
            )
    if request.method in _MUTATING_METHODS and request.path.startswith("/api/"):
        # Reject the CSRF-capable "simple" content types; JSON is required for
        # bodies, while bodyless calls (rescan, stop, cancel, ...) stay allowed.
        ct = (request.content_type or "").lower()
        if ct.startswith(("application/x-www-form-urlencoded", "multipart/form-data", "text/plain")):
            return jsonify({"error": "Expected Content-Type: application/json."}), 415
        # Session-aware CSRF protection: the Origin header must name this
        # exact deployment (scheme, host, and port), not merely a localhost
        # hostname, and must also match HANDOFF_EXPECTED_ORIGINS when that
        # variable is set. Requests without an Origin (curl, server-side
        # callers) are covered by the session requirement above.
        origin = request.headers.get("Origin")
        if origin and not deployment.origin_allowed(origin, request.is_secure, request.host):
            return jsonify({"error": "Forbidden origin."}), 403
        sec = request.headers.get("Sec-Fetch-Site")
        if sec and sec not in {"same-origin", "same-site", "none"}:
            return jsonify({"error": "Forbidden origin."}), 403
    return None

@app.get("/first-run")
def first_run():
    """Exchange the one-time bootstrap token for an operator session.

    The token arrives only as a query parameter of the URL the operator read
    from the terminal; it is rotated the moment it is consumed, and the
    resulting session cookie is HttpOnly + SameSite=Strict so pages and
    agent processes can neither read nor replay it.
    """
    from flask import make_response, redirect, render_template, request
    session_id = control.consume_bootstrap(request.args.get("bootstrap"))
    if not session_id:
        return (
            render_template(
                "first-run.html",
                version=config.VERSION,
                error="That first-run link is invalid, expired, or was already used.",
            ),
            403,
        )
    response = make_response(redirect("/"))
    response.set_cookie(
        auth.COOKIE_NAME,
        session_id,
        max_age=auth.SESSION_TTL_SECONDS,
        httponly=True,
        samesite="Strict",
        path="/",
    )
    return response


@app.post("/api/auth/logout")
def api_auth_logout():
    from flask import make_response, jsonify, request
    control.logout(request.cookies.get(auth.COOKIE_NAME))
    response = make_response(jsonify({"ok": True}))
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    return response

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
    parser.add_argument(
        "--allow-host",
        action="append",
        default=[],
        metavar="HOST",
        help="Approve an extra Host value (hostname or IP) for a deliberate "
             "LAN deployment. Repeatable. Alternative: HANDOFF_ALLOWED_HOSTS=host1,host2.",
    )
    args = parser.parse_args()

    deployment.configure(args.allow_host)
    # An unspecified bind address is not openable; hand the browser the
    # loopback view of the same server instead (IPv6 hosts get brackets in
    # the generated URL).
    browser_host = deployment.loopback_browser_host(args.host)
    url = f"http://{browser_host}:{args.port}"
    bootstrap_url = control.bootstrap_url(browser_host, args.port)
    print(f"\n  Handoff Runner {config.VERSION}")
    print(f"  {url}\n")
    extra_hosts = deployment.allowed_hosts() - deployment.LOOPBACK_HOSTS
    if extra_hosts:
        print(f"  LAN opt-in: extra allowed Hosts: {', '.join(sorted(extra_hosts))}")
        print("  (Every visitor still needs the one-time first-run sign-in.)\n")
    print(f"  First run: open this URL to sign in (single-use, expires in a few minutes):")
    print(f"  {bootstrap_url}\n")
    print(f"  Handoffs: {resolve_dir(raw_settings()['handoff_dir'])}")
    print(f"  Engine:   {raw_settings()['engine']}\n")

    if not args.no_open:
        threading.Timer(1.0, lambda: webbrowser.open(bootstrap_url)).start()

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
