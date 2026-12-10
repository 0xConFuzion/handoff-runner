"""GPU detection and acceleration recommendations for the llama.cpp installer."""
from __future__ import annotations

import pytest

from handoff_runner.integrations import llama_installer


@pytest.fixture(autouse=True)
def _reset_cache():
    llama_installer._gpu_cache.update({"at": 0.0, "data": None})
    yield
    llama_installer._gpu_cache.update({"at": 0.0, "data": None})


def _detect(monkeypatch, *, gpu_name: str, vulkan: bool, rocm: bool) -> dict:
    monkeypatch.setattr(llama_installer, "_nvidia", lambda: None)
    monkeypatch.setattr(llama_installer, "_lspci_gpu_name", lambda: gpu_name)
    monkeypatch.setattr(llama_installer, "_vulkan_available", lambda: vulkan)
    monkeypatch.setattr(llama_installer, "_rocm_available", lambda: rocm)
    monkeypatch.setattr(llama_installer, "_cuda_toolkit_present", lambda: False)
    monkeypatch.setattr(llama_installer.config, "find_llama_binary", lambda: "")
    monkeypatch.setattr(
        llama_installer,
        "platform_info",
        lambda: {"os": "linux", "arch": "x86_64", "machine": "x86_64", "system": "Linux", "release": "6"},
    )
    return llama_installer.detect_gpu(force=True)


def test_radeon_consumer_prefers_vulkan_over_rocm(monkeypatch):
    gpu = _detect(
        monkeypatch,
        gpu_name="AMD Radeon RX 9070 XT (RDNA4)",
        vulkan=True,
        rocm=True,
    )

    assert gpu["vendor"] == "amd"
    assert gpu["recommended"] == "vulkan"


def test_amd_without_vulkan_falls_back_to_rocm(monkeypatch):
    gpu = _detect(
        monkeypatch,
        gpu_name="AMD Radeon RX 7900 XTX",
        vulkan=False,
        rocm=True,
    )

    assert gpu["recommended"] == "rocm"


def test_instinct_prefers_rocm(monkeypatch):
    gpu = _detect(
        monkeypatch,
        gpu_name="AMD Instinct MI300X",
        vulkan=True,
        rocm=True,
    )

    assert gpu["recommended"] == "rocm"
