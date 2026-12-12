"""Playwright end-to-end tests: edit window functionality.

Tests editing queue items through the edit window, including model and mode changes.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.e2e

HANDOFF_FILENAME = "e2e-edit-test.md"
HANDOFF_TEXT = """# Test Edit Window

This is a test for the edit window functionality.

- [ ] First step
- [ ] Second step
"""


def test_edit_window_model_and_mode_change(e2e_page):
    """Test opening edit window, changing model and mode, saving, then reopening to verify."""
    page, app = e2e_page.page, e2e_page.app
    
    # Create a test handoff file
    (e2e_page.handoffs / HANDOFF_FILENAME).write_text(HANDOFF_TEXT, encoding="utf-8")

    # Navigate to the queue
    page.goto(e2e_page.base)
    
    # Find our test item in the queue
    row = page.locator(f'.queue-item[data-filename="{HANDOFF_FILENAME}"]')
    row.wait_for(state="visible")
    
    # Click on the edit button to open the edit window
    edit_button = row.locator('[data-act="edit"]')
    edit_button.click()
    
    # Wait for the edit modal to appear
    modal = page.locator(".modal.is-active")
    modal.wait_for(state="visible")
    
    # Change the model in the edit form
    model_input = page.locator('[name="model"]')
    model_input.wait_for(state="visible")
    model_input.fill("test-model-123")
    
    # Change the mode to steps
    mode_select = page.locator('[name="mode"]')
    mode_select.wait_for(state="visible")
    mode_select.select_option("steps")
    
    # Save the changes
    save_button = page.locator("#saveHandoffBtn")
    save_button.click()
    
    # Wait for the modal to close and verify the save was successful
    page.wait_for_selector(".modal.is-active", state="detached")
    
    # One compact chip: steps mode wins over the model chip.
    row = page.locator(f'.queue-item[data-filename="{HANDOFF_FILENAME}"]')
    row.wait_for(state="visible")
    assert row.locator(".badge.is-steps").text_content() == "Steps"
    
    # Reopen to verify changes persist
    edit_button.click()
    modal = page.locator(".modal.is-active")
    modal.wait_for(state="visible")
    
    # Verify model is still set correctly
    model_input = page.locator('[name="model"]')
    model_input.wait_for(state="visible")
    assert model_input.input_value() == "test-model-123"
    
    # Verify mode is set correctly  
    mode_select = page.locator('[name="mode"]')
    mode_select.wait_for(state="visible")
    assert mode_select.input_value() == "steps"
    
    # Close modal without saving to avoid interfering with other tests
    page.locator("#cancelEditBtn").click()
    page.wait_for_selector(".modal.is-active", state="detached")


def test_edit_window_step_model_change(e2e_page):
    """The steps panel is read-only; step models live in the Edit window."""
    page, app = e2e_page.page, e2e_page.app

    (e2e_page.handoffs / HANDOFF_FILENAME).write_text(HANDOFF_TEXT, encoding="utf-8")

    page.goto(e2e_page.base)
    page.click("#tabSettings")
    toggle = page.locator('[name="enable_step_models"]')
    toggle.wait_for(state="visible")
    toggle.check()
    page.click("#saveBtn")
    page.wait_for_function(
        "document.querySelector('#saveState').textContent === 'All changes saved'"
    )
    page.click("#tabQueue")

    row = page.locator(f'.queue-item[data-filename="{HANDOFF_FILENAME}"]')
    row.wait_for(state="visible")
    row.locator('[data-act="steps-preview"]').click()
    page.wait_for_selector(".queue-steps")
    page.wait_for_function(
        "(count) => document.querySelectorAll('.queue-steps .queue-step').length === count",
        arg=2,
    )
    # No editable step-model inputs in the panel.
    assert page.locator(".queue-step-model").count() == 0

    # The Edit window owns the step-model inputs.
    row.locator('[data-act="edit"]').click()
    modal = page.locator(".modal.is-active")
    modal.wait_for(state="visible")
    fields = modal.locator('[name^="step_model:"]')
    assert fields.count() == 2
    step_key = fields.first.get_attribute("name").split("step_model:", 1)[1]
    fields.first.fill("step-model-1")
    modal.locator("#saveHandoffBtn").click()
    page.wait_for_selector(".modal.is-active", state="detached")

    entry = app.store.get_queue_entry(HANDOFF_FILENAME)
    assert entry["step_models"][step_key]["model"] == "step-model-1"


def test_edit_window_save_path_regression(e2e_page):
    """Test that save path regressions don't occur - changes should be persisted properly."""
    page, app = e2e_page.page, e2e_page.app
    
    # Create a test handoff file
    (e2e_page.handoffs / HANDOFF_FILENAME).write_text(HANDOFF_TEXT, encoding="utf-8")

    # Navigate to the queue
    page.goto(e2e_page.base)
    
    # Find our test item in the queue
    row = page.locator(f'.queue-item[data-filename="{HANDOFF_FILENAME}"]')
    row.wait_for(state="visible")
    
    # Click on the edit button to open the edit window
    edit_button = row.locator('[data-act="edit"]')
    edit_button.click()
    
    # Wait for the edit modal to appear
    modal = page.locator(".modal.is-active")
    modal.wait_for(state="visible")
    
    # Change the model in the edit form
    model_input = page.locator('[name="model"]')
    model_input.wait_for(state="visible")
    model_input.fill("regression-test-model")
    
    # Save the changes
    save_button = page.locator("#saveHandoffBtn")
    save_button.click()
    
    # Wait for the modal to close and verify the save was successful
    page.wait_for_selector(".modal.is-active", state="detached")
    
    # Reload the page to make sure changes persist
    page.goto(e2e_page.base)
    
    # Find our test item in the queue again
    row = page.locator(f'.queue-item[data-filename="{HANDOFF_FILENAME}"]')
    row.wait_for(state="visible")
    
    # Verify the model was saved by checking the queue item
    assert row.locator(".badge.is-model").text_content() == "regression-test-model"
    
    # Reopen edit window to verify persistence
    edit_button = row.locator('[data-act="edit"]')
    edit_button.click()
    
    # Wait for the edit modal to appear
    modal = page.locator(".modal.is-active")
    modal.wait_for(state="visible")
    
    # Verify model value is preserved in edit form
    model_input = page.locator('[name="model"]')
    model_input.wait_for(state="visible")
    assert model_input.input_value() == "regression-test-model"
    
    # Close modal without saving to avoid interfering with other tests
    page.locator("#cancelEditBtn").click()
    page.wait_for_selector(".modal.is-active", state="detached")

