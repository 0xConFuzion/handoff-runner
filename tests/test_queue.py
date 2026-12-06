"""Unit tests for queue sync, ordering, toggles, and last-run context.

Covers the ``Store`` methods backing the queue UI:
- ``sync_queue``  reconciles the queue with the ``.md`` files on disk
- ``set_order``   client drag ordering (unknown/omitted names handled)
- ``set_enabled`` / ``remove_from_queue`` / ``enabled_filenames``
- ``latest_item_by_filename`` the per-file last-run context shown in the
  queue (status, note, and timestamps of the most recent run item)

Every test builds its own database and handoff directory under pytest's
temp directory; no project data is touched.
"""
from __future__ import annotations

import pytest

from handoff_runner.store import Store


@pytest.fixture
def store(tmp_path) -> Store:
    return Store(tmp_path / "app.db")


@pytest.fixture
def handoffs(tmp_path):
    directory = tmp_path / "handoffs"
    directory.mkdir()
    return directory


def _add_handoffs(directory, *names: str) -> None:
    for name in names:
        (directory / name).write_text(f"# {name}\n", encoding="utf-8")


def _names(rows: list[dict]) -> list[str]:
    return [row["filename"] for row in rows]


# -- sync -------------------------------------------------------------------
class TestQueueSync:
    def test_sync_empty_directory_yields_empty_queue(self, store, handoffs):
        assert store.sync_queue(handoffs) == []

    def test_sync_collects_markdown_files_in_sorted_order(self, store, handoffs):
        _add_handoffs(handoffs, "c.md", "a.md", "b.md")
        queue = store.sync_queue(handoffs)
        assert _names(queue) == ["a.md", "b.md", "c.md"]
        assert [row["position"] for row in queue] == [0, 1, 2]
        assert all(row["enabled"] is True for row in queue)
        # The returned payload and the stored queue agree.
        assert queue == store.get_queue()

    def test_sync_ignores_non_markdown_files_and_directories(self, store, handoffs):
        (handoffs / "notes.txt").write_text("not a handoff", encoding="utf-8")
        (handoffs / "UPPER.MD").write_text("# upper\n", encoding="utf-8")
        (handoffs / "folder.md").mkdir()  # a directory, not a file
        (handoffs / "ok.md").write_text("# ok\n", encoding="utf-8")
        assert _names(store.sync_queue(handoffs)) == ["UPPER.MD", "ok.md"]

    def test_sync_creates_missing_directory(self, store, tmp_path):
        missing = tmp_path / "not-there" / "handoffs"
        assert store.sync_queue(missing) == []
        assert missing.is_dir()

    def test_sync_removes_files_deleted_from_disk(self, store, handoffs):
        _add_handoffs(handoffs, "a.md", "b.md")
        store.sync_queue(handoffs)
        (handoffs / "a.md").unlink()
        queue = store.sync_queue(handoffs)
        assert _names(queue) == ["b.md"]
        # Surviving rows keep their positions (no renumbering).
        assert queue[0]["position"] == 1

    def test_sync_appends_new_files_after_existing_positions(self, store, handoffs):
        _add_handoffs(handoffs, "a.md", "b.md")
        store.sync_queue(handoffs)
        _add_handoffs(handoffs, "c.md")
        queue = store.sync_queue(handoffs)
        assert [row["position"] for row in queue] == [0, 1, 2]
        assert _names(queue) == ["a.md", "b.md", "c.md"]

    def test_sync_is_idempotent(self, store, handoffs):
        _add_handoffs(handoffs, "a.md", "b.md")
        first = store.sync_queue(handoffs)
        assert store.sync_queue(handoffs) == first


# -- ordering -----------------------------------------------------------------
class TestQueueOrder:
    def test_set_order_reorders_queue(self, store, handoffs):
        _add_handoffs(handoffs, "a.md", "b.md", "c.md")
        store.sync_queue(handoffs)
        store.set_order(["c.md", "a.md", "b.md"])
        queue = store.get_queue()
        assert _names(queue) == ["c.md", "a.md", "b.md"]
        assert [row["position"] for row in queue] == [0, 1, 2]

    def test_set_order_ignores_unknown_filenames(self, store, handoffs):
        _add_handoffs(handoffs, "a.md", "b.md")
        store.sync_queue(handoffs)
        store.set_order(["ghost.md", "b.md"])
        queue = store.get_queue()
        # The unknown name is dropped; the omitted file keeps a slot.
        assert _names(queue) == ["b.md", "a.md"]
        assert "ghost.md" not in {row["filename"] for row in queue}

    def test_set_order_keeps_omitted_files_at_the_end_sorted(self, store, handoffs):
        _add_handoffs(handoffs, "a.md", "b.md", "c.md")
        store.sync_queue(handoffs)
        store.set_order(["b.md"])
        assert _names(store.get_queue()) == ["b.md", "a.md", "c.md"]

    def test_set_order_persists_across_reopens(self, store, handoffs, tmp_path):
        _add_handoffs(handoffs, "a.md", "b.md")
        store.sync_queue(handoffs)
        store.set_order(["b.md", "a.md"])
        reopened = Store(store.db_path)
        assert _names(reopened.get_queue()) == ["b.md", "a.md"]


