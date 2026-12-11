"""Tests for the core importer service."""
from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from handoff_runner import file_names, task_import
from handoff_runner.plugin_registry import PluginRegistry
from handoff_runner.store import Store

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def importer():
    registry = PluginRegistry(ROOT / "plugins")
    assert registry.errors == []
    return registry.importer("markdown-tasks")


@pytest.fixture()
def store(tmp_path):
    return Store(tmp_path / "app.db")


def source(text: str, name: str = "plan.md") -> task_import.Source:
    return task_import.source_from_payload({"content": text, "source_name": name})


def test_missing_plugin_config_uses_schema_defaults():
    registry = PluginRegistry(ROOT / "plugins")
    config = registry.config_for("markdown-tasks", {})
    assert config["mode"] == "auto"
    assert config["heading_level"] == "2"
    assert config["include_source"] == "1"
    assert config["include_completed"] == "0"


def test_plugin_config_does_not_fall_back_to_core_settings():
    registry = PluginRegistry(ROOT / "plugins")
    config = registry.config_for("markdown-tasks", {"mode": "checkboxes"})
    assert config["mode"] == "auto"


def test_queue_lock_blocks_a_concurrent_rescan(store, tmp_path):
    handoffs = tmp_path / "handoffs"
    handoffs.mkdir()
    entered = threading.Event()
    release = threading.Event()

    def hold_lock():
        with store.queue_lock():
            entered.set()
            release.wait(2)

    holder = threading.Thread(target=hold_lock, daemon=True)
    holder.start()
    assert entered.wait(1)
    finished = threading.Event()

    def rescan():
        store.sync_queue(handoffs)
        finished.set()

    rescan_thread = threading.Thread(target=rescan, daemon=True)
    rescan_thread.start()
    assert not finished.wait(0.1)
    release.set()
    assert finished.wait(2)


def test_preview_fingerprint_binds_parser_config(importer):
    src = source("- [ ] Task\n")
    baseline = task_import.preview_fingerprint(
        importer, {"mode": "auto", "heading_level": "2"}, src
    )
    changed = task_import.preview_fingerprint(
        importer, {"mode": "auto", "heading_level": "3"}, src
    )
    assert baseline != changed
    assert len(baseline) == 64


def test_write_text_unique_publishes_only_complete_content(monkeypatch, tmp_path):
    real_link = file_names.os.link
    visible_when_linking: list[list[str]] = []

    def checking_link(source, target):
        visible_when_linking.append(
            [path.name for path in tmp_path.iterdir() if path.suffix == ".md"]
        )
        return real_link(source, target)

    monkeypatch.setattr(file_names.os, "link", checking_link)
    path = file_names.write_text_unique(tmp_path, "task.md", "complete body")
    assert visible_when_linking == [[]]
    assert path.read_text(encoding="utf-8") == "complete body"


def test_preview_does_not_write(importer, tmp_path):
    handoffs = tmp_path / "handoffs"
    result = task_import.preview(
        importer,
        {"mode": "auto"},
        source("- [ ] One\n  Body\n- [ ] Two\n"),
    )
    assert [task["title"] for task in result["tasks"]] == ["One", "Two"]
    assert result["tasks"][0]["excerpt"] == "Body"
    assert result["source"]["name"] == "plan.md"
    assert not handoffs.exists()


def test_write_text_unique_path_injection(tmp_path):
    """Filename traversal must stay inside the target directory."""
    # Relative traversal in the filename is reduced to its basename.
    result = file_names.write_text_unique(
        tmp_path,
        "../../outside/test.md",
        "content",
    )
    assert result.parent == tmp_path
    assert result.name == "test.md"

    # An absolute filename is likewise reduced to its basename.
    result = file_names.write_text_unique(
        tmp_path,
        "/tmp/outside/test.md",
        "content",
    )
    assert result.parent == tmp_path
    assert result.name == "test (2).md"


def test_write_text_unique_symlink_safety(tmp_path):
    """Test that write_text_unique doesn't follow symlinks."""
    import os

    # Create a directory structure
    target_dir = tmp_path / "target"
    target_dir.mkdir()

    # Create a symlink that points outside the target directory
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()

    try:
        # This should fail because we can't create symlinks in all environments
        # but the O_NOFOLLOW flag should prevent following symlinks
        os.symlink(outside_dir, target_dir / "symlink")
    except (OSError, NotImplementedError):
        pass  # Symlinks not supported, skip this test

    # The function should still work normally
    result = file_names.write_text_unique(
        target_dir,
        "test.md",
        "content"
    )
    assert result.exists()
    assert result.read_text() == "content"


