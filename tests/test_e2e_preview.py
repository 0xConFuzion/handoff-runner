"""Playwright end-to-end test: run the queue with the Preview engine.

Boots the real Flask app against a temporary database and handoff
directory (the config paths are patched *before* importing ``app`` so the
import-time ``Store``/``RunManager`` never touch project data), serves it
on a random ``127.0.0.1`` port, and drives headless Chromium: select the
Preview engine, start the queue from the top bar (through the "Save &
run" dialog), then check the streamed terminal output, the success
state, and the run recorded in the database.

Requires the ``playwright`` package and a Chromium build
(``python -m playwright install chromium``); without them the test is
skipped so the unit suite stays runnable everywhere.
"""
from __future__ import annotations

import sys
import threading

import pytest

pytest.importorskip("playwright")
from playwright.sync_api import sync_playwright  # noqa: E402

pytestmark = pytest.mark.e2e

HANDOFF_FILENAME = "e2e-preview.md"
HANDOFF_MARKER = "E2E marker line: the preview engine must stream this verbatim."
HANDOFF_TEXT = f"# E2E preview handoff\n\n{HANDOFF_MARKER}\n"


@pytest.fixture()
def app_server(tmp_path):
    """Serve the real app in a thread, bound to temp-only paths."""
    import config

    # app.py reads these at import time; patch them before the import.
    config.DATA_DIR = tmp_path / "data"
    config.DB_PATH = config.DATA_DIR / "app.db"
    config.HANDOFFS_DIR = tmp_path / "handoffs"
    config.MODELS_DIR = tmp_path / "models"
    config.BACKUPS_DIR = config.DATA_DIR / "backups"
    config.TOOLS_DIR = config.DATA_DIR / "tools"

    # A second e2e test in the same process must re-run app's import-time
    # code against its own temp paths.
    sys.modules.pop("app", None)
    import app as app_module  # noqa: E402

    handoffs = config.HANDOFFS_DIR
    handoffs.mkdir(parents=True, exist_ok=True)
    (handoffs / HANDOFF_FILENAME).write_text(HANDOFF_TEXT, encoding="utf-8")

    # Keep every path the run touches inside the temp tree.
    app_module.store.set_settings(
        {"handoff_dir": str(handoffs), "workdir": str(tmp_path)}
    )

    from werkzeug.serving import make_server

    server = make_server("127.0.0.1", 0, app_module.app, threaded=True)
    thread = threading.Thread(
        target=server.serve_forever, daemon=True, name="hr-e2e-server"
    )
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", app_module
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        app_module.manager.shutdown()
        sys.modules.pop("app", None)


def test_queue_run_with_preview(app_server):
    base, app_module = app_server
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        # Generous by default: a cold Chromium start can be slow on a loaded VM.
        page.set_default_timeout(30_000)
        page.goto(base)

        # The app boots and the handoff shows up in the queue.
        page.wait_for_selector(
            f'.queue-item[data-filename="{HANDOFF_FILENAME}"]', state="visible"
        )

        # Settings tab; wait until the form is populated from /api/settings.
        page.click("#tabSettings")
        page.wait_for_function(
            "() => {"
            " const el = document.querySelector('[name=llama_port]');"
            " return !!el && el.value === '8090';"
            " }"
        )

        # Switch the execution engine to Preview.
        page.click('.engine-option[data-engine="preview"]')

        # Start the queue from the top bar; the engine change is unsaved,
        # so the app offers to save it first.
        page.click("#globalRunBtn")
        page.click("#saveAndRunBtn")

        # Preview streams the handoff and the run finishes cleanly.
        page.wait_for_selector("#runPill.is-success", timeout=30_000)
        assert page.locator("#runSubtitle").inner_text() == (
            "Everything finished cleanly."
        )
        assert page.locator("#runEngine").inner_text() == "Preview"
        assert page.locator("#runCount").inner_text() == "1 / 1"
        assert HANDOFF_MARKER in page.locator("#terminal").inner_text()
        browser.close()

    # The full loop is also visible in the database.
    run = app_module.store.last_run()
    assert run is not None
    assert run["status"] == "success"
    assert run["engine"] == "preview"
