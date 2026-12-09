"""The llama.cpp install start/cancel routes and install generations.

Covers fix plan step 7: the routes must treat ``cancelling`` as active (a
worker that is still unwinding blocks replacement starts, and a duplicate
cancel must not fail), and a delayed completion of a replaced install
generation must not re-apply settings, stop the model server, or publish
``done`` over the replacement's state. The shared cancel event is never
replaced at runtime (``app.py`` re-exports it at import time), so the guard
that keeps generations from overlapping is what makes clearing it safe.
"""
from __future__ import annotations

import sys
import threading
import time

import pytest

from handoff_runner.integrations import llama_installer
from handoff_runner.integrations.downloads import DownloadCancelled

from auth_util import authenticate


@pytest.fixture()
def api_client(tmp_path, monkeypatch):
    from handoff_runner import config

    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data" / "app.db")
    monkeypatch.setattr(config, "HANDOFFS_DIR", tmp_path / "handoffs")
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    monkeypatch.setattr(config, "BACKUPS_DIR", tmp_path / "data" / "backups")
    monkeypatch.setattr(config, "TOOLS_DIR", tmp_path / "data" / "tools")

    sys.modules.pop("app", None)
    import app as app_module

    handoffs = tmp_path / "handoffs"
    handoffs.mkdir(parents=True, exist_ok=True)
    app_module.store.set_settings(
        {"handoff_dir": str(handoffs), "workdir": str(tmp_path), "engine": "preview"}
    )
    with app_module.app.test_client() as test_client:
        authenticate(test_client, app_module)
        yield test_client, app_module, tmp_path
    sys.modules.pop("app", None)


def _wait_status(client, predicate, timeout: float = 15.0) -> dict:
    deadline = time.time() + timeout
    last: dict | None = None
    while time.time() < deadline:
        last = client.get("/api/llama/install/status").get_json()
        if predicate(last):
            return last
        time.sleep(0.02)
    raise AssertionError(f"timed out; last status {last}")


def _instant_install_variant(variant, progress=None, cancel_event=None, force=False):
    if progress:
        progress({"state": "downloading", "percent": 50})
    return {
        "binary": f"/fake/llama-{variant}",
        "tag": "v1",
        "bytes": 10,
        "label": variant,
        "verification": {},
    }


def test_start_while_cancelling_is_rejected(api_client, monkeypatch):
    """Cancel/restart cannot create two active install workers."""
    client, app_module, tmp_path = api_client

    def blocking_install_variant(variant, progress=None, cancel_event=None, force=False):
        if progress:
            progress({"state": "downloading", "percent": 20})
        # Hold the worker in "downloading" until the cancel event is set,
        # then unwind exactly like a cancelled download.
        if cancel_event is not None:
            cancel_event.wait(timeout=30)
        raise DownloadCancelled("cancelled by test")

    monkeypatch.setattr(llama_installer, "install_variant", blocking_install_variant)
    monkeypatch.setattr(llama_installer, "detect_gpu", lambda force=False: {})

    response = client.post("/api/llama/install", json={"variant": "cpu"})
    assert response.status_code == 202
    _wait_status(client, lambda s: s["state"] == "downloading")

    response = client.post("/api/llama/install/cancel")
    assert response.status_code == 202
    assert response.get_json()["state"] == "cancelling"

    # A duplicate cancel while cancelling must not fail.
    response = client.post("/api/llama/install/cancel")
    assert response.status_code == 202
    assert response.get_json()["state"] == "cancelling"

    # The previous worker is still unwinding: a replacement must be
    # rejected with the original message.
    response = client.post("/api/llama/install", json={"variant": "cpu"})
    assert response.status_code == 409
    assert response.get_json()["error"] == "A llama.cpp install is already in progress."

    status = _wait_status(client, lambda s: s["state"] == "cancelled")
    assert "Partial download data" in status["message"]

    # Once the previous worker is terminal a new install may start.
    monkeypatch.setattr(llama_installer, "install_variant", _instant_install_variant)
    response = client.post("/api/llama/install", json={"variant": "cpu"})
    assert response.status_code == 202
    status = _wait_status(client, lambda s: s["state"] == "done")
    assert status["variant"] == "cpu"


def test_stale_generation_cannot_finalize_install(api_client, monkeypatch):
    """A delayed completion of an old generation is ignored.

    The route guard keeps generations from overlapping through the public
    API, so the stale worker is driven directly, exactly as an abandoned
    thread would run: its progress publishes and its finalization (settings,
    model stop, "done") must be dropped because a newer generation owns the
    installer state.
    """
    client, app_module, tmp_path = api_client
    from handoff_runner.web.routes import installer as installer_module

    stops = []
    monkeypatch.setattr(app_module.deps.manager.llama, "stop", lambda: stops.append(1))
    monkeypatch.setattr(llama_installer, "detect_gpu", lambda force=False: {})
    monkeypatch.setattr(llama_installer, "install_variant", _instant_install_variant)

    # Generation 1 (cpu) completes, then generation 2 (gpu) completes.
    response = client.post("/api/llama/install", json={"variant": "cpu"})
    assert response.status_code == 202
    _wait_status(client, lambda s: s["state"] == "done" and s["variant"] == "cpu")
    response = client.post("/api/llama/install", json={"variant": "gpu"})
    assert response.status_code == 202
    _wait_status(client, lambda s: s["state"] == "done" and s["variant"] == "gpu")
    assert app_module.store.get_settings()["llama_variant"] == "gpu"
    stops_before = len(stops)

    installer_module._run_install("cpu", 1)  # superseded generation

    assert app_module.store.get_settings()["llama_variant"] == "gpu"
    assert len(stops) == stops_before  # the model server must not be stopped
    status = client.get("/api/llama/install/status").get_json()
    assert status["variant"] == "gpu"


def test_cancel_without_active_install_is_rejected(api_client):
    client, app_module, tmp_path = api_client

    response = client.post("/api/llama/install/cancel")
    assert response.status_code == 409
    assert response.get_json()["error"] == "No llama.cpp install is in progress."
