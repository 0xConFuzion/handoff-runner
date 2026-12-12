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

    def test_sync_skips_escaping_symlinks(self, store, handoffs, tmp_path):
        outside = tmp_path / "outside.md"
        outside.write_text("# outside\n", encoding="utf-8")
        (handoffs / "link.md").symlink_to(outside)
        (handoffs / "real.md").write_text("# real\n", encoding="utf-8")
        assert _names(store.sync_queue(handoffs)) == ["real.md"]

    def test_sync_keeps_symlinks_that_stay_inside(self, store, handoffs):
        target = handoffs / "target.md"
        target.write_text("# target\n", encoding="utf-8")
        (handoffs / "alias.md").symlink_to(target)
        assert _names(store.sync_queue(handoffs)) == ["alias.md", "target.md"]

    def test_sync_drops_a_previously_synced_escaping_symlink(self, store, handoffs, tmp_path):
        outside = tmp_path / "outside.md"
        outside.write_text("# outside\n", encoding="utf-8")
        link = handoffs / "link.md"
        link.symlink_to(outside)
        # Simulate a legacy database row that was synced before the guard.
        store.sync_queue(handoffs)
        assert _names(store.sync_queue(handoffs)) == []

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


# -- step mode ------------------------------------------------------------------
class TestQueueStepMode:
    def test_mode_defaults_for_new_rows(self, store, handoffs):
        _add_handoffs(handoffs, "a.md")
        store.sync_queue(handoffs)
        entry = store.get_queue_entry("a.md")
        assert entry["mode"] == "single"
        assert entry["steps_importer"] == "markdown-tasks"
        assert entry["steps_mode"] == "auto"
        assert entry["model"] == ""
        assert entry["step_models"] == {}

    def test_get_queue_entry_returns_none_for_unknown_file(self, store, handoffs):
        _add_handoffs(handoffs, "a.md")
        store.sync_queue(handoffs)
        assert store.get_queue_entry("ghost.md") is None

    def test_set_queue_mode_roundtrip(self, store, handoffs):
        _add_handoffs(handoffs, "a.md")
        store.sync_queue(handoffs)
        store.set_queue_mode("a.md", "steps", importer="markdown-tasks", steps_mode="manual")
        entry = store.get_queue_entry("a.md")
        assert entry["mode"] == "steps"
        assert entry["steps_importer"] == "markdown-tasks"
        assert entry["steps_mode"] == "manual"
        # get_queue carries the same fields.
        assert store.get_queue()[0]["mode"] == "steps"

    def test_set_queue_mode_updates_only_supplied_fields(self, store, handoffs):
        _add_handoffs(handoffs, "a.md")
        store.sync_queue(handoffs)
        # Only the mode changes; importer/steps_mode keep their defaults.
        store.set_queue_mode("a.md", "steps")
        entry = store.get_queue_entry("a.md")
        assert entry["mode"] == "steps"
        assert entry["steps_importer"] == "markdown-tasks"
        assert entry["steps_mode"] == "auto"
        # Switching back to single leaves the other fields untouched.
        store.set_queue_mode("a.md", "single", steps_mode="manual")
        entry = store.get_queue_entry("a.md")
        assert entry["mode"] == "single"
        assert entry["steps_mode"] == "manual"

    def test_set_queue_mode_rejects_invalid_mode(self, store, handoffs):
        _add_handoffs(handoffs, "a.md")
        store.sync_queue(handoffs)
        for bad in ("", "single ", "STEPS", "batch", "step"):
            with pytest.raises(ValueError):
                store.set_queue_mode("a.md", bad)
        # The row is unchanged.
        assert store.get_queue_entry("a.md")["mode"] == "single"

    def test_set_queue_model_roundtrip(self, store, handoffs):
        _add_handoffs(handoffs, "a.md")
        store.sync_queue(handoffs)
        store.set_queue_model("a.md", "gpt-5", engine="opencode")
        entry = store.get_queue_entry("a.md")
        assert entry["model"] == "gpt-5"
        assert entry["model_engine"] == "opencode"
        store.set_queue_model("a.md", "")
        entry = store.get_queue_entry("a.md")
        assert entry["model"] == ""
        assert entry["model_engine"] == ""

    def test_set_queue_github_readonly_roundtrip(self, store, handoffs):
        _add_handoffs(handoffs, "a.md")
        store.sync_queue(handoffs)
        assert store.get_queue_entry("a.md")["github_readonly"] is False
        store.set_queue_github_readonly("a.md", True)
        assert store.get_queue_entry("a.md")["github_readonly"] is True
        assert store.get_queue()[0]["github_readonly"] is True
        store.set_queue_github_readonly("a.md", False)
        assert store.get_queue_entry("a.md")["github_readonly"] is False

    def test_set_queue_step_model_merges_and_sorts(self, store, handoffs):
        _add_handoffs(handoffs, "a.md")
        store.sync_queue(handoffs)
        store.set_queue_step_model("a.md", "b" * 16, "model-b")
        store.set_queue_step_model("a.md", "a" * 16, "model-a")
        entry = store.get_queue_entry("a.md")
        assert entry["step_models"] == {
            "a" * 16: {"model": "model-a", "engine": ""},
            "b" * 16: {"model": "model-b", "engine": ""},
        }
        # The stored text is sorted JSON.
        conn = store.connect()
        try:
            raw = conn.execute(
                "SELECT step_models FROM queue WHERE filename = 'a.md'"
            ).fetchone()[0]
        finally:
            conn.close()
        assert raw == (
            '{"' + "a" * 16 + '": {"engine": "", "model": "model-a"}, '
            '"' + "b" * 16 + '": {"engine": "", "model": "model-b"}}'
        )

    def test_set_queue_step_model_records_the_engine(self, store, handoffs):
        _add_handoffs(handoffs, "a.md")
        store.sync_queue(handoffs)
        key = "d" * 16
        store.set_queue_step_model("a.md", key, "gpt-5", engine="opencode")
        assert store.get_queue_entry("a.md")["step_models"] == {
            key: {"model": "gpt-5", "engine": "opencode"}
        }

    def test_legacy_string_step_model_is_normalised(self, store, handoffs):
        _add_handoffs(handoffs, "a.md")
        store.sync_queue(handoffs)
        key = "e" * 16
        conn = store.connect()
        try:
            conn.execute(
                "UPDATE queue SET step_models = ? WHERE filename = 'a.md'",
                ('{"' + key + '": "legacy-model"}',),
            )
            conn.commit()
        finally:
            conn.close()
        assert store.get_queue_entry("a.md")["step_models"] == {
            key: {"model": "legacy-model", "engine": ""}
        }

    def test_legacy_string_step_model_is_rewritten_on_open(self, store, handoffs):
        _add_handoffs(handoffs, "a.md")
        store.sync_queue(handoffs)
        key = "f" * 16
        conn = store.connect()
        try:
            conn.execute(
                "UPDATE queue SET step_models = ? WHERE filename = 'a.md'",
                ('{"' + key + '": "legacy-model"}',),
            )
            conn.commit()
        finally:
            conn.close()

        reopened = Store(store.db_path)
        assert reopened.get_queue_entry("a.md")["step_models"] == {
            key: {"model": "legacy-model", "engine": ""}
        }
        conn = reopened.connect()
        try:
            raw = conn.execute(
                "SELECT step_models FROM queue WHERE filename = 'a.md'"
            ).fetchone()[0]
        finally:
            conn.close()
        assert raw == '{"' + key + '": {"engine": "", "model": "legacy-model"}}'

    def test_set_queue_step_model_overwrites_existing_key(self, store, handoffs):
        _add_handoffs(handoffs, "a.md")
        store.sync_queue(handoffs)
        key = "c" * 16
        store.set_queue_step_model("a.md", key, "first")
        store.set_queue_step_model("a.md", key, "second")
        assert store.get_queue_entry("a.md")["step_models"] == {
            key: {"model": "second", "engine": ""}
        }

    def test_set_queue_step_model_rejects_invalid_key(self, store, handoffs):
        _add_handoffs(handoffs, "a.md")
        store.sync_queue(handoffs)
        for bad in (
            "", "abc", "A" * 16, "g" * 16, "a" * 15, "a" * 17,
            "a b c d e f g h i j k l m", "a" * 16 + "\n",
        ):
            with pytest.raises(ValueError):
                store.set_queue_step_model("a.md", bad, "model")
        assert store.get_queue_entry("a.md")["step_models"] == {}

    def test_invalid_step_models_json_decodes_to_empty_dict(self, store, handoffs):
        _add_handoffs(handoffs, "a.md")
        store.sync_queue(handoffs)
        conn = store.connect()
        try:
            conn.execute(
                "UPDATE queue SET step_models = ? WHERE filename = 'a.md'",
                ("{not valid json",),
            )
            conn.commit()
        finally:
            conn.close()
        assert store.get_queue_entry("a.md")["step_models"] == {}
        assert store.get_queue()[0]["step_models"] == {}

    def test_non_dict_step_models_json_decodes_to_empty_dict(self, store, handoffs):
        _add_handoffs(handoffs, "a.md")
        store.sync_queue(handoffs)
        conn = store.connect()
        try:
            conn.execute(
                "UPDATE queue SET step_models = ? WHERE filename = 'a.md'",
                ('["a", "b"]',),
            )
            conn.commit()
        finally:
            conn.close()
        assert store.get_queue_entry("a.md")["step_models"] == {}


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