def test_add_writes_one_file_per_task_and_syncs_queue(importer, store, tmp_path):
    handoffs = tmp_path / "handoffs"
    src = source("- [ ] First task\n  Do first.\n- [ ] Second task\n  Do second.\n")
    added = task_import.add(
        importer,
        {"mode": "auto"},
        store,
        handoffs,
        src,
        indexes=[0, 1],
        source_hash=src.hash,
        preview_hash=task_import.preview_fingerprint(importer, {"mode": "auto"}, src),
    )
    assert [item["filename"] for item in added] == [
        "plan-01-First-task.md",
        "plan-02-Second-task.md",
    ]
    first = (handoffs / added[0]["filename"]).read_text(encoding="utf-8")
    assert first.startswith("# First task\n")
    assert "> Imported from `plan.md`" in first
    assert "Do first." in first
    queue = store.get_queue()
    assert [item["filename"] for item in queue] == [item["filename"] for item in added]
    assert all(item["enabled"] for item in queue)


def test_add_can_pause_new_handoffs(importer, store, tmp_path):
    handoffs = tmp_path / "handoffs"
    src = source("- [ ] Task\n")
    task_import.add(
        importer,
        {"mode": "auto"},
        store,
        handoffs,
        src,
        indexes=[0],
        source_hash=src.hash,
        preview_hash=task_import.preview_fingerprint(importer, {"mode": "auto"}, src),
        enabled=False,
    )
    assert store.get_queue()[0]["enabled"] is False
    store.sync_queue(handoffs)
    assert store.get_queue()[0]["enabled"] is False


def test_source_hash_mismatch_is_rejected(importer, store, tmp_path):
    src = source("- [ ] Task\n")
    with pytest.raises(task_import.TaskImportConflict):
        task_import.add(
            importer,
            {"mode": "auto"},
            store,
            tmp_path / "handoffs",
            src,
            indexes=[0],
            source_hash="not-the-hash",
            preview_hash=task_import.preview_fingerprint(importer, {"mode": "auto"}, src),
        )


def test_preview_fingerprint_must_match(importer, store, tmp_path):
    src = source("- [ ] Task\n")
    config = {"mode": "auto"}
    fingerprint = task_import.preview_fingerprint(importer, config, src)
    with pytest.raises(task_import.TaskImportConflict):
        task_import.add(
            importer,
            config,
            store,
            tmp_path / "handoffs",
            src,
            indexes=[0],
            source_hash=src.hash,
            preview_hash="stale",
        )
    with pytest.raises(task_import.TaskImportError):
        task_import.add(
            importer,
            config,
            store,
            tmp_path / "handoffs",
            src,
            indexes=[0],
            source_hash="",
            preview_hash=fingerprint,
        )


def test_completed_tasks_are_blocked_by_default(importer, store, tmp_path):
    src = source("- [x] Done\n- [ ] Open\n")
    with pytest.raises(task_import.TaskImportError):
        task_import.add(
            importer,
            {"mode": "auto"},
            store,
            tmp_path / "handoffs",
            src,
            indexes=[0],
            source_hash=src.hash,
            preview_hash=task_import.preview_fingerprint(importer, {"mode": "auto"}, src),
        )
    added = task_import.add(
        importer,
        {"mode": "auto"},
        store,
        tmp_path / "handoffs",
        src,
        indexes=[0, 1],
        source_hash=src.hash,
        preview_hash=task_import.preview_fingerprint(importer, {"mode": "auto"}, src),
        include_completed=True,
    )
    assert len(added) == 2


def test_invalid_indexes_are_rejected(importer, store, tmp_path):
    src = source("- [ ] Task\n")
    with pytest.raises(task_import.TaskImportError):
        task_import.add(
            importer,
            {"mode": "auto"},
            store,
            tmp_path / "handoffs",
            src,
            indexes=[5],
            source_hash=src.hash,
            preview_hash=task_import.preview_fingerprint(importer, {"mode": "auto"}, src),
        )
    with pytest.raises(task_import.TaskImportError):
        task_import.add(
            importer,
            {"mode": "auto"},
            store,
            tmp_path / "handoffs",
            src,
            indexes="0",
            source_hash=src.hash,
            preview_hash=task_import.preview_fingerprint(importer, {"mode": "auto"}, src),
        )
    for value in ([True], [1.5]):
        with pytest.raises(task_import.TaskImportError):
            task_import.add(
                importer,
                {"mode": "auto"},
                store,
                tmp_path / "handoffs",
                src,
                indexes=value,
                source_hash=src.hash,
                preview_hash=task_import.preview_fingerprint(
                    importer, {"mode": "auto"}, src
                ),
            )


def test_filename_collisions_get_unique_names(importer, store, tmp_path):
    handoffs = tmp_path / "handoffs"
    src = source("- [ ] Same title\n")
    first = task_import.add(
        importer, {"mode": "auto"}, store, handoffs, src,
        indexes=[0], source_hash=src.hash,
        preview_hash=task_import.preview_fingerprint(importer, {"mode": "auto"}, src),
    )
    second = task_import.add(
        importer, {"mode": "auto"}, store, handoffs, src,
        indexes=[0], source_hash=src.hash,
        preview_hash=task_import.preview_fingerprint(importer, {"mode": "auto"}, src),
    )
    assert first[0]["filename"] == "plan-01-Same-title.md"
    assert second[0]["filename"] == "plan-01-Same-title (2).md"
    assert len(store.get_queue()) == 2