# -- toggles ------------------------------------------------------------------
class TestQueueToggle:
    def test_set_enabled_roundtrip(self, store, handoffs):
        _add_handoffs(handoffs, "a.md")
        store.sync_queue(handoffs)
        store.set_enabled("a.md", False)
        assert store.get_queue()[0]["enabled"] is False
        store.set_enabled("a.md", True)
        assert store.get_queue()[0]["enabled"] is True

    def test_enabled_filenames_respects_toggle_and_order(self, store, handoffs):
        _add_handoffs(handoffs, "a.md", "b.md", "c.md")
        store.sync_queue(handoffs)
        store.set_enabled("b.md", False)
        store.set_order(["c.md", "a.md", "b.md"])
        assert store.enabled_filenames() == ["c.md", "a.md"]

    def test_remove_from_queue_drops_row(self, store, handoffs):
        _add_handoffs(handoffs, "a.md", "b.md")
        store.sync_queue(handoffs)
        store.remove_from_queue("b.md")
        assert _names(store.get_queue()) == ["a.md"]
        store.remove_from_queue("b.md")  # removing twice is a no-op

    def test_sync_readds_file_removed_from_queue(self, store, handoffs):
        _add_handoffs(handoffs, "a.md")
        store.sync_queue(handoffs)
        store.remove_from_queue("a.md")
        assert _names(store.get_queue()) == []
        # The file still exists on disk, so the next sync restores it.
        queue = store.sync_queue(handoffs)
        assert _names(queue) == ["a.md"]
        assert queue[0]["position"] == 0

    def test_set_enabled_on_unknown_file_is_noop(self, store, handoffs):
        _add_handoffs(handoffs, "a.md")
        store.sync_queue(handoffs)
        store.set_enabled("ghost.md", False)  # must not raise
        assert _names(store.get_queue()) == ["a.md"]


# -- last-run context ----------------------------------------------------------
class TestLastRunContext:
    def test_no_runs_yields_empty_context(self, store):
        assert store.latest_item_by_filename() == {}

    def test_context_reports_latest_item_per_file(self, store, handoffs):
        run_id, items = store.create_run(
            "cat {content}", str(handoffs), ["a.md", "b.md"],
            started_at="2026-01-01T00:00:00+00:00",
        )
        store.update_run_item(
            items[0]["id"], status="success", exit_code=0,
            finished_at="2026-01-01T00:10:00+00:00",
        )
        store.update_run_item(
            items[1]["id"], status="failed", note="boom",
            finished_at="2026-01-01T00:11:00+00:00",
        )
        context = store.latest_item_by_filename()
        assert set(context) == {"a.md", "b.md"}
        assert context["a.md"] == {
            "run_id": run_id,
            "status": "success",
            "note": None,
            "finished_at": "2026-01-01T00:10:00+00:00",
            "started_at": "2026-01-01T00:00:00+00:00",
        }
        assert context["b.md"]["status"] == "failed"
        assert context["b.md"]["note"] == "boom"

    def test_context_prefers_the_most_recent_run(self, store, handoffs):
        first, _ = store.create_run(
            "cat {content}", str(handoffs), ["a.md", "c.md"],
            started_at="2026-01-01T00:00:00+00:00",
        )
        second, _ = store.create_run(
            "cat {content}", str(handoffs), ["a.md", "b.md"],
            started_at="2026-01-02T00:00:00+00:00",
        )
        context = store.latest_item_by_filename()
        # a.md ran in both: the newer run wins. c.md only ran once.
        assert context["a.md"]["run_id"] == second
        assert context["b.md"]["run_id"] == second
        assert context["c.md"]["run_id"] == first

    def test_context_falls_back_after_runs_are_deleted(self, store, handoffs):
        first, _ = store.create_run(
            "cat {content}", str(handoffs), ["a.md", "c.md"],
            started_at="2026-01-01T00:00:00+00:00",
        )
        second, _ = store.create_run(
            "cat {content}", str(handoffs), ["a.md"],
            started_at="2026-01-02T00:00:00+00:00",
        )
        store.delete_run(second)
        context = store.latest_item_by_filename()
        assert context["a.md"]["run_id"] == first
        store.delete_run(first)
        assert store.latest_item_by_filename() == {}
