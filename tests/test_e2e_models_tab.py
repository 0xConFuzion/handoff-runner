"""Playwright end-to-end tests for the Models tab.

Covers the local GGUF inventory (sizes and the Use action), the model source
browser with the network layer fully mocked, graceful behaviour when every
source is disabled, and token configuration through the plugin modal.
"""
from __future__ import annotations

import pytest

from handoff_runner.plugin_api import ModelSourceError

from auth_util import authenticate

pytestmark = pytest.mark.e2e

MODEL_REPOS = [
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


def _fake_search(query: str = "", sort: str = "downloads", skip=0, limit=30, config=None):
    if query.strip():
        needle = query.strip().lower()
        models = [repo for repo in MODEL_REPOS if needle in repo["id"].lower()]
    else:
        models = list(MODEL_REPOS)
    return {"models": models, "skip": skip, "limit": limit, "has_more": False}


def _fake_detail(repo_id: str, config=None):
    repo = next((item for item in MODEL_REPOS if item["id"] == repo_id), None)
    if repo is None:
        raise ModelSourceError("Model or file not found.")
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


def _model_status(page, text: str, timeout: int = 30_000) -> None:
    page.wait_for_function(
        "(text) => {"
        " const el = document.getElementById('modelStatus');"
        " return !!el && el.textContent === text;"
        "}",
        arg=text,
        timeout=timeout,
    )


def _browse_source(app, monkeypatch):
    source = app.registry.model_source("huggingface")
    assert source is not None, "the bundled Hugging Face plugin must load"
    monkeypatch.setattr(source, "search", _fake_search)
    monkeypatch.setattr(source, "model_detail", _fake_detail)
    return source


def test_models_tab_lists_local_models_with_sizes(e2e_page):
    page, app = e2e_page.page, e2e_page.app
    models_dir = e2e_page.config.MODELS_DIR
    models_dir.mkdir(parents=True, exist_ok=True)
    model = models_dir / "tiny-test-Q4_K_M.gguf"
    model.write_bytes(b"x" * 4096)

    page.goto(e2e_page.base)
    page.click("#tabModels")
    page.wait_for_selector("#modelsLocalList .hf-file-row")

    row = page.locator("#modelsLocalList .hf-file-row").first
    text = row.inner_text()
    assert "tiny-test-Q4_K_M.gguf" in text
    assert "Q4_K_M" in text
    assert "4.0 KB" in text

    row.locator("[data-use-model]").click()
    page.wait_for_function(
        "document.querySelector('[name=model_path]').value.endsWith('tiny-test-Q4_K_M.gguf')"
    )
    # Selecting only marks the form dirty; nothing is persisted yet.
    assert app.store.get_settings()["model_path"] != str(model)


def test_models_tab_browse_mocked(e2e_page, monkeypatch):
    page, app = e2e_page.page, e2e_page.app
    _browse_source(app, monkeypatch)
    external = []
    page.on(
        "request",
        lambda request: external.append(request.url)
        if "huggingface.co" in request.url
        else None,
    )

    page.goto(e2e_page.base)
    page.click("#tabModels")

    _model_status(page, "3 GGUF repositories found.")
    rows = page.locator(".hf-model-row[data-model-repo]")
    assert rows.count() == 3
    assert rows.nth(0).get_attribute("data-model-repo") == "acme/llama-3-8b-gguf"
    assert page.locator(".hf-model-row .hf-badge.is-warn").count() == 1
    assert rows.nth(2).locator(".hf-badge.is-warn").text_content() == "Gated"

    # Query filter narrows the list.
    page.fill("#modelSearch", "qwen")
    page.click("#modelSearchBtn")
    _model_status(page, "1 GGUF repositories found.")
    rows = page.locator(".hf-model-row[data-model-repo]")
    assert rows.count() == 1
    page.wait_for_timeout(450)  # let the input debounce settle

    # Detail view: file sizes, recommended file, and download buttons.
    rows.nth(0).click()
    _model_status(page, "Choose a GGUF file to download.")
    assert page.locator("#modelContent h3").inner_text() == "acme/qwen-14b-gguf"
    assert page.locator(".hf-file-row").count() == 2
    recommended = page.locator(".hf-file-row.is-recommended")
    assert recommended.count() == 1
    assert "llama-3-8b-q4_k_m.gguf" in recommended.inner_text()
    assert "GB" in recommended.inner_text()
    assert page.locator("[data-model-download]").count() == 2

    page.click("[data-model-back]")
    _model_status(page, "1 GGUF repositories found.")
    assert page.locator(".hf-model-row[data-model-repo]").count() == 1
    assert external == []


def test_models_tab_without_sources_still_works(e2e_page):
    page, app = e2e_page.page, e2e_page.app
    app.store.set_settings(
        {"plugin.huggingface.enabled": "0", "plugin.modelscope.enabled": "0"}
    )
    page.goto(e2e_page.base)
    page.click("#tabModels")

    page.wait_for_selector("#modelsNoSources", state="visible")
    assert page.locator("#modelsBrowser").is_hidden()
    # Local model management does not depend on any plugin.
    page.wait_for_selector("#modelsLocalList", state="attached")

    # Direct API calls degrade with a clear error instead of crashing.
    client = app.app.test_client()
    authenticate(client, app)
    response = client.get("/api/model-sources/huggingface/search")
    assert response.status_code == 409


def test_model_source_token_config(e2e_page_temp):
    page, app = e2e_page_temp.page, e2e_page_temp.app
    page.goto(e2e_page_temp.base)
    page.click("#tabSettings")

    page.wait_for_selector('#pluginModelSources [data-plugin-config="huggingface"]')
    page.click('#pluginModelSources [data-plugin-config="huggingface"]')
    page.wait_for_selector("#pluginConfigSave")
    assert page.locator("#modalTitle").inner_text() == "Configure Hugging Face"

    page.fill('[data-plugin-field="token"]', "hf_e2e_token")
    page.click("#pluginConfigSave")
    page.get_by_text("Plugin settings saved.", exact=True).wait_for(timeout=30_000)

    assert app.store.get_settings()["plugin.huggingface.token"] == "hf_e2e_token"


def test_settings_browse_button_opens_models_tab(e2e_page):
    page, app = e2e_page.page, e2e_page.app
    app.store.set_settings({"engine": "local"})
    page.goto(e2e_page.base)
    page.click("#tabSettings")
    page.wait_for_selector("#browseModelsBtn", state="visible")

    page.click("#browseModelsBtn")

    page.wait_for_selector("#tabModels.is-active")
