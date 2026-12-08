"""Playwright end-to-end tests for nested step rows in the live runner.

A steps-mode handoff expands into a parent row plus indented child rows. The
active leaf, step-based progress, and per-row models are all rendered from the
same runner snapshot the SSE stream pushes into the page.
"""
from __future__ import annotations

import time

import pytest

pytestmark = pytest.mark.e2e

HANDOFF_FILENAME = "e2e-run-steps.md"
HANDOFF_TEXT = """# Runner step rows

- [ ] First runner task
  Details for the first runner task.
- [ ] Second runner task
  Details for the second runner task.
- [ ] Third runner task
  Details for the third runner task.
"""
TASK_TITLES = ["First runner task", "Second runner task", "Third runner task"]


def test_nested_step_rows_show_active_leaf_and_step_progress(e2e_page, monkeypatch):
    page, app = e2e_page.page, e2e_page.app

    # Slow the Preview provider enough for the browser to observe the running
    # leaf between SSE item events. The engine is still the real Preview.
    from handoff_runner.providers.preview import PreviewProvider

    original_run = PreviewProvider.run

    def slow_preview(self, ctx, **kwargs):
        time.sleep(0.25)
        return original_run(self, ctx, **kwargs)

    monkeypatch.setattr(PreviewProvider, "run", slow_preview)

    app.store.set_settings({"engine": "preview"})
    (e2e_page.handoffs / HANDOFF_FILENAME).write_text(HANDOFF_TEXT, encoding="utf-8")

    page.goto(e2e_page.base)
    row = page.locator(f'.queue-item[data-filename="{HANDOFF_FILENAME}"]')
    row.wait_for(state="visible")

    # Mark the handoff as steps from the sub-step panel, then start the queue.
    row.locator('[data-act="steps-preview"]').click()
    page.locator('.queue-steps-head [data-act="steps"]').click()
    row.locator(".badge.is-steps").wait_for(state="visible")
    page.click("#globalRunBtn")

    # Progress is reported in steps, including the parent-file layer.
    page.wait_for_function(
        "() => {"
        " const text = document.querySelector('#runSubtitle').textContent;"
        " return /Working through \\d+ of 3 steps/.test(text);"
        "}"
    )
    assert "0 of 1 files" in page.locator("#runSubtitle").inner_text()
    assert page.locator("#runCount").inner_text().endswith("/ 3")

    # The parent row stays a container and carries the child-step badge.
    parent = page.locator("#runItems .run-item:not(.is-substep)").first
    assert parent.locator(".run-item-name").inner_text() == HANDOFF_FILENAME
    assert parent.locator(".run-item-badge").inner_text() == "3 steps"

    # Three indented child rows appear under it, numbered against the parent.
    children = page.locator("#runItems .run-item.is-substep")
    page.wait_for_function(
        "() => document.querySelectorAll('#runItems .run-item.is-substep').length === 3"
    )
    assert children.count() == 3
    child_names = children.locator(".run-item-name").all_inner_texts()
    assert child_names == [
        f"{index}/3 · {title}" for index, title in enumerate(TASK_TITLES, start=1)
    ]
    assert children.first.evaluate(
        "(el) => getComputedStyle(el).paddingLeft"
    ) == "28px"

    # Exactly the running leaf is the current step — never the parent container.
    current = page.locator('#runItems [aria-current="step"]')
    page.wait_for_function(
        "() => document.querySelectorAll('#runItems [aria-current=\"step\"]').length === 1"
    )
    assert current.count() == 1
    assert "is-substep" in (current.get_attribute("class") or "")
    assert "is-running" in (current.get_attribute("class") or "")

    # Step events advance the bar itself (not the parent-file counter).
    page.wait_for_function(
        "() => document.querySelector('#runCount').textContent === '1 / 3'"
        " && document.querySelector('#runPill').classList.contains('is-running')"
    )
    assert page.locator("#runProgress").evaluate("(el) => el.style.width") == "33%"

    # The run finishes cleanly, leaving the full nested tree in place.
    page.wait_for_selector("#runPill.is-success", timeout=30_000)
    assert page.locator("#runItems .run-item.is-substep").count() == 3
    assert page.locator("#runItems .run-item.is-success").count() == 4
