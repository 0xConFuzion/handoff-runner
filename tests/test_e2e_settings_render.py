"""Playwright end-to-end: the settings form renders every plain key exactly
once and a plain-field edit survives a save + reload round-trip."""
from __future__ import annotations

import pytest

from handoff_runner.web.settings_schema import ALLOWED_SETTINGS, SETTINGS_SCHEMA

pytestmark = pytest.mark.e2e

# Keys owned by bespoke widgets (engine picker, llama installer, download
# card, backup browser) rather than a plain form control.
CUSTOM_KEYS = {
    field["key"] for field in SETTINGS_SCHEMA if field.get("custom_widget")
}

# Rendered by the llama installer after the model list loads, not present in
# the static markup.
DYNAMIC_KEYS = {"llama_tag", "llama_variant"}


def test_settings_form_renders_each_key_once(e2e_page):
    page = e2e_page.page
    page.goto(e2e_page.base)
    page.click("#tabSettings")
    page.wait_for_selector("#settingsForm")

    expected = sorted(set(ALLOWED_SETTINGS) - CUSTOM_KEYS - DYNAMIC_KEYS)
    counts = page.evaluate(
        """(keys) => {
            const form = document.querySelector('#settingsForm');
            const out = {};
            for (const key of keys) out[key] = form.querySelectorAll('[name="' + key + '"]').length;
            return out;
        }""",
        expected,
    )

    missing = [key for key, count in counts.items() if count == 0]
    duplicated = [key for key, count in counts.items() if count > 1]
    assert not missing, f"missing settings fields: {missing}"
    assert not duplicated, f"duplicated settings fields: {duplicated}"


def test_settings_plain_field_save_roundtrip(e2e_page):
    page, app = e2e_page.page, e2e_page.app
    page.goto(e2e_page.base)
    page.click("#tabSettings")

    box = page.locator('[name="backup_before_run"]')
    box.wait_for(state="visible")
    before = box.is_checked()
    box.set_checked(not before)
    page.click("#saveBtn")
    page.wait_for_function(
        "document.querySelector('#saveState').textContent === 'All changes saved'"
    )
    assert app.store.get_settings()["backup_before_run"] == ("0" if before else "1")

    page.goto(e2e_page.base)
    page.click("#tabSettings")
    box = page.locator('[name="backup_before_run"]')
    box.wait_for(state="visible")
    assert box.is_checked() is (not before)
