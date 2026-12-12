"""Playwright end-to-end tests for the Settings tab (unsaved-changes guard),
and the Plugins tab (workflow toggle, plugin settings modal).

(a) Dirty guard — the unsaved-settings dialogs:
    * starting a run with unsaved changes offers "Run with saved"; the run
      proceeds with the saved configuration, switches straight to the
      runner tab without a second dialog, and the dirty values stay on
      screen, unpersisted;
    * leaving the tab offers save/discard, each persisted (or reverted)
      correctly;
    * a provider's "Configure in Plugins" button (temp app variant, which
      has an external provider) raises the guard instead of silently
      opening its modal on top of it.
(b) Plugins — the temp app variant whose plugin dir adds an echo-tool
    provider with a ``config_schema`` (the Configure modal is exercised
    through it):
    * toggling the plan-then-code workflow persists ``plan_then_code``;
    * the Configure modal persists ``plugin.echo-tool.*`` settings and the
      enable toggle persists ``plugin.echo-tool.enabled``.
"""
from __future__ import annotations

import pytest

from conftest import wait_for_terminal

pytestmark = pytest.mark.e2e

DIRTY_TIMEOUT = "900"
GREETING = "hello e2e"


# -- (a) unsaved-settings guard ----------------------------------------------


def test_dirty_run_dialog_runs_with_saved(e2e_page):
    page, app = e2e_page.page, e2e_page.app
    app.store.set_settings({"engine": "preview"})
    (e2e_page.handoffs / "d.md").write_text("# dirty check\n", encoding="utf-8")

    page.goto(e2e_page.base)
    page.wait_for_selector('.queue-item[data-filename="d.md"]', state="visible")

    # Make the form dirty without saving.
    page.click("#tabSettings")
    page.wait_for_function(
        "document.querySelector('[name=llama_port]') !== null &&"
        " document.querySelector('[name=llama_port]').value === '8090'"
    )
    # per_file_timeout sits in the always-visible workspace card (the
    # command_template textarea only exists in the CLI engine panel, which is
    # hidden for the preview engine).
    page.fill("[name=per_file_timeout]", DIRTY_TIMEOUT)

    # The global run button must not start the run while the form is dirty.
    page.click("#globalRunBtn")
    page.wait_for_selector("#runWithSavedBtn")
    assert page.locator("#modalTitle").inner_text() == "Unsaved settings"
    page.click("#runWithSavedBtn")

    # The run starts with the saved settings and switches straight to the
    # runner tab — startRun() knows the dirty dialog was already answered,
    # so no second "Unsaved settings" dialog may appear.
    page.wait_for_selector("#modalRoot .modal", state="detached")
    page.wait_for_selector("#tabRunner.is-active")
    page.wait_for_selector("#runPill.is-success")
    wait_for_terminal(page, "▶ d.md")
    assert page.locator("#runEngine").inner_text() == "Preview"

    # The dirty value is still on screen and was never persisted.
    assert page.locator("[name=per_file_timeout]").input_value() == DIRTY_TIMEOUT
    assert app.store.get_settings()["per_file_timeout"] != DIRTY_TIMEOUT
    last = app.store.last_run()
    assert last["status"] == "success"
    assert last["engine"] == "preview"

    # The dirty state was preserved, not consumed by the tab switch: back in
    # Settings the unsaved value is still on screen, and leaving Settings
    # again raises the guard.
    page.click("#tabSettings")
    page.wait_for_selector("#tabSettings.is-active")
    assert page.locator("[name=per_file_timeout]").input_value() == DIRTY_TIMEOUT
    page.click("#tabQueue")
    page.wait_for_selector("#saveAndLeaveBtn")
    assert page.locator("#modalTitle").inner_text() == "Unsaved settings"
    page.click("#modalRoot .modal-close")
    page.wait_for_selector("#modalRoot .modal", state="detached")


