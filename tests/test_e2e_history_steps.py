"""Playwright end-to-end test for nested sub-steps in the History detail.

A steps-mode handoff is run once with the Preview engine, then its History
detail must render one parent group with three child rows. Each child loads
its own logs lazily, and Re-run must queue the parent handoff once instead of
once per child.
"""
from __future__ import annotations

import time

import pytest

pytestmark = pytest.mark.e2e

HANDOFF_FILENAME = "e2e-history-steps.md"
HANDOFF_TEXT = """# History nested steps

- [ ] First history task
  Details for the first history task.
- [ ] Second history task
  Details for the second history task.
- [ ] Third history task
  Details for the third history task.
"""
TASK_TITLES = ["First history task", "Second history task", "Third history task"]


def _wait_for_new_run(app, before_ids, timeout=30.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for run in app.store.list_runs():
            if run["id"] not in before_ids:
                return run
        time.sleep(0.1)
    pytest.fail("Re-run did not start a new run.")


def test_history_nested_steps_lazy_logs_and_single_rerun(e2e_page):
    page, app = e2e_page.page, e2e_page.app
    app.store.set_settings({"engine": "preview"})
    (e2e_page.handoffs / HANDOFF_FILENAME).write_text(HANDOFF_TEXT, encoding="utf-8")

    page.goto(e2e_page.base)
    row = page.locator(f'.queue-item[data-filename="{HANDOFF_FILENAME}"]')
    row.wait_for(state="visible")
    row.locator('[data-act="steps-preview"]').click()
    page.locator('.queue-steps-head [data-act="steps"]').click()
    row.locator(".badge.is-steps").wait_for(state="visible")
    page.click("#globalRunBtn")
    page.wait_for_selector("#runPill.is-success", timeout=30_000)

    run = app.store.list_runs()[0]
    assert run["total_items"] == 1
    assert run["total_steps"] == 3

    # Open the run detail from History.
    page.click("#tabHistory")
    page.wait_for_selector(f'[data-run-id="{run["id"]}"]')
    page.click(f'[data-run-id="{run["id"]}"]')
    page.wait_for_selector(".history-group")

    groups = page.locator(".history-items .history-group")
    assert groups.count() == 1
    assert groups.locator(".hi-name").inner_text() == HANDOFF_FILENAME
    assert groups.locator(".history-group-count").inner_text() == "3 steps"

    children = page.locator(".history-item.is-substep")
    assert children.count() == 3
    assert children.locator(".hi-name").all_inner_texts() == [
        f"{index}/3 · {title}" for index, title in enumerate(TASK_TITLES, start=1)
    ]

    # Child logs are not loaded until the row is expanded.
    child = children.first
    pre = child.locator("pre")
    assert pre.get_attribute("data-loaded") == "0"
    assert pre.inner_text() == ""

    with page.expect_response(
        lambda response: "/items/" in response.url and response.url.endswith("/logs")
    ) as log_info:
        child.locator("summary").click()
    log_data = log_info.value.json()
    assert log_data["item_id"] == int(child.get_attribute("data-item-id"))
    page.wait_for_function(
        "(text) => {"
        " const p = document.querySelector('.history-item.is-substep pre');"
        " return !!p && p.textContent.includes(text);"
        "}",
        arg=TASK_TITLES[0],
        timeout=30_000,
    )
    assert child.get_attribute("open") is not None
    assert pre.get_attribute("data-loaded") == "1"
    assert TASK_TITLES[0] in pre.inner_text()

    # Re-run queues the top-level handoff once, not once per child step.
    before = {entry["id"] for entry in app.store.list_runs()}
    page.click("#rerunRunBtn")
    new_run = _wait_for_new_run(app, before)
    detail = app.store.get_run(new_run["id"])
    top_level = [item for item in detail["items"] if not item["parent_id"]]
    assert len(top_level) == 1
    assert top_level[0]["filename"] == HANDOFF_FILENAME
    assert detail["total_items"] == 1
    assert detail["total_steps"] == 3
