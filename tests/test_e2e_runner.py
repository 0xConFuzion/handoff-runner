"""Playwright end-to-end tests for the live runner: terminal streaming,
stop of a slow run, and retry of failed handoffs.

Each test boots the real app (shared harness in ``conftest.py``) with the
Custom CLI engine seeded directly in the temp database, then drives the
top-bar Run / Stop / Retry-failed controls in headless Chromium and checks
both the streamed UI and the run recorded in the database.
"""
from __future__ import annotations

import pytest

# The tests/ directory precedes the repo root on sys.path while pytest runs,
# so this is the shared e2e harness in tests/conftest.py.
from conftest import wait_for_terminal

pytestmark = pytest.mark.e2e

CLI_SETTINGS = {"engine": "cli"}


def _seed_cli(app, template: str) -> None:
    """Point the temp app at the Custom CLI engine with a test template."""
    app.store.set_settings({**CLI_SETTINGS, "command_template": template})


def test_cli_terminal_streams_output(e2e_page):
    page = e2e_page.page
    app = e2e_page.app
    _seed_cli(
        app,
        "echo e2e-line-1; echo e2e-line-2; echo done",
    )
    (e2e_page.handoffs / "term.md").write_text("# terminal check\n", encoding="utf-8")

    page.goto(e2e_page.base)
    page.wait_for_selector('.queue-item[data-filename="term.md"]', state="visible")
    page.click("#globalRunBtn")

    # The CLI streams each line into the terminal and the run ends clean.
    # The pill flips in the same task as the final status event, while the
    # terminal lines are flushed on the next animation frame — so wait for
    # the last streamed line before reading the terminal.
    page.wait_for_selector("#runPill.is-success", timeout=30_000)
    wait_for_terminal(page, "done")
    terminal = page.locator("#terminal").inner_text()
    assert "e2e-line-1" in terminal
    assert "e2e-line-2" in terminal
    assert "done" in terminal
    assert page.locator("#runSubtitle").inner_text() == "Everything finished cleanly."
    assert page.locator("#runEngine").inner_text() == "Custom CLI"

    run = app.store.last_run()
    assert run is not None
    assert run["status"] == "success"
    assert run["engine"] == "cli"


def test_stop_cancels_slow_run(e2e_page):
    page = e2e_page.page
    app = e2e_page.app
    _seed_cli(app, "sleep 15; echo never-reached")
    (e2e_page.handoffs / "a.md").write_text("# a\n", encoding="utf-8")
    (e2e_page.handoffs / "b.md").write_text("# b\n", encoding="utf-8")

    page.goto(e2e_page.base)
    page.wait_for_selector('.queue-item[data-filename="a.md"]', state="visible")
    page.click("#globalRunBtn")

    # Stop as soon as the first handoff is actually executing.
    wait_for_terminal(page, "▶ a.md")
    page.click("#globalStopBtn")

    page.wait_for_selector("#runPill.is-cancelled", timeout=30_000)
    assert page.locator("#runSubtitle").inner_text() == (
        "Stopped before the queue finished."
    )
    wait_for_terminal(page, "Stopped by user")
    assert "never-reached" not in page.locator("#terminal").inner_text()

    # The database records the stop: the in-flight item is cancelled, the
    # queued remainder is skipped, and the run itself is cancelled.
    run = app.store.last_run()
    assert run is not None
    assert run["status"] == "cancelled"
    items = {
        entry["filename"]: entry
        for entry in app.store.get_run(run["id"], include_logs=False)["items"]
    }
    assert items["a.md"]["status"] == "cancelled"
    assert items["a.md"]["note"] == "Stopped by user"
    assert items["b.md"]["status"] == "skipped"
    assert items["b.md"]["note"] == "Run cancelled"


