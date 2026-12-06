"""SQLite persistence for the queue, runs, logs, and settings."""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

SCHEMA = """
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


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def iso_from_mtime(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).astimezone().isoformat(timespec="seconds")


class Store:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # Concurrent HTTP requests can all reconcile the queue at once. A
        # re-entrant lock lets an importer hold it across file publication and
        # a nested sync_queue() call.
        self._queue_lock = threading.RLock()
        self._init_schema()

    # -- plumbing ---------------------------------------------------------
    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    def _init_schema(self) -> None:
        conn = self.connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(runs)").fetchall()}
            if "engine" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN engine TEXT NOT NULL DEFAULT ''")
            conn.commit()
        finally:
            conn.close()

    def _vacuum(self) -> None:
        """Reclaim disk space after history rows have been deleted."""
        conn = self.connect()
        try:
            # VACUUM cannot run inside an implicit transaction.
            conn.isolation_level = None
            conn.execute("VACUUM")
        finally:
            conn.close()

    # -- settings ---------------------------------------------------------
    def get_settings(self) -> dict[str, str]:
        conn = self.connect()
        try:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
        finally:
            conn.close()
        return {row["key"]: row["value"] for row in rows}

    def set_settings(self, values: dict[str, Any]) -> None:
        conn = self.connect()
        try:
            conn.executemany(
                "INSERT INTO settings(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                [(key, str(value)) for key, value in values.items()],
            )
            conn.commit()
        finally:
            conn.close()

    def ensure_settings(self, defaults: dict[str, str]) -> None:
        existing = self.get_settings()
        missing = {key: value for key, value in defaults.items() if key not in existing}
        if missing:
            self.set_settings(missing)

    def migrate_settings(
        self, mutate: Callable[[dict[str, str]], dict[str, str]]
    ) -> dict[str, str]:
        """Apply a one-way settings migration, persisting the changes it returns."""
        changes = mutate(self.get_settings())
        if changes:
            self.set_settings(changes)
        return changes

    # -- queue ------------------------------------------------------------
    @contextmanager
    def queue_lock(self) -> Iterator[None]:
        """Hold the queue reconciliation lock across a multi-step operation."""
        with self._queue_lock:
            yield

    def sync_queue(self, directory: str | Path) -> list[dict]:
        """Reconcile the queue with the .md files currently on disk."""
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        with self._queue_lock:
            on_disk = sorted(
                entry.name
                for entry in directory.iterdir()
                if entry.is_file() and entry.suffix.lower() == ".md"
            )
            conn = self.connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                existing = {
                    row["filename"]
                    for row in conn.execute("SELECT filename FROM queue").fetchall()
                }
                for name in existing - set(on_disk):
                    conn.execute("DELETE FROM queue WHERE filename = ?", (name,))
                max_position = conn.execute(
                    "SELECT COALESCE(MAX(position), -1) FROM queue"
                ).fetchone()[0]
                for name in on_disk:
                    if name not in existing:
                        max_position += 1
                        conn.execute(
                            "INSERT OR IGNORE INTO queue(filename, position, enabled) "
                            "VALUES (?, ?, 1)",
                            (name, max_position),
                        )
                conn.commit()
            finally:
                conn.close()
            # Keep the snapshot and the returned rows in the same critical
            # section so a concurrent importer cannot change enabled state in
            # between reconciliation and the caller's read.
            return self.get_queue()

    def get_queue(self) -> list[dict]:
        with self._queue_lock:
            conn = self.connect()
            try:
                rows = conn.execute(
                    "SELECT filename, position, enabled FROM queue ORDER BY position, filename"
                ).fetchall()
            finally:
                conn.close()
        return [
            {
                "filename": row["filename"],
                "position": row["position"],
                "enabled": bool(row["enabled"]),
            }
            for row in rows
        ]

    def set_order(self, filenames: Iterable[str]) -> None:
        with self._queue_lock:
            conn = self.connect()
            try:
                known = {
                    row["filename"]
                    for row in conn.execute("SELECT filename FROM queue").fetchall()
                }
                ordered = [name for name in filenames if name in known]
                # Keep anything the client forgot at the end rather than dropping it.
                for name in sorted(known - set(ordered)):
                    ordered.append(name)
                conn.executemany(
                    "UPDATE queue SET position = ? WHERE filename = ?",
                    [(index, name) for index, name in enumerate(ordered)],
                )
                conn.commit()
            finally:
                conn.close()

    def set_enabled(self, filename: str, enabled: bool) -> None:
        with self._queue_lock:
            conn = self.connect()
            try:
                conn.execute(
                    "UPDATE queue SET enabled = ? WHERE filename = ?",
                    (1 if enabled else 0, filename),
                )
                conn.commit()
            finally:
                conn.close()

    def remove_from_queue(self, filename: str) -> None:
        with self._queue_lock:
            conn = self.connect()
            try:
                conn.execute("DELETE FROM queue WHERE filename = ?", (filename,))
                conn.commit()
            finally:
                conn.close()

    def enabled_filenames(self) -> list[str]:
        with self._queue_lock:
            conn = self.connect()
            try:
                rows = conn.execute(
                    "SELECT filename FROM queue WHERE enabled = 1 ORDER BY position, filename"
                ).fetchall()
            finally:
                conn.close()
        return [row["filename"] for row in rows]

    def latest_item_by_filename(self) -> dict[str, dict]:
        """Return the most recent run item for each handoff filename."""
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT ri.filename, ri.status, ri.note, ri.finished_at, "
                "       ri.run_id, r.started_at AS run_started_at "
                "FROM run_items ri "
                "JOIN runs r ON r.id = ri.run_id "
                "JOIN (SELECT filename, MAX(id) AS item_id "
                "      FROM run_items GROUP BY filename) latest "
                "  ON latest.item_id = ri.id"
            ).fetchall()
        finally:
            conn.close()
        return {
            row["filename"]: {
                "run_id": row["run_id"],
                "status": row["status"],
                "note": row["note"],
                "finished_at": row["finished_at"],
                "started_at": row["run_started_at"],
            }
            for row in rows
        }

    # -- runs -------------------------------------------------------------
    def create_run(
        self,
        template: str,
        workdir: str,
        filenames: list[str],
        started_at: str | None = None,
        engine: str = "",
    ) -> tuple[int, list[dict]]:
        started_at = started_at or now_iso()
        conn = self.connect()
        try:
            cursor = conn.execute(
                "INSERT INTO runs(status, started_at, total_items, command_template, workdir, engine) "
                "VALUES ('running', ?, ?, ?, ?, ?)",
                (started_at, len(filenames), template, workdir, engine),
            )
            run_id = int(cursor.lastrowid)
            items = []
            for position, filename in enumerate(filenames):
                item_cursor = conn.execute(
                    "INSERT INTO run_items(run_id, filename, position, status) "
                    "VALUES (?, ?, ?, 'queued')",
                    (run_id, filename, position),
                )
                items.append(
                    {
                        "id": int(item_cursor.lastrowid),
                        "run_id": run_id,
                        "filename": filename,
                        "position": position,
                        "status": "queued",
                        "exit_code": None,
                        "note": None,
                        "started_at": None,
                        "finished_at": None,
                    }
                )
            conn.commit()
        finally:
            conn.close()
        return run_id, items

    def update_run(self, run_id: int, **fields: Any) -> None:
        if not fields:
            return
        columns = ", ".join(f"{key} = ?" for key in fields)
        conn = self.connect()
        try:
            conn.execute(
                f"UPDATE runs SET {columns} WHERE id = ?",
                (*fields.values(), run_id),
            )
            conn.commit()
        finally:
            conn.close()

    def update_run_item(self, item_id: int, **fields: Any) -> None:
        if not fields:
            return
        columns = ", ".join(f"{key} = ?" for key in fields)
        conn = self.connect()
        try:
            conn.execute(
                f"UPDATE run_items SET {columns} WHERE id = ?",
                (*fields.values(), item_id),
            )
            conn.commit()
        finally:
            conn.close()

    def append_logs_batch(
        self, rows: list[tuple[int, int | None, str, str, str]]
    ) -> None:
        """Insert (run_id, item_id, ts, stream, text) rows in one transaction."""
        if not rows:
            return
        conn = self.connect()
        try:
            conn.executemany(
                "INSERT INTO run_logs(run_id, item_id, ts, stream, text) "
                "VALUES (?, ?, ?, ?, ?)",
                rows,
            )
            conn.commit()
        finally:
            conn.close()

    def add_logs(self, rows: list[tuple[int, int | None, str, str, str]]) -> None:
        """rows: (run_id, item_id, ts, stream, text)."""
        self.append_logs_batch(rows)

    def list_runs(self, limit: int = 100) -> list[dict]:
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            run_ids = [row["id"] for row in rows]
            counts: dict[int, sqlite3.Row] = {}
            items: dict[int, list[dict]] = {}
            if run_ids:
                placeholders = ",".join("?" for _ in run_ids)
                counts = {
                    row["run_id"]: row
                    for row in conn.execute(
                        "SELECT run_id, "
                        "SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) AS success, "
                        "SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed, "
                        "SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled, "
                        "SUM(CASE WHEN status = 'skipped' THEN 1 ELSE 0 END) AS skipped "
                        f"FROM run_items WHERE run_id IN ({placeholders}) "
                        "GROUP BY run_id",
                        run_ids,
                    ).fetchall()
                }
                for item in conn.execute(
                    f"SELECT run_id, filename, status, note FROM run_items "
                    f"WHERE run_id IN ({placeholders}) ORDER BY position, id",
                    run_ids,
                ).fetchall():
                    items.setdefault(item["run_id"], []).append(
                        {
                            "filename": item["filename"],
                            "status": item["status"],
                            "note": item["note"],
                        }
                    )
        finally:
            conn.close()

        runs = []
        for row in rows:
            stats = counts.get(row["id"])
            runs.append(
                {
                    **dict(row),
                    "success_count": int(stats["success"] or 0) if stats else 0,
                    "failed_count": int(stats["failed"] or 0) if stats else 0,
                    "cancelled_count": int(stats["cancelled"] or 0) if stats else 0,
                    "skipped_count": int(stats["skipped"] or 0) if stats else 0,
                    "item_count": len(items.get(row["id"], [])),
                    "items": items.get(row["id"], []),
                }
            )
        return runs

    def get_run(self, run_id: int, include_logs: bool = True) -> dict | None:
        conn = self.connect()
        try:
            run = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if run is None:
                return None
            items = conn.execute(
                "SELECT * FROM run_items WHERE run_id = ? ORDER BY position, id",
                (run_id,),
            ).fetchall()
            logs = []
            if include_logs:
                logs = conn.execute(
                    "SELECT id, run_id, item_id, ts, stream, text FROM run_logs "
                    "WHERE run_id = ? ORDER BY id",
                    (run_id,),
                ).fetchall()
        finally:
            conn.close()
        return {
            **dict(run),
            "items": [dict(item) for item in items],
            "logs": [dict(log) for log in logs],
        }

    def get_item_logs(self, run_id: int, item_id: int) -> list[dict]:
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT id, run_id, item_id, ts, stream, text FROM run_logs "
                "WHERE run_id = ? AND item_id = ? ORDER BY id",
                (run_id, item_id),
            ).fetchall()
        finally:
            conn.close()
        return [dict(row) for row in rows]

    def get_recent_logs(self, run_id: int, limit: int = 5000) -> list[dict]:
        """Return up to ``limit`` of the newest logs in chronological order."""
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT id, run_id, item_id, ts, stream, text FROM run_logs "
                "WHERE run_id = ? ORDER BY id DESC LIMIT ?",
                (run_id, limit),
            ).fetchall()
        finally:
            conn.close()
        return [dict(row) for row in reversed(rows)]

    def get_run_item(self, run_id: int, item_id: int) -> dict | None:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM run_items WHERE run_id = ? AND id = ?",
                (run_id, item_id),
            ).fetchone()
        finally:
            conn.close()
        return dict(row) if row else None

    def delete_run(self, run_id: int) -> bool:
        conn = self.connect()
        try:
            cursor = conn.execute("DELETE FROM runs WHERE id = ?", (run_id,))
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    def clear_history(self) -> None:
        conn = self.connect()
        try:
            with conn:
                conn.execute("DELETE FROM runs")
        finally:
            conn.close()
        self._vacuum()

    def prune_history(self, keep_runs: int) -> int:
        """Delete all but the newest *keep_runs* runs and reclaim space."""
        keep = max(int(keep_runs), 0)
        if keep <= 0:
            return 0
        conn = self.connect()
        try:
            with conn:
                cutoff = conn.execute(
                    "SELECT id FROM runs ORDER BY id DESC LIMIT 1 OFFSET ?",
                    (keep,),
                ).fetchone()
                if cutoff is None:
                    return 0
                cursor = conn.execute(
                    "DELETE FROM runs WHERE id <= ?", (cutoff["id"],)
                )
                deleted = max(cursor.rowcount, 0)
        finally:
            conn.close()
        if deleted:
            self._vacuum()
        return deleted

    def enforce_history_retention(self) -> int:
        """Apply the stored ``history_retention_runs`` setting, if any.

        ``0`` (the default) keeps every run, preserving the existing behaviour.
        """
        try:
            keep = int(str(self.get_settings().get("history_retention_runs") or "0"))
        except (TypeError, ValueError):
            keep = 0
        return self.prune_history(keep)

    def fail_stale_runs(self) -> int:
        """Mark runs left in 'running' by a crash/restart as failed."""
        conn = self.connect()
        try:
            stale = [
                row["id"]
                for row in conn.execute(
                    "SELECT id FROM runs WHERE status = 'running'"
                ).fetchall()
            ]
            if not stale:
                return 0
            finished = now_iso()
            conn.execute(
                "UPDATE runs SET status = 'failed', finished_at = ? WHERE status = 'running'",
                (finished,),
            )
            placeholders = ",".join("?" for _ in stale)
            conn.execute(
                f"UPDATE run_items SET status = 'failed', "
                f"note = 'Interrupted (app restarted)', finished_at = ? "
                f"WHERE run_id IN ({placeholders}) AND status IN ('running', 'queued')",
                (finished, *stale),
            )
            conn.commit()
        finally:
            conn.close()
        return len(stale)

    def last_run(self, include_logs: bool = True) -> dict | None:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT id FROM runs ORDER BY id DESC LIMIT 1"
            ).fetchone()
        finally:
            conn.close()
        return self.get_run(int(row["id"]), include_logs=include_logs) if row else None
