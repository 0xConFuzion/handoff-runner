"""Playwright end-to-end tests for the Settings tab (unsaved-changes guard),
the Plugins tab (workflow toggle, plugin settings modal), and the Hugging
Face model browser with the network layer fully mocked.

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
    provider with a ``config_schema`` (no bundled plugin has one, so the
    Configure modal needs it):
    * toggling the plan-then-code workflow persists ``plan_then_code``;
    * the Configure modal persists ``plugin.echo-tool.*`` settings and the
      enable toggle persists ``plugin.echo-tool.enabled``.
(c) HF browser — ``huggingface.search_models`` / ``model_detail`` are
    monkeypatched with fakes shaped exactly like the real return dicts, so
    the whole flow (search, query filter, detail, recommended file, back)
    runs with no network. The Download buttons are asserted to exist but
    are never clicked, because they would start a real download.
"""
from __future__ import annotations

import pytest

from handoff_runner.integrations import huggingface as hf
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


# -- (c) mocked Hugging Face browser -------------------------------------------

HF_REPOS = [
    {
        "id": "acme/llama-3-8b-gguf",
        "author": "acme",
        "downloads": 5000,
        "likes": 120,
        "pipeline_tag": "text-generation",
        "tags": ["gguf"],
        "last_modified": "2026-11-01T00:00:00Z",
        "gated": False,
        "private": False,
        "library": "gguf",
    },
    {
        "id": "acme/qwen-14b-gguf",
        "author": "acme",
        "downloads": 1200,
        "likes": 40,
        "pipeline_tag": "text-generation",
        "tags": ["gguf"],
        "last_modified": "2026-10-01T00:00:00Z",
        "gated": False,
        "private": False,
        "library": "gguf",
    },
    {
        "id": "gated-org/secret-gguf",
        "author": "gated-org",
        "downloads": 80,
        "likes": 2,
        "pipeline_tag": "text-generation",
        "tags": ["gguf"],
        "last_modified": "2026-09-01T00:00:00Z",
        "gated": True,
        "private": False,
        "library": "gguf",
    },
]


def _fake_search(query: str = "", sort: str = "downloads", skip=0, limit=30):
    """Same shape as huggingface.search_models (see its return dict)."""
    if query.strip():
        needle = query.strip().lower()
        models = [repo for repo in HF_REPOS if needle in repo["id"].lower()]
    else:
        models = list(HF_REPOS)
    return {"models": models, "skip": skip, "limit": limit, "has_more": False}


def _fake_detail(repo_id: str):
    """Same shape as huggingface.model_detail; raises for unknown repos."""
    repo = next((item for item in HF_REPOS if item["id"] == repo_id), None)
    if repo is None:
        raise hf.HuggingFaceError("Model or file not found on Hugging Face.")
    files = [
        {
            "name": "llama-3-8b-q4_k_m.gguf",
            "size": 4_800_000_000,
            "sha256": None,
            "quant": "Q4_K_M",
            "is_mmproj": False,
            "split": False,
            "shard": None,
        },
        {
            "name": "llama-3-8b-iq4_xs.gguf",
            "size": 3_400_000_000,
            "sha256": None,
            "quant": "IQ4_XS",
            "is_mmproj": False,
            "split": False,
            "shard": None,
        },
    ]
    return {
        "id": repo["id"],
        "author": repo["author"],
        "downloads": repo["downloads"],
        "likes": repo["likes"],
        "pipeline_tag": "text-generation",
        "license": "llama3",
        "gated": bool(repo["gated"]),
        "private": False,
        "last_modified": repo["last_modified"],
        "tags": ["gguf"],
        "files": files,
        "recommended": "llama-3-8b-q4_k_m.gguf",
        "url": "https://huggingface.co/" + repo["id"],
        "token_set": False,
    }


def _hf_status(page, text: str, timeout: int = 30_000) -> None:
    page.wait_for_function(
        "(text) => {"
        " const el = document.getElementById('hfStatus');"
        " return !!el && el.textContent === text;"
        "}",
        arg=text,
        timeout=timeout,
    )


def test_hf_browser_mocked(e2e_page, monkeypatch):
    page, app = e2e_page.page, e2e_page.app

    # The fake raises for unknown repos — the app maps that to a 502 error.
    with pytest.raises(hf.HuggingFaceError):
        _fake_detail("no-such/unknown")

    monkeypatch.setattr(hf, "search_models", _fake_search)
    monkeypatch.setattr(hf, "model_detail", _fake_detail)
    external = []
    page.on(
        "request",
        lambda request: external.append(request.url)
        if "huggingface.co" in request.url
        else None,
    )

    # The local engine panel is what hosts the browse button.
    app.store.set_settings({"engine": "local"})
    page.goto(e2e_page.base)
    page.click("#tabSettings")
    page.wait_for_function(
        "document.querySelector('[name=llama_port]') !== null &&"
        " document.querySelector('[name=llama_port]').value === '8090'"
    )
    page.wait_for_selector("#browseModelsBtn", state="visible")

    # Initial search: all three fake repositories, in downloads-descending
    # order (the fake returns its list as-is, like the API sorted by
    # downloads).
    page.click("#browseModelsBtn")
    _hf_status(page, "3 GGUF repositories found.")
    rows = page.locator(".hf-model-row[data-hf-repo]")
    assert rows.count() == 3
    assert rows.nth(0).get_attribute("data-hf-repo") == "acme/llama-3-8b-gguf"
    assert rows.nth(1).get_attribute("data-hf-repo") == "acme/qwen-14b-gguf"
    assert rows.nth(2).get_attribute("data-hf-repo") == "gated-org/secret-gguf"
    assert page.locator(".hf-model-row .hf-badge.is-warn").count() == 1
    # The badge text is uppercased by CSS, so read the DOM text, not the
    # rendered innerText.
    gated_badge = rows.nth(2).locator(".hf-badge.is-warn")
    assert gated_badge.count() == 1
    assert gated_badge.text_content() == "Gated"

    # Query filter narrows the list to the qwen repo.
    page.fill("#hfSearch", "qwen")
    page.click("#hfSearchBtn")
    _hf_status(page, "1 GGUF repositories found.")
    rows = page.locator(".hf-model-row[data-hf-repo]")
    assert rows.count() == 1
    assert rows.nth(0).get_attribute("data-hf-repo") == "acme/qwen-14b-gguf"
    # Let the 350 ms input debounce fire (it re-runs the same search) so it
    # cannot interleave with the detail view.
    page.wait_for_timeout(450)

    # Detail view: license line, two file rows, recommended row, and the
    # Download buttons — which exist but must not be clicked (network).
    rows.nth(0).click()
    _hf_status(page, "Choose a GGUF file to download.")
    assert page.locator("#hfContent h3").inner_text() == "acme/qwen-14b-gguf"
    assert "llama3" in page.locator(".hf-model-head .hint").inner_text()
    assert page.locator(".hf-file-row").count() == 2
    recommended = page.locator(".hf-file-row.is-recommended")
    assert recommended.count() == 1
    assert recommended.locator(".hf-rec").text_content() == "Recommended"
    assert "llama-3-8b-q4_k_m.gguf" in recommended.inner_text()
    assert page.locator("[data-hf-download]").count() == 2

    # Back returns to the (filtered) results list.
    page.click("[data-hf-back]")
    _hf_status(page, "1 GGUF repositories found.")
    assert page.locator(".hf-model-row[data-hf-repo]").count() == 1

    # No real network anywhere.
    assert external == []
