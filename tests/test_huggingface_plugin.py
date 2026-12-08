"""Unit tests for the bundled Hugging Face model source plugin.

The plugin is loaded from ``plugins/huggingface/plugin.py`` the same way the
app's registry loads it. Network calls go through ``_get_json``, which every
test monkeypatches, so nothing here touches huggingface.co.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PLUGIN_PATH = ROOT / "plugins" / "huggingface" / "plugin.py"


def _load():
    spec = importlib.util.spec_from_file_location("hf_source_test_plugin", PLUGIN_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HF = _load()


# -- metadata and input validation ------------------------------------------
def test_source_metadata():
    assert HF.MODEL_SOURCE.id == "huggingface"
    assert HF.MODEL_SOURCE.storage_subdir == "huggingface"
    assert [field["key"] for field in HF.MODEL_SOURCE.config_schema] == ["token"]
    assert HF.MODEL_SOURCE.config_schema[0]["type"] == "secret"


@pytest.mark.parametrize("value", ["acme/model", "a/b", "Org.Name/model_v1"])
def test_validate_repo_accepts(value):
    assert HF.validate_repo(value) == value


@pytest.mark.parametrize("value", ["", "no-slash", "/leading", "a/b/c", "a b/c", "../x"])
def test_validate_repo_rejects(value):
    with pytest.raises(HF.HuggingFaceError):
        HF.validate_repo(value)


def test_safe_name_strips_paths_and_bad_characters():
    assert HF._safe_name("../../etc/passwd") == "passwd"
    assert HF._safe_name("weird:name?.gguf") == "weird-name-.gguf"
    assert HF._safe_name("") == "model.gguf"


# -- token precedence -------------------------------------------------------
def test_token_prefers_plugin_config(monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "env-token")
    assert HF.token({"token": "config-token"}) == "config-token"


def test_token_falls_back_to_environment(monkeypatch):
    monkeypatch.delenv("HUGGING_FACE_HUB_TOKEN", raising=False)
    monkeypatch.setenv("HF_TOKEN", "env-token")
    assert HF.token({}) == "env-token"


def test_token_accepts_hub_token_variable(monkeypatch):
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.setenv("HUGGING_FACE_HUB_TOKEN", "hub-token")
    assert HF.token(None) == "hub-token"


# -- file metadata ----------------------------------------------------------
def test_file_entry_parses_quant_and_shard():
    entry = HF._file_entry(
        {
            "rfilename": "Qwen3-8B-Q4_K_M-00001-of-00002.gguf",
            "lfs": {"size": 123, "sha256": "AB" * 32},
        }
    )
    assert entry["size"] == 123
    assert entry["quant"] == "Q4_K_M"
    assert entry["split"] is True
    assert entry["shard"]["index"] == "00001"
    assert entry["sha256"] == ("ab" * 32)


def test_file_entry_ignores_non_gguf_and_flags_mmproj():
    assert HF._file_entry({"rfilename": "README.md"}) is None
    entry = HF._file_entry({"rfilename": "mmproj-model.gguf"})
    assert entry["is_mmproj"] is True


def test_score_prefers_q4_k_m_and_penalizes_splits():
    base = {"is_mmproj": False, "split": False, "quant": "Q4_K_M"}
    assert HF._score_file(base) > HF._score_file({**base, "quant": "Q8_0"})
    assert HF._score_file({**base, "split": True}) == -1000


def test_shard_group_returns_sorted_family():
    files = [
        {"shard": {"prefix": "m", "count": "00002", "index": "00002"}},
        {"shard": {"prefix": "m", "count": "00002", "index": "00001"}},
        {"shard": {"prefix": "other", "count": "00002", "index": "00001"}},
    ]
    group = HF._shard_group(files, files[0])
    assert [item["shard"]["index"] for item in group] == ["00001", "00002"]


def test_resolve_url_builds_repo_path():
    assert HF._resolve_url("acme/repo", "model.gguf") == (
        "https://huggingface.co/acme/repo/resolve/main/model.gguf"
    )
    with pytest.raises(HF.HuggingFaceError):
        HF._resolve_url("acme/repo", "../evil.gguf")


# -- search / detail / download plan ---------------------------------------
SEARCH_PAYLOAD = [
    {
        "id": "acme/llama-gguf",
        "downloads": 10,
        "likes": 2,
        "pipeline_tag": "text-generation",
        "tags": ["gguf"],
        "lastModified": "2026-01-01",
        "gated": False,
        "private": False,
    }
]

DETAIL_PAYLOAD = {
    "id": "acme/llama-gguf",
    "downloads": 10,
    "likes": 2,
    "pipeline_tag": "text-generation",
    "gated": False,
    "private": False,
    "lastModified": "2026-01-01",
    "tags": ["gguf"],
    "cardData": {"license": "mit"},
    "siblings": [
        {"rfilename": "llama-Q8_0.gguf", "lfs": {"size": 900}},
        {"rfilename": "llama-Q4_K_M.gguf", "lfs": {"size": 500}},
        {"rfilename": "llama-Q4_K_M-00001-of-00002.gguf", "lfs": {"size": 400}},
        {"rfilename": "llama-Q4_K_M-00002-of-00002.gguf", "lfs": {"size": 400}},
        {"rfilename": "mmproj.gguf", "lfs": {"size": 50}},
        {"rfilename": "README.md"},
    ],
}


def test_search_builds_query_and_maps_results(monkeypatch):
    calls = []

    def fake_get(url, config=None, timeout=20):
        calls.append((url, config))
        return SEARCH_PAYLOAD

    monkeypatch.setattr(HF, "_get_json", fake_get)
    data = HF.MODEL_SOURCE.search("qwen", sort="likes", skip=10, limit=5, config={"token": "t"})

    url, config = calls[0]
    assert "search=qwen" in url
    assert "sort=likes" in url
    assert "skip=10" in url
    assert "limit=5" in url
    assert config == {"token": "t"}
    assert data["models"][0]["id"] == "acme/llama-gguf"
    assert data["has_more"] is False


def test_model_detail_sorts_files_and_recommends(monkeypatch):
    monkeypatch.setattr(HF, "_get_json", lambda url, config=None, timeout=20: DETAIL_PAYLOAD)
    detail = HF.MODEL_SOURCE.model_detail("acme/llama-gguf")

    assert detail["license"] == "mit"
    assert detail["recommended"] == "llama-Q4_K_M.gguf"
    names = [file["name"] for file in detail["files"]]
    assert "README.md" not in names
    assert names.index("llama-Q4_K_M.gguf") < names.index("llama-Q8_0.gguf")
    assert detail["files"][-1]["split"] is True


def test_model_detail_rejects_gated_without_token(monkeypatch):
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("HUGGING_FACE_HUB_TOKEN", raising=False)
    payload = {**DETAIL_PAYLOAD, "gated": True}
    monkeypatch.setattr(HF, "_get_json", lambda url, config=None, timeout=20: payload)

    with pytest.raises(HF.HuggingFaceError, match="gated"):
        HF.MODEL_SOURCE.model_detail("acme/llama-gguf")


def test_download_plan_groups_shards_with_primary_first(monkeypatch):
    monkeypatch.setattr(HF, "_get_json", lambda url, config=None, timeout=20: DETAIL_PAYLOAD)
    plan = HF.MODEL_SOURCE.download_plan(
        "acme/llama-gguf", "llama-Q4_K_M-00002-of-00002.gguf"
    )

    assert [entry["filename"] for entry in plan] == [
        "llama-Q4_K_M-00001-of-00002.gguf",
        "llama-Q4_K_M-00002-of-00002.gguf",
    ]
    assert plan[0]["primary"] is True
    assert plan[1]["primary"] is False
    assert plan[0]["size"] == 400


def test_download_plan_rejects_unknown_and_projector(monkeypatch):
    monkeypatch.setattr(HF, "_get_json", lambda url, config=None, timeout=20: DETAIL_PAYLOAD)
    with pytest.raises(HF.HuggingFaceError, match="not part"):
        HF.MODEL_SOURCE.download_plan("acme/llama-gguf", "nope.gguf")
    with pytest.raises(HF.HuggingFaceError, match="projector"):
        HF.MODEL_SOURCE.download_plan("acme/llama-gguf", "mmproj.gguf")
