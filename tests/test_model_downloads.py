"""Unit tests for the source-agnostic model download manager.

A local threaded HTTP server (127.0.0.1, random port) serves a deterministic
payload with Range support, so the manager is exercised end-to-end without
touching the network. A fake model source supplies download plans.
"""
from __future__ import annotations

import hashlib
import json
import socketserver
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest

from handoff_runner.integrations.model_downloads import ModelDownloadManager
from handoff_runner.plugin_api import ModelSourceError

PAYLOAD = bytes(range(256)) * 800
PAYLOAD_SHA = hashlib.sha256(PAYLOAD).hexdigest()


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        payload = self.server.payload
        start = 0
        header = self.headers.get("Range")
        if header and header.startswith("bytes="):
            start = int(header.split("=", 1)[1].split("-")[0] or 0)
        body = payload[start:]
        if start:
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(payload) - 1}/{len(payload)}")
        else:
            self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.path == "/slow":
            half = len(body) // 2
            self.wfile.write(body[:half])
            self.wfile.flush()
            time.sleep(0.4)
            self.wfile.write(body[half:])
            return
        self.wfile.write(body)


@pytest.fixture
def server():
    class _Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    instance = _Server(("127.0.0.1", 0), _Handler)
    instance.payload = PAYLOAD
    thread = threading.Thread(target=instance.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{instance.server_address[1]}"
    instance.shutdown()
    instance.server_close()
    thread.join(timeout=5)


class FakeSource:
    id = "fake"
    storage_subdir = "fake"

    def __init__(self, plan):
        self.plan = plan

    def download_plan(self, repo_id, filename, config=None):
        return self.plan


def _plan(base: str, **overrides):
    entry = {
        "url": base + "/file",
        "filename": "model.gguf",
        "size": len(PAYLOAD),
        "sha256": PAYLOAD_SHA,
        "primary": True,
    }
    entry.update(overrides)
    return [entry]


def _wait(manager: ModelDownloadManager, states: set[str], timeout: float = 15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = manager.status()
        if status["state"] in states:
            return status
        time.sleep(0.02)
    raise AssertionError(f"timed out; last state {manager.status()}")


def test_downloads_into_source_subdir_and_writes_sidecar(server, tmp_path):
    events = []
    manager = ModelDownloadManager(lambda kind, payload: events.append((kind, payload)))

    manager.start(FakeSource(_plan(server)), "acme/repo", "model.gguf", tmp_path)
    status = _wait(manager, {"done"})

    expected = tmp_path / "fake" / "acme" / "repo" / "model.gguf"
    assert status["path"] == str(expected)
    assert expected.read_bytes() == PAYLOAD
    assert status["percent"] == 100
    sidecar = json.loads((expected.parent / ".handoff-download.json").read_text())
    assert sidecar["repo"] == "acme/repo"
    assert sidecar["files"] == ["model.gguf"]
    assert sidecar["primary"] == str(expected)
    assert any(kind == "model_download" for kind, _payload in events)


def test_invalid_storage_subdir_is_rejected(server, tmp_path):
    source = FakeSource(_plan(server))
    source.storage_subdir = "../evil"
    manager = ModelDownloadManager(lambda *args: None)

    with pytest.raises(ModelSourceError, match="storage folder"):
        manager.start(source, "acme/repo", "model.gguf", tmp_path)


def test_filename_with_path_is_rejected(server, tmp_path):
    source = FakeSource(_plan(server, filename="../evil.gguf"))
    manager = ModelDownloadManager(lambda *args: None)

    with pytest.raises(ModelSourceError, match="invalid filename"):
        manager.start(source, "acme/repo", "evil.gguf", tmp_path)


def test_non_http_url_is_rejected(server, tmp_path):
    source = FakeSource(_plan(server, url="file:///etc/passwd"))
    manager = ModelDownloadManager(lambda *args: None)

    with pytest.raises(ModelSourceError, match="invalid download URL"):
        manager.start(source, "acme/repo", "model.gguf", tmp_path)


def test_empty_plan_is_rejected(server, tmp_path):
    manager = ModelDownloadManager(lambda *args: None)

    with pytest.raises(ModelSourceError, match="no files"):
        manager.start(FakeSource([]), "acme/repo", "model.gguf", tmp_path)


def test_second_start_while_active_is_rejected(server, tmp_path):
    manager = ModelDownloadManager(lambda *args: None)
    plan = _plan(server, url=server + "/slow")
    manager.start(FakeSource(plan), "acme/repo", "model.gguf", tmp_path)
    try:
        with pytest.raises(ModelSourceError, match="already in progress"):
            manager.start(FakeSource(plan), "acme/repo", "model.gguf", tmp_path)
    finally:
        _wait(manager, {"done", "error", "cancelled"})


def test_cancel_stops_before_publishing(server, tmp_path):
    manager = ModelDownloadManager(lambda *args: None)
    manager.start(
        FakeSource(_plan(server, url=server + "/slow")),
        "acme/repo",
        "model.gguf",
        tmp_path,
    )
    deadline = time.time() + 10
    while time.time() < deadline:
        if manager.status()["state"] == "downloading":
            break
        time.sleep(0.02)
    manager.cancel()
    status = _wait(manager, {"cancelled"})
    assert "Partial data" in status["message"]
    destination = tmp_path / "fake" / "acme" / "repo" / "model.gguf"
    assert not destination.exists()  # nothing is published on cancel


def test_shard_plan_totals_and_primary(server, tmp_path):
    plan = [
        {
            "url": server + "/file",
            "filename": "m-00001-of-00002.gguf",
            "size": len(PAYLOAD),
            "sha256": PAYLOAD_SHA,
            "primary": True,
        },
        {
            "url": server + "/file",
            "filename": "m-00002-of-00002.gguf",
            "size": len(PAYLOAD),
            "sha256": PAYLOAD_SHA,
            "primary": False,
        },
    ]
    manager = ModelDownloadManager(lambda *args: None)

    manager.start(FakeSource(plan), "acme/repo", "m-00001-of-00002.gguf", tmp_path)
    status = _wait(manager, {"done"})

    assert status["total"] == len(PAYLOAD) * 2
    assert status["files"] == ["m-00001-of-00002.gguf", "m-00002-of-00002.gguf"]
    folder = tmp_path / "fake" / "acme" / "repo"
    assert (folder / "m-00001-of-00002.gguf").exists()
    assert (folder / "m-00002-of-00002.gguf").exists()
    sidecar = json.loads((folder / ".handoff-download.json").read_text())
    assert sidecar["primary"].endswith("m-00001-of-00002.gguf")


def test_cancel_without_active_download_is_rejected():
    manager = ModelDownloadManager(lambda *args: None)

    with pytest.raises(ModelSourceError, match="No model download"):
        manager.cancel()


def test_start_while_cancelling_is_rejected(server, tmp_path):
    """Cancel/restart cannot create two active download workers."""
    manager = ModelDownloadManager(lambda *args: None)
    manager.start(
        FakeSource(_plan(server, url=server + "/slow")),
        "acme/repo",
        "model.gguf",
        tmp_path,
    )
    deadline = time.time() + 10
    while time.time() < deadline:
        if manager.status()["state"] == "downloading":
            break
        time.sleep(0.02)
    manager.cancel()
    assert manager.status()["state"] == "cancelling"

    # The previous worker is still unwinding: a replacement must be
    # rejected, and re-cancelling must not fail.
    manager.cancel()
    with pytest.raises(ModelSourceError, match="already in progress"):
        manager.start(
            FakeSource(_plan(server)), "acme/repo", "model.gguf", tmp_path
        )
    status = _wait(manager, {"cancelled"})
    assert "Partial data" in status["message"]

    # Once the previous worker is terminal a new download may start.
    manager.start(FakeSource(_plan(server)), "acme/repo", "model.gguf", tmp_path)
    _wait(manager, {"done"})


def test_stale_generation_cannot_publish_state_or_manifest(server, tmp_path):
    """A delayed completion of an old generation is ignored.

    The guard keeps generations from overlapping through the public API, so
    the stale worker is driven directly, exactly as an abandoned thread
    would run: its state publishes and manifest writes must be dropped
    because a newer generation owns the manager.
    """
    events = []
    manager = ModelDownloadManager(lambda kind, payload: events.append(payload))

    manager.start(FakeSource(_plan(server)), "acme/repo", "model.gguf", tmp_path)
    _wait(manager, {"done"})
    manager.start(FakeSource(_plan(server)), "acme/repo", "model.gguf", tmp_path)
    _wait(manager, {"done"})

    destination = tmp_path / "fake" / "acme" / "repo" / "model.gguf"
    manifest = json.loads(
        (destination.parent / ".handoff-download.json").read_text()
    )
    fresh = manager.status()
    events.clear()

    manager._run(
        FakeSource(_plan(server)),
        "fake",
        "acme/repo",
        _plan(server),
        tmp_path,
        threading.Event(),
        1,  # generation 1: superseded by the second start
    )

    assert manager.status() == fresh
    assert events == []
    assert (
        json.loads((destination.parent / ".handoff-download.json").read_text())
        == manifest
    )
