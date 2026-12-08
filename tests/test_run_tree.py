"""Unit tests for the parent/child run tree.

Covers the ``Store`` methods that back step-mode runs:
- ``create_run`` with per-file model overrides
- ``add_run_steps``  child steps under a parent item
- ``recompute_run_totals``  parent/leaf counters from the item tree
- ``get_run`` / ``list_runs`` / ``latest_item_by_filename`` tree-aware queries

Every test builds its own database under pytest's temp directory; no project
data is touched.
"""
from __future__ import annotations

import pytest

from handoff_runner.store import Store

TERMINAL = ("success", "failed", "cancelled", "skipped")


@pytest.fixture
def store(tmp_path) -> Store:
    return Store(tmp_path / "app.db")


def _make_run(store, filenames, models=None):
    return store.create_run(
        "cat {content}", "/tmp/work", filenames,
        started_at="2026-01-01T00:00:00+00:00", models=models,
    )


# -- create_run ---------------------------------------------------------------
class TestCreateRun:
    def test_parent_items_carry_step_fields(self, store):
        run_id, items = _make_run(store, ["a.md", "b.md"])
        for item in items:
            assert item["parent_id"] is None
            assert item["step_index"] == 0
            assert item["title"] is None
            assert item["model"] == ""
            assert item["source_start"] is None
            assert item["source_end"] is None
        # total_steps starts at the number of files.
        assert store.get_run(run_id)["total_steps"] == 2
        assert store.get_run(run_id)["total_items"] == 2

    def test_models_override_is_stored_per_file(self, store):
        run_id, items = _make_run(
            store, ["a.md", "b.md"], models={"a.md": "gpt-5"}
        )
        assert items[0]["model"] == "gpt-5"
        assert items[1]["model"] == ""
        run = store.get_run(run_id)
        assert [item["model"] for item in run["items"]] == ["gpt-5", ""]


# -- add_run_steps ------------------------------------------------------------
class TestAddRunSteps:
    def test_inserts_children_with_step_index_and_position(self, store):
        run_id, parents = _make_run(store, ["a.md", "b.md"])
        parent = parents[0]
        steps = [
            {"title": "Task 1", "model": "gpt-5", "source_start": 10, "source_end": 20},
            {"title": "Task 2"},
            {"model": "local", "source_start": 30, "source_end": 40},
        ]
        children = store.add_run_steps(run_id, parent["id"], steps)
        assert len(children) == 3
        assert [child["step_index"] for child in children] == [1, 2, 3]
        # Children share the parent's position and filename.
        assert all(child["position"] == parent["position"] for child in children)
        assert all(child["filename"] == "a.md" for child in children)
        assert all(child["parent_id"] == parent["id"] for child in children)
        assert all(child["status"] == "queued" for child in children)
        assert children[0]["title"] == "Task 1"
        assert children[0]["model"] == "gpt-5"
        assert children[0]["source_start"] == 10
        assert children[0]["source_end"] == 20
        assert children[1]["title"] == "Task 2"
        assert children[1]["model"] == ""
        assert children[1]["source_start"] is None
        assert children[2]["title"] is None
        assert children[2]["model"] == "local"

    def test_children_are_persisted(self, store):
        run_id, parents = _make_run(store, ["a.md"])
        store.add_run_steps(run_id, parents[0]["id"], [{"title": "Task 1"}])
        run = store.get_run(run_id)
        assert len(run["items"]) == 2
        child = run["items"][1]
        assert child["parent_id"] == parents[0]["id"]
        assert child["step_index"] == 1
        assert child["title"] == "Task 1"

    def test_rejects_unknown_parent(self, store):
        run_id, _ = _make_run(store, ["a.md"])
        with pytest.raises(ValueError):
            store.add_run_steps(run_id, 9999, [{"title": "Task 1"}])
        with pytest.raises(ValueError):
            # A valid item id, but from a different run.
            other_id, _ = _make_run(store, ["b.md"])
            store.add_run_steps(run_id, other_id, [{"title": "Task 1"}])


