"""Playwright end-to-end tests for the Settings → Backups panel.

The fixture boots the real app under a temp tree; snapshots are written with
the same library the runner uses, then the browser exercises run rows, snapshot
selection, deletion, copy-path, and the restore confirmation modal.
"""
from __future__ import annotations

import pytest

from handoff_runner import backup

pytestmark = pytest.mark.e2e

RUN = "run-000012-20261205-143000"


def _seed_backups(e2e_page) -> None:
    work = e2e_page.tmp / "backup-work"
    work.mkdir()
    (work / "keep.txt").write_text("keep\n", encoding="utf-8")
    (work / "run.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    backup.create_backup(
        work,
        e2e_page.config.BACKUPS_DIR,
        label=f"{RUN}/01-survey",
        run_id=12,
    )
    backup.create_backup(
        work,
        e2e_page.config.BACKUPS_DIR,
        label=f"{RUN}/02-plan",
        run_id=12,
    )


def test_backups_panel_lists_runs_and_deletes_selection(e2e_page):
    _seed_backups(e2e_page)
    page = e2e_page.page
    page.goto(e2e_page.base + "/#settings")

    # The snapshot browser starts collapsed; open it to list runs.
    assert page.locator("#backupsBody").is_hidden()
    page.click("#backupsCollapseBtn")
    assert page.locator("#backupsBody").is_visible()

    page.wait_for_selector(f'.backup-run[data-backup-run="{RUN}"]', timeout=15_000)
    assert page.locator(".backup-snapshot-row").count() == 2
    assert page.locator(f'.backup-run[data-backup-run="{RUN}"]').inner_text().find(RUN) >= 0
    assert "/api/backups" not in page.url  # still the app, not an error page

    # Selection checkboxes must be absent from saveSettings(): no name attr.
    no_names = page.evaluate(
        "() => Array.from(document.querySelectorAll('input[data-backup-check]'))"
        ".every((el) => !el.hasAttribute('name'))"
    )
    assert no_names is True

    first_check = page.locator("input[data-backup-check]").first
    first_check.check()
    delete_button = page.locator("[data-backup-delete-selected]").first
    assert delete_button.is_enabled()
    delete_button.click()

    page.wait_for_selector("#confirmAction")
    page.click("#confirmAction")
    page.wait_for_function(
        "() => document.querySelectorAll('.backup-snapshot-row').length === 1",
        timeout=15_000,
    )
    assert page.locator(".backup-snapshot-row").count() == 1


def test_backups_copy_path_and_restore_requires_confirmation(e2e_page):
    _seed_backups(e2e_page)
    page = e2e_page.page
    page.add_init_script(
        """
        window.__copiedPath = null;
        try {
          Object.defineProperty(navigator, 'clipboard', {
            configurable: true,
            value: { writeText: async (text) => { window.__copiedPath = text; } },
          });
        } catch (error) {
          try {
            navigator.clipboard.writeText = async (text) => { window.__copiedPath = text; };
          } catch (inner) { /* ignore */ }
        }
        """
    )
    page.goto(e2e_page.base + "/#settings")
    page.click("#backupsCollapseBtn")
    page.wait_for_selector(f'.backup-run[data-backup-run="{RUN}"]', timeout=15_000)

    copy_button = page.locator("[data-copy-path]").first
    expected = copy_button.get_attribute("data-copy-path")
    copy_button.click()
    page.wait_for_function(
        "() => window.__copiedPath !== null",
        timeout=10_000,
    )
    assert page.evaluate("() => window.__copiedPath") == expected

    page.locator("[data-backup-restore]").first.click()
    page.wait_for_selector("#restoreConfirm")
    assert page.locator("#restoreConfirm").is_checked() is False
    assert page.locator("#restoreConfirmBtn").is_disabled() is True
    page.locator("#restoreConfirm").check()
    assert page.locator("#restoreConfirmBtn").is_enabled() is True
    page.click("[data-close]")


def test_retention_mode_disables_unused_counter(e2e_page):
    page = e2e_page.page
    page.goto(e2e_page.base + "/#settings")
    page.wait_for_selector("#backupRetentionMode", timeout=15_000)

    assert page.locator("[name=max_backups]").is_disabled() is True
    assert page.locator("[name=backup_retention_days]").is_disabled() is True
    page.select_option("#backupRetentionMode", "keep_last")
    assert page.locator("[name=max_backups]").is_enabled() is True
    assert page.locator("[name=backup_retention_days]").is_disabled() is True
    page.select_option("#backupRetentionMode", "keep_days")
    assert page.locator("[name=max_backups]").is_disabled() is True
    assert page.locator("[name=backup_retention_days]").is_enabled() is True


def test_backups_browser_scrolls_with_many_snapshots(e2e_page):
    work = e2e_page.tmp / "many-work"
    work.mkdir()
    (work / "keep.txt").write_text("keep\n", encoding="utf-8")
    for index in range(10):
        backup.create_backup(
            work,
            e2e_page.config.BACKUPS_DIR,
            label=f"run-{index + 1:06d}-20261205-143000/01-step",
            run_id=index + 1,
        )
    page = e2e_page.page
    page.goto(e2e_page.base + "/#settings")
    page.click("#backupsCollapseBtn")
    page.wait_for_selector(".backup-run")
    metrics = page.evaluate(
        "() => { const el = document.querySelector('#backupsList');"
        " return { client: el.clientHeight, scroll: el.scrollHeight,"
        " overflow: getComputedStyle(el).overflowY }; }"
    )
    assert metrics["overflow"] == "auto"
    assert metrics["scroll"] > metrics["client"]
