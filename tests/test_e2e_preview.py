"""Playwright end-to-end test: run the queue with the Preview engine.

Boots the real Flask app against a temporary database and handoff
directory (the shared harness in ``conftest.py`` patches the config
paths *before* importing ``app`` so the import-time ``Store``/
``RunManager`` never touch project data), serves it on a random
``127.0.0.1`` port, and drives headless Chromium: select the Preview
engine, start the queue from the top bar (through the "Save & run"
dialog), then check the streamed terminal output, the success state,
and the run recorded in the database.

Requires the ``playwright`` package and a Chromium build
(``python -m playwright install chromium``); without them the test is
skipped so the unit suite stays runnable everywhere.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.e2e

HANDOFF_FILENAME = "e2e-preview.md"
HANDOFF_MARKER = "E2E marker line: the preview engine must stream this verbatim."
HANDOFF_TEXT = f"# E2E preview handoff\n\n{HANDOFF_MARKER}\n"


def test_queue_run_with_preview(e2e_page):
    page = e2e_page.page
    (e2e_page.handoffs / HANDOFF_FILENAME).write_text(HANDOFF_TEXT, encoding="utf-8")

    page.goto(e2e_page.base)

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
    # Log lines can flush on the next animation frame after the run event.
    page.wait_for_function(
        "marker => document.querySelector('#terminal').innerText.includes(marker)",
        arg=HANDOFF_MARKER,
    )
    assert HANDOFF_MARKER in page.locator("#terminal").inner_text()

    # The full loop is also visible in the database.
    run = e2e_page.app.store.last_run()
    assert run is not None
    assert run["status"] == "success"
    assert run["engine"] == "preview"


def test_engine_sidebar_collapses_and_remembers(e2e_page):
    page = e2e_page.page
    page.goto(e2e_page.base)
    page.click("#tabSettings")
    page.wait_for_selector("#engineBody")
    assert page.locator("#engineBody").is_visible()

    page.click("#engineCollapseBtn")
    assert page.locator("#engineBody").is_hidden()

    # The choice survives a reload.
    page.reload()
    page.click("#tabSettings")
    page.wait_for_selector("#engineCollapseBtn")
    assert page.locator("#engineBody").is_hidden()

    page.click("#engineCollapseBtn")
    assert page.locator("#engineBody").is_visible()


def test_settings_sections_are_ordered_and_jumpable(e2e_page):
    page = e2e_page.page
    page.goto(e2e_page.base + "/#settings")
    page.wait_for_selector(".settings-nav")

    order = page.evaluate(
        "() => Array.from(document.querySelectorAll('#settingsForm .settings-card'))"
        ".map((el) => el.id)"
    )
    assert order == [
        "settings-engine",
        "settings-workspace",
        "settings-data",
        "settings-performance",
        "settings-plugins",
        "settings-system",
    ]

    button = page.locator('[data-settings-jump="settings-system"]')
    button.click()
    assert "is-active" in (button.get_attribute("class") or "")
    page.wait_for_function(
        "() => { const rect = document.querySelector('#settings-system').getBoundingClientRect();"
        " return rect.top >= 0 && rect.top < window.innerHeight; }"
    )