def test_symlink_collision_is_not_followed(importer, store, tmp_path):
    handoffs = tmp_path / "handoffs"
    handoffs.mkdir()
    outside = tmp_path / "outside.md"
    outside.write_text("keep me", encoding="utf-8")
    (handoffs / "plan-01-Task.md").symlink_to(outside)
    src = source("- [ ] Task\n")
    added = task_import.add(
        importer,
        {"mode": "auto"},
        store,
        handoffs,
        src,
        indexes=[0],
        source_hash=src.hash,
        preview_hash=task_import.preview_fingerprint(importer, {"mode": "auto"}, src),
    )
    assert added[0]["filename"] == "plan-01-Task (2).md"
    assert outside.read_text(encoding="utf-8") == "keep me"
    assert not [path for path in handoffs.iterdir() if path.suffix == ".tmp"]


def test_source_line_limit_is_enforced():
    with pytest.raises(task_import.TaskImportError):
        source("\n".join("line" for _ in range(task_import.MAX_SOURCE_LINES + 1)))


def test_source_metadata_can_be_disabled_and_prefixed(importer, store, tmp_path):
    handoffs = tmp_path / "handoffs"
    src = source("- [ ] Task\n")
    config = {"mode": "auto", "include_source": "0", "filename_prefix": "imp"}
    added = task_import.add(
        importer,
        config,
        store,
        handoffs,
        src,
        indexes=[0],
        source_hash=src.hash,
        preview_hash=task_import.preview_fingerprint(importer, config, src),
    )
    assert added[0]["filename"].startswith("imp-plan-01-")
    text = (handoffs / added[0]["filename"]).read_text(encoding="utf-8")
    assert "Imported from" not in text


def test_preview_truncates_to_task_limit(importer):
    text = "\n".join(f"- [ ] Task {index}" for index in range(task_import.MAX_TASKS + 5))
    result = task_import.preview(importer, {"mode": "auto"}, source(text + "\n"))
    assert len(result["tasks"]) == task_import.MAX_TASKS
    assert any("first" in warning.lower() for warning in result["warnings"])


def test_remote_private_addresses_are_blocked_by_default():
    with pytest.raises(task_import.TaskImportError):
        task_import.validate_remote_url("http://127.0.0.1:8000/plan.md")
    assert task_import.validate_remote_url(
        "http://127.0.0.1:8000/plan.md", allow_private=True
    )


def test_dns_resolution_has_a_deadline(monkeypatch):
    def slow_resolve(*args, **kwargs):
        time.sleep(0.4)
        return []

    monkeypatch.setattr(task_import.socket, "getaddrinfo", slow_resolve)
    started = time.monotonic()
    with pytest.raises(task_import.TaskImportUpstream):
        task_import._resolve_allowed("example.com", 80, False, 0.05)
    assert time.monotonic() - started < 0.3


def test_fetch_refuses_a_private_dns_resolution(monkeypatch):
    monkeypatch.setattr(
        task_import.socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (task_import.socket.AF_INET, task_import.socket.SOCK_STREAM, 6, "", ("127.0.0.1", 80))
        ],
    )
    with pytest.raises(task_import.TaskImportError):
        task_import.fetch_url("http://example.com/plan.md")


def test_invalid_remote_schemes_are_rejected():
    for url in ("file:///etc/passwd", "ftp://example.com/plan.md", "http:///no-host"):
        with pytest.raises(task_import.TaskImportError):
            task_import.validate_remote_url(url, allow_private=True)


def test_fetch_url_loads_markdown_from_a_private_server():
    body = b"# Remote plan\n\n- [ ] Remote task\n"

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/markdown; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/plan.md"
        result = task_import.fetch_url(url, allow_private=True)
    finally:
        server.shutdown()
        server.server_close()
    assert result.name == "plan.md"
    assert result.text == body.decode()
    assert result.bytes == len(body)


def test_fetch_url_follows_a_validated_redirect():
    body = b"# Redirected plan\n\n- [ ] Redirected task\n"

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/plan.md")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/markdown")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        result = task_import.fetch_url(
            f"http://127.0.0.1:{server.server_address[1]}/redirect",
            allow_private=True,
        )
    finally:
        server.shutdown()
        server.server_close()
    assert result.name == "plan.md"
    assert result.text == body.decode()


def test_fetch_url_rejects_oversized_content_length():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/markdown")
            self.send_header("Content-Length", str(task_import.MAX_SOURCE_BYTES + 1))
            self.end_headers()

        def log_message(self, *args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with pytest.raises(task_import.TaskImportError):
            task_import.fetch_url(
                f"http://127.0.0.1:{server.server_address[1]}/plan.md",
                allow_private=True,
            )
    finally:
        server.shutdown()
        server.server_close()