def test_retry_failed_step_reruns_only_that_step(e2e_page):
    page = e2e_page.page
    app = e2e_page.app
    # Each step counts its own attempts: step 1 fails once, then succeeds.
    _seed_cli(
        app,
        "f={workdir}/attempt-$HANDOFF_STEP_INDEX; "
        "n=$(cat $f 2>/dev/null || echo 0); n=$((n+1)); echo $n > $f; "
        "echo step-$HANDOFF_STEP_INDEX-attempt-$n; test $n -ge 2",
    )
    (e2e_page.handoffs / "steps.md").write_text(
        "# Plan\n\n- [ ] First step\n- [ ] Second step\n", encoding="utf-8"
    )
    app.store.sync_queue(e2e_page.handoffs)
    app.store.set_queue_mode("steps.md", "steps")

    page.goto(e2e_page.base)
    page.wait_for_selector('.queue-item[data-filename="steps.md"]', state="visible")
    page.click("#globalRunBtn")

    page.wait_for_selector("#runPill.is-failed", timeout=30_000)
    wait_for_terminal(page, "step-1-attempt-1")
    retry_btn = page.locator("#runnerRetryBtn")
    assert retry_btn.is_enabled()
    # Only the failed child is counted, not the parent container.
    assert "(1)" in retry_btn.inner_text()

    retry_btn.click()
    page.wait_for_selector("#runPill.is-success", timeout=30_000)
    wait_for_terminal(page, "step-1-attempt-2")
    assert "step-2" not in page.locator("#terminal").inner_text()

    newest = app.store.list_runs()[0]
    items = app.store.get_run(newest["id"], include_logs=False)["items"]
    children = [item for item in items if item["parent_id"] is not None]
    assert len(children) == 1
    assert children[0]["step_index"] == 1
    assert children[0]["status"] == "success"


def test_retry_whole_handoff_reruns_every_step(e2e_page):
    page = e2e_page.page
    app = e2e_page.app
    _seed_cli(
        app,
        "f={workdir}/attempt-$HANDOFF_STEP_INDEX; "
        "n=$(cat $f 2>/dev/null || echo 0); n=$((n+1)); echo $n > $f; "
        "echo step-$HANDOFF_STEP_INDEX-attempt-$n; "
        "test \"$HANDOFF_STEP_INDEX\" != 1 || test $n -ge 2",
    )
    (e2e_page.handoffs / "steps.md").write_text(
        "# Plan\n\n- [ ] First step\n- [ ] Second step\n", encoding="utf-8"
    )
    app.store.sync_queue(e2e_page.handoffs)
    app.store.set_queue_mode("steps.md", "steps")

    page.goto(e2e_page.base)
    page.wait_for_selector('.queue-item[data-filename="steps.md"]', state="visible")
    page.click("#globalRunBtn")
    page.wait_for_selector("#runPill.is-failed", timeout=30_000)

    page.locator("#retryWholeHandoff").check()
    # The choice survives a reload.
    page.reload()
    page.wait_for_selector("#retryWholeHandoff", state="visible")
    assert page.locator("#retryWholeHandoff").is_checked()

    page.locator("#runnerRetryBtn").click()
    page.wait_for_selector("#runPill.is-success", timeout=30_000)

    newest = app.store.list_runs()[0]
    items = app.store.get_run(newest["id"], include_logs=False)["items"]
    children = [item for item in items if item["parent_id"] is not None]
    assert len(children) == 2


def test_retry_failed_succeeds_on_second_attempt(e2e_page):
    page = e2e_page.page
    app = e2e_page.app
    # The counter file lives in the (writable) workdir: attempt 1 exits
    # non-zero, attempt 2 exits clean — so a retry of the failure succeeds.
    _seed_cli(
        app,
        "n=$(cat {workdir}/e2e-attempts 2>/dev/null || echo 0); "
        "n=$((n+1)); echo $n > {workdir}/e2e-attempts; "
        "echo attempt-$n-for-{filename}; test $n -ge 2",
    )
    (e2e_page.handoffs / "retry.md").write_text("# retry check\n", encoding="utf-8")

    page.goto(e2e_page.base)
    page.wait_for_selector('.queue-item[data-filename="retry.md"]', state="visible")
    page.click("#globalRunBtn")

    page.wait_for_selector("#runPill.is-failed", timeout=30_000)
    wait_for_terminal(page, "attempt-1-for-retry.md")
    retry_btn = page.locator("#runnerRetryBtn")
    assert retry_btn.is_enabled()
    assert "(1)" in retry_btn.inner_text()
    assert "attempt-1-for-retry.md" in page.locator("#terminal").inner_text()

    # Retry starts a new run containing only the failed handoff.
    retry_btn.click()
    page.wait_for_selector("#runPill.is-success", timeout=30_000)
    wait_for_terminal(page, "attempt-2-for-retry.md")
    assert "attempt-2-for-retry.md" in page.locator("#terminal").inner_text()

    runs = app.store.list_runs()
    assert len(runs) == 2
    assert runs[0]["status"] == "success"
    assert runs[0]["engine"] == "cli"
    assert runs[1]["status"] == "failed"
