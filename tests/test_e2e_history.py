"""Playwright end-to-end tests for the History tab: the run list, the
detail modal with lazily loaded item logs, log export to a downloaded file,
and run deletion.

A shared helper performs two real UI runs per test — a Custom CLI run that
echoes two markers over ``hist.md``, then a Preview-engine run over
``prev.md`` (``hist.md`` is disabled in the store first, so the second run
covers only the new file). The CLI run is the one whose logs the assertions
inspect; the Preview run is a second row that also gets deleted.
"""
from __future__ import annotations

import pytest

from conftest import wait_for_terminal

pytestmark = pytest.mark.e2e

CLI_TEMPLATE = "echo hist-marker-alpha; echo hist-marker-beta"
PREVIEW_TEXT = "# preview check\npreview-marker-gamma\n"


def _two_runs(page, app, base, handoffs):
    """Run the CLI echo over hist.md, then Preview over prev.md.

    Returns ``(preview_run_id, cli_run_id)`` — newest first.
    """
    # Run 1: Custom CLI over hist.md.
    app.store.set_settings({"engine": "cli", "command_template": CLI_TEMPLATE})
    (handoffs / "hist.md").write_text("# history check\n", encoding="utf-8")
    page.goto(base)
    page.wait_for_selector('.queue-item[data-filename="hist.md"]', state="visible")
    page.click("#globalRunBtn")
    page.wait_for_selector("#runPill.is-success", timeout=30_000)
    wait_for_terminal(page, "hist-marker-beta")

    # Run 2: Preview engine over prev.md only.
    app.store.set_enabled("hist.md", False)
    app.store.set_settings({"engine": "preview"})
    (handoffs / "prev.md").write_text(PREVIEW_TEXT, encoding="utf-8")
    page.reload()
    # The active tab persists in the URL hash; run 1 left us on #runner,
    # so switch back to the queue before interacting with it.
    page.click("#tabQueue")
    page.wait_for_selector('.queue-item[data-filename="prev.md"]', state="visible")
    page.click("#globalRunBtn")
    # The pill already shows run 1's success after the reload, so anchor on
    # run 2's own streamed output before waiting for the finished pill.
    wait_for_terminal(page, "preview-marker-gamma")
    page.wait_for_selector("#runPill.is-success", timeout=30_000)

    runs = app.store.list_runs()
    assert len(runs) == 2
    return runs[0]["id"], runs[1]["id"]


def test_history_detail_lazy_logs(e2e_page):
    page, app = e2e_page.page, e2e_page.app
    preview_id, cli_id = _two_runs(page, app, e2e_page.base, e2e_page.handoffs)

    page.click("#tabHistory")
    rows = page.locator("#historyList [data-run-id]")
    page.wait_for_selector(f'[data-run-id="{preview_id}"]')
    assert rows.count() == 2
    # store.list_runs is newest-first, and the list keeps that order.
    assert rows.nth(0).get_attribute("data-run-id") == str(preview_id)
    assert rows.nth(1).get_attribute("data-run-id") == str(cli_id)

    # Row click opens the wide detail modal for that run.
    page.click(f'[data-run-id="{cli_id}"]')
    item = page.locator(".history-item")
    page.wait_for_selector(".history-item")
    assert page.locator("#modalTitle").inner_text() == f"Run #{cli_id}"
    status = page.locator(".detail-stat", has_text="Status").locator("strong")
    assert status.inner_text() == "success"

    # The single item is collapsed and its log is not loaded yet.
    assert item.count() == 1
    assert item.get_attribute("open") is None
    pre = item.locator("pre")
    assert pre.get_attribute("data-loaded") == "0"
    assert pre.inner_text() == ""

    # Expanding the item fetches exactly its own logs and renders them.
    with page.expect_response(
        lambda response: "/items/" in response.url and response.url.endswith("/logs")
    ) as log_info:
        item.locator("summary").click()
    logs = log_info.value.json()["logs"]
    texts = [entry["text"] for entry in logs]
    assert any("hist-marker-alpha" in text for text in texts)
    assert any("hist-marker-beta" in text for text in texts)
    page.wait_for_function(
        "(text) => {"
        " const p = document.querySelector('.history-item pre');"
        " return !!p && p.textContent.includes(text);"
        "}",
        arg="hist-marker-alpha",
        timeout=30_000,
    )
    assert item.get_attribute("open") is not None
    assert pre.get_attribute("data-loaded") == "1"
    assert "hist-marker-beta" in pre.inner_text()


def test_history_export_download(e2e_page):
    page, app = e2e_page.page, e2e_page.app
    _, cli_id = _two_runs(page, app, e2e_page.base, e2e_page.handoffs)

    page.click("#tabHistory")
    page.wait_for_selector(f'[data-run-id="{cli_id}"]')
    page.click(f'[data-run-id="{cli_id}"]')
    page.wait_for_selector("#exportRunBtn")

    with page.expect_download() as download_info:
        page.click("#exportRunBtn")
    download = download_info.value
    assert download.suggested_filename == f"handoff-run-{cli_id}.log"

    target = e2e_page.tmp / "exported-run.log"
    download.save_as(target)
    content = target.read_text(encoding="utf-8")
    assert f"Handoff Runner — Run #{cli_id}" in content
    assert "Status: success" in content
    assert "=== hist.md [success] ===" in content
    assert "hist-marker-alpha" in content
    assert "hist-marker-beta" in content

    page.get_by_text("Log exported.", exact=True).wait_for(timeout=30_000)


def test_history_delete_run(e2e_page):
    page, app = e2e_page.page, e2e_page.app
    preview_id, cli_id = _two_runs(page, app, e2e_page.base, e2e_page.handoffs)

    page.click("#tabHistory")
    page.wait_for_selector(f'[data-run-id="{preview_id}"]')

    # Delete the newer (preview) run from its row action.
    page.click(f'[data-run-id="{preview_id}"] [data-history-action="delete"]')
    page.wait_for_selector("#confirmAction")
    assert page.locator("#modalTitle").inner_text() == f"Delete run #{preview_id}?"
    assert page.locator("#confirmAction").inner_text() == "Delete run"
    page.click("#confirmAction")
    page.get_by_text(f"Run #{preview_id} deleted.", exact=True).wait_for(timeout=30_000)

    # The row is gone, the CLI run remains, and the database agrees.
    page.wait_for_selector(f'[data-run-id="{preview_id}"]', state="detached")
    assert page.locator(f'[data-run-id="{cli_id}"]').count() == 1
    assert app.store.get_run(preview_id) is None

    # Delete the CLI run too: the empty state is shown.
    page.click(f'[data-run-id="{cli_id}"] [data-history-action="delete"]')
    page.click("#confirmAction")
    page.get_by_text(f"Run #{cli_id} deleted.", exact=True).wait_for(timeout=30_000)
    page.wait_for_selector("#historyEmpty", state="visible")
    assert page.locator("#historyList [data-run-id]").count() == 0
    assert app.store.get_run(cli_id) is None


def test_jump_failure_on_clean_run(e2e_page):
    page, app = e2e_page.page, e2e_page.app
    _, cli_id = _two_runs(page, app, e2e_page.base, e2e_page.handoffs)

    page.click("#tabHistory")
    page.wait_for_selector(f'[data-run-id="{cli_id}"]')
    page.click(f'[data-run-id="{cli_id}"]')
    page.click("#jumpFailureBtn")
    page.get_by_text("This run has no failed steps.", exact=True).wait_for(timeout=30_000)