def test_dirty_tab_switch_save_and_discard(e2e_page):
    page, app = e2e_page.page, e2e_page.app

    # The port field lives in the local engine panel; seed that engine so it
    # is visible (the fresh-install default engine depends on detect_clis()).
    app.store.set_settings({"engine": "local"})
    page.goto(e2e_page.base)
    page.click("#tabSettings")
    page.wait_for_function(
        "document.querySelector('[name=llama_port]') !== null &&"
        " document.querySelector('[name=llama_port]').value === '8090'"
    )

    # Save & continue: the changed port is persisted and the tab switch goes
    # ahead.
    page.fill("[name=llama_port]", "9999")
    page.click("#tabQueue")
    page.wait_for_selector("#saveAndLeaveBtn")
    page.click("#saveAndLeaveBtn")
    page.wait_for_selector("#tabQueue.is-active")
    assert app.store.get_settings()["llama_port"] == "9999"

    # Discard changes: the new edit is reverted to the saved value.
    page.click("#tabSettings")
    page.wait_for_function(
        "document.querySelector('[name=llama_port]').value === '9999'"
    )
    page.fill("[name=llama_port]", "7777")
    page.click("#tabRunner")
    page.wait_for_selector("#discardAndLeaveBtn")
    page.click("#discardAndLeaveBtn")
    page.wait_for_selector("#tabRunner.is-active")
    assert app.store.get_settings()["llama_port"] == "9999"

    # Back in Settings the form shows the saved value.
    page.click("#tabSettings")
    page.wait_for_function(
        "document.querySelector('[name=llama_port]').value === '9999'"
    )


def test_unchanged_edit_does_not_raise_the_dirty_guard(e2e_page):
    page, app = e2e_page.page, e2e_page.app
    app.store.set_settings({"engine": "local"})
    page.goto(e2e_page.base)
    page.click("#tabSettings")
    page.wait_for_function(
        "document.querySelector('[name=llama_port]') !== null &&"
        " document.querySelector('[name=llama_port]').value === '8090'"
    )

    # Edit and then restore the value: the form matches the saved state again.
    page.fill("[name=llama_port]", "9999")
    page.fill("[name=llama_port]", "8090")
    assert "All changes saved" in page.locator("#saveState").inner_text()

    # Leaving Settings must not raise the unsaved-changes dialog.
    page.click("#tabQueue")
    page.wait_for_selector("#tabQueue.is-active")
    assert page.locator("#modalTitle").count() == 0


def test_container_shows_bubblewrap_controls(e2e_page, monkeypatch):
    from handoff_runner import sandbox

    monkeypatch.setattr(sandbox, "in_container", lambda: True)
    page = e2e_page.page
    page.goto(e2e_page.base)
    page.click("#tabSettings")
    page.wait_for_selector("#sandboxRow", state="attached")
    state = page.evaluate(
        "() => fetch('/api/state').then((r) => r.json()).then((d) => d.sandbox)"
    )
    assert state["container"] is True
    # Confinement is enforced per command inside containers as well, so the
    # controls stay visible instead of being hidden.
    assert page.locator("#sandboxRow").is_visible()
    assert page.locator("#sandboxNote").is_visible()
    assert "bubblewrap" in page.locator("#sandboxNote").inner_text()


def test_configure_button_keeps_dirty_guard(e2e_page_temp):
    page, app = e2e_page_temp.page, e2e_page_temp.app

    # "Configure in Plugins" lives on the external provider's engine panel;
    # the temp app's echo-tool is the only non-bundled provider, so seed its
    # engine to make the panel visible.
    app.store.set_settings({"engine": "echo-tool"})
    page.goto(e2e_page_temp.base)
    page.click("#tabSettings")
    page.wait_for_function(
        "document.querySelector('[name=llama_port]') !== null &&"
        " document.querySelector('[name=llama_port]').value === '8090'"
    )
    page.fill("[name=per_file_timeout]", DIRTY_TIMEOUT)
    assert page.locator("#discardBtn").is_enabled()  # form is dirty

    # While dirty, Configure must raise the guard dialog and must NOT open
    # the plugin config modal on top of it (the modal would replace the
    # dialog and silently defeat the guard).
    page.click('[data-plugin-configure="echo-tool"]')
    page.wait_for_selector("#saveAndLeaveBtn")
    assert page.locator("#modalTitle").inner_text() == "Unsaved settings"
    page.wait_for_timeout(250)  # longer than the 100 ms config-modal delay
    assert page.locator("#pluginConfigSave").count() == 0
    page.click("#modalRoot .modal-close")
    page.wait_for_selector("#modalRoot .modal", state="detached")
    assert page.locator("#tabSettings").evaluate(
        "el => el.classList.contains('is-active')"
    )

    # After saving, the same click switches tabs and opens the config modal.
    page.click("#saveBtn")
    page.wait_for_function(
        "document.querySelector('#saveState').textContent === 'All changes saved'"
    )
    page.click('[data-plugin-configure="echo-tool"]')
    page.wait_for_selector("#tabPlugins.is-active")
    page.wait_for_selector("#pluginConfigSave")


