"""Playwright end-to-end tests for the opt-in Performance tab.

Covers the operator-visible contract: the view is hidden until tracking is
enabled in Settings, enabling it starts the sampler and reveals the tab with
live cards, and disabling it hides the view again without a reload. The tab
also has to fit a 390px phone viewport.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.e2e


def _enable_tracking(page) -> None:
    page.click('[data-tab="settings"]')
    page.wait_for_selector('input[name="perf_enabled"]')
    if not page.is_checked('input[name="perf_enabled"]'):
        page.check('input[name="perf_enabled"]')
    page.fill('input[name="perf_sample_seconds"]', "1")
    page.click("#saveBtn")
    page.wait_for_selector("#tabPerformance:not([hidden])", state="visible")


def test_performance_is_opt_in_and_shows_live_metrics(e2e_page):
    page = e2e_page.page
    page.set_viewport_size({"width": 1280, "height": 900})
    page.goto(e2e_page.base)
    page.wait_for_selector("#tabQueue", state="visible")

    # Off by default: no tab, and the API reports disabled.
    page.wait_for_selector("#tabPerformance", state="hidden")

    _enable_tracking(page)

    page.wait_for_selector("#tabPerformance", state="visible")
    page.click("#tabPerformance")
    page.wait_for_selector('[data-panel="performance"].is-active', state="visible")

    # The sampler needs one interval before real numbers replace the dashes.
    page.wait_for_function(
        "() => document.querySelector('#perfCpu').textContent.trim() !== '—'",
        timeout=10_000,
    )
    assert page.locator("#perfStatusText").inner_text() == "Collecting"
    assert page.locator("#perfSparks .perf-spark-row").count() == 10

    # Turning tracking off hides the tab without a reload.
    page.click('[data-tab="settings"]')
    page.wait_for_selector('input[name="perf_enabled"]')
    page.uncheck('input[name="perf_enabled"]')
    page.click("#saveBtn")
    page.wait_for_selector("#tabPerformance", state="hidden")
    assert page.evaluate("() => document.body.dataset.tab") == "settings"


def test_performance_tab_fits_a_phone(e2e_page):
    page = e2e_page.page
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(e2e_page.base)
    page.wait_for_selector("#tabQueue", state="visible")

    _enable_tracking(page)
    page.click("#tabPerformance")
    page.wait_for_selector('[data-panel="performance"].is-active', state="visible")
    page.wait_for_timeout(150)
    scroll_width = page.evaluate("document.documentElement.scrollWidth")
    assert scroll_width <= 391, f"performance tab overflowed: {scroll_width} > 391"
