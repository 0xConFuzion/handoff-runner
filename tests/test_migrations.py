"""Unit tests for the SQLite schema and the ``runs.engine`` migration.

The store migrates databases in place: ``Store._init_schema()`` re-runs the
full schema (every object is ``IF NOT EXISTS``) and then adds the
``runs.engine`` column when a pre-migration database does not have it.
These tests cover both halves of that: fresh databases and legacy databases
shipped before the ``engine`` column existed (see commit 94a1630).
"""
from __future__ import annotations

import sqlite3

import pytest

from handoff_runner.store import Store

# The schema exactly as it shipped before the ``engine`` column: the ``runs``
# table has no engine column, everything else matches the current schema.
LEGACY_SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS queue (
    filename  TEXT PRIMARY KEY,
    position  INTEGER NOT NULL,
    enabled   INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS runs (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    status           TEXT NOT NULL DEFAULT 'running',
    started_at       TEXT NOT NULL,
    finished_at      TEXT,
    total_items      INTEGER NOT NULL DEFAULT 0,
    completed_items  INTEGER NOT NULL DEFAULT 0,
    command_template TEXT NOT NULL,
    workdir          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS run_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    filename    TEXT NOT NULL,
    position    INTEGER NOT NULL,
    status      TEXT NOT NULL DEFAULT 'queued',
    exit_code   INTEGER,
    note        TEXT,
    started_at  TEXT,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS run_logs (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id  INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    item_id INTEGER,
    ts      TEXT NOT NULL,
    stream  TEXT NOT NULL DEFAULT 'stdout',
    text    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_run_items_run ON run_items(run_id, position);
CREATE INDEX IF NOT EXISTS idx_run_logs_run ON run_logs(run_id, id);
"""

EXPECTED_TABLES = {"settings", "queue", "runs", "run_items", "run_logs"}
EXPECTED_INDEXES = {"idx_run_items_run", "idx_run_logs_run"}

LEGACY_RUN = {
    "status": "success",
    "started_at": "2026-01-01T00:00:00+00:00",
    "total_items": 2,
    "completed_items": 2,
    "command_template": "cat {content}",
    "workdir": "/tmp/legacy-project",
}


# -- helpers ---------------------------------------------------------------
def _table_names(conn: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%'"
        )
    }


def _index_names(conn: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' "
            "AND name NOT LIKE 'sqlite_%'"
        )
    }


def _table_columns(conn: sqlite3.Connection, table: str) -> dict[str, dict]:
    """Map column name -> {type, notnull, default, pk} from PRAGMA table_info."""
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {
        row[1]: {"type": row[2], "notnull": row[3], "default": row[4], "pk": row[5]}
        for row in rows
    }


def _seed_legacy_db(path) -> None:
    """Build a pre-migration database with one finished run, items, and a log."""
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(LEGACY_SCHEMA)
        cursor = conn.execute(
            "INSERT INTO runs(status, started_at, total_items, completed_items, "
            "command_template, workdir) VALUES (?, ?, ?, ?, ?, ?)",
            (
                LEGACY_RUN["status"],
                LEGACY_RUN["started_at"],
                LEGACY_RUN["total_items"],
                LEGACY_RUN["completed_items"],
                LEGACY_RUN["command_template"],
                LEGACY_RUN["workdir"],
            ),
        )
        run_id = cursor.lastrowid
        for position, filename in enumerate(("alpha.md", "beta.md")):
            conn.execute(
                "INSERT INTO run_items(run_id, filename, position, status, exit_code) "
                "VALUES (?, ?, ?, 'success', 0)",
                (run_id, filename, position),
            )
        conn.execute(
            "INSERT INTO run_logs(run_id, item_id, ts, stream, text) "
            "VALUES (?, 1, ?, 'stdout', 'legacy log line')",
            (run_id, LEGACY_RUN["started_at"]),
        )
        conn.commit()
    finally:
        conn.close()


def _engine_column(path) -> dict:
    store = Store(path)
    conn = store.connect()
    try:
        return _table_columns(conn, "runs")["engine"]
    finally:
        conn.close()


def assert_engine_column(column: dict) -> None:
    assert column["type"] == "TEXT"
    assert column["notnull"] == 1
    assert column["default"] == "''"


# -- fresh databases --------------------------------------------------------
class TestFreshDatabase:
    def test_creates_all_tables_and_indexes(self, tmp_path):
        store = Store(tmp_path / "app.db")
        conn = store.connect()
        try:
            assert EXPECTED_TABLES <= _table_names(conn)
            assert EXPECTED_INDEXES <= _index_names(conn)
        finally:
            conn.close()

    def test_runs_table_includes_engine_column(self, tmp_path):
        column = _engine_column(tmp_path / "app.db")
        assert_engine_column(column)

    def test_reopening_an_existing_database_is_safe(self, tmp_path):
        path = tmp_path / "app.db"
        Store(path)
        store = Store(path)  # second open must not raise
        run_id, items = store.create_run(
            "cat {content}", "/tmp/work", ["a.md"], engine="cli"
        )
        assert len(items) == 1
        assert store.get_run(run_id)["engine"] == "cli"


# -- legacy (pre-engine) databases ------------------------------------------
class TestEngineMigration:
    def test_legacy_database_gains_engine_column(self, tmp_path):
        path = tmp_path / "app.db"
        _seed_legacy_db(path)
        store = Store(path)  # must migrate without raising
        conn = store.connect()
        try:
            columns = _table_columns(conn, "runs")
        finally:
            conn.close()
        assert "engine" in columns
        assert_engine_column(columns["engine"])

    def test_legacy_rows_default_to_empty_engine(self, tmp_path):
        path = tmp_path / "app.db"
        _seed_legacy_db(path)
        store = Store(path)
        run = store.get_run(1)
        assert run is not None
        assert run["engine"] == ""

    def test_legacy_run_data_is_preserved(self, tmp_path):
        path = tmp_path / "app.db"
        _seed_legacy_db(path)
        store = Store(path)
        run = store.get_run(1)
        assert run is not None
        for key, value in LEGACY_RUN.items():
            assert run[key] == value
        assert [item["filename"] for item in run["items"]] == ["alpha.md", "beta.md"]
        assert [item["status"] for item in run["items"]] == ["success", "success"]
        assert [log["text"] for log in run["logs"]] == ["legacy log line"]

    def test_migration_is_idempotent(self, tmp_path):
        path = tmp_path / "app.db"
        _seed_legacy_db(path)
        Store(path)
        store = Store(path)  # re-migration must not raise or duplicate columns
        conn = store.connect()
        try:
            columns = _table_columns(conn, "runs")
        finally:
            conn.close()
        assert list(columns) == [
            "id",
            "status",
            "started_at",
            "finished_at",
            "total_items",
            "completed_items",
            "command_template",
            "workdir",
            "engine",
        ]
        assert store.get_run(1)["engine"] == ""

    def test_new_runs_record_engine_on_migrated_database(self, tmp_path):
        path = tmp_path / "app.db"
        _seed_legacy_db(path)
        store = Store(path)
        run_id, _ = store.create_run(
            "opencode run --auto {content}", "/tmp/work", ["gamma.md"],
            engine="opencode",
        )
        default_id, _ = store.create_run("cat {content}", "/tmp/work", ["delta.md"])
        assert store.get_run(run_id)["engine"] == "opencode"
        assert store.get_run(default_id)["engine"] == ""
        listed = {run["id"]: run for run in store.list_runs()}
        assert listed[run_id]["engine"] == "opencode"
        assert listed[default_id]["engine"] == ""

    def test_engine_column_rejects_null(self, tmp_path):
        path = tmp_path / "app.db"
        _seed_legacy_db(path)
        store = Store(path)
        conn = store.connect()
        try:
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO runs(status, started_at, command_template, workdir, engine) "
                    "VALUES ('running', '2026-01-02T00:00:00+00:00', 't', 'w', NULL)"
                )
        finally:
            conn.close()