# -- recompute_run_totals -----------------------------------------------------
class TestRecomputeRunTotals:
    def test_counts_parents_and_leaves(self, store):
        run_id, parents = _make_run(store, ["a.md", "b.md", "c.md"])
        # a.md gets 3 children (becomes a non-leaf), b.md gets 1, c.md none.
        store.add_run_steps(run_id, parents[0]["id"], [{"title": f"a{i}"} for i in range(3)])
        store.add_run_steps(run_id, parents[1]["id"], [{"title": "b0"}])
        totals = store.recompute_run_totals(run_id)
        assert totals == {
            "total_items": 3,
            "completed_items": 0,
            "total_steps": 3 + 1 + 1,  # a's 3 children + b's child + c itself
            "completed_steps": 0,
        }
        run = store.get_run(run_id)
        assert run["total_items"] == 3
        assert run["total_steps"] == 5

    def test_terminal_statuses_count(self, store):
        run_id, parents = _make_run(store, ["a.md", "b.md", "c.md", "d.md"])
        store.add_run_steps(run_id, parents[0]["id"], [{"title": "a1"}, {"title": "a2"}])
        # a.md has children (not a leaf); b/c/d are leaves.
        # Terminal: a1 (success), a2 (failed), b (cancelled), d (skipped).
        # Non-terminal: a (running parent), c (queued leaf).
        run = store.get_run(run_id)
        store.update_run_item(parents[0]["id"], status="running")
        for status, name in (
            ("success", "a1"),
            ("failed", "a2"),
            ("cancelled", "b.md"),
            ("skipped", "d.md"),
        ):
            item = next(
                i for i in run["items"]
                if (i["title"] or i["filename"]) == name
            )
            store.update_run_item(item["id"], status=status)
        totals = store.recompute_run_totals(run_id)
        assert totals["total_items"] == 4
        # Terminal parents: b (cancelled) and d (skipped) — both are leaves.
        assert totals["completed_items"] == 2
        assert totals["total_steps"] == 5  # a1, a2, b, c, d
        assert totals["completed_steps"] == 4  # a1, a2, b, d

    def test_terminal_parents_count(self, store):
        run_id, parents = _make_run(store, ["a.md", "b.md"])
        store.add_run_steps(run_id, parents[0]["id"], [{"title": "a1"}])
        store.update_run_item(parents[0]["id"], status="success")
        store.update_run_item(parents[1]["id"], status="failed")
        totals = store.recompute_run_totals(run_id)
        assert totals["total_items"] == 2
        assert totals["completed_items"] == 2
        assert totals["total_steps"] == 2  # a1 and b.md are the leaves
        assert totals["completed_steps"] == 1  # only b.md is terminal

    def test_recompute_is_idempotent(self, store):
        run_id, parents = _make_run(store, ["a.md"])
        store.add_run_steps(run_id, parents[0]["id"], [{"title": "a1"}])
        first = store.recompute_run_totals(run_id)
        assert store.recompute_run_totals(run_id) == first

    def test_rejects_unknown_run(self, store):
        with pytest.raises(ValueError):
            store.recompute_run_totals(9999)


# -- tree-aware queries -------------------------------------------------------
class TestTreeQueries:
    def test_latest_item_by_filename_ignores_children(self, store):
        run_id, parents = _make_run(store, ["a.md"])
        children = store.add_run_steps(run_id, parents[0]["id"], [{"title": "a1"}])
        # Only the child finished; the parent is still queued.
        store.update_run_item(
            children[0]["id"], status="success",
            finished_at="2026-01-01T00:05:00+00:00",
        )
        context = store.latest_item_by_filename()
        assert context["a.md"]["run_id"] == run_id
        assert context["a.md"]["status"] == "queued"
        assert context["a.md"]["finished_at"] is None

    def test_latest_item_prefers_latest_parent(self, store):
        first, first_parents = _make_run(store, ["a.md"])
        store.update_run_item(
            first_parents[0]["id"], status="success",
            finished_at="2026-01-01T00:05:00+00:00",
        )
        second, second_parents = _make_run(store, ["a.md"])
        store.add_run_steps(second, second_parents[0]["id"], [{"title": "a1"}])
        context = store.latest_item_by_filename()
        # The newer run's parent wins even though its child has a higher id.
        assert context["a.md"]["run_id"] == second
        assert context["a.md"]["status"] == "queued"

    def test_get_run_orders_parent_then_children(self, store):
        run_id, parents = _make_run(store, ["a.md", "b.md"])
        # Insert b's child first so insertion order differs from display order.
        store.add_run_steps(run_id, parents[1]["id"], [{"title": "b1"}])
        store.add_run_steps(run_id, parents[0]["id"], [{"title": "a1"}, {"title": "a2"}])
        run = store.get_run(run_id)
        sequence = [(item["filename"], item["step_index"], item["title"])
                    for item in run["items"]]
        assert sequence == [
            ("a.md", 0, None),
            ("a.md", 1, "a1"),
            ("a.md", 2, "a2"),
            ("b.md", 0, None),
            ("b.md", 1, "b1"),
        ]

    def test_list_runs_counts_parents_only(self, store):
        run_id, parents = _make_run(store, ["a.md", "b.md"])
        store.add_run_steps(run_id, parents[0]["id"], [{"title": "a1"}])
        store.update_run_item(parents[0]["id"], status="success")
        store.update_run_item(parents[1]["id"], status="failed")
        runs = store.list_runs()
        assert len(runs) == 1
        row = runs[0]
        assert row["item_count"] == 2
        assert [item["filename"] for item in row["items"]] == ["a.md", "b.md"]
        assert row["success_count"] == 1
        assert row["failed_count"] == 1
        assert row["cancelled_count"] == 0
        assert row["skipped_count"] == 0
        # The step counters survive the run-tree migration.
        assert row["total_steps"] == 2
        assert row["completed_steps"] == 0

    def test_list_runs_chips_ignore_child_statuses(self, store):
        run_id, parents = _make_run(store, ["a.md"])
        children = store.add_run_steps(run_id, parents[0]["id"], [{"title": "a1"}])
        store.update_run_item(children[0]["id"], status="failed")
        row = store.list_runs()[0]
        assert row["failed_count"] == 0
        assert row["success_count"] == 0
        assert row["items"] == [
            {"filename": "a.md", "status": "queued", "note": None}
        ]