# -- (b) plugins --------------------------------------------------------------


def test_workflow_toggle(e2e_page_temp):
    page, app = e2e_page_temp.page, e2e_page_temp.app

    page.goto(e2e_page_temp.base)
    page.click("#tabPlugins")
    page.wait_for_selector('#pluginWorkflows [data-plugin-toggle="plan-then-code"]')

    toggle = page.locator('#pluginWorkflows [data-plugin-toggle="plan-then-code"]')
    row = page.locator("#pluginWorkflows .plugin-row", has_text="Plan then code")
    # A fresh install ships plan_then_code="0", so the workflow starts
    # disabled (the manifest's enabled_by_default does not apply to it).
    assert app.store.get_settings()["plan_then_code"] == "0"
    assert not toggle.is_checked()
    assert row.evaluate("el => el.classList.contains('is-disabled')")

    toggle.click()
    page.get_by_text("Enabled plan-then-code.", exact=True).wait_for(timeout=30_000)
    assert not row.evaluate("el => el.classList.contains('is-disabled')")
    assert app.store.get_settings()["plan_then_code"] == "1"

    toggle.click()
    page.get_by_text("Disabled plan-then-code.", exact=True).wait_for(timeout=30_000)
    assert row.evaluate("el => el.classList.contains('is-disabled')")
    assert app.store.get_settings()["plan_then_code"] == "0"

    # The workflow toggle lives only in the workflows section, never in the
    # provider list.
    assert page.locator(
        '#pluginProviders [data-plugin-toggle="plan-then-code"]'
    ).count() == 0


def test_plugin_config_modal(e2e_page_temp):
    page, app = e2e_page_temp.page, e2e_page_temp.app

    page.goto(e2e_page_temp.base)
    page.click("#tabPlugins")
    page.wait_for_selector('#pluginProviders [data-plugin-config="echo-tool"]')

    row = page.locator("#pluginProviders .plugin-row", has_text="Echo tool")
    assert row.locator('[data-plugin-toggle="echo-tool"]').count() == 1

    # The Configure modal is generated from the plugin's config_schema.
    row.locator('[data-plugin-config="echo-tool"]').click()
    page.wait_for_selector("#pluginConfigSave")
    assert page.locator("#modalTitle").inner_text() == "Configure Echo tool"
    page.fill('[data-plugin-field="greeting"]', GREETING)
    page.locator('[data-plugin-field="loud"]').click()
    page.click("#pluginConfigSave")
    page.get_by_text("Plugin settings saved.", exact=True).wait_for(timeout=30_000)

    settings = app.store.get_settings()
    assert settings["plugin.echo-tool.greeting"] == GREETING
    assert settings["plugin.echo-tool.loud"] == "1"

    # Disabling the plugin persists the enabled flag and marks the row.
    row.locator('[data-plugin-toggle="echo-tool"]').click()
    page.get_by_text("Disabled echo-tool.", exact=True).wait_for(timeout=30_000)
    assert row.evaluate("el => el.classList.contains('is-disabled')")
    assert app.store.get_settings()["plugin.echo-tool.enabled"] == "0"


