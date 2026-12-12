"""SQLite persistence for the queue, runs, logs, and settings."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

# A step key is a 16-character lowercase hex string (the task fingerprint).
STEP_KEY_RE = re.compile(r"^[0-9a-f]{16}$")


# Fields safe to expose for a background task. Process ids, owning paths, and
# the full command are internal and must never reach an API/SSE client.
_TASK_PUBLIC_FIELDS = (
    "id",
    "run_id",
    "item_id",
    "title",
    "status",
    "detached",
    "created_at",
    "started_at",
    "finished_at",
    "exit_code",
    "last_activity",
    "output_bytes",
    "note",
)


def public_task(task: dict[str, Any]) -> dict[str, Any]:
    """Project a ``run_tasks`` row to its API-safe shape."""
    view = {key: task.get(key) for key in _TASK_PUBLIC_FIELDS}
    view["title"] = view.get("title") or task.get("id")
    view["detached"] = bool(task.get("detached"))
    view["output_bytes"] = int(task.get("output_bytes") or 0)
    return view

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS queue (
    filename       TEXT PRIMARY KEY,
    position       INTEGER NOT NULL,
    enabled        INTEGER NOT NULL DEFAULT 1,
    mode           TEXT NOT NULL DEFAULT 'single',
    steps_importer TEXT NOT NULL DEFAULT 'markdown-tasks',
    steps_mode     TEXT NOT NULL DEFAULT 'auto',
    model          TEXT NOT NULL DEFAULT '',
    model_engine   TEXT NOT NULL DEFAULT '',
    step_models    TEXT NOT NULL DEFAULT '{}',
    github_readonly INTEGER NOT NULL DEFAULT 0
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
    engine           TEXT NOT NULL DEFAULT '',
    total_steps      INTEGER NOT NULL DEFAULT 0,
    completed_steps  INTEGER NOT NULL DEFAULT 0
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
    finished_at TEXT,
    parent_id   INTEGER REFERENCES run_items(id) ON DELETE CASCADE,
    step_index  INTEGER NOT NULL DEFAULT 0,
    step_key    TEXT NOT NULL DEFAULT '',
    title       TEXT,
    model       TEXT NOT NULL DEFAULT '',
    source_start INTEGER,
    source_end   INTEGER
);

CREATE TABLE IF NOT EXISTS run_logs (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id  INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    item_id INTEGER,
    ts      TEXT NOT NULL,
    stream  TEXT NOT NULL DEFAULT 'stdout',
    text    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS run_tasks (
    id            TEXT PRIMARY KEY,
    run_id        INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    item_id       INTEGER,
    parent_task_id TEXT,
    title         TEXT NOT NULL DEFAULT '',
    command       TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'running',
    pid           INTEGER,
    pgid          INTEGER,
    process_start INTEGER,
    detached      INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    started_at    TEXT,
    finished_at   TEXT,
    exit_code     INTEGER,
    last_activity TEXT,
    output_path   TEXT NOT NULL DEFAULT '',
    output_bytes  INTEGER NOT NULL DEFAULT 0,
    note          TEXT
);

CREATE INDEX IF NOT EXISTS idx_run_items_run ON run_items(run_id, position);
CREATE INDEX IF NOT EXISTS idx_run_items_filename ON run_items(filename, id);
CREATE INDEX IF NOT EXISTS idx_run_logs_run ON run_logs(run_id, id);
CREATE INDEX IF NOT EXISTS idx_run_tasks_run_status
    ON run_tasks(run_id, status, created_at);
CREATE INDEX IF NOT EXISTS idx_run_tasks_item ON run_tasks(item_id);
"""

# Indexes that depend on the sub-step columns. They are created after the
# column migration in _init_schema: on a legacy database the columns do not
# exist yet when SCHEMA runs, so creating these indexes there would fail.
STEP_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_run_items_parent ON run_items(parent_id);
CREATE INDEX IF NOT EXISTS idx_run_items_order
    ON run_items(run_id, position, step_index, id);
