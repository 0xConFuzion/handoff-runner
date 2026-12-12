"""Sequential handoff runner with live streaming and cancellation.

Supports four execution engines:
  * ``opencode`` — the OpenCode CLI with a model from a Go subscription
  * ``cli``      — any custom shell command template
  * ``local``    — a managed llama.cpp server running a local GGUF model
  * ``api``      — an existing OpenAI-compatible local model server
"""
from __future__ import annotations

import copy
import errno
import os
import pty
import queue
import re
import shlex
import shutil
import signal
import subprocess
import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from handoff_runner import config, sandbox, task_import
from handoff_runner.envpolicy import ENV_ALLOWLIST, allowlisted_environ  # noqa: F401
from handoff_runner.tasks import (
    TaskError,
    TaskSupervisor,
    find_descendants,
    new_task_token,
    process_start_ticks,
    terminate_pids,
)
from handoff_runner.backup import (
    create_backup,
    prune_backups_from_settings,
    timestamp_slug,
)
from handoff_runner.engines.llamacpp import LlamaServer
from handoff_runner.plugin_api import ProviderContext, ProviderResult, WorkflowContext
from handoff_runner.store import Store, now_iso

ANSI_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\)|[@-Z\\-_])"
)
MAX_LINE_LENGTH = 4000
MAX_SSE_SUBSCRIBERS = 64
MAX_MODEL_LENGTH = 200
LOG_FLUSH_EVERY = 50
LOG_FLUSH_INTERVAL = 0.25
# How long to keep looking for a just-spawned background child after the main
# process exits, so ``cmd &`` is not mistaken for a clean finish.
DESCENDANT_SETTLE = 0.4

ENGINE_LABELS = {
    "preview": "Preview",
    "opencode": "OpenCode",
    "cli": "Custom CLI",
    "local": "Local llama.cpp",
    "api": "Local API",
}

class RunnerError(RuntimeError):
    """Raised when a run cannot be started or configured."""


class RunnerConflict(RunnerError):
    """A run or backup restore already holds the workdir operation gate."""


def select_retry_items(
    run: dict[str, Any],
    item_ids: list[int],
    whole: bool = False,
) -> tuple[list[str], dict[str, dict[str, str]]]:
    """Resolve failed run items into filenames and per-step overrides.

    Shared by the retry API and the watchdog service so both retry exactly
    the same selection. Raises ``ValueError`` for an unknown item id.
    """
    by_id = {item["id"]: item for item in run["items"]}
    failed_children: dict[int, int] = {}
    for item in run["items"]:
        if item["parent_id"] is not None and item["status"] == "failed":
            failed_children[item["parent_id"]] = failed_children.get(item["parent_id"], 0) + 1

    filenames: list[str] = []
    only_steps: dict[str, dict[str, str]] = {}
    for item_id in dict.fromkeys(item_ids):
        item = by_id.get(item_id)
        if item is None:
            raise ValueError(f"Run item {item_id} was not found.")
        if item["status"] != "failed":
            continue
        filename = item["filename"]
        if whole or item["parent_id"] is None:
            if item["parent_id"] is None and failed_children.get(item["id"]):
                # The container failed because its children did; those are
                # retried through their own ids.
                continue
            if filename not in filenames:
                filenames.append(filename)
            continue
        step_key = str(item.get("step_key") or "")
        if not step_key:
            # Runs created before step keys existed can still retry one step by
            # its 1-based index; the file may have changed since, hence the
            # warning the runner logs when the index no longer matches.
            step_index = int(item.get("step_index") or 0)
            if step_index > 0:
                only_steps.setdefault(filename, {})[f"#{step_index}"] = str(
                    item.get("model") or ""
                )
            elif filename not in filenames:
                filenames.append(filename)
            continue
        only_steps.setdefault(filename, {})[step_key] = str(item.get("model") or "")

    # A whole-file retry supersedes step retries for the same file.
    for filename in filenames:
        only_steps.pop(filename, None)
    filenames.extend(name for name in only_steps if name not in filenames)
    return filenames, only_steps


def _clean_line(text: str) -> str:
    text = ANSI_RE.sub("", text).replace("\x00", "")
    if len(text) > MAX_LINE_LENGTH:
        text = text[:MAX_LINE_LENGTH] + " …"
    return text


def _clean_pty_line(text: str) -> str:
    """Collapse PTY CRLF endings and carriage-return redraws."""
    text = text.rstrip("\r")
    if "\r" in text:
        text = text.rsplit("\r", 1)[-1]
    return text


def _format_bytes(value: int | float) -> str:
    amount = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if amount < 1024 or unit == "TB":
            return f"{amount:.0f} {unit}" if unit == "B" else f"{amount:.1f} {unit}"
        amount /= 1024
    return f"{amount:.1f} TB"


_ENV_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _slug(name: str) -> str:
    stem = Path(str(name or "")).stem
    slug = _SLUG_RE.sub("-", stem).strip("._-")
    return (slug or "handoff")[:60]


def _unique_path(directory: Path, filename: str) -> Path:
    candidate = directory / filename
    if not candidate.exists() and not candidate.is_symlink():
        return candidate
    stem = Path(filename).stem
    suffix = Path(filename).suffix or ".md"
    for index in range(2, 1000):
        candidate = directory / f"{stem}-{index}{suffix}"
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
    raise OSError("Could not find a free filename for the planned handoff.")


def _substep_prompt_path(run_id: int, item_id: int) -> Path:
    """Return the app-owned prompt file for one child step of a run."""
    return config.DATA_DIR / "substeps" / f"run-{run_id}" / f"item-{item_id}.md"


