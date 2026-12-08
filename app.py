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
