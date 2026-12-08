"""Unit tests for the bundled ModelScope model source plugin.

The plugin is loaded from ``plugins/modelscope/plugin.py``; ``_get_json`` is
monkeypatched in every test, so nothing touches modelscope.cn. The payload
shapes mirror the public API responses (verified live while writing this).
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PLUGIN_PATH = ROOT / "plugins" / "modelscope" / "plugin.py"


def _load():
    spec = importlib.util.spec_from_file_location("ms_source_test_plugin", PLUGIN_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MS = _load()


def test_source_metadata():
    assert MS.MODEL_SOURCE.id == "modelscope"
    assert MS.MODEL_SOURCE.storage_subdir == "modelscope"
    assert [field["key"] for field in MS.MODEL_SOURCE.config_schema] == ["token"]


def test_token_precedence(monkeypatch):
    monkeypatch.setenv("MODELSCOPE_API_TOKEN", "env-token")
    assert MS.token({"token": "config-token"}) == "config-token"
    assert MS.token({}) == "env-token"


@pytest.mark.parametrize("value", ["", "no-slash", "a/b/c", "a b/c", "../x"])
def test_validate_repo_rejects(value):
    with pytest.raises(MS.ModelScopeError):
        MS.validate_repo(value)


def test_flat_name_keeps_subdirectory_context():
    assert MS._flat_name("BF16/model.gguf") == "BF16__model.gguf"
    assert MS._flat_name("model.gguf") == "model.gguf"


def test_flat_name_rejects_traversal():
    with pytest.raises(MS.ModelScopeError):
        MS._flat_name("../evil.gguf")


def test_file_entry_parses_blob():
    entry = MS._file_entry(
        {
            "Path": "Q4_K_M/model-00001-of-00002.gguf",
            "Name": "model-00001-of-00002.gguf",
            "Type": "blob",
            "Size": 42,
            "Sha256": "AB" * 32,
        }
    )
    assert entry["name"] == "Q4_K_M__model-00001-of-00002.gguf"
    assert entry["path"] == "Q4_K_M/model-00001-of-00002.gguf"
    assert entry["size"] == 42
    assert entry["quant"] == "Q4_K_M"
    assert entry["split"] is True
    assert entry["sha256"] == ("ab" * 32)


def test_file_entry_skips_trees_and_non_gguf():
    assert MS._file_entry({"Path": "dir", "Type": "tree"}) is None
    assert MS._file_entry({"Path": "README.md", "Type": "blob"}) is None


def test_file_download_url_matches_hub_format():
    url = MS.file_download_url("acme/repo", "sub dir/model.gguf")
    assert url.startswith("https://www.modelscope.cn/api/v1/models/acme/repo/repo?")
    assert "Revision=master" in url
    assert "FilePath=sub+dir%2Fmodel.gguf" in url


SEARCH_PAYLOAD = {
    "data": {
        "models": [
            {
                "id": "acme/llama-gguf",
                "downloads": 100,
                "likes": 5,
                "tasks": ["text-generation"],
                "tags": ["library:gguf"],
                "last_modified": "2026-01-01T00:00:00Z",
                "private": False,
                "gated": False,
            }
        ],
        "total_count": 40,
        "page_number": 1,
        "page_size": 1,
    }
}


def test_search_maps_results_and_has_more(monkeypatch):
    calls = []

    def fake_get(url, config=None, timeout=20):
        calls.append(url)
        return SEARCH_PAYLOAD

    monkeypatch.setattr(MS, "_get_json", fake_get)
    data = MS.MODEL_SOURCE.search("qwen", sort="recent", skip=0, limit=1)

    url = calls[0]
    assert "library=gguf" in url
    assert "search=qwen" in url
    assert "sort=last_modified" in url
    assert "page_number=1" in url
    assert data["models"][0]["id"] == "acme/llama-gguf"
    assert data["models"][0]["pipeline_tag"] == "text-generation"
    assert data["has_more"] is True


def test_search_page_number_follows_skip(monkeypatch):
    calls = []
    monkeypatch.setattr(MS, "_get_json", lambda url, config=None, timeout=20: calls.append(url) or SEARCH_PAYLOAD)
    MS.MODEL_SOURCE.search(skip=20, limit=10)
    assert "page_number=3" in calls[0]


DETAIL_PAYLOAD = {
    "Code": 200,
    "Data": {
        "Files": [
            {"Path": "Q8_0.gguf", "Type": "blob", "Size": 900, "Sha256": ""},
            {"Path": "Q4_K_M.gguf", "Type": "blob", "Size": 500, "Sha256": ""},
            {"Path": "split/Q4_K_M-00001-of-00002.gguf", "Type": "blob", "Size": 400, "Sha256": ""},
            {"Path": "split/Q4_K_M-00002-of-00002.gguf", "Type": "blob", "Size": 400, "Sha256": ""},
            {"Path": "mmproj.gguf", "Type": "blob", "Size": 50, "Sha256": ""},
            {"Path": "README.md", "Type": "blob", "Size": 1, "Sha256": ""},
        ]
    },
}


def test_model_detail_filters_sorts_and_recommends(monkeypatch):
    monkeypatch.setattr(MS, "_get_json", lambda url, config=None, timeout=20: DETAIL_PAYLOAD)
    detail = MS.MODEL_SOURCE.model_detail("acme/llama-gguf")

    names = [file["name"] for file in detail["files"]]
    assert "README.md" not in names
    assert detail["recommended"] == "Q4_K_M.gguf"
    assert names.index("Q4_K_M.gguf") < names.index("Q8_0.gguf")
    assert detail["url"] == "https://www.modelscope.cn/models/acme/llama-gguf"


def test_download_plan_uses_original_paths_for_shards(monkeypatch):
    monkeypatch.setattr(MS, "_get_json", lambda url, config=None, timeout=20: DETAIL_PAYLOAD)
    plan = MS.MODEL_SOURCE.download_plan("acme/llama-gguf", "split__Q4_K_M-00002-of-00002.gguf")

    assert [entry["filename"] for entry in plan] == [
        "split__Q4_K_M-00001-of-00002.gguf",
        "split__Q4_K_M-00002-of-00002.gguf",
    ]
    assert plan[0]["primary"] is True
    assert "FilePath=split%2FQ4_K_M-00001-of-00002.gguf" in plan[0]["url"]


def test_download_plan_rejects_projector(monkeypatch):
    monkeypatch.setattr(MS, "_get_json", lambda url, config=None, timeout=20: DETAIL_PAYLOAD)
    with pytest.raises(MS.ModelScopeError, match="projector"):
        MS.MODEL_SOURCE.download_plan("acme/llama-gguf", "mmproj.gguf")
