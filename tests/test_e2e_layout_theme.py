"""Playwright end-to-end tests for the mobile layout and the appearance
(theme) cycle.

(1) Mobile — at a 390x844 viewport (a small phone), every tab renders
    without horizontal overflow, the segmented navigation stretches to
    full width, the global run button stays visible, and the New-handoff
    modal fits inside the viewport.
(2) Theme — the ``#themeBtn`` cycle is system → light → dark → system,
    each step persisted to the ``hr-theme`` preference; in system mode
    the rendered theme follows the OS color scheme; an explicitly chosen
    theme survives a reload because the inline head script applies the
    stored preference before first paint.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.e2e


def _html_theme(page) -> list[str]:
    """Return ``[data-theme-mode, data-theme]`` from the document element."""
    return page.evaluate(
        "() => ["
        " document.documentElement.dataset.themeMode,"
        " document.documentElement.dataset.theme"
        "]"
    )


def test_mobile_390_no_overflow_all_tabs(e2e_page):
    page, app = e2e_page.page, e2e_page.app
    (e2e_page.handoffs / "m.md").write_text("# mobile check\n", encoding="utf-8")

    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(e2e_page.base)
    page.wait_for_selector('.queue-item[data-filename="m.md"]', state="visible")

    # No tab may introduce horizontal overflow at phone width. Allow one
    # pixel of rounding tolerance on the 390px document width.
    for tab in ["queue", "runner", "history", "models", "settings", "plugins"]:
        page.click(f'[data-tab="{tab}"]')
        page.wait_for_selector(f'[data-panel="{tab}"].is-active', state="visible")
        page.wait_for_timeout(120)  # let the fade-up settle before measuring
        scroll_width = page.evaluate("document.documentElement.scrollWidth")
        assert scroll_width <= 391, f"tab {tab}: scrollWidth {scroll_width} > 391"

    # On small screens the segmented nav drops to a full-width row
    # (CSS @760px: order 3, width 100%; topbar padding 16px each side).
    segmented_box = page.locator(".segmented").bounding_box()
    assert segmented_box["width"] >= 358

    # The global run button remains visible in the wrapped topbar.
    page.wait_for_selector("#globalRunBtn", state="visible")

    # The New-handoff trigger lives in the queue hero, so return to the
    # queue tab (the loop above ends on plugins).
    page.click("#tabQueue")
    page.wait_for_selector("#newBtn", state="visible")

    # The New-handoff modal must fit inside the viewport, then close.
    page.click("#newBtn")
    page.wait_for_selector("#modalRoot .modal", state="visible")
    modal_box = page.locator("#modalRoot .modal").bounding_box()
    assert modal_box["width"] <= 390
    page.click("#modalRoot .modal-close")
    page.wait_for_selector("#modalRoot .modal", state="detached")


def test_dark_mode_cycle_and_persistence(e2e_page):
    page, app = e2e_page.page, e2e_page.app
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(e2e_page.base)
    page.wait_for_selector("#themeBtn")

    def stored() -> str | None:
        return page.evaluate("() => localStorage.getItem('hr-theme')")

    # Fresh install: system mode, nothing stored, light rendering (headless
    # Chromium's default color scheme is light).
    assert _html_theme(page) == ["system", "light"]
    assert stored() is None

    # system → light
    page.click("#themeBtn")
    assert _html_theme(page) == ["light", "light"]
    assert stored() == "light"

    # light → dark
    page.click("#themeBtn")
    assert _html_theme(page) == ["dark", "dark"]
    assert stored() == "dark"

    # dark → system
    page.click("#themeBtn")
    assert _html_theme(page) == ["system", "light"]
    assert stored() == "system"

    # In system mode the rendered theme follows the OS color scheme.
    page.emulate_media(color_scheme="dark")
    page.wait_for_function("document.documentElement.dataset.theme === 'dark'")
    page.emulate_media(color_scheme="light")
    page.wait_for_function("document.documentElement.dataset.theme === 'light'")

    # An explicitly chosen theme persists across a reload: the inline head
    # script reads hr-theme before first paint, so the dark theme is
    # applied even before app.js loads.
    page.click("#themeBtn")  # system → light
    page.click("#themeBtn")  # light → dark
    assert _html_theme(page) == ["dark", "dark"]
    assert stored() == "dark"
    page.reload()
    page.wait_for_function(
        "document.documentElement.dataset.themeMode === 'dark' &&"
        " document.documentElement.dataset.theme === 'dark'"
    )
