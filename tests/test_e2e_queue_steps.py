"""Playwright end-to-end tests: queue steps toggle, task preview panel, and
per-task model overrides.

The handoff lives in the temp handoff directory from the shared ``e2e_page``
fixture, so toggling the mode persists in the app's temporary SQLite database.
Without Playwright/Chromium the test is skipped by the fixture.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.e2e

HANDOFF_FILENAME = "e2e-steps.md"
HANDOFF_TEXT = """# E2E steps handoff

- [ ] First step task
  Details for the first step.
- [ ] Second step task
  Details for the second step.
- [ ] Third step task
  Details for the third step.
"""
TASK_TITLES = ["First step task", "Second step task", "Third step task"]


def test_queue_steps_toggle_and_preview(e2e_page):
    page = e2e_page.page
    (e2e_page.handoffs / HANDOFF_FILENAME).write_text(HANDOFF_TEXT, encoding="utf-8")

    page.goto(e2e_page.base)
    row = page.locator(f'.queue-item[data-filename="{HANDOFF_FILENAME}"]')
    row.wait_for(state="visible")

    # Open the sub-step panel, then enable steps mode from it.
    row.locator('[data-act="steps-preview"]').click()
    panel = page.locator(".queue-steps")
    panel.wait_for(state="visible")
    panel.locator('.queue-steps-head [data-act="steps"]').click()
    row.locator(".badge.is-steps").wait_for(state="visible")
    assert row.locator(".badge.is-steps").text_content() == "Steps"

    # The open panel parses the tasks and renders one row per checkbox.
    page.wait_for_function(
        "(count) => document.querySelectorAll('.queue-steps .queue-step').length === count",
        arg=len(TASK_TITLES),
    )
    titles = page.locator(".queue-steps .queue-step-title").all_inner_texts()
    assert titles == TASK_TITLES

    # Clicking the chevron again closes the panel.
    row.locator('[data-act="steps-preview"]').click()
    page.wait_for_selector(".queue-steps", state="detached")

    # The mode is stored in SQLite, so it survives a full page reload.
    page.goto(e2e_page.base)
    row = page.locator(f'.queue-item[data-filename="{HANDOFF_FILENAME}"]')
    row.wait_for(state="visible")
    row.locator(".badge.is-steps").wait_for(state="visible")
    row.locator('[data-act="steps-preview"]').click()
    page.wait_for_selector(".queue-steps")
    assert page.locator('.queue-steps-head [data-act="steps"]').get_attribute("aria-pressed") == "true"


def test_queue_task_model_roundtrip(e2e_page):
    page, app = e2e_page.page, e2e_page.app
    # A model-capable engine keeps the task model input visible.
    app.store.set_settings({"engine": "local", "model_path": ""})
    (e2e_page.handoffs / HANDOFF_FILENAME).write_text(HANDOFF_TEXT, encoding="utf-8")

    page.goto(e2e_page.base)
    row = page.locator(f'.queue-item[data-filename="{HANDOFF_FILENAME}"]')
    row.wait_for(state="visible")

    # With the feature off, opening the preview renders no model field.
    row.locator('[data-act="steps-preview"]').click()
    page.wait_for_selector(".queue-steps")
    assert page.locator(".queue-model-input").count() == 0
    row.locator('[data-act="steps-preview"]').click()
    page.wait_for_selector(".queue-steps", state="detached")

    # Enable per-step models through the Settings form and save.
    page.click("#tabSettings")
    toggle = page.locator('[name="enable_step_models"]')
    toggle.wait_for(state="visible")
    toggle.check()
    page.click("#saveBtn")
    page.wait_for_function(
        "document.querySelector('#saveState').textContent === 'All changes saved'"
    )
    assert app.store.get_settings()["enable_step_models"] == "1"

    # Open the preview and save a task-level model override.
    page.click("#tabQueue")
    row = page.locator(f'.queue-item[data-filename="{HANDOFF_FILENAME}"]')
    row.locator('[data-act="steps-preview"]').click()
    # toggleStepsPreview() renders once while parsing and again when the task
    # list arrives. Filling the model field during the parsing render loses
    # the value (and the change event) when the second render replaces it.
    page.wait_for_function(
        "(count) => document.querySelectorAll('.queue-steps .queue-step').length === count",
        arg=len(TASK_TITLES),
    )
    model_input = page.locator(
        f'.queue-model-input[data-queue-model="{HANDOFF_FILENAME}"]'
    )
    model_input.wait_for(state="visible")
    model_input.fill("test-model")
    with page.expect_response(
        lambda response: response.url.endswith("/api/queue/model")
        and response.request.method == "POST"
    ) as response_info:
        model_input.press("Tab")
    assert response_info.value.ok
    row.locator(".badge", has_text="test-model").wait_for(state="visible")
    assert app.store.get_queue_entry(HANDOFF_FILENAME)["model"] == "test-model"

    # The model round-trips through SQLite and the field shows it on reload.
    page.goto(e2e_page.base)
    row = page.locator(f'.queue-item[data-filename="{HANDOFF_FILENAME}"]')
    row.wait_for(state="visible")
    row.locator('[data-act="steps-preview"]').click()
    model_input = page.locator(
        f'.queue-model-input[data-queue-model="{HANDOFF_FILENAME}"]'
    )
    model_input.wait_for(state="visible")
    assert model_input.input_value() == "test-model"


def test_queue_step_model_roundtrip(e2e_page):
    page, app = e2e_page.page, e2e_page.app
    # Model-capable engine so the step fields are available.
    app.store.set_settings({"engine": "local", "model_path": ""})
    (e2e_page.handoffs / HANDOFF_FILENAME).write_text(HANDOFF_TEXT, encoding="utf-8")

    def expand_row():
        row = page.locator(f'.queue-item[data-filename="{HANDOFF_FILENAME}"]')
        row.wait_for(state="visible")
        row.locator('[data-act="steps-preview"]').click()
        page.wait_for_selector(".queue-steps")
        page.wait_for_function(
            "(count) => document.querySelectorAll('.queue-steps .queue-step').length === count",
            arg=len(TASK_TITLES),
        )
        return row

    page.goto(e2e_page.base)
    page.locator(f'.queue-item[data-filename="{HANDOFF_FILENAME}"]').wait_for(state="visible")

    # Enable per-step models through the Settings form and save.
    page.click("#tabSettings")
    toggle = page.locator('[name="enable_step_models"]')
    toggle.wait_for(state="visible")
    toggle.check()
    page.click("#saveBtn")
    page.wait_for_function(
        "document.querySelector('#saveState').textContent === 'All changes saved'"
    )
    assert app.store.get_settings()["enable_step_models"] == "1"

    # Each previewed task gets its own model field.
    page.click("#tabQueue")
    expand_row()
    fields = page.locator(".queue-step-model")
    page.wait_for_function(
        "(count) => document.querySelectorAll('.queue-step-model').length === count",
        arg=len(TASK_TITLES),
    )
    assert fields.count() == len(TASK_TITLES)

    # Type a model into the second task and let the change event save it.
    step_key = fields.nth(1).get_attribute("data-step-key")
    fields.nth(1).fill("child-model")
    with page.expect_response(
        lambda response: response.url.endswith("/api/queue/step-model")
        and response.request.method == "POST"
    ) as response_info:
        fields.nth(1).press("Tab")
    assert response_info.value.ok
    page.wait_for_function(
        "(value) => {"
        " const inputs = document.querySelectorAll('.queue-step-model');"
        " return inputs.length === 3 && inputs[1].value === value;"
        "}",
        arg="child-model",
    )
    assert app.store.get_queue_entry(HANDOFF_FILENAME)["step_models"][step_key]["model"] == "child-model"

    # It round-trips through SQLite: reload and expand again.
    page.goto(e2e_page.base)
    expand_row()
    values = page.locator(".queue-step-model").evaluate_all(
        "(inputs) => inputs.map((input) => input.value)"
    )
    assert values == ["", "child-model", ""]

    # Clearing the override persists as empty.
    field = page.locator(".queue-step-model").nth(1)
    field.fill("")
    with page.expect_response(
        lambda response: response.url.endswith("/api/queue/step-model")
        and response.request.method == "POST"
    ) as response_info:
        field.press("Tab")
    assert response_info.value.ok
    entry = app.store.get_queue_entry(HANDOFF_FILENAME)
    assert step_key not in entry["step_models"]

    page.goto(e2e_page.base)
    expand_row()
    assert page.locator(".queue-step-model").nth(1).input_value() == ""

    # Turning the setting off removes every step model field.
    page.click("#tabSettings")
    toggle = page.locator('[name="enable_step_models"]')
    toggle.wait_for(state="visible")
    toggle.uncheck()
    page.click("#saveBtn")
    page.wait_for_function(
        "document.querySelector('#saveState').textContent === 'All changes saved'"
    )
    assert app.store.get_settings()["enable_step_models"] == "0"

    page.goto(e2e_page.base)
    expand_row()
    assert page.locator(".queue-step-model").count() == 0


def test_queue_github_readonly_roundtrip(e2e_page):
    page, app = e2e_page.page, e2e_page.app
    (e2e_page.handoffs / HANDOFF_FILENAME).write_text(HANDOFF_TEXT, encoding="utf-8")

    page.goto(e2e_page.base)
    row = page.locator(f'.queue-item[data-filename="{HANDOFF_FILENAME}"]')
    row.wait_for(state="visible")
    assert row.locator(".badge", has_text="GitHub RO").count() == 0

    row.locator('[data-act="menu"]').click()
    with page.expect_response(
        lambda response: response.url.endswith("/api/queue/github-readonly")
        and response.request.method == "POST"
    ) as response_info:
        row.locator('[data-act="github-readonly"]').click()
    assert response_info.value.ok
    row.locator(".badge", has_text="GitHub RO").wait_for(state="visible")
    assert app.store.get_queue_entry(HANDOFF_FILENAME)["github_readonly"] is True

    # The flag round-trips through SQLite and survives a reload.
    page.goto(e2e_page.base)
    row = page.locator(f'.queue-item[data-filename="{HANDOFF_FILENAME}"]')
    row.wait_for(state="visible")
    row.locator(".badge", has_text="GitHub RO").wait_for(state="visible")

    # Toggling it off again clears the badge and the stored flag.
    row.locator('[data-act="menu"]').click()
    with page.expect_response(
        lambda response: response.url.endswith("/api/queue/github-readonly")
        and response.request.method == "POST"
    ):
        row.locator('[data-act="github-readonly"]').click()
    row.locator(".badge", has_text="GitHub RO").wait_for(state="detached")
    assert app.store.get_queue_entry(HANDOFF_FILENAME)["github_readonly"] is False