def _write_private_text(path: Path, text: str) -> None:
    """Write UTF-8 text as owner-only, refusing to follow a symlink."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            fd = -1  # the file object now owns the descriptor
            handle.write(text)
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass


# Environment variables a coding agent legitimately needs. The policy itself
# lives in ``handoff_runner.envpolicy`` (imported above and re-exported here)
# so helper subprocesses outside the runner — opencode model listings, the
# llama.cpp server, the installer — can share the same filtering.


REDACTED = "••••••"


def _collect_secrets(options: dict[str, Any], registry: Any) -> tuple[str, ...]:
    """Collect secret values that must never reach logs or history."""
    values: set[str] = set()
    api_key = str(options.get("api_key") or "").strip()
    if api_key:
        values.add(api_key)
    plugin_config = options.get("plugin_config") or {}
    if registry is not None and isinstance(plugin_config, dict):
        for key in registry.secret_keys():
            parts = str(key).split(".")
            if len(parts) < 3 or parts[0] != "plugin":
                continue
            plugin_id, field = parts[1], ".".join(parts[2:])
            raw = str((plugin_config.get(plugin_id) or {}).get(field) or "").strip()
            if raw:
                values.add(raw)
                # Secret env blocks (KEY=VALUE per line) hide one credential
                # per line; redact the values too, not only the whole block.
                if "\n" in raw and re.search(r"(?m)^[A-Za-z_][A-Za-z0-9_]*=", raw):
                    for line in raw.splitlines():
                        _name, separator, value = line.partition("=")
                        if separator and value.strip():
                            values.add(value.strip())
    # Longest first so a secret that contains another is fully masked.
    return tuple(sorted(values, key=len, reverse=True))


def _redact(text: str, secrets: tuple[str, ...]) -> str:
    if not secrets or not text:
        return text
    for secret in secrets:
        if len(secret) >= 4 and secret in text:
            text = text.replace(secret, REDACTED)
    return text


def _tool_name(command: str) -> str:
    """Best-effort name of the program a shell command will launch."""
    try:
        tokens = shlex.split(command)
    except ValueError:
        return ""
    for token in tokens:
        if _ENV_ASSIGN.match(token):
            continue
        return Path(token).name
    return ""


class RunManager:
    """Owns the background runner thread and fans events out to SSE clients."""

    def __init__(self, store: Store, registry: Any = None) -> None:
        self._store = store
        self.registry = registry
        self._lock = threading.RLock()
        # One shared, non-blocking gate for every operation that starts a run
        # (initial start, HTTP retry, service retry) or extracts into the
        # workdir (backup restore).  Holding it inside the manager, not in
        # individual routes, means no future caller can bypass it.
        self._op_gate = threading.Lock()
        self._op_holder: str | None = None  # "start" | "restore", under _lock
        self._subscribers: set[queue.Queue] = set()
        self._secrets: tuple[str, ...] = ()
        self._logs: deque[dict] = deque(maxlen=5000)
        self._state = "idle"  # idle | running | stopping
        self._run: dict | None = None
        self._current_item_id: int | None = None
        self._stop_event = threading.Event()
        self._leaf_backups_root: Path | None = None
        self._leaf_backup_stamp = ""
        self._thread: threading.Thread | None = None
        self._proc: Any = None
        self._log_lock = threading.Lock()
        self._log_buffer: list[tuple[int, int | None, str, str, str]] = []
        self._last_log_flush = time.monotonic()
        self._approval_lock = threading.Lock()
        self._approval_counter = 0
        self._pending_approval: dict | None = None
        self._approval_event: threading.Event | None = None
        self._approval_decision: str | None = None
        self._effective_approval_mode = "auto_safe"
        self._last_leaf_model: str | None = None
        #: Latest context snapshot reported by the active provider (runner view).
        self._run_context: dict | None = None
        self.llama = LlamaServer(self._broadcast)
        self.tasks = TaskSupervisor(
            store,
            run_id=lambda: self._run["id"] if self._run else None,
            broadcast=self._broadcast,
            log=self._log,
            clean=_clean_line,
            redact=lambda text: _redact(text, self._secrets),
            prepare_launch=self._prepare_launch,
            data_dir=config.DATA_DIR,
        )
        self._cleanup_leftover_substeps()
        self._load_last_run()

    # -- startup recovery -------------------------------------------------
    @staticmethod
    def _cleanup_leftover_substeps() -> None:
        """Drop prompt files from runs that cannot resume after a restart."""
        root = config.DATA_DIR / "substeps"
        if root.is_symlink():
            try:
                root.unlink()
            except OSError:
                pass
            return
        if root.exists() and not root.is_dir():
            root.unlink(missing_ok=True)
            return
        shutil.rmtree(root, ignore_errors=True)

    def _load_last_run(self) -> None:
        interrupted = self._store.fail_stale_runs()
        last = self._store.last_run(include_logs=False)
        if not last:
            return
        completed = sum(
            1
            for item in last["items"]
            if item["status"] in {"success", "failed", "cancelled", "skipped"}
        )
        self._run = {
            "id": last["id"],
            "status": last["status"],
            "started_at": last["started_at"],
            "finished_at": last["finished_at"],
            "total_items": last["total_items"],
            "completed_items": completed,
            "command_template": last["command_template"],
            "workdir": last["workdir"],
            "items": last["items"],
            "interrupted": interrupted > 0,
            "backups": [],
        }
        for log in self._store.get_recent_logs(last["id"], 5000):
            entry = {
                "ts": log["ts"],
                "text": log["text"],
                "stream": log["stream"],
                "item_id": log["item_id"],
            }
            self._logs.append(entry)
        # Restored counters must use the same parent/leaf split as live runs.
        self._set_completed()

    # -- pub/sub ----------------------------------------------------------
    def subscribe(self) -> queue.Queue | None:
        """Add one SSE subscriber, or None when the global cap is reached."""
        with self._lock:
            if len(self._subscribers) >= MAX_SSE_SUBSCRIBERS:
                return None
            subscription: queue.Queue = queue.Queue(maxsize=2000)
            self._subscribers.add(subscription)
            return subscription

    def unsubscribe(self, subscription: queue.Queue) -> None:
        with self._lock:
            self._subscribers.discard(subscription)

    def _broadcast(self, event: str, data: Any) -> None:
        message = {"event": event, "data": data}
        with self._lock:
            subscribers = list(self._subscribers)
        for subscription in subscribers:
            try:
                subscription.put_nowait(message)
            except queue.Full:
                pass

    def publish(self, event: str, data: Any) -> None:
        """Publish an app-level event (downloads, installs) over the SSE stream."""
        self._broadcast(event, data)

    # -- public API -------------------------------------------------------
    def snapshot(self) -> dict:
        pending = self._visible_pending_approval()
        with self._lock:
            return {
                "state": self._state,
                "run": copy.deepcopy(self._run),
                "logs": list(self._logs),
                "current_item_id": self._current_item_id,
                "pending_approval": pending,
                "tasks": self._task_snapshot(),
                "context": copy.deepcopy(self._run_context),
            }

    def _task_snapshot(self) -> list[dict]:
        run_id = self._run["id"] if self._run else None
        if run_id is None:
            return []
        try:
            return [
                self.tasks.public(task)
                for task in self._store.list_tasks(run_id)
            ]
        except Exception:  # noqa: BLE001 - a task list must not break status
            return []

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._state in {"running", "stopping"}

    # -- workdir operation gate --------------------------------------------
    def _acquire_operation(self, holder: str, running_message: str) -> None:
        """Take the operation gate non-blocking, or raise RunnerConflict.

        ``running_message`` is the conflict message for the caller when a run
        start already holds the gate.  A restore holding the gate yields the
        restore-specific message: "A backup restore is in progress." to run
        starters, "A restore is already in progress." to a concurrent
        restore (the message the route-local lock used to produce).
        """
        if not self._op_gate.acquire(blocking=False):
            with self._lock:
                current = self._op_holder
            if current == "workspace":
                if holder == "workspace":
                    raise RunnerConflict("A repository import is already in progress.")
                raise RunnerConflict("A repository import is in progress.")
            if current == "restore":
                if holder == "restore":
                    raise RunnerConflict("A restore is already in progress.")
                raise RunnerConflict("A backup restore is in progress.")
            raise RunnerConflict(running_message)
        with self._lock:
            self._op_holder = holder

    def _release_operation(self) -> None:
        with self._lock:
            self._op_holder = None
        self._op_gate.release()

    @contextmanager
    def restore_gate(self):
        """Hold the operation gate for the duration of a backup restore.

        ``is_running`` is rechecked *under* the gate: a run that becomes
        active after the caller's own earlier check can no longer slip in
        between that check and the archive extraction.
        """
        self._acquire_operation(
            "restore", "Stop the active run before restoring a backup."
        )
        try:
            if self.is_running:
                raise RunnerConflict(
                    "Stop the active run before restoring a backup."
                )
            yield
        finally:
            self._release_operation()

    def begin_workspace_operation(self) -> None:
        """Hold the gate for a repository import; ``end_workspace_operation``
        releases it (possibly from the worker thread)."""
        self._acquire_operation(
            "workspace", "Stop the active run before importing a repository."
        )
        if self.is_running:
            self._release_operation()
            raise RunnerConflict(
                "Stop the active run before importing a repository."
            )

    def end_workspace_operation(self) -> None:
        self._release_operation()

    # -- run lifecycle ------------------------------------------------------
    def start(
        self,
        filenames: list[str],
        options: dict[str, Any],
        *,
        only_steps: dict[str, dict[str, str]] | None = None,
    ) -> dict:
        """Start a run. The only public run-start path, and therefore the
        single place the workdir operation gate is held for initial starts,
        HTTP retries, and service-driven retries alike."""
        if not filenames:
            raise RunnerError("No handoffs selected to run.")
        self._acquire_operation("start", "A run is already in progress.")
        try:
            return self._start(filenames, options, only_steps=only_steps)
        finally:
            self._release_operation()

    def _start(
        self,
        filenames: list[str],
        options: dict[str, Any],
        *,
        only_steps: dict[str, dict[str, str]] | None = None,
    ) -> dict:
        workdir = Path(options["workdir"]).expanduser()
        if not workdir.is_dir():
            raise RunnerError(f"Working directory does not exist: {workdir}")

        engine = str(options.get("engine") or "cli")
        if self.registry is None:
            raise RunnerError("Provider registry is not available.")
        provider = self.registry.provider(engine)
        if provider is None:
            raise RunnerError(f"Unknown provider: {engine}")
        if not self.registry.provider_enabled(engine, options):
            raise RunnerError(f"The “{engine}” provider is disabled. Enable it in Plugins.")
        try:
            provider.validate(options)
        except ValueError as exc:
            raise RunnerError(str(exc)) from exc
        label = provider.label(options)
        stop_on_failure = bool(options.get("stop_on_failure", True))
        timeout = int(options.get("per_file_timeout", 1800) or 0)

        # Resolve step-mode documents before creating the run. A file that
        # cannot be split is reported as a failed item instead of aborting the
        # whole start; only a selection with nothing runnable is rejected.
        handoff_dir = Path(options["handoff_dir"]).expanduser()
        queue = {row["filename"]: row for row in self._store.get_queue()}
        tasks_by_filename: dict[str, tuple[list[Any], dict[str, Any]]] = {}
        step_notes: dict[str, str] = {}
        step_warnings: list[str] = []
        expansion_errors: dict[str, str] = {}
        resolved_forced: dict[str, dict[str, str]] = {}

        for filename in filenames:
            entry = queue.get(filename) or {}
            if str(entry.get("mode") or "single") != "steps":
                continue
            importer_id = str(entry.get("steps_importer") or "markdown-tasks")
            importer = self.registry.importer(importer_id) if self.registry else None
            if importer is None:
                expansion_errors[filename] = (
                    f"Step importer “{importer_id}” is not available."
                )
                continue
            path = handoff_dir / filename
            try:
                source = task_import.source_from_text(
                    path.read_text(encoding="utf-8", errors="replace"), filename
                )
                importer_config = (options.get("plugin_config") or {}).get(
                    importer_id, {}
                )
                mode = task_import.validate_mode(entry.get("steps_mode") or "auto")
                tasks, _warnings = task_import.parse_tasks(
                    importer, importer_config, source, mode
                )
            except (OSError, task_import.TaskImportError) as exc:
                expansion_errors[filename] = f"Could not split into steps: {exc}"
                continue
            if not task_import.truthy(importer_config.get("include_completed")):
                tasks = [task for task in tasks if not task.completed]
            forced = (only_steps or {}).get(filename)
            if forced is not None:
                selected = []
                matched: set[str] = set()
                models: dict[str, str] = {}
                for index, task in enumerate(tasks, start=1):
                    key = task_import.step_key(task)
                    by_index = f"#{index}"
                    requested = [name for name in (key, by_index) if name in forced]
                    if not requested:
                        continue
                    selected.append(task)
                    matched.update(requested)
                    models[key] = str(forced.get(key) or forced.get(by_index) or "")
                missing = [name for name in forced if name not in matched]
                tasks = selected
                resolved_forced[filename] = models
                if missing:
                    step_warnings.append(
                        f"{filename}: {len(missing)} selected step(s) no longer "
                        "exist in the file."
                    )
                if not tasks:
                    expansion_errors[filename] = (
                        "None of the selected steps exist in the file anymore."
                    )
                    continue
            if len(tasks) >= 2 or forced is not None:
                tasks_by_filename[filename] = (tasks, importer_config)
            else:
                step_notes[filename] = (
                    f"{filename}: no tasks detected; running as a single step."
                    if not tasks
                    else f"{filename}: only one task detected; running as a "
                    "single step."
                )

        if expansion_errors and len(expansion_errors) == len(filenames):
            details = " ".join(
                f"{name}: {message}" for name, message in expansion_errors.items()
            )
            raise RunnerError(
                f"{details} The run was not started; fix the file(s) or switch "
                "them to single mode."
            )

        # Resolve per-file and per-step model overrides. The queue stores only
        # overrides; an empty override means "use the model from Settings".
        # An override saved for a different engine is never handed to this
        # engine: it is ignored and reported in the run log instead.
        model_key = str(getattr(provider, "model_key", "") or "")
        use_models = bool(options.get("enable_step_models")) and bool(model_key)
        global_model = str(options.get(model_key) or "") if model_key else ""
        if len(global_model) > MAX_MODEL_LENGTH:
            raise RunnerError(
                f"The configured model name is longer than {MAX_MODEL_LENGTH} characters."
            )
        model_notes: list[str] = []

        def usable_override(filename: str, value: str, owner: str) -> str:
            if not value:
                return ""
            if owner and owner != engine:
                model_notes.append(
                    f"{filename}: ignoring model “{value}” "
                    f"(saved for {owner}, running {engine})."
                )
                return ""
            return value

        parent_models: dict[str, str] = {}
        step_models: dict[str, dict[str, str]] = {}
        for filename in filenames:
            entry = queue.get(filename) or {}
            override = ""
            if use_models:
                raw_override = str(entry.get("model") or "")
                if len(raw_override) > MAX_MODEL_LENGTH:
                    raise RunnerError(
                        f"The model override for {filename} is longer than "
                        f"{MAX_MODEL_LENGTH} characters."
                    )
                override = usable_override(
                    filename,
                    raw_override,
                    str(entry.get("model_engine") or ""),
                )
            parent_models[filename] = override or global_model
            if filename in tasks_by_filename:
                stored = (entry.get("step_models") or {}) if use_models else {}
                forced_models = resolved_forced.get(filename, {})
                resolvable: dict[str, str] = {}
                for task in tasks_by_filename[filename][0]:
                    key = task_import.step_key(task)
                    saved = stored.get(key) or {}
                    if isinstance(saved, dict):
                        value = str(saved.get("model") or "")
                        owner = str(saved.get("engine") or "")
                    else:  # legacy row that bypassed the store decoder
                        value, owner = str(saved), ""
                    forced_model = str(forced_models.get(key) or "")
                    if forced_model:
                        if len(forced_model) > MAX_MODEL_LENGTH:
                            raise RunnerError(
                                f"A retried model override in {filename} is longer "
                                f"than {MAX_MODEL_LENGTH} characters."
                            )
                        value, owner = forced_model, ""
                    if len(value) > MAX_MODEL_LENGTH:
                        raise RunnerError(
                            f"A model override in {filename} is longer than "
                            f"{MAX_MODEL_LENGTH} characters."
                        )
                    resolvable[key] = usable_override(filename, value, owner)
                step_models[filename] = resolvable

        with self._lock:
            if self._state != "idle":
                # A conflict, not a configuration error: a caller that
                # checked is_running a moment ago must still get a 409.
                raise RunnerConflict("A run is already in progress.")

            started_at = now_iso()
            self._secrets = _collect_secrets(options, self.registry)
            label = _redact(label, self._secrets)
            run_id, items = self._store.create_run(
                template=label,
                workdir=str(workdir),
                filenames=filenames,
                started_at=started_at,
                engine=engine,
                models=parent_models,
            )
            for filename, (tasks, importer_config) in tasks_by_filename.items():
                parent = next(
                    item
                    for item in items
                    if item["filename"] == filename and item["parent_id"] is None
                )
                step_rows = []
                for task in tasks:
                    key = task_import.step_key(task)
                    step_model = step_models.get(filename, {}).get(key, "")
                    step_rows.append(
                        {
                            "title": task.title,
                            "model": step_model or parent_models[filename],
                            "step_key": key,
                            "source_start": task.start_line,
                            "source_end": task.end_line,
                        }
                    )
                children = self._store.add_run_steps(
                    run_id,
                    parent["id"],
                    step_rows,
                )
                for task, child in zip(tasks, children):
                    content = task_import.render_task(
                        task,
                        filename,
                        task.index + 1,
                        len(tasks),
                        importer_config,
                    )
                    prompt_path = _substep_prompt_path(run_id, child["id"])
                    prompt_path.parent.mkdir(parents=True, exist_ok=True)
                    _write_private_text(prompt_path, content)
                items.extend(children)
                step_notes[filename] = f"Split {filename} into {len(tasks)} steps."
            for filename, message in expansion_errors.items():
                parent = next(
                    item
                    for item in items
                    if item["filename"] == filename and item["parent_id"] is None
                )
                finished = now_iso()
                self._store.update_run_item(
                    parent["id"],
                    status="failed",
                    note=message,
                    finished_at=finished,
                )
                parent.update(
                    status="failed",
                    note=message,
                    finished_at=finished,
                )
            items.sort(
                key=lambda item: (
                    item["position"],
                    item["step_index"],
                    item["id"],
                )
            )
            self._state = "running"
            self._stop_event.clear()
            self._effective_approval_mode = str(
                options.get("tool_approval_mode") or "auto_safe"
            )
            self._pending_approval = None
            self._approval_event = None
            self._approval_decision = None
            self._logs.clear()
            self._log_buffer.clear()
            self._last_log_flush = time.monotonic()
            self._current_item_id = None
            self._last_leaf_model = None
            self._run_context = None
            self._run = {
                "id": run_id,
                "status": "running",
                "started_at": started_at,
                "finished_at": None,
                "total_items": len(items),
                "completed_items": 0,
                "command_template": label,
                "workdir": str(workdir),
                "items": items,
                "interrupted": False,
                "engine": engine,
                "backups": [],
            }
            totals = self._store.recompute_run_totals(run_id)
            self._run.update(
                {
                    "total_items": totals["total_items"],
                    "total_steps": totals["total_steps"],
                    "completed_items": totals["completed_items"],
                    "completed_steps": totals["completed_steps"],
                    "items": items,
                }
            )
            self._thread = threading.Thread(
                target=self._run_queue,
                args=(
                    run_id,
                    items,
                    Path(options["handoff_dir"]).expanduser(),
                    workdir,
                    options,
                ),
                name=f"handoff-run-{run_id}",
                daemon=True,
            )

        # Publish the running state before the worker can emit log/item events.
        # Otherwise a fast worker can log first and the client's status handler
        # clears the terminal it just populated.
        self._broadcast("status", self._status_payload())
        for filename in filenames:
            note = step_notes.get(filename)
            if note:
                self._log(None, note, "system")
            error = expansion_errors.get(filename)
            if error:
                self._log(None, f"{filename}: {error}", "error")
        for note in model_notes:
            self._log(None, note, "system")
        for warning in step_warnings:
            self._log(None, warning, "error")
        # Capture the response before the worker starts: live SSE log events are
        # newer than this snapshot, so it must never contain lines the client
        # could mistake for the complete terminal history.
        initial_snapshot = self.snapshot()
        self._thread.start()
        return initial_snapshot

    def stop(self) -> bool:
        with self._lock:
            if self._state != "running":
                return False
            self._state = "stopping"
            self._stop_event.set()
            proc = self._proc
            run_id = self._run["id"] if self._run else None
        self._deny_pending_approval()
        if run_id is not None:
            self.tasks.cancel_all(run_id)
        self._broadcast("status", self._status_payload())
        if proc is not None:
            self._terminate(proc)
        return True

    def shutdown(self) -> None:
        self._stop_event.set()
        with self._lock:
            proc = self._proc
            run_id = self._run["id"] if self._run else None
        if run_id is not None:
            self.tasks.cancel_all(run_id)
        if proc is not None:
            self._terminate(proc)
        self.llama.shutdown()

    # -- background tasks -------------------------------------------------
    def list_background_tasks(self, run_id: int | None = None) -> list[dict]:
        run_id = run_id if run_id is not None else (
            self._run["id"] if self._run else None
        )
        if run_id is None:
            return []
        return [
            self.tasks.public(task)
            for task in self._store.list_tasks(run_id)
        ]

    def background_task_output(
        self,
        task_id: str,
        *,
        offset: int = 0,
        limit: int = 200 * 1024,
    ) -> dict:
        return self.tasks.output(task_id, offset=offset, limit=limit)

    def get_background_task(self, task_id: str) -> dict:
        return self.tasks.status(task_id)

    def wait_background_task(
        self, task_id: str, timeout: float | None = None
    ) -> dict:
        return self.tasks.wait(task_id, timeout=timeout)

    def stop_background_task(self, task_id: str) -> dict:
        task = self._store.get_task(task_id)
        if task is None:
            raise TaskError("Task not found.")
        run_id = self._run["id"] if self._run else None
        if run_id is None or task.get("run_id") != run_id:
            raise TaskError("Only tasks from the active run can be stopped.")
        return self.tasks.cancel(task_id)

    def spawn_background_task(
        self,
        item: dict,
        command: str,
        *,
        title: str = "",
        detached: bool = False,
        options: dict[str, Any] | None = None,
        workdir: Path | None = None,
        file_path: Path | None = None,
        engine: str = "local",
        read_only: bool = False,
    ) -> dict:
        options = options or {}
        workdir = Path(workdir or options.get("workdir") or ".").expanduser()
        file_path = Path(
            file_path or options.get("file_path") or (workdir / "handoff.md")
        ).expanduser()
        return self.tasks.spawn(
            item,
            command,
            workdir,
            file_path,
            engine,
            options,
            title=title,
            detached=detached,
            read_only=read_only,
            extra_env={"HANDOFF_RUN_ID": str(self._run["id"] if self._run else "")},
        )

    # -- internals --------------------------------------------------------
    def _status_payload(self) -> dict:
        pending = self._visible_pending_approval()
        with self._lock:
            return {
                "state": self._state,
                "run": copy.deepcopy(self._run),
                "current_item_id": self._current_item_id,
                "completed_items": self._run["completed_items"] if self._run else 0,
                "completed_steps": (
                    self._run.get("completed_steps", 0) if self._run else 0
                ),
                "pending_approval": pending,
                "tasks": self._task_snapshot(),
                "context": copy.deepcopy(self._run_context),
            }

    @staticmethod
    def _substep_prompt_path(run_id: int, item_id: int) -> Path:
        return _substep_prompt_path(run_id, item_id)

    def _leaf_path(self, item: dict, handoff_dir: Path, run_id: int) -> Path:
        """Return the file a step should read: source parent or rendered child."""
        if item.get("parent_id") is not None:
            return self._substep_prompt_path(run_id, item["id"])
        return handoff_dir / item["filename"]

    # -- tool approvals ---------------------------------------------------
    def _visible_pending_approval(self) -> dict | None:
        """Pending approval as clients and plugins should see it.

        A recorded decision makes the approval resolved: the worker clears
        it on its next tick, but any snapshot taken in that window (for
        example the response of an approval decision) must not report it as
        pending, or a client could resurrect the resolved card.
        """
        with self._approval_lock:
            pending = self._pending_approval
            if pending is not None and pending.get("decision") is not None:
                return None
            return copy.deepcopy(pending)

    def _pending_approval_snapshot(self) -> dict | None:
        with self._approval_lock:
            return copy.deepcopy(self._pending_approval)

    @staticmethod
    def _call_attribute(call: Any, key: str, default: Any = None) -> Any:
        if isinstance(call, dict):
            return call.get(key, default)
        return getattr(call, key, default)

    @classmethod
    def _approval_summary(cls, call: Any) -> str:
        name = str(cls._call_attribute(call, "name", "") or "")
        arguments = cls._call_attribute(call, "arguments", {}) or {}
        if not isinstance(arguments, dict):
            return name
        if name == "run_command":
            return str(arguments.get("command") or "")
        if name == "spawn_task":
            return str(arguments.get("command") or "")
        if name in {"write_file", "edit_file"}:
            return str(arguments.get("path") or "")
        return name

    def request_tool_approval(
        self,
        item: dict,
        call: Any,
        *,
        deadline: float | None = None,
        read_only: bool = False,
    ) -> str:
        """Block until the user allows or denies one mutating tool call.

        Returns one of ``allow``, ``deny``, ``timeout`` or ``stop`` — the same
        vocabulary :class:`AgentLoop` understands.
        """
        mode = self._effective_approval_mode
        if mode == "never":
            return "allow"
        if mode == "auto_safe" and not bool(
            self._call_attribute(call, "mutating", False)
        ):
            return "allow"
        if self._stop_event.is_set():
            return "stop"

        approval_deadline = time.monotonic() + 300.0
        if deadline is not None:
            approval_deadline = min(approval_deadline, deadline)
        with self._approval_lock:
            self._approval_counter += 1
            approval_id = f"approval-{self._approval_counter}"
            event = threading.Event()
            self._pending_approval = {
                "id": approval_id,
                "item_id": item.get("id"),
                "tool_name": str(self._call_attribute(call, "name", "") or ""),
                "summary": self._approval_summary(call),
                "read_only": bool(read_only),
                "arguments": copy.deepcopy(
                    self._call_attribute(call, "arguments", {}) or {}
                ),
                "deadline": approval_deadline,
                "decision": None,
            }
            self._approval_event = event
            self._approval_decision = None

        self._broadcast("approval", self._pending_approval_snapshot())
        self._broadcast("status", self._status_payload())

        decision: str | None = None
        while True:
            if self._stop_event.is_set():
                decision = "stop"
                break
            if event.wait(0.1):
                with self._approval_lock:
                    decision = self._approval_decision
                break
            if time.monotonic() >= approval_deadline:
                decision = "timeout"
                break

        with self._approval_lock:
            self._pending_approval = None
            self._approval_event = None
            self._approval_decision = None

        self._broadcast("approval", None)
        self._broadcast("status", self._status_payload())

        if decision == "allow_all_run":
            with self._approval_lock:
                self._effective_approval_mode = "never"
            return "allow"
        if decision == "allow":
            return "allow"
        if decision == "stop":
            return "stop"
        if decision == "timeout":
            return "timeout"
        return "deny"

    def decide_approval(self, approval_id: str, decision: str) -> bool:
        """Resolve a pending approval.  Returns False for stale ids."""
        if decision not in {"allow", "allow_all_run", "deny"}:
            return False
        with self._approval_lock:
            pending = self._pending_approval
            if (
                not pending
                or pending.get("id") != approval_id
                or pending.get("decision") is not None
            ):
                return False
            pending["decision"] = decision
            event = self._approval_event
            self._approval_decision = decision
        if event is not None:
            event.set()
        return True

    def _deny_pending_approval(self) -> None:
        with self._approval_lock:
            if self._pending_approval is None:
                return
            event = self._approval_event
            self._approval_decision = "deny"
            # Hide the prompt immediately; the waiting worker still reads the
            # decision from the lock and then finishes its cleanup.
            self._pending_approval = None
            self._approval_event = None
        if event is not None:
            event.set()
        self._broadcast("approval", None)

    def _clear_pending_approval(self) -> None:
        with self._approval_lock:
            self._pending_approval = None
            self._approval_event = None
            self._approval_decision = None

    def _emit_tool_event(self, item_id: int | None, event: dict) -> None:
        """Persist and broadcast one structured tool line."""
        text = str(event.get("text") or "")
        if text:
            stream = str(event.get("stream") or "tool")
            if stream == "system":
                stream = "tool"
            self._log(item_id, text, stream)
        payload = dict(event)
        payload["item_id"] = item_id
        self._broadcast("tool", payload)

    def _emit_context(self, payload: dict) -> None:
        """Record and publish live context usage for the runner view."""
        if not isinstance(payload, dict):
            return
        with self._lock:
            self._run_context = dict(payload)
        self._broadcast("context", payload)

    def _flush_logs(self) -> None:
        with self._log_lock:
            with self._lock:
                rows = self._log_buffer
                self._log_buffer = []
                self._last_log_flush = time.monotonic()
            if rows:
                self._store.append_logs_batch(rows)

    def _log(self, item_id: int | None, text: str, stream: str = "stdout") -> None:
        text = _redact(_clean_line(text), self._secrets)
        entry = {
            "ts": now_iso(),
            "text": text,
            "stream": stream,
            "item_id": item_id,
        }
        with self._lock:
            self._logs.append(entry)
            run_id = self._run["id"] if self._run else None
            if run_id is not None:
                self._log_buffer.append(
                    (run_id, item_id, entry["ts"], stream, text)
                )
            should_flush = bool(
                run_id is not None
                and self._log_buffer
                and (
                    len(self._log_buffer) >= LOG_FLUSH_EVERY
                    or (time.monotonic() - self._last_log_flush)
                    >= LOG_FLUSH_INTERVAL
                )
            )
        self._broadcast("log", entry)
        if should_flush:
            self._flush_logs()

    def _log_partial(self, item_id: int | None, text: str, stream: str = "stdout") -> None:
        """Broadcast an in-progress line without persisting it."""
        if not text:
            return
        self._broadcast(
            "log_partial",
            {
                "item_id": item_id,
                "text": text,
                "stream": stream,
                "ts": now_iso(),
            },
        )

    def _update_item(self, item: dict, **fields: Any) -> None:
        self._store.update_run_item(item["id"], **fields)
        with self._lock:
            item.update(fields)
        payload = {
            "item": copy.deepcopy(item),
            "state": self._state,
            "current_item_id": self._current_item_id,
            "completed_items": self._run["completed_items"] if self._run else 0,
            "completed_steps": (
                self._run.get("completed_steps", 0) if self._run else 0
            ),
            "run_status": self._run["status"] if self._run else None,
        }
        self._broadcast("item", payload)

    def _set_completed(self) -> None:
        with self._lock:
            if not self._run:
                return
            items = self._run["items"]
            container_ids = {
                item["parent_id"]
                for item in items
                if item.get("parent_id") is not None
            }
            parents = [item for item in items if item.get("parent_id") is None]
            leaves = [item for item in items if item["id"] not in container_ids]
            terminal = {"success", "failed", "cancelled", "skipped"}
            self._run["completed_items"] = sum(
                1 for item in parents if item["status"] in terminal
            )
            self._run["completed_steps"] = sum(
                1 for item in leaves if item["status"] in terminal
            )

    def _execute_leaf(
        self,
        item: dict,
        handoff_dir: Path,
        workdir: Path,
        options: dict,
        run_id: int,
        *,
        do_backup: bool,
    ) -> str:
        """Run one leaf item. Returns success | failed | cancelled."""
        with self._lock:
            items = self._run["items"] if self._run else []
            container_ids = {
                i["parent_id"] for i in items if i.get("parent_id")
            }
            others = [
                i
                for i in items
                if i["id"] != item["id"]
                and i["status"] in {"running", "waiting_on_tasks"}
                and i["id"] not in container_ids
            ]
        if others:
            raise RunnerError(
                f"Overlapping steps: {others[0]['filename']} is still running."
            )

        path = self._leaf_path(item, handoff_dir, run_id)
        if item.get("parent_id") is not None:
            safe_root = config.DATA_DIR / "substeps" / f"run-{run_id}"
        else:
            safe_root = handoff_dir
        try:
            path.resolve().relative_to(safe_root.resolve())
        except ValueError:
            self._mark_failed(item, "Invalid file path")
            return "failed"

        if not path.is_file():
            self._mark_failed(item, "File not found")
            self._log(item["id"], f"File not found: {path}", "error")
            return "failed"

        with self._lock:
            self._current_item_id = item["id"]
        self._update_item(item, status="running", started_at=now_iso(), note=None)
        self._log(item["id"], f"▶ {item['filename']}", "system")

        backup_ok = True
        if do_backup:
            backups_root = self._leaf_backups_root
            if backups_root is None:
                backup_value = str(options.get("backups_dir") or "").strip()
                backups_root = (
                    Path(backup_value).expanduser() if backup_value else None
                )
            if backups_root is not None:
                backup_stamp = self._leaf_backup_stamp or timestamp_slug()
                backup_ok = self._backup_before_item(
                    item, run_id, workdir, backups_root, backup_stamp
                )

        engine = str(options.get("engine") or "cli")
        provider = self.registry.provider(engine) if self.registry else None
        exec_item = item
        exec_path = path
        plan_error: str | None = None

        provider_options = dict(options)
        model = str(item.get("model") or "")
        model_key = str(getattr(provider, "model_key", "") or "")
        if model and model_key:
            if len(model) > MAX_MODEL_LENGTH:
                self._log(
                    item["id"],
                    f"Ignoring a model name longer than {MAX_MODEL_LENGTH} characters.",
                    "error",
                )
            else:
                provider_options[model_key] = model
                with self._lock:
                    previous_model = self._last_leaf_model
                    self._last_leaf_model = model
                if previous_model is not None and model != previous_model:
                    self._log(item["id"], f"Model: {model}", "system")

        workflow_error: str | None = None
        workflow_note: str | None = None
        is_child = item.get("parent_id") is not None
        plan_dir = (
            config.DATA_DIR / "substeps" / f"run-{run_id}" / "plans"
            if is_child
            else handoff_dir
        )
        write_plan = lambda text: self._write_plan_handoff(
            plan_dir, item, text, queue_plan=not is_child
        )
        if backup_ok and not self._stop_event.is_set():
            for workflow in self.registry.enabled_workflows(options):
                try:
                    wctx = WorkflowContext(
                        run=self._run,
                        item=item,
                        path=exec_path,
                        workdir=workdir,
                        options=provider_options,
                        stop_event=self._stop_event,
                        provider=provider,
                        log=lambda text, stream="system": self._log(item["id"], text, stream),
                        execute_provider=lambda prompt_path, **kwargs: self._run_provider(
                            provider,
                            item,
                            prompt_path,
                            workdir,
                            provider_options,
                            plan_pass=True,
                            **kwargs,
                        ),
                        write_plan_handoff=write_plan,
                    )
                    result = workflow.before_item(wctx, self.registry.workflow_config(workflow.id, options))
                except Exception as exc:  # noqa: BLE001 - keep the queue alive
                    workflow_error = f"{workflow.name} failed: {exc}"
                    break
                if not result:
                    continue
                if result.error:
                    workflow_error = result.error
                    break
                if result.execute_path:
                    exec_path = result.execute_path
                    exec_item = {**item, "filename": exec_path.name}
                if result.note:
                    workflow_note = result.note
            if workflow_error is not None:
                self._log(item["id"], f"Workflow failed: {workflow_error}", "error")

        if not backup_ok:
            status, exit_code, note = (
                "failed",
                None,
                "Backup failed; handoff was not run",
            )
        elif workflow_error is not None:
            status, exit_code, note = (
                "failed",
                None,
                f"Workflow failed: {workflow_error}",
            )
        elif self._stop_event.is_set():
            status, exit_code, note = "cancelled", None, "Stopped by user"
        else:
            try:
                result = self._run_provider(
                    provider, exec_item, exec_path, workdir, provider_options
                )
                status, exit_code, note = result.status, result.exit_code, result.note
            except Exception as exc:  # noqa: BLE001 - keep the queue alive
                status, exit_code, note = (
                    "failed",
                    None,
                    f"Runner error: {exc}",
                )

        if status == "success" and exec_path != path:
            note = workflow_note or f"Plan → {exec_path.name}"

        if self._stop_event.is_set():
            status = "cancelled"
            note = "Stopped by user"

        with self._lock:
            self._current_item_id = None
        self._update_item(
            item,
            status=status,
            exit_code=exit_code,
            note=note,
            finished_at=now_iso(),
        )
        if status == "success":
            self._log(item["id"], f"✓ {item['filename']} completed", "system")
        else:
            self._log(
                item["id"],
                f"✕ {item['filename']} {note or status}",
                "error" if status != "cancelled" else "system",
            )
        self._set_completed()
        return status

    def _run_queue(
        self,
        run_id: int,
        items: list[dict],
        handoff_dir: Path,
        workdir: Path,
        options: dict[str, Any],
    ) -> None:
        engine = str(options.get("engine") or "cli")
        provider = self.registry.provider(engine) if self.registry else None
        timeout = int(options.get("per_file_timeout", 1800) or 0)
        stop_on_failure = bool(options.get("stop_on_failure", True))
        backup_stamp = timestamp_slug()
        backups_root: Path | None = None
        prune_protect: tuple[Path, ...] = ()
        parents = [item for item in items if item.get("parent_id") is None]
        children: dict[int, list[dict]] = {}
        for item in items:
            if item.get("parent_id") is not None:
                children.setdefault(item["parent_id"], []).append(item)
        groups = [
            (parent, children.get(parent["id"]) or [parent])
            for parent in parents
        ]
        any_failed = any(parent["status"] == "failed" for parent in parents)
        stop_requested = False

        try:
            self._log(
                None,
                f"Run #{run_id} started · {len(parents)} handoff"
                f"{'s' if len(parents) != 1 else ''} · {(provider.name if provider else ENGINE_LABELS.get(engine, engine))}",
                "system",
            )

            if bool(options.get("sandbox_runs", True)):
                if sandbox.bwrap_available():
                    self._log(
                        None,
                        f"Filesystem sandbox active · writes limited to {workdir}",
                        "system",
                    )
                else:
                    self._log(
                        None,
                        "Filesystem sandbox unavailable (install bubblewrap) · "
                        "running without confinement",
                        "system",
                    )
            else:
                self._log(
                    None,
                    "Filesystem sandbox is off · commands can write anywhere "
                    "this user can",
                    "system",
                )

            backup_value = str(options.get("backups_dir") or "").strip()
            backups_root = Path(backup_value).expanduser() if backup_value else None
            backup_enabled = bool(options.get("backup_before_run", True)) and bool(
                backup_value
            )
            backup_per_substep = bool(options.get("backup_per_substep", False))
            self._leaf_backups_root = backups_root
            self._leaf_backup_stamp = backup_stamp
            if backup_enabled and backups_root is not None:
                prune_protect = (
                    backups_root / f"run-{run_id:06d}-{backup_stamp}",
                )
            if bool(options.get("backup_before_run", True)) and not backup_value:
                self._log(
                    None,
                    "Backups are enabled but no backup folder is configured.",
                    "error",
                )
            if backup_enabled:
                self._log(
                    None,
                    "Backups: snapshot before each handoff.",
                    "system",
                )

            for index, (parent, leaves) in enumerate(groups):
                # A parent whose step expansion failed is already terminal.
                if parent["status"] != "queued":
                    continue
                is_container = leaves[0] is not parent
                if is_container:
                    self._update_item(
                        parent,
                        status="running",
                        started_at=now_iso(),
                        note=None,
                    )
                    self._log(
                        parent["id"],
                        f"▶ {parent['filename']} · {len(leaves)} steps",
                        "system",
                    )

                failed_steps = 0
                cancelled = False
                backup_failed = False

                # With per-substep backups off, snapshot once for the whole
                # parent (labelled with the file, not its first child).
                if backup_enabled and is_container and not backup_per_substep:
                    if backups_root is not None and not self._backup_before_item(
                        parent, run_id, workdir, backups_root, backup_stamp
                    ):
                        backup_failed = True
                        backup_note = "Backup failed; handoff was not run"
                        self._log(parent["id"], backup_note, "error")
                        self._skip_leaves(leaves, backup_note)

                if not backup_failed:
                    for leaf_index, leaf in enumerate(leaves):
                        status = self._execute_leaf(
                            leaf,
                            handoff_dir,
                            workdir,
                            options,
                            run_id,
                            do_backup=backup_enabled
                            and (not is_container or backup_per_substep),
                        )
                        remaining = leaves[leaf_index + 1:]
                        if status == "failed":
                            failed_steps += 1
                            self._skip_leaves(remaining, "Skipped after failure")
                            break
                        if status == "cancelled":
                            cancelled = True
                            self._skip_leaves(remaining, "Run cancelled")
                            break

                if is_container:
                    if cancelled or self._stop_event.is_set():
                        parent_status = "cancelled"
                        parent_note = "Stopped by user"
                    elif backup_failed:
                        parent_status = "failed"
                        parent_note = "Backup failed; handoff was not run"
                    elif failed_steps:
                        parent_status = "failed"
                        parent_note = (
                            f"{failed_steps} of {len(leaves)} steps failed"
                        )
                    else:
                        parent_status = "success"
                        parent_note = f"{len(leaves)} steps completed"
                    self._update_item(
                        parent,
                        status=parent_status,
                        note=parent_note,
                        finished_at=now_iso(),
                    )
                    self._set_completed()

                if cancelled or self._stop_event.is_set():
                    stop_requested = True
                    self._skip_groups(groups[index + 1:], "Run cancelled")
                    break
                if backup_failed or failed_steps:
                    any_failed = True
                    if stop_on_failure:
                        self._skip_groups(
                            groups[index + 1:], "Skipped after failure"
                        )
                        break

        except Exception as exc:  # noqa: BLE001 - never leave a run hanging
            any_failed = True
            note = f"Runner error: {exc}"
            self._log(None, note, "error")
            for item in items:
                if item["status"] in {"running", "waiting_on_tasks"}:
                    self._update_item(
                        item,
                        status="failed",
                        note=note,
                        finished_at=now_iso(),
                    )
        finally:
            run_snapshot = None
            try:
                # Required background work must never outlive the run that
                # owns it. Detached tasks are left visible by policy.
                self.tasks.cancel_required(run_id)
                for item in items:
                    if item["status"] == "queued":
                        self._update_item(
                            item,
                            status="skipped",
                            note="Run cancelled" if stop_requested else "Not reached",
                            finished_at=now_iso(),
                        )
                self._set_completed()
                with self._lock:
                    if self._run and self._state in {"running", "stopping"}:
                        if stop_requested:
                            final_status = "cancelled"
                        elif any_failed:
                            final_status = "failed"
                        else:
                            final_status = "success"
                        self._run["status"] = final_status
                        self._run["finished_at"] = now_iso()
                        self._current_item_id = None
                        self._run_context = None
                        self._state = "idle"
                        run_snapshot = copy.deepcopy(self._run)
                    else:
                        run_snapshot = copy.deepcopy(self._run)

                try:
                    self._store.update_run(
                        run_id,
                        status=run_snapshot["status"] if run_snapshot else "failed",
                        finished_at=(
                            run_snapshot["finished_at"] if run_snapshot else now_iso()
                        ),
                        completed_items=(
                            run_snapshot["completed_items"] if run_snapshot else 0
                        ),
                        completed_steps=(
                            run_snapshot.get("completed_steps", 0)
                            if run_snapshot
                            else 0
                        ),
                    )
                except Exception:
                    pass

                self._log(
                    None,
                    f"Run finished · {run_snapshot['status'] if run_snapshot else 'failed'}",
                    "system",
                )
            finally:
                # Always persist buffered lines before terminal run events.
                self._clear_pending_approval()
                try:
                    self._flush_logs()
                finally:
                    # Prompt files are scratch data for this run only.
                    shutil.rmtree(
                        config.DATA_DIR / "substeps" / f"run-{run_id}",
                        ignore_errors=True,
                    )
                    self._broadcast("status", self._status_payload())
                    if run_snapshot:
                        self._broadcast("run", {"run": run_snapshot})
                    if backups_root is not None:
                        try:
                            prune_backups_from_settings(
                                backups_root,
                                self._store.get_settings(),
                                protect=prune_protect,
                            )
                        except Exception:  # noqa: BLE001 - retention is best-effort
                            pass

    # -- provider execution ----------------------------------------------
    def _run_provider(
        self,
        provider: Any,
        item: dict,
        path: Path,
        workdir: Path,
        options: dict[str, Any],
        *,
        plan_pass: bool = False,
        system_prompt: str = "",
        read_only: bool = False,
        capture: list[str] | None = None,
    ) -> ProviderResult:
        provider_options = dict(options)
        plan_model = ""
        if plan_pass:
            if provider.id == "opencode":
                provider_options["opencode_agent"] = str(
                    options.get("opencode_plan_agent") or "plan"
                )
            provider_options["_plan_pass"] = True
            # A provider may name a separate model for read-only planning
            # passes; it replaces the run model for this call only.
            resolve_plan_model = getattr(provider, "plan_model", None)
            if callable(resolve_plan_model):
                plan_model = str(resolve_plan_model(provider_options) or "").strip()
            model_key = str(getattr(provider, "model_key", "") or "")
            if plan_model and model_key:
                provider_options[model_key] = plan_model
                provider_options["_effective_model"] = plan_model
        timeout = int(provider_options.get("per_file_timeout", 0) or 0)
        deadline = time.monotonic() + timeout if timeout > 0 else None
        raw_max_steps = provider_options.get("local_max_steps", 25)
        max_steps = (
            int(raw_max_steps)
            if raw_max_steps not in (None, "")
            else 25
        )
        tool_sources = None
        if self.registry is not None:
            tool_sources = self.registry.enabled_tool_sources(provider_options)
            entry = self._store.get_queue_entry(str(item.get("filename") or ""))
            if entry and entry.get("github_readonly"):
                # The queue toggle can only narrow the GitHub server, never
                # widen it: the plugin-level switch still applies too.
                tool_sources = [
                    (
                        source,
                        {**config, "readonly": "1"}
                        if getattr(source, "id", "") == "mcp-github"
                        else config,
                    )
                    for source, config in tool_sources
                ]
        ctx = ProviderContext(
            run_id=self._run["id"] if self._run else None,
            item=item,
            path=path,
            workdir=workdir,
            options=provider_options,
            stop_event=self._stop_event,
            llama=self.llama,
            log=lambda text, stream="stdout": self._log(item["id"], text, stream),
            process_runner=self._execute_process,
            max_steps=max_steps,
            deadline=deadline,
            read_only=read_only,
            request_approval=lambda call: self.request_tool_approval(
                item, call, deadline=deadline, read_only=read_only
            ),
            emit_tool_event=lambda event: self._emit_tool_event(item["id"], event),
            emit_context=self._emit_context,
            log_partial=lambda text, stream="stdout": self._log_partial(
                item["id"], text, stream
            ),
            task_supervisor=self,
            tool_sources=tool_sources,
        )
        if plan_model:
            ctx.log(f"Plan pass model: {plan_model}", "system")
        result = provider.run(
            ctx,
            system_prompt=system_prompt,
            capture=capture,
            read_only=read_only,
        )
        return self._reconcile_supervised_tasks(item, result, deadline)

    def _reconcile_supervised_tasks(
        self,
        item: dict,
        result: ProviderResult,
        deadline: float | None,
    ) -> ProviderResult:
        """Keep the item active until cooperative background tasks finish."""
        run_id = self._run["id"] if self._run else None
        if run_id is None or not self.tasks.has_required(run_id, item["id"]):
            return result
        active = self.tasks.active_for_item(run_id, item["id"])
        self._mark_waiting(item, len(active))
        outcome = "done"
        while True:
            active = self.tasks.active_for_item(run_id, item["id"])
            if not active:
                break
            if self._stop_event.is_set():
                self.tasks.cancel_all(run_id)
                outcome = "stopped"
                break
            if deadline is not None and time.monotonic() > deadline:
                self.tasks.cancel_all(run_id)
                outcome = "timeout"
                break
            time.sleep(0.2)
        if item.get("status") == "waiting_on_tasks":
            self._update_item(item, status="running", note=None)
        tasks = [
            task
            for task in self._store.list_tasks(run_id)
            if task.get("item_id") == item["id"] and not task.get("detached")
        ]
        failed = [task for task in tasks if task.get("status") == "failed"]
        cancelled = [task for task in tasks if task.get("status") == "cancelled"]
        if outcome == "stopped":
            return ProviderResult("cancelled", result.exit_code, "Stopped by user")
        if outcome == "timeout":
            return ProviderResult(
                "failed",
                result.exit_code,
                "Timed out waiting for background tasks",
            )
        if result.status != "success":
            return result
        if failed:
            return ProviderResult(
                "failed",
                result.exit_code,
                f"Background task failed: {failed[0].get('title') or failed[0]['id']}",
            )
        if cancelled and not result.status == "cancelled":
            return ProviderResult("cancelled", result.exit_code, "Background task stopped")
        return result

    # -- engines ----------------------------------------------------------
    def _backup_before_item(
        self,
        item: dict,
        run_id: int,
        workdir: Path,
        backups_root: Path,
        stamp: str,
    ) -> bool:
        position = int(item.get("position", 0)) + 1
        step = int(item.get("step_index") or 0)
        step_part = f"{step:02d}-" if step else ""
        label = (
            f"run-{run_id:06d}-{stamp}/"
            f"{position:02d}-{step_part}{_slug(item['filename'])}"
        )
        self._log(
            item["id"],
            f"Backing up before {item['filename']}…",
            "system",
        )
        try:
            info = create_backup(
                workdir,
                backups_root,
                run_id=run_id,
                timestamp=stamp,
                label=label,
                exclude_paths=(config.DATA_DIR, config.MODELS_DIR),
            )
        except Exception as exc:  # noqa: BLE001 - a backup must not abort the run
            self._log(item["id"], f"Backup failed: {exc}", "error")
            return False

        with self._lock:
            if self._run is not None:
                self._run.setdefault("backups", []).append(info)
                self._run["backup"] = info
        summary = f"{info['file_count']} file{'s' if info['file_count'] != 1 else ''}"
        self._log(
            item["id"],
            f"Backup saved: {info['path']} ({summary}, {_format_bytes(info['bytes'])})",
            "system",
        )
        for message in info.get("errors", [])[:5]:
            self._log(item["id"], f"Backup warning: {message}", "error")
        self._broadcast("status", self._status_payload())
        return True

    def _write_plan_handoff(
        self,
        handoff_dir: Path,
        item: dict,
        plan_text: str,
        *,
        queue_plan: bool = True,
    ) -> Path:
        handoff_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
        filename = f"plan-{timestamp}-{_slug(item['filename'])}.md"
        path = _unique_path(handoff_dir, filename)
        sandbox.ensure_inside(path, handoff_dir, label="Generated handoff")
        header = (
            f"# Code handoff · {Path(item['filename']).stem}\n\n"
            f"> Generated by a read-only planning session on {now_iso()}.\n"
            f"> Source handoff: `{item['filename']}`\n\n"
        )
        path.write_text(header + plan_text.rstrip() + "\n", encoding="utf-8")
        # Make it available for review/reruns without letting the next queue
        # run pick it up automatically and do the work twice. Child plans are
        # scratch files under data/substeps and never enter the queue.
        if queue_plan:
            try:
                self._store.sync_queue(handoff_dir)
                self._store.set_enabled(path.name, False)
            except Exception:  # noqa: BLE001 - the file is still usable on disk
                pass
        return path

    def _prepare_launch(
        self,
        item: dict,
        command: str,
        workdir: Path,
        file_path: Path,
        engine: str,
        options: dict[str, Any],
        read_only: bool,
        extra_env: dict[str, str] | None = None,
    ) -> tuple[dict[str, str], Any, dict[str, Any]]:
        """Build the environment and launch vector for one command.

        Shared by the synchronous runner and the background-task supervisor so
        both paths get the same allowlisted environment and sandbox wrapping.
        Raises :class:`RunnerError` when confinement was requested but could
        not be built.
        """
        env = {
            **allowlisted_environ(),
            "HANDOFF_FILE": str(file_path),
            "HANDOFF_FILENAME": str(item.get("filename", "")),
            "HANDOFF_DIR": str(file_path.parent),
            "HANDOFF_RUN_ID": str(self._run["id"] if self._run else ""),
            "HANDOFF_ITEM_ID": str(item["id"]),
            "HANDOFF_MODEL": str(
                options.get("_effective_model") or item.get("model") or ""
            ),
            "HANDOFF_STEP_KEY": str(item.get("step_key") or ""),
            "PYTHONUNBUFFERED": "1",
        }
        if item.get("parent_id") is not None:
            env["HANDOFF_PARENT_FILE"] = str(
                Path(str(options.get("handoff_dir") or "")) / item["filename"]
            )
            env["HANDOFF_STEP_INDEX"] = str(item.get("step_index") or 0)
            env["HANDOFF_STEP_TITLE"] = str(item.get("title") or "")
        if extra_env:
            env.update({str(key): str(value) for key, value in extra_env.items()})

        use_pty = (
            engine == "opencode"
            and bool(options.get("opencode_live_output"))
            and hasattr(pty, "openpty")
        )
        if use_pty:
            env["TERM"] = "dumb"
            env["NO_COLOR"] = "1"

        shell = "/bin/bash" if Path("/bin/bash").exists() else (
            shutil.which("sh") or "/bin/sh"
        )
        wrapped: list[str] | None = None
        sandbox_error = ""
        if bool(options.get("sandbox_runs", True)):
            protected = [file_path.parent]
            for key in ("data_dir", "backups_dir", "models_dir"):
                value = str(options.get(key) or "")
                if value:
                    protected.append(Path(value))
            try:
                wrapped = sandbox.wrap_command(
                    [shell, "-c", command],
                    workdir=workdir,
                    engine=engine,
                    tool=_tool_name(command),
                    read_only=read_only,
                    protected_paths=protected,
                )
            except Exception as exc:  # noqa: BLE001 - keep the reason for the log
                wrapped = None
                sandbox_error = str(exc) or exc.__class__.__name__
            if wrapped is None:
                message = (
                    "Sandbox was requested but could not be built; refusing to run "
                    "unsandboxed. Disable \"Confine agents\" to run anyway."
                )
                if sandbox_error:
                    message += f" ({sandbox_error})"
                raise RunnerError(message)

        if wrapped is not None:
            return env, wrapped, {"shell": False}
        return env, command, {
            "shell": True,
            "executable": shell if Path(shell).exists() else None,
        }

    def _execute_process(
        self,
        item: dict,
        command: str,
        workdir: Path,
        timeout: int,
        file_path: Path,
        engine: str = "cli",
        options: dict[str, Any] | None = None,
        *,
        capture: list[str] | None = None,
        read_only: bool = False,
    ) -> tuple[str, int | None, str | None]:
        options = options or {}
        token = new_task_token()
        try:
            env, launch, launch_options = self._prepare_launch(
                item,
                command,
                workdir,
                file_path,
                engine,
                options,
                read_only,
                {"HANDOFF_TASK_TOKEN": token},
            )
        except RunnerError as exc:
            self._log(item["id"], str(exc), "error")
            return ("failed", None, "Sandbox unavailable; run refused")

        use_pty = (
            engine == "opencode"
            and bool(options.get("opencode_live_output"))
            and hasattr(pty, "openpty")
        )
        master_fd: int | None = None
        try:
            if use_pty:
                master_fd, slave_fd = pty.openpty()
                try:
                    proc = subprocess.Popen(
                        launch,
                        cwd=str(workdir),
                        stdout=slave_fd,
                        stderr=slave_fd,
                        stdin=subprocess.DEVNULL,
                        start_new_session=True,
                        env=env,
                        **launch_options,
                    )
                finally:
                    os.close(slave_fd)
            else:
                proc = subprocess.Popen(
                    launch,
                    cwd=str(workdir),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    start_new_session=True,
                    env=env,
                    **launch_options,
                )
        except Exception as exc:  # noqa: BLE001
            if master_fd is not None:
                os.close(master_fd)
            self._log(item["id"], f"Could not launch command: {exc}", "error")
            return "failed", None, f"Could not launch command: {exc}"

        with self._lock:
            self._proc = proc

        group_start = process_start_ticks(proc.pid) or 0
        line_queue: queue.Queue = queue.Queue()
        if use_pty:
            reader = threading.Thread(
                target=self._pump_pty, args=(master_fd, line_queue), daemon=True
            )
        else:
            reader = threading.Thread(
                target=self._pump_output, args=(proc.stdout, line_queue), daemon=True
            )
        reader.start()

        deadline = time.monotonic() + timeout if timeout > 0 else None
        timed_out = False
        stopped = False
        waiting_marked = False
        while True:
            if self._stop_event.is_set():
                stopped = True
                self._terminate(proc)
                break
            if deadline is not None and time.monotonic() > deadline:
                timed_out = True
                self._log(
                    item["id"],
                    f"Timed out after {timeout}s — terminating process.",
                    "error",
                )
                self._terminate(proc)
                break
            try:
                line = line_queue.get(timeout=0.2)
            except queue.Empty:
                if proc.poll() is not None:
                    if not reader.is_alive():
                        break
                    # The main process is gone but something still holds the
                    # output pipe: the agent finished while a child runs.
                    if not waiting_marked:
                        self._mark_waiting_for_descendants(
                            item, proc.pid, token, group_start
                        )
                        waiting_marked = True
                continue
            if line is None:
                break
            if capture is not None:
                capture.append(_clean_line(line))
            self._log(item["id"], line)

        # Drain anything buffered after the process exited.
        while True:
            try:
                line = line_queue.get_nowait()
            except queue.Empty:
                break
            if line is not None:
                if capture is not None:
                    capture.append(_clean_line(line))
                self._log(item["id"], line)
        try:
            reader.join(timeout=2)
        except RuntimeError:
            pass

        # The reader can reach EOF while descendants that redirected their
        # output keep running. Detect them by process group and by the unique
        # environment token before deciding the step is finished.
        if not stopped and not timed_out:
            outcome = self._wait_for_descendants(
                item,
                proc.pid,
                token,
                group_start,
                deadline,
                timeout,
            )
            if outcome == "stopped":
                stopped = True
            elif outcome == "timeout":
                timed_out = True
        else:
            self._terminate_descendants(proc.pid, token, group_start)

        try:
            exit_code = proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            self._terminate(proc)
            exit_code = proc.poll()

        with self._lock:
            self._proc = None

        if stopped:
            return "cancelled", exit_code, "Stopped by user"
        if timed_out:
            return "failed", exit_code, f"Timed out after {timeout}s"
        if exit_code == 0:
            return "success", 0, None
        return "failed", exit_code, f"Exited with code {exit_code}"

    def _mark_waiting_for_descendants(
        self,
        item: dict,
        pgid: int,
        token: str,
        group_start: int,
    ) -> bool:
        survivors = find_descendants(pgid, token, min_start_ticks=group_start)
        if not survivors:
            return False
        self._mark_waiting(item, len(survivors))
        return True

    def _mark_waiting(self, item: dict, count: int) -> None:
        if item.get("status") in {"success", "failed", "cancelled", "skipped"}:
            return
        noun = "background task" if count == 1 else "background tasks"
        note = f"Waiting for {count} {noun}"
        self._update_item(item, status="waiting_on_tasks", note=note)
        self._log(item["id"], f"Agent finished · {note.lower()}", "system")

    def _terminate_descendants(
        self, pgid: int, token: str, group_start: int
    ) -> None:
        survivors = find_descendants(pgid, token, min_start_ticks=group_start)
        if not survivors:
            return
        terminate_pids(
            [info.pid for info in survivors],
            pgids=[pgid],
        )

    def _wait_for_descendants(
        self,
        item: dict,
        pgid: int,
        token: str,
        group_start: int,
        deadline: float | None,
        timeout: int,
    ) -> str:
        """Wait for surviving children. Returns done | stopped | timeout."""
        survivors = find_descendants(pgid, token, min_start_ticks=group_start)
        if not survivors:
            # ``cmd &`` returns control to the shell before the child has
            # finished exec'ing; give a just-forked descendant a brief moment
            # to appear instead of orphaning it silently.
            settle = time.monotonic() + DESCENDANT_SETTLE
            while time.monotonic() < settle:
                time.sleep(0.05)
                survivors = find_descendants(
                    pgid, token, min_start_ticks=group_start
                )
                if survivors:
                    break
            if not survivors:
                return "done"
        self._mark_waiting(item, len(survivors))
        while survivors:
            if self._stop_event.is_set():
                terminate_pids(
                    [info.pid for info in survivors],
                    pgids=[pgid],
                )
                return "stopped"
            if deadline is not None and time.monotonic() > deadline:
                self._log(
                    item["id"],
                    f"Timed out after {timeout}s waiting for background tasks — "
                    "terminating them.",
                    "error",
                )
                terminate_pids(
                    [info.pid for info in survivors],
                    pgids=[pgid],
                )
                return "timeout"
            time.sleep(0.2)
            survivors = find_descendants(pgid, token, min_start_ticks=group_start)
        if item.get("status") == "waiting_on_tasks":
            self._update_item(item, status="running", note=None)
        return "done"

    def _mark_failed(self, item: dict, note: str) -> None:
        self._update_item(
            item,
            status="failed",
            note=note,
            started_at=item.get("started_at") or now_iso(),
            finished_at=now_iso(),
        )
        self._set_completed()

    def _skip_leaves(self, leaves: list[dict], note: str) -> None:
        for leaf in leaves:
            if leaf["status"] == "queued":
                self._update_item(
                    leaf,
                    status="skipped",
                    note=note,
                    finished_at=now_iso(),
                )
        self._set_completed()

    def _skip_groups(self, groups: list[tuple[dict, list[dict]]], note: str) -> None:
        for parent, leaves in groups:
            is_container = leaves[0] is not parent
            self._skip_leaves(leaves, note)
            if is_container and parent["status"] == "queued":
                self._update_item(
                    parent,
                    status="skipped",
                    note=note,
                    finished_at=now_iso(),
                )
        self._set_completed()

    @staticmethod
    def _pump_output(stream: Any, out: queue.Queue) -> None:
        try:
            while True:
                line = stream.readline()
                if line == "":
                    break
                out.put(line.rstrip("\r\n"))
        except Exception as exc:  # noqa: BLE001
            out.put(f"[stream error: {exc}]")
        finally:
            try:
                stream.close()
            except Exception:
                pass
            out.put(None)

    @staticmethod
    def _pump_pty(fd: int, out: queue.Queue) -> None:
        """Read a PTY until the child closes it, emitting cleaned lines."""
        buffer = ""
        try:
            while True:
                try:
                    chunk = os.read(fd, 4096)
                except OSError as exc:
                    if exc.errno == errno.EIO:  # normal EOF on Linux PTYs
                        break
                    raise
                if not chunk:
                    break
                buffer += chunk.decode("utf-8", "replace")
                while "\n" in buffer:
                    line, buffer = buffer.split("\n", 1)
                    out.put(_clean_pty_line(line))
            if buffer:
                out.put(_clean_pty_line(buffer))
        except Exception as exc:  # noqa: BLE001
            out.put(f"[stream error: {exc}]")
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
            out.put(None)

    @staticmethod
    def _terminate(proc: Any) -> None:
        if proc is None:
            return
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.terminate()
            except Exception:
                pass
        try:
            proc.wait(timeout=5)
            return
        except Exception:
            pass
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.kill()
            except Exception:
                pass
