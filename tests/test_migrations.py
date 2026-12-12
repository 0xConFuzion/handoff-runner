"""Unit tests for the SQLite schema and the in-place column migrations.

The store migrates databases in place: ``Store._init_schema()`` re-runs the
full schema (every object is ``IF NOT EXISTS``) and then adds any missing
columns:

* ``runs.engine`` — added by the original migration (see commit 94a1630);
* the sub-step columns — ``queue.mode``/``steps_importer``/``steps_mode``/
  ``model``/``step_models``, ``runs.total_steps``/``completed_steps`` (backfilled
  from the item counters), and the ``run_items`` step columns plus the
  ``idx_run_items_parent``/``idx_run_items_order`` indexes.

These tests cover fresh databases, legacy databases shipped before each
migration, and the idempotency of re-running the migration on every startup.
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

# The schema exactly as it shipped before the sub-step columns: the
# ``engine`` column already exists, but ``queue`` has no mode/importer/model
# columns, ``runs`` has no step counters, and ``run_items`` has no step
# columns (nor the parent/order indexes).
PRE_STEP_SCHEMA = """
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
    workdir          TEXT NOT NULL,
    engine           TEXT NOT NULL DEFAULT ''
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
CREATE INDEX IF NOT EXISTS idx_run_items_filename ON run_items(filename, id);
CREATE INDEX IF NOT EXISTS idx_run_logs_run ON run_logs(run_id, id);
"""

EXPECTED_TABLES = {"settings", "queue", "runs", "run_items", "run_logs"}
EXPECTED_INDEXES = {
    "idx_run_items_run",
    "idx_run_items_filename",
    "idx_run_logs_run",
    "idx_run_items_parent",
    "idx_run_items_order",
}

LEGACY_RUN = {
    "status": "success",
    "started_at": "2026-01-01T00:00:00+00:00",
    "total_items": 2,
    "completed_items": 2,
    "command_template": "cat {content}",
    "workdir": "/tmp/legacy-project",
}

# Pre-step legacy data: one finished run (counters to backfill), one running
# run (zero counters, which must stay zero), and one queue row.
PRE_STEP_RUN_FINISHED = {
    "status": "success",
    "started_at": "2026-02-01T00:00:00+00:00",
    "total_items": 3,
    "completed_items": 3,
    "command_template": "cat {content}",
    "workdir": "/tmp/pre-step-project",
    "engine": "cli",
}
PRE_STEP_RUN_RUNNING = {
    "status": "running",
    "started_at": "2026-02-02T00:00:00+00:00",
    "total_items": 0,
    "completed_items": 0,
    "command_template": "echo {content}",
    "workdir": "/tmp/pre-step-project",
    "engine": "",
}
PRE_STEP_QUEUE_ROW = {"filename": "alpha.md", "position": 0, "enabled": 1}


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


def _seed_pre_step_db(path) -> None:
    """Build a database with the pre-step schema and a little history."""
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(PRE_STEP_SCHEMA)
        cursor = conn.execute(
            "INSERT INTO runs(status, started_at, total_items, completed_items, "
            "command_template, workdir, engine) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                PRE_STEP_RUN_FINISHED["status"],
                PRE_STEP_RUN_FINISHED["started_at"],
                PRE_STEP_RUN_FINISHED["total_items"],
                PRE_STEP_RUN_FINISHED["completed_items"],
                PRE_STEP_RUN_FINISHED["command_template"],
                PRE_STEP_RUN_FINISHED["workdir"],
                PRE_STEP_RUN_FINISHED["engine"],
            ),
        )
        finished_id = cursor.lastrowid
        for position, filename in enumerate(("alpha.md", "beta.md", "gamma.md")):
            conn.execute(
                "INSERT INTO run_items(run_id, filename, position, status, exit_code) "
                "VALUES (?, ?, ?, 'success', 0)",
                (finished_id, filename, position),
            )
        cursor = conn.execute(
            "INSERT INTO runs(status, started_at, total_items, completed_items, "
            "command_template, workdir, engine) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                PRE_STEP_RUN_RUNNING["status"],
                PRE_STEP_RUN_RUNNING["started_at"],
                PRE_STEP_RUN_RUNNING["total_items"],
                PRE_STEP_RUN_RUNNING["completed_items"],
                PRE_STEP_RUN_RUNNING["command_template"],
                PRE_STEP_RUN_RUNNING["workdir"],
                PRE_STEP_RUN_RUNNING["engine"],
            ),
        )
        running_id = cursor.lastrowid
        conn.execute(
            "INSERT INTO run_items(run_id, filename, position, status) "
            "VALUES (?, ?, ?, 'queued')",
            (running_id, "delta.md", 0),
        )
        conn.execute(
            "INSERT INTO run_logs(run_id, item_id, ts, stream, text) "
            "VALUES (?, 1, ?, 'stdout', 'pre-step log line')",
            (finished_id, PRE_STEP_RUN_FINISHED["started_at"]),
        )
        conn.execute(
            "INSERT INTO queue(filename, position, enabled) VALUES (?, ?, ?)",
            (
                PRE_STEP_QUEUE_ROW["filename"],
                PRE_STEP_QUEUE_ROW["position"],
                PRE_STEP_QUEUE_ROW["enabled"],
            ),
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


def assert_step_columns(conn: sqlite3.Connection) -> None:
    """Assert the sub-step columns exist on all three tables with the
    expected types, NOT NULL flags, and defaults."""
    queue = _table_columns(conn, "queue")
    assert queue["mode"] == {"type": "TEXT", "notnull": 1, "default": "'single'", "pk": 0}
    assert queue["steps_importer"] == {
        "type": "TEXT", "notnull": 1, "default": "'markdown-tasks'", "pk": 0,
    }
    assert queue["steps_mode"] == {"type": "TEXT", "notnull": 1, "default": "'auto'", "pk": 0}
    assert queue["model"] == {"type": "TEXT", "notnull": 1, "default": "''", "pk": 0}
    assert queue["step_models"] == {"type": "TEXT", "notnull": 1, "default": "'{}'", "pk": 0}
    assert queue["github_readonly"] == {
        "type": "INTEGER", "notnull": 1, "default": "0", "pk": 0,
    }

    runs = _table_columns(conn, "runs")
    assert runs["total_steps"] == {"type": "INTEGER", "notnull": 1, "default": "0", "pk": 0}
    assert runs["completed_steps"] == {"type": "INTEGER", "notnull": 1, "default": "0", "pk": 0}

    items = _table_columns(conn, "run_items")
    assert items["parent_id"] == {"type": "INTEGER", "notnull": 0, "default": None, "pk": 0}
    assert items["step_index"] == {"type": "INTEGER", "notnull": 1, "default": "0", "pk": 0}
    assert items["title"] == {"type": "TEXT", "notnull": 0, "default": None, "pk": 0}
    assert items["model"] == {"type": "TEXT", "notnull": 1, "default": "''", "pk": 0}
    assert items["source_start"] == {"type": "INTEGER", "notnull": 0, "default": None, "pk": 0}
    assert items["source_end"] == {"type": "INTEGER", "notnull": 0, "default": None, "pk": 0}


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
            "total_steps",
            "completed_steps",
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


# -- sub-step columns (queue/runs/run_items) ---------------------------------
class TestStepColumns:
    def test_fresh_database_has_step_columns_and_indexes(self, tmp_path):
        store = Store(tmp_path / "app.db")
        conn = store.connect()
        try:
            assert EXPECTED_TABLES <= _table_names(conn)
            assert EXPECTED_INDEXES <= _index_names(conn)
            assert_step_columns(conn)
        finally:
            conn.close()

    def test_fresh_queue_rows_get_step_defaults(self, tmp_path):
        store = Store(tmp_path / "app.db")
        directory = tmp_path / "handoffs"
        directory.mkdir()
        (directory / "a.md").write_text("# a\n", encoding="utf-8")
        store.sync_queue(directory)
        conn = store.connect()
        try:
            row = conn.execute("SELECT * FROM queue WHERE filename = 'a.md'").fetchone()
        finally:
            conn.close()
        assert row["mode"] == "single"
        assert row["steps_importer"] == "markdown-tasks"
        assert row["steps_mode"] == "auto"
        assert row["model"] == ""
        assert row["step_models"] == "{}"
        assert row["github_readonly"] == 0

    def test_legacy_database_gains_step_columns_with_defaults(self, tmp_path):
        path = tmp_path / "app.db"
        _seed_pre_step_db(path)
        store = Store(path)  # must migrate without raising
        conn = store.connect()
        try:
            assert_step_columns(conn)
            queue = conn.execute("SELECT * FROM queue").fetchall()
            assert len(queue) == 1
            assert queue[0]["mode"] == "single"
            assert queue[0]["steps_importer"] == "markdown-tasks"
            assert queue[0]["steps_mode"] == "auto"
            assert queue[0]["model"] == ""
            assert queue[0]["step_models"] == "{}"
            assert queue[0]["github_readonly"] == 0
            items = conn.execute("SELECT * FROM run_items ORDER BY id").fetchall()
            assert len(items) == 4
            for item in items:
                assert item["parent_id"] is None
                assert item["step_index"] == 0
                assert item["title"] is None
                assert item["model"] == ""
                assert item["source_start"] is None
                assert item["source_end"] is None
        finally:
            conn.close()

    def test_step_counters_are_backfilled_from_item_counters(self, tmp_path):
        path = tmp_path / "app.db"
        _seed_pre_step_db(path)
        store = Store(path)
        finished = store.get_run(1)
        running = store.get_run(2)
        assert finished is not None and running is not None
        # The finished run's counters are copied from the item counters...
        assert finished["total_steps"] == 3
        assert finished["completed_steps"] == 3
        # ...while a run with zero item counters stays at zero.
        assert running["total_steps"] == 0
        assert running["completed_steps"] == 0

    def test_legacy_rows_keep_their_data(self, tmp_path):
        path = tmp_path / "app.db"
        _seed_pre_step_db(path)
        store = Store(path)
        finished = store.get_run(1)
        assert finished is not None
        for key, value in PRE_STEP_RUN_FINISHED.items():
            assert finished[key] == value
        assert [item["filename"] for item in finished["items"]] == [
            "alpha.md",
            "beta.md",
            "gamma.md",
        ]
        assert [item["status"] for item in finished["items"]] == [
            "success",
            "success",
            "success",
        ]
        assert [log["text"] for log in finished["logs"]] == ["pre-step log line"]
        running = store.get_run(2)
        assert running is not None
        for key, value in PRE_STEP_RUN_RUNNING.items():
            assert running[key] == value
        assert [item["filename"] for item in running["items"]] == ["delta.md"]
        assert running["items"][0]["status"] == "queued"
        assert store.get_queue() == [
            {
                "filename": PRE_STEP_QUEUE_ROW["filename"],
                "position": PRE_STEP_QUEUE_ROW["position"],
                "enabled": True,
                "mode": "single",
                "steps_importer": "markdown-tasks",
                "steps_mode": "auto",
                "model": "",
                "model_engine": "",
                "step_models": {},
                "github_readonly": False,
            }
        ]

    def test_reopening_a_migrated_database_is_idempotent(self, tmp_path):
        path = tmp_path / "app.db"
        _seed_pre_step_db(path)
        Store(path)
        store = Store(path)  # second open must not raise or duplicate anything
        conn = store.connect()
        try:
            queue = _table_columns(conn, "queue")
            runs = _table_columns(conn, "runs")
            items = _table_columns(conn, "run_items")
            assert list(queue) == [
                "filename",
                "position",
                "enabled",
                "mode",
                "steps_importer",
                "steps_mode",
                "model",
                "model_engine",
                "step_models",
                "github_readonly",
            ]
            assert list(runs) == [
                "id",
                "status",
                "started_at",
                "finished_at",
                "total_items",
                "completed_items",
                "command_template",
                "workdir",
                "engine",
                "total_steps",
                "completed_steps",
            ]
            assert list(items) == [
                "id",
                "run_id",
                "filename",
                "position",
                "status",
                "exit_code",
                "note",
                "started_at",
                "finished_at",
                "parent_id",
                "step_index",
                "step_key",
                "title",
                "model",
                "source_start",
                "source_end",
            ]
            assert EXPECTED_INDEXES <= _index_names(conn)
            assert conn.execute("SELECT COUNT(*) FROM queue").fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 2
            assert conn.execute("SELECT COUNT(*) FROM run_items").fetchone()[0] == 4
        finally:
            conn.close()
        # The backfill must not re-run on the second open: the counters are
        # unchanged and the data is intact.
        assert store.get_run(1)["total_steps"] == 3
        assert store.get_run(1)["completed_steps"] == 3
        assert store.get_run(2)["total_steps"] == 0
        assert store.get_run(2)["completed_steps"] == 0
        assert store.get_queue()[0]["filename"] == "alpha.md"