def test_tool_source_plugin_row_and_config(e2e_page):
    """A bundled MCP tool source renders, configures, and toggles."""
    page, app = e2e_page.page, e2e_page.app

    page.goto(e2e_page.base)
    page.click("#tabPlugins")
    page.wait_for_selector('#pluginToolSources [data-plugin-toggle="mcp-context7"]')

    row = page.locator("#pluginToolSources .plugin-row", has_text="Context7")
    assert row.locator(".plugin-badge", has_text="Tool source").count() == 1
    # The schema default endpoint counts as configured; the server is not started.
    assert "HTTP · https://mcp.context7.com/mcp" in row.inner_text()
    assert row.evaluate("el => el.classList.contains('is-disabled')")

    # Configure the endpoint through the schema-driven modal.
    row.locator('[data-plugin-config="mcp-context7"]').click()
    page.wait_for_selector("#pluginConfigSave")
    assert page.locator("#modalTitle").inner_text() == "Configure Context7"
    page.fill('[data-plugin-field="url"]', "http://127.0.0.1:9999/mcp")
    page.click("#pluginConfigSave")
    page.get_by_text("Plugin settings saved.", exact=True).wait_for(timeout=30_000)
    assert (
        app.store.get_settings()["plugin.mcp-context7.url"]
        == "http://127.0.0.1:9999/mcp"
    )

    row = page.locator("#pluginToolSources .plugin-row", has_text="Context7")
    assert "HTTP · http://127.0.0.1:9999/mcp" in row.inner_text()

    # Enable it: the flag persists even though the server is never started.
    row.locator('[data-plugin-toggle="mcp-context7"]').click()
    page.get_by_text("Enabled mcp-context7.", exact=True).wait_for(timeout=30_000)
    assert app.store.get_settings()["plugin.mcp-context7.enabled"] == "1"


def test_tool_source_env_is_a_masked_secret_textarea(e2e_page):
    """The stdio env block is multiline, saved, and never returned to the page."""
    page, app = e2e_page.page, e2e_page.app

    page.goto(e2e_page.base)
    page.click("#tabPlugins")
    page.wait_for_selector('#pluginToolSources [data-plugin-toggle="mcp-github"]')

    row = page.locator("#pluginToolSources .plugin-row", has_text="GitHub")
    row.locator('[data-plugin-config="mcp-github"]').click()
    page.wait_for_selector("#pluginConfigSave")
    env = page.locator('[data-plugin-field="env"]')
    assert env.evaluate("el => el.tagName") == "TEXTAREA"
    assert env.input_value() == ""

    env.fill("GITHUB_PERSONAL_ACCESS_TOKEN=ghp_e2e_secret")
    page.click("#pluginConfigSave")
    page.get_by_text("Plugin settings saved.", exact=True).wait_for(timeout=30_000)
    assert (
        app.store.get_settings()["plugin.mcp-github.env"]
        == "GITHUB_PERSONAL_ACCESS_TOKEN=ghp_e2e_secret"
    )

    # Reopening shows a blank field and a "saved secret" hint, not the value.
    row = page.locator("#pluginToolSources .plugin-row", has_text="GitHub")
    row.locator('[data-plugin-config="mcp-github"]').click()
    page.wait_for_selector("#pluginConfigSave")
    env = page.locator('[data-plugin-field="env"]')
    assert env.input_value() == ""
    assert "Saved secret" in (env.get_attribute("placeholder") or "")


# -- (c) per-machine model profiles ------------------------------------------


def test_model_profile_fills_fields_and_saves(e2e_page):
    import json

    page, app = e2e_page.page, e2e_page.app
    app.store.set_settings({"engine": "preview"})

    data_dir = e2e_page.config.DATA_DIR
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "model-profiles.json").write_text(
        json.dumps(
            {
                "profiles": {
                    "lmstudio": {
                        "label": "LM Studio",
                        "engine": "api",
                        "settings": {
                            "api_base_url": "http://127.0.0.1:1234",
                            "api_model": "qwen3-coder",
                            "api_plan_model": "qwen3-8b",
                        },
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    page.goto(e2e_page.base)
    page.click("#tabSettings")
    page.wait_for_selector("#modelProfileSelect")
    page.click("#modelProfileReload")
    page.wait_for_function(
        "document.querySelector('#modelProfileSelect option[value=lmstudio]') !== null"
    )

    page.check("[name=plan_then_code]")
    page.select_option("#modelProfileSelect", "lmstudio")

    assert page.input_value("#engineInput") == "api"
    assert page.input_value("[name=api_model]") == "qwen3-coder"
    assert page.locator("[name=api_plan_model]").is_visible()
    assert page.input_value("[name=api_plan_model]") == "qwen3-8b"

    page.click("#saveBtn")
    page.wait_for_function(
        "document.querySelector('#saveState').textContent === 'All changes saved'"
    )
    saved = app.store.get_settings()
    assert saved["engine"] == "api"
    assert saved["api_model"] == "qwen3-coder"
    assert saved["api_plan_model"] == "qwen3-8b"
