"""End-to-end test for the task import preview and add flow."""
from __future__ import annotations

import json
import sys
import threading
import urllib.request

import pytest

pytest.importorskip("playwright")
from playwright.sync_api import sync_playwright  # noqa: E402

pytestmark = pytest.mark.e2e

SOURCE = """# Plan

- [ ] First imported task
  Details for the first task.
- [ ] Second imported task
  Details for the second task.
"""


@pytest.fixture()
def app_server(tmp_path):
    from handoff_runner import config

    config.DATA_DIR = tmp_path / "data"
    config.DB_PATH = config.DATA_DIR / "app.db"
    config.HANDOFFS_DIR = tmp_path / "handoffs"
    config.MODELS_DIR = tmp_path / "models"
    config.BACKUPS_DIR = config.DATA_DIR / "backups"
    config.TOOLS_DIR = config.DATA_DIR / "tools"

    sys.modules.pop("app", None)
    import app as app_module  # noqa: E402

    handoffs = config.HANDOFFS_DIR
    handoffs.mkdir(parents=True, exist_ok=True)
    app_module.store.set_settings(
        {
            "handoff_dir": str(handoffs),
            "workdir": str(tmp_path),
            "engine": "preview",
        }
    )

    from werkzeug.serving import make_server

    server = make_server("127.0.0.1", 0, app_module.app, threaded=True)
    thread = threading.Thread(
        target=server.serve_forever, daemon=True, name="hr-e2e-import-server"
    )
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        # The urllib side of the tests needs the operator session too.
        # Exchange one bootstrap token for a cookie; the browser pages each
        # consume their own through the still-current token on ``app_module``.
        import http.cookiejar

        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar)
        )
        opener.open(f"{url}/first-run?{app_module.control.bootstrap_query()}").read()
        cookie = "; ".join(f"{c.name}={c.value}" for c in jar)
        yield url, handoffs, app_module, cookie
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        app_module.manager.shutdown()
        sys.modules.pop("app", None)


def _open_app(page, base_url: str, app_module) -> None:
    """Sign the page in through its own one-time first-run URL, then load the app."""
    page.goto(
        f"{base_url}/first-run?{app_module.control.bootstrap_query()}",
        wait_until="networkidle",
    )
    page.goto(base_url, wait_until="networkidle")


def test_upload_previews_before_adding(app_server, tmp_path):
    base_url, _handoffs, app_module, _cookie = app_server
    source = tmp_path / "uploaded.md"
    source.write_text(SOURCE, encoding="utf-8")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        _open_app(page, base_url, app_module)
        page.set_input_files("#fileInput", source)

        row = page.locator(".upload-row")
        row.wait_for(state="visible")
        # The modal detects two tasks before anything is written.
        assert row.locator("[data-upload-mode]").text_content() == "Steps · 2 tasks"

        page.locator("#uploadConfirmBtn").click()
        item = page.locator('.queue-item[data-filename="uploaded.md"]')
        item.wait_for(state="visible")
        assert "steps" in item.inner_text().lower()
        browser.close()


def test_upload_hides_step_detection_without_an_importer(app_server, tmp_path):
    base_url, _handoffs, app_module, cookie = app_server
    request = urllib.request.Request(
        base_url + "/api/settings",
        data=json.dumps({"plugin.markdown-tasks.enabled": "0"}).encode(),
        headers={
            "Content-Type": "application/json",
            "Cookie": cookie,
        },
        method="POST",
    )
    urllib.request.urlopen(request).read()

    source = tmp_path / "plain.md"
    source.write_text(SOURCE, encoding="utf-8")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        _open_app(page, base_url, app_module)
        page.set_input_files("#fileInput", source)

        row = page.locator(".upload-row")
        row.wait_for(state="visible")
        # No importer: no auto-detect toggle and no step detection.
        assert page.locator("#uploadAsSteps").count() == 0
        assert row.locator("[data-upload-mode]").text_content() == "Single handoff"

        page.locator("#uploadConfirmBtn").click()
        item = page.locator('.queue-item[data-filename="plain.md"]')
        item.wait_for(state="visible")
        assert "steps" not in item.inner_text().lower()
        browser.close()


def test_import_preview_adds_selected_tasks(app_server):
    base_url, handoffs, app_module, _cookie = app_server
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        console_errors = []
        page.on("console", lambda message: console_errors.append(message.text) if message.type == "error" else None)
        _open_app(page, base_url, app_module)
        page.locator("#importTasksBtn").click()
        page.locator("#importContent").fill(SOURCE)
        page.locator("#importSourceName").fill("plan.md")
        page.locator("#importPreviewBtn").click()
        page.locator(".import-task").first.wait_for(state="visible")
        assert page.locator(".import-task").count() == 2
        assert page.locator(".import-task-title").first.inner_text().startswith("First imported task")

        # Add the first task on its own; the preview stays open and marks it.
        page.locator('[data-import-add="0"]').click()
        page.locator('.queue-item[data-filename="plan-01-First-imported-task.md"]').wait_for(state="visible")
        assert page.locator(".import-task.is-added").count() == 1
        assert page.locator('[data-import-add="0"]').is_disabled()

        # Then add the remaining selection and close the modal.
        page.locator("#importAddSelected").click()
        page.locator('.queue-item[data-filename="plan-02-Second-imported-task.md"]').wait_for(state="visible")
        assert (handoffs / "plan-01-First-imported-task.md").is_file()
        assert (handoffs / "plan-02-Second-imported-task.md").is_file()
        assert console_errors == []
        browser.close()


def test_import_selected_tasks_as_one_substep_handoff(app_server):
    base_url, handoffs, app_module, _cookie = app_server
    source = """# Bundle

- [ ] First bundled task
  Details for the first bundled task.
- [ ] Second bundled task
  Details for the second bundled task.
- [ ] Third bundled task
  Details for the third bundled task.
"""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        console_errors = []
        page.on("console", lambda message: console_errors.append(message.text) if message.type == "error" else None)
        _open_app(page, base_url, app_module)
        before = page.locator(".queue-item").count()

        page.locator("#importTasksBtn").click()
        page.locator("#importContent").fill(source)
        page.locator("#importSourceName").fill("bundle.md")
        page.locator("#importPreviewBtn").click()
        page.locator(".import-task").first.wait_for(state="visible")
        assert page.locator(".import-task").count() == 3
        assert "Add as sub-steps (3)" in page.locator("#importAddSubsteps").inner_text()

        page.locator("#importAddSubsteps").click()
        row = page.locator('.queue-item[data-filename="bundle-steps.md"]')
        row.wait_for(state="visible")
        assert page.locator(".queue-item").count() == before + 1
        assert row.locator(".badge.is-steps").text_content().strip() == "Steps"

        row.locator('[data-act="steps-preview"]').click()
        page.locator(".queue-steps .queue-step").first.wait_for(state="visible")
        assert page.locator(".queue-steps .queue-step").count() == 3

        assert (handoffs / "bundle-steps.md").is_file()
        assert console_errors == []
        browser.close()