def test_edit_window_step_models_persist(e2e_page):
    """Step-model overrides are edited in the Edit window and persist."""
    page, app = e2e_page.page, e2e_page.app

    (e2e_page.handoffs / HANDOFF_FILENAME).write_text(HANDOFF_TEXT, encoding="utf-8")

    page.goto(e2e_page.base)
    page.click("#tabSettings")
    toggle = page.locator('[name="enable_step_models"]')
    toggle.wait_for(state="visible")
    toggle.check()
    page.click("#saveBtn")
    page.wait_for_function(
        "document.querySelector('#saveState').textContent === 'All changes saved'"
    )
    page.click("#tabQueue")

    row = page.locator(f'.queue-item[data-filename="{HANDOFF_FILENAME}"]')
    row.wait_for(state="visible")
    row.locator('[data-act="edit"]').click()
    modal = page.locator(".modal.is-active")
    modal.wait_for(state="visible")

    fields = modal.locator('[name^="step_model:"]')
    assert fields.count() == 2
    step_key = fields.first.get_attribute("name").split("step_model:", 1)[1]
    fields.first.fill("step-model-1")
    modal.locator("#saveHandoffBtn").click()
    page.wait_for_selector(".modal.is-active", state="detached")

    entry = app.store.get_queue_entry(HANDOFF_FILENAME)
    assert entry["step_models"][step_key]["model"] == "step-model-1"

    # Reopen the window: the saved value is shown again.
    row.locator('[data-act="edit"]').click()
    modal = page.locator(".modal.is-active")
    modal.wait_for(state="visible")
    assert modal.locator('[name="step_model:' + step_key + '"]').input_value() == "step-model-1"
    modal.locator("#cancelEditBtn").click()
    page.wait_for_selector(".modal.is-active", state="detached")