"""


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def iso_from_mtime(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).astimezone().isoformat(timespec="seconds")


def _restrict_permissions(path: Path, mode: int) -> None:
    """Best-effort chmod; never fail the caller over permissions."""
    try:
        if path.exists():
            os.chmod(path, mode)
    except OSError:
        pass


def _is_handoff_file(entry: Path, root: Path) -> bool:
    """True for a real .md file that stays inside the handoff folder.

    Escaping symlinks are skipped: they would be hidden from the queue list
    (the payload enforces confinement) yet stay enabled in the database and
    block every run with "Handoff file not found".
    """
    try:
        if not entry.is_file() or entry.suffix.lower() != ".md":
            return False
        return entry.resolve().is_relative_to(root)
    except OSError:
        return False


class Store:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        _restrict_permissions(self.db_path.parent, 0o700)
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
        # The database and its WAL/SHM sidecars hold handoff text: owner-only.
        for suffix in ("", "-wal", "-shm"):
            _restrict_permissions(Path(str(self.db_path) + suffix), 0o600)
        return conn

    def _init_schema(self) -> None:
        conn = self.connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
            # Databases shipped before the engine column: keep the explicit
            # check for the column the original migration added.
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(runs)").fetchall()}
            if "engine" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN engine TEXT NOT NULL DEFAULT ''")
            # Databases shipped before the sub-step columns: add any that are
            # missing. Safe to run on every startup (idempotent).
            self._ensure_columns(
                conn,
                "queue",
                {
                    "mode": "TEXT NOT NULL DEFAULT 'single'",
                    "steps_importer": "TEXT NOT NULL DEFAULT 'markdown-tasks'",
                    "steps_mode": "TEXT NOT NULL DEFAULT 'auto'",
                    "model": "TEXT NOT NULL DEFAULT ''",
                    "model_engine": "TEXT NOT NULL DEFAULT ''",
                    "step_models": "TEXT NOT NULL DEFAULT '{}'",
                    "github_readonly": "INTEGER NOT NULL DEFAULT 0",
                },
            )
            self._normalise_step_models(conn)
            self._ensure_columns(
                conn,
                "runs",
                {
                    "total_steps": "INTEGER NOT NULL DEFAULT 0",
                    "completed_steps": "INTEGER NOT NULL DEFAULT 0",
                },
            )
            self._ensure_columns(
                conn,
                "run_items",
                {
                    "parent_id": "INTEGER REFERENCES run_items(id) ON DELETE CASCADE",
                    "step_index": "INTEGER NOT NULL DEFAULT 0",
                    "step_key": "TEXT NOT NULL DEFAULT ''",
                    "title": "TEXT",
                    "model": "TEXT NOT NULL DEFAULT ''",
                    "source_start": "INTEGER",
                    "source_end": "INTEGER",
                },
            )
            # Create the indexes that depend on the sub-step columns now
            # that they exist (they cannot be part of SCHEMA because a
            # legacy database lacks the columns when SCHEMA runs).
            conn.executescript(STEP_INDEXES)
            # Backfill the step counters from the item counters once, after
            # the columns exist. The WHERE clauses make it a no-op on
            # databases that already carry real step counts.
            conn.execute(
                "UPDATE runs SET total_steps = total_items "
                "WHERE total_steps = 0 AND total_items > 0"
            )
            conn.execute(
                "UPDATE runs SET completed_steps = completed_items "
                "WHERE completed_steps = 0 AND completed_items > 0"
            )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _ensure_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
        """Add any missing columns to *table* (idempotent startup migration)."""
        existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        for name, definition in columns.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")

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
            root = directory.resolve()
            on_disk = sorted(
                entry.name
                for entry in directory.iterdir()
                if _is_handoff_file(entry, root)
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
                    "SELECT filename, position, enabled, mode, steps_importer, "
                    "steps_mode, model, model_engine, step_models, github_readonly "
                    "FROM queue ORDER BY position, filename"
                ).fetchall()
            finally:
                conn.close()
        return [
            {
                "filename": row["filename"],
                "position": row["position"],
                "enabled": bool(row["enabled"]),
                "mode": row["mode"] or "single",
                "steps_importer": row["steps_importer"],
                "steps_mode": row["steps_mode"],
                "model": row["model"],
                "model_engine": row["model_engine"],
                "step_models": self._decode_step_models(row["step_models"]),
                "github_readonly": bool(row["github_readonly"]),
            }
            for row in rows
        ]

    def get_queue_entry(self, filename: str) -> dict | None:
        """Return one queue row (same shape as ``get_queue`` entries) or None."""
        with self._queue_lock:
            conn = self.connect()
            try:
                row = conn.execute(
                    "SELECT filename, position, enabled, mode, steps_importer, "
                    "steps_mode, model, model_engine, step_models, github_readonly "
                    "FROM queue WHERE filename = ?",
                    (filename,),
                ).fetchone()
            finally:
                conn.close()
        if row is None:
            return None
        return {
            "filename": row["filename"],
            "position": row["position"],
            "enabled": bool(row["enabled"]),
            "mode": row["mode"] or "single",
            "steps_importer": row["steps_importer"],
            "steps_mode": row["steps_mode"],
            "model": row["model"],
            "model_engine": row["model_engine"],
            "step_models": self._decode_step_models(row["step_models"]),
            "github_readonly": bool(row["github_readonly"]),
        }

    @staticmethod
    def _decode_step_models(raw: str | None) -> dict:
        """Decode the ``step_models`` JSON text into ``{key: {model, engine}}``.

        Invalid JSON yields ``{}``. Legacy plain-string values are normalised to
        ``{"model": value, "engine": ""}`` (an empty engine means "any engine").
        """
        if not raw:
            return {}
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            return {}
        if not isinstance(value, dict):
            return {}
        models: dict[str, dict[str, str]] = {}
        for key, entry in value.items():
            if isinstance(entry, str):
                models[str(key)] = {"model": entry, "engine": ""}
            elif isinstance(entry, dict):
                models[str(key)] = {
                    "model": str(entry.get("model") or ""),
                    "engine": str(entry.get("engine") or ""),
                }
        return models

    @staticmethod
    def _normalise_step_models(conn: sqlite3.Connection) -> None:
        """Rewrite legacy string overrides to ``{model, engine}`` once.

        Runs at every startup but only writes rows that still use the old
        string form (or an invalid value), so it is idempotent and cheap.
        """
        rows = conn.execute("SELECT filename, step_models FROM queue").fetchall()
        for row in rows:
            try:
                value = json.loads(row["step_models"] or "{}")
            except (TypeError, ValueError):
                continue
            if not isinstance(value, dict):
                continue
            normalised: dict[str, dict[str, str]] = {}
            changed = False
            for key, entry in value.items():
                if isinstance(entry, str):
                    normalised[str(key)] = {"model": entry, "engine": ""}
                    changed = True
                elif isinstance(entry, dict):
                    normalised[str(key)] = {
                        "model": str(entry.get("model") or ""),
                        "engine": str(entry.get("engine") or ""),
                    }
                else:
                    changed = True
            if changed:
                conn.execute(
                    "UPDATE queue SET step_models = ? WHERE filename = ?",
                    (json.dumps(normalised, sort_keys=True), row["filename"]),
                )
        conn.commit()

    def set_queue_mode(
        self,
        filename: str,
        mode: str,
        *,
        importer: str | None = None,
        steps_mode: str | None = None,
    ) -> None:
        """Update the queue row's step-mode fields (only the ones supplied)."""
        if mode not in ("single", "steps"):
            raise ValueError(f"Invalid queue mode: {mode!r}")
        assignments = ["mode = ?"]
        params: list[Any] = [mode]
        if importer is not None:
            assignments.append("steps_importer = ?")
            params.append(importer)
        if steps_mode is not None:
            assignments.append("steps_mode = ?")
            params.append(steps_mode)
        params.append(filename)
        conn = self.connect()
        try:
            conn.execute(
                f"UPDATE queue SET {', '.join(assignments)} WHERE filename = ?",
                params,
            )
            conn.commit()
        finally:
            conn.close()

    def set_queue_model(self, filename: str, model: str, engine: str = "") -> None:
        conn = self.connect()
        try:
            conn.execute(
                "UPDATE queue SET model = ?, model_engine = ? WHERE filename = ?",
                (model, engine, filename),
            )
            conn.commit()
        finally:
            conn.close()

    def set_queue_github_readonly(self, filename: str, enabled: bool) -> None:
        conn = self.connect()
        try:
            conn.execute(
                "UPDATE queue SET github_readonly = ? WHERE filename = ?",
                (1 if enabled else 0, filename),
            )
            conn.commit()
        finally:
            conn.close()

    def set_queue_step_model(
        self, filename: str, step_key: str, model: str, engine: str = ""
    ) -> None:
        """Set one step's model override; the map is stored as sorted JSON."""
        if not STEP_KEY_RE.fullmatch(step_key):
            raise ValueError(f"Invalid step key: {step_key!r}")
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT step_models FROM queue WHERE filename = ?", (filename,)
            ).fetchone()
            models = self._decode_step_models(row["step_models"] if row else None)
            if model:
                models[step_key] = {"model": model, "engine": engine}
            else:
                models.pop(step_key, None)
            conn.execute(
                "UPDATE queue SET step_models = ? WHERE filename = ?",
                (json.dumps(models, sort_keys=True), filename),
            )
            conn.commit()
        finally:
            conn.close()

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
        """Return the most recent run item for each handoff filename.

        Only parent items (``parent_id IS NULL``) are considered, so a child
        step can never become the queue's "last run" badge.
        """
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT ri.filename, ri.status, ri.note, ri.finished_at, "
                "       ri.run_id, r.started_at AS run_started_at "
                "FROM run_items ri "
                "JOIN runs r ON r.id = ri.run_id "
                "JOIN (SELECT filename, MAX(id) AS item_id "
                "      FROM run_items WHERE parent_id IS NULL "
                "      GROUP BY filename) latest "
                "  ON latest.item_id = ri.id "
                "WHERE ri.parent_id IS NULL"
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
        models: dict[str, str] | None = None,
    ) -> tuple[int, list[dict]]:
        """Create a run with one parent item per filename.

        When *models* is provided, the parent item for each filename stores
        ``model=models.get(filename, "")``. ``total_steps`` starts at
        ``len(filenames)``; callers that add child steps run
        ``recompute_run_totals`` afterwards.
        """
        started_at = started_at or now_iso()
        conn = self.connect()
        try:
            cursor = conn.execute(
                "INSERT INTO runs(status, started_at, total_items, total_steps, "
                "command_template, workdir, engine) "
                "VALUES ('running', ?, ?, ?, ?, ?, ?)",
                (started_at, len(filenames), len(filenames), template, workdir, engine),
            )
            run_id = int(cursor.lastrowid)
            items = []
            for position, filename in enumerate(filenames):
                model = (models or {}).get(filename, "")
                item_cursor = conn.execute(
                    "INSERT INTO run_items(run_id, filename, position, status, model) "
                    "VALUES (?, ?, ?, 'queued', ?)",
                    (run_id, filename, position, model),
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
                        "parent_id": None,
                        "step_index": 0,
                        "step_key": "",
                        "title": None,
                        "model": model,
                        "source_start": None,
                        "source_end": None,
                    }
                )
            conn.commit()
        finally:
            conn.close()
        return run_id, items

    def add_run_steps(
        self, run_id: int, parent_id: int, steps: list[dict]
    ) -> list[dict]:
        """Insert child steps under a parent run item.

        Each step dict may contain: title, model, step_key, source_start,
        source_end.
        Children share the parent's position and get step_index 1..N.
        Returns the inserted rows shaped like create_run items.
        """
        conn = self.connect()
        try:
            parent = conn.execute(
                "SELECT id, run_id, filename, position FROM run_items WHERE id = ?",
                (parent_id,),
            ).fetchone()
            if parent is None or parent["run_id"] != run_id:
                raise ValueError(f"Parent item {parent_id} not found in run {run_id}")
            items = []
            for index, step in enumerate(steps, start=1):
                item_cursor = conn.execute(
                    "INSERT INTO run_items(run_id, filename, position, status, parent_id, "
                    "step_index, step_key, title, model, source_start, source_end) "
                    "VALUES (?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?, ?)",
                    (
                        run_id,
                        parent["filename"],
                        parent["position"],
                        parent_id,
                        index,
                        step.get("step_key", ""),
                        step.get("title"),
                        step.get("model", ""),
                        step.get("source_start"),
                        step.get("source_end"),
                    ),
                )
                items.append(
                    {
                        "id": int(item_cursor.lastrowid),
                        "run_id": run_id,
                        "filename": parent["filename"],
                        "position": parent["position"],
                        "status": "queued",
                        "exit_code": None,
                        "note": None,
                        "started_at": None,
                        "finished_at": None,
                        "parent_id": parent_id,
                        "step_index": index,
                        "step_key": step.get("step_key", ""),
                        "title": step.get("title"),
                        "model": step.get("model", ""),
                        "source_start": step.get("source_start"),
                        "source_end": step.get("source_end"),
                    }
                )
            conn.commit()
        finally:
            conn.close()
        return items

    def recompute_run_totals(self, run_id: int) -> dict:
        """Recompute the runs counters from the run_items tree.

        ``total_items`` counts parents, ``total_steps`` counts leaves (items
        with no children), and the ``completed_*`` counters count items in a
        terminal status (success, failed, cancelled, skipped).
        """
        terminal = "'success', 'failed', 'cancelled', 'skipped'"
        conn = self.connect()
        try:
            conn.execute(
                "UPDATE runs SET "
                "total_items = ("
                "  SELECT COUNT(*) FROM run_items "
                "  WHERE run_id = ? AND parent_id IS NULL), "
                "total_steps = ("
                "  SELECT COUNT(*) FROM run_items child "
                "  WHERE child.run_id = ? AND NOT EXISTS ("
                "    SELECT 1 FROM run_items grand "
                "    WHERE grand.run_id = ? AND grand.parent_id = child.id)), "
                "completed_items = ("
                "  SELECT COUNT(*) FROM run_items "
                "  WHERE run_id = ? AND parent_id IS NULL "
                f"  AND status IN ({terminal})), "
                "completed_steps = ("
                "  SELECT COUNT(*) FROM run_items child "
                "  WHERE child.run_id = ? AND NOT EXISTS ("
                "    SELECT 1 FROM run_items grand "
                "    WHERE grand.run_id = ? AND grand.parent_id = child.id) "
                f"  AND child.status IN ({terminal})) "
                "WHERE id = ?",
                (run_id, run_id, run_id, run_id, run_id, run_id, run_id),
            )
            conn.commit()
            row = conn.execute(
                "SELECT total_items, completed_items, total_steps, completed_steps "
                "FROM runs WHERE id = ?",
                (run_id,),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            raise ValueError(f"Run {run_id} not found")
        return {
            "total_items": row["total_items"],
            "completed_items": row["completed_items"],
            "total_steps": row["total_steps"],
            "completed_steps": row["completed_steps"],
        }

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
                        "AND parent_id IS NULL "
                        "GROUP BY run_id",
                        run_ids,
                    ).fetchall()
                }
                for item in conn.execute(
                    f"SELECT run_id, filename, status, note FROM run_items "
                    f"WHERE run_id IN ({placeholders}) AND parent_id IS NULL "
                    "ORDER BY position, id",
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
                "SELECT * FROM run_items WHERE run_id = ? "
                "ORDER BY position, step_index, id",
                (run_id,),
            ).fetchall()
            tasks = conn.execute(
                "SELECT * FROM run_tasks WHERE run_id = ? ORDER BY created_at, id",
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
            "tasks": [public_task(dict(task)) for task in tasks],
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

    # -- background tasks --------------------------------------------------
    _TASK_FIELDS = (
        "run_id",
        "item_id",
        "parent_task_id",
        "title",
        "command",
        "status",
        "pid",
        "pgid",
        "process_start",
        "detached",
        "created_at",
        "started_at",
        "finished_at",
        "exit_code",
        "last_activity",
        "output_path",
        "output_bytes",
        "note",
    )

    # Columns declared NOT NULL with a SQL default in SCHEMA. Because every
    # field is always present in the INSERT, a Python ``None`` would override
    # the SQL default, so substitute the same value here.
    _TASK_DEFAULTS = {
        "title": "",
        "command": "",
        "status": "running",
        "detached": 0,
        "output_path": "",
        "output_bytes": 0,
    }

    def create_task(self, task: dict[str, Any]) -> dict[str, Any]:
        """Insert one background-task record and return its stored shape."""
        fields = {key: task.get(key) for key in self._TASK_FIELDS}
        for key, default in self._TASK_DEFAULTS.items():
            if fields.get(key) is None:
                fields[key] = default
        fields["run_id"] = int(fields["run_id"])
        fields["detached"] = 1 if fields.get("detached") else 0
        if fields.get("created_at") is None:
            fields["created_at"] = now_iso()
        columns = ", ".join(fields)
        placeholders = ", ".join("?" for _ in fields)
        conn = self.connect()
        try:
            conn.execute(
                f"INSERT INTO run_tasks(id, {columns}) VALUES (?, {placeholders})",
                (str(task["id"]), *fields.values()),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM run_tasks WHERE id = ?", (str(task["id"]),)
            ).fetchone()
        finally:
            conn.close()
        return dict(row) if row else {}

    def update_task(self, task_id: str, **fields: Any) -> None:
        if not fields:
            return
        allowed = {key: value for key, value in fields.items() if key in self._TASK_FIELDS}
        if not allowed:
            return
        columns = ", ".join(f"{key} = ?" for key in allowed)
        conn = self.connect()
        try:
            conn.execute(
                f"UPDATE run_tasks SET {columns} WHERE id = ?",
                (*allowed.values(), task_id),
            )
            conn.commit()
        finally:
            conn.close()

    def get_task(self, task_id: str) -> dict | None:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT * FROM run_tasks WHERE id = ?", (task_id,)
            ).fetchone()
        finally:
            conn.close()
        return dict(row) if row else None

    def list_tasks(
        self, run_id: int, *, active_only: bool = False
    ) -> list[dict]:
        conn = self.connect()
        try:
            query = "SELECT * FROM run_tasks WHERE run_id = ?"
            params: list[Any] = [run_id]
            if active_only:
                query += " AND status IN ('running', 'waiting')"
            query += " ORDER BY created_at, id"
            rows = conn.execute(query, params).fetchall()
        finally:
            conn.close()
        return [dict(row) for row in rows]

    def mark_stale_tasks(self) -> int:
        """Mark tasks left active by a crash/restart as interrupted.

        The process is gone by definition once the app has restarted, so the
        record must never keep claiming that work is running.
        """
        conn = self.connect()
        try:
            finished = now_iso()
            cursor = conn.execute(
                "UPDATE run_tasks SET status = 'interrupted', finished_at = ?, "
                "last_activity = ?, note = COALESCE(note, 'Interrupted (app restarted)') "
                "WHERE status IN ('running', 'waiting')",
                (finished, finished),
            )
            conn.commit()
            return max(cursor.rowcount, 0)
        finally:
            conn.close()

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
                conn.commit()
            else:
                finished = now_iso()
                conn.execute(
                    "UPDATE runs SET status = 'failed', finished_at = ? WHERE status = 'running'",
                    (finished,),
                )
                placeholders = ",".join("?" for _ in stale)
                conn.execute(
                    f"UPDATE run_items SET status = 'failed', "
                    f"note = 'Interrupted (app restarted)', finished_at = ? "
                    f"WHERE run_id IN ({placeholders}) "
                    f"AND status IN ('running', 'waiting_on_tasks', 'queued')",
                    (finished, *stale),
                )
                conn.commit()
        finally:
            conn.close()
        # Task records are independent of the run-status sweep: a task can be
        # persisted without its run row still saying 'running'.
        self.mark_stale_tasks()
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
