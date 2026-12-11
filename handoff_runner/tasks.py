"""Background-task supervision for agent-spawned work.

An agent can start work that outlives its own process.  This module provides
two layers of visibility:

* **Cooperative tasks** are launched through :class:`TaskSupervisor`; the
  supervisor owns the process, records it in SQLite, captures bounded output,
  and exposes status/wait/cancel operations.
* **OS-level detection** finds descendants that were started by an ordinary
  shell command.  Two independent signals are used: the process group created
  for the agent process, and a unique ``HANDOFF_TASK_TOKEN`` in the child's
  environment.  The token catches children that call ``setsid`` but keep the
  inherited environment; it cannot catch a child that both detaches and
  sanitises its environment.  That limitation is deliberate and documented.
"""
from __future__ import annotations

import os
import secrets
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from handoff_runner import config
from handoff_runner.store import Store, now_iso, public_task

ACTIVE_STATUSES = {"running", "waiting"}
TERMINAL_STATUSES = {"success", "failed", "cancelled", "interrupted", "orphaned"}
MAX_TASKS_PER_RUN = 32
MAX_ACTIVE_TASKS = 8
MAX_OUTPUT_BYTES = 2 * 1024 * 1024
OUTPUT_READ_LIMIT = 200 * 1024
TERMINATE_GRACE = 2.0


class TaskError(RuntimeError):
    """A background-task request was rejected."""


@dataclass(frozen=True)
class ProcessInfo:
    pid: int
    ppid: int
    pgrp: int
    session: int
    state: str
    start_ticks: int


def read_proc_stat(pid: int) -> ProcessInfo | None:
    """Parse one ``/proc/<pid>/stat`` entry without trusting the process name."""
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        return None
    try:
        left, right = raw.rsplit(")", 1)
        fields = right.split()
        # fields[0] is state (field 3 in proc(5)); starttime is field 22.
        return ProcessInfo(
            pid=int(left.split()[0]),
            state=fields[0],
            ppid=int(fields[1]),
            pgrp=int(fields[2]),
            session=int(fields[3]),
            start_ticks=int(fields[19]),
        )
    except (IndexError, ValueError):
        return None


def process_start_ticks(pid: int) -> int | None:
    info = read_proc_stat(pid)
    return info.start_ticks if info else None


def pid_alive(pid: int, start_ticks: int | None = None) -> bool:
    """True when *pid* is live and (when given) still the same process."""
    if pid <= 0 or pid == os.getpid():
        return False
    info = read_proc_stat(pid)
    if info is None or info.state == "Z":
        return False
    return start_ticks is None or info.start_ticks == start_ticks


def _iter_pids() -> Iterable[int]:
    try:
        entries = os.listdir("/proc")
    except OSError:
        return ()
    return (int(name) for name in entries if name.isdigit())


def find_group_processes(
    pgid: int, *, min_start_ticks: int = 0
) -> list[ProcessInfo]:
    """Live processes in *pgid*, excluding zombies and our own process."""
    found: list[ProcessInfo] = []
    for pid in _iter_pids():
        info = read_proc_stat(pid)
        if info is None or info.state == "Z":
            continue
        if info.pgrp != pgid or info.pid == os.getpid():
            continue
        if info.start_ticks < min_start_ticks:
            continue
        found.append(info)
    return found


def find_token_processes(
    token: str, *, min_start_ticks: int = 0
) -> list[ProcessInfo]:
    """Live processes carrying the per-execution environment token."""
    if not token:
        return []
    needle = f"HANDOFF_TASK_TOKEN={token}".encode()
    found: list[ProcessInfo] = []
    for pid in _iter_pids():
        if pid == os.getpid():
            continue
        info = read_proc_stat(pid)
        if info is None or info.state == "Z":
            continue
        if info.start_ticks < min_start_ticks:
            continue
        try:
            environ = Path(f"/proc/{pid}/environ").read_bytes()
        except OSError:
            continue
        if needle in environ.split(b"\0"):
            found.append(info)
    return found


def find_descendants(
    pgid: int, token: str, *, min_start_ticks: int = 0
) -> list[ProcessInfo]:
    """Union of process-group and environment-token descendants."""
    merged: dict[int, ProcessInfo] = {}
    for info in find_group_processes(pgid, min_start_ticks=min_start_ticks):
        merged[info.pid] = info
    for info in find_token_processes(token, min_start_ticks=min_start_ticks):
        merged[info.pid] = info
    return list(merged.values())


def terminate_pids(
    pids: Iterable[int],
    *,
    pgids: Iterable[int] = (),
    grace: float = TERMINATE_GRACE,
) -> None:
    """Terminate process groups and individual PIDs we own.

    ``SIGTERM`` is tried first, then ``SIGKILL`` for anything still alive.
    Only groups created by this application may be passed in *pgids*.
    """
    own_pid = os.getpid()
    groups = [pgid for pgid in pgids if pgid > 0 and pgid != own_pid]
    targets = [pid for pid in pids if pid > 0 and pid != own_pid]
    for pgid in groups:
        try:
            os.killpg(pgid, signal.SIGTERM)
        except (OSError, ProcessLookupError):
            pass
    for pid in targets:
        try:
            os.kill(pid, signal.SIGTERM)
        except (OSError, ProcessLookupError):
            pass
    deadline = time.monotonic() + max(0.0, grace)
    while time.monotonic() < deadline:
        if not any(pid_alive(pid) for pid in targets):
            break
        time.sleep(0.05)
    for pgid in groups:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            pass
    for pid in targets:
        if pid_alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except (OSError, ProcessLookupError):
                pass


def new_task_token() -> str:
    return secrets.token_hex(16)


def describe_command(command: str, limit: int = 120) -> str:
    text = " ".join(str(command or "").split())
    return text[: limit - 1] + "…" if len(text) > limit else text


class TaskSupervisor:
    """Owns supervised background processes for one RunManager."""

    def __init__(
        self,
        store: Store,
        *,
        run_id: Callable[[], int | None],
        broadcast: Callable[[str, Any], None],
        log: Callable[[int | None, str, str], None],
        clean: Callable[[str], str],
        redact: Callable[[str], str],
        prepare_launch: Callable[..., tuple[dict[str, str], Any, dict[str, Any]]],
        data_dir: Path | None = None,
    ) -> None:
        self._store = store
        self._run_id = run_id
        self._broadcast = broadcast
        self._log = log
        self._clean = clean
        self._redact = redact
        self._prepare_launch = prepare_launch
        self._root = (data_dir or config.DATA_DIR) / "tasks"
        self._lock = threading.RLock()
        self._procs: dict[str, subprocess.Popen] = {}
        self._cancel: set[str] = set()
        self._sizes: dict[str, int] = {}
        self._threads: dict[str, threading.Thread] = {}

    # -- public API --------------------------------------------------------
    def spawn(
        self,
        item: dict[str, Any],
        command: str,
        workdir: Path,
        file_path: Path,
        engine: str,
        options: dict[str, Any],
        *,
        title: str = "",
        detached: bool = False,
        read_only: bool = False,
        extra_env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        run_id = self._run_id()
        if run_id is None:
            raise TaskError("No run is active; a background task cannot start.")
        if not str(command or "").strip():
            raise TaskError("Command must not be empty.")
        if len(command) > 20_000:
            raise TaskError("Command is too long.")
        with self._lock:
            tasks = self._store.list_tasks(run_id)
            if len(tasks) >= MAX_TASKS_PER_RUN:
                raise TaskError(
                    f"A run is limited to {MAX_TASKS_PER_RUN} background tasks."
                )
            active = [t for t in tasks if t.get("status") in ACTIVE_STATUSES]
            if len(active) >= MAX_ACTIVE_TASKS:
                raise TaskError(
                    f"Too many background tasks are already running "
                    f"(limit {MAX_ACTIVE_TASKS})."
                )

        task_id = f"task-{secrets.token_hex(8)}"
        token = new_task_token()
        env_extra = {
            "HANDOFF_TASK_TOKEN": token,
            "HANDOFF_SUPERVISED_TASK_ID": task_id,
            **(extra_env or {}),
        }
        env, launch, launch_options = self._prepare_launch_or_error(
            item,
            command,
            workdir,
            file_path,
            engine,
            options,
            read_only,
            env_extra,
        )
        try:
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
            raise TaskError(f"Could not launch background task: {exc}") from exc

        output_dir = self._root / f"run-{run_id}"
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
            os.chmod(output_dir, 0o700)
        except OSError:
            pass
        output_path = output_dir / f"{task_id}.log"
        now = now_iso()
        record = {
            "id": task_id,
            "run_id": run_id,
            "item_id": item.get("id"),
            "parent_task_id": None,
            "title": self._redact(title or describe_command(command)) or task_id,
            "command": self._redact(describe_command(command, 2000)),
            "status": "running",
            "pid": proc.pid,
            "pgid": proc.pid,
            "process_start": process_start_ticks(proc.pid),
            "detached": 1 if detached else 0,
            "created_at": now,
            "started_at": now,
            "finished_at": None,
            "exit_code": None,
            "last_activity": now,
            "output_path": str(output_path),
            "output_bytes": 0,
            "note": "Detached by policy" if detached else None,
        }
        try:
            stored = self._store.create_task(record)
        except Exception:
            terminate_pids([proc.pid], pgids=[proc.pid])
            raise
        self._sizes[task_id] = 0
        with self._lock:
            self._procs[task_id] = proc
        self._broadcast("task_spawned", self.public(stored or record))
        self._log(
            item.get("id"),
            f"↳ background task {task_id} started · {record['title']}",
            "system",
        )
        threading.Thread(
            target=self._pump,
            args=(task_id, proc, item.get("id")),
            name=f"task-out-{task_id}",
            daemon=True,
        ).start()
        watcher = threading.Thread(
            target=self._wait,
            args=(task_id, proc),
            name=f"task-wait-{task_id}",
            daemon=True,
        )
        self._threads[task_id] = watcher
        watcher.start()
        return self.public(stored or record)

    def status(self, task_id: str) -> dict[str, Any]:
        task = self._store.get_task(task_id)
        if task is None:
            raise TaskError("Task not found.")
        return self.public(task)

    def output(
        self, task_id: str, *, offset: int = 0, limit: int = OUTPUT_READ_LIMIT
    ) -> dict[str, Any]:
        task = self._store.get_task(task_id)
        if task is None:
            raise TaskError("Task not found.")
        limit = max(1, min(int(limit), OUTPUT_READ_LIMIT))
        path = Path(str(task.get("output_path") or ""))
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        offset = max(0, min(int(offset), size))
        data = b""
        if size and offset < size:
            try:
                with path.open("rb") as handle:
                    handle.seek(offset)
                    data = handle.read(limit)
            except OSError:
                data = b""
        return {
            "id": task_id,
            "offset": offset,
            "next_offset": offset + len(data),
            "size": size,
            "truncated": offset + len(data) < size,
            "text": data.decode("utf-8", "replace"),
        }

    def wait(self, task_id: str, timeout: float | None = None) -> dict[str, Any]:
        deadline = time.monotonic() + timeout if timeout and timeout > 0 else None
        while True:
            task = self._store.get_task(task_id)
            if task is None:
                raise TaskError("Task not found.")
            if task.get("status") not in ACTIVE_STATUSES:
                return self.public(task)
            if deadline is not None and time.monotonic() >= deadline:
                return self.public(task)
            time.sleep(0.1)

    def cancel(self, task_id: str) -> dict[str, Any]:
        task = self._request_cancel(task_id)
        try:
            return self.wait(task_id, timeout=TERMINATE_GRACE + 3)
        except TaskError:
            return self.public(task)

    def _request_cancel(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            proc = self._procs.get(task_id)
            task = self._store.get_task(task_id)
            if task is None:
                raise TaskError("Task not found.")
            if task.get("status") not in ACTIVE_STATUSES:
                return task
            self._cancel.add(task_id)
        pgid = int(task.get("pgid") or task.get("pid") or 0)
        if proc is not None:
            terminate_pids([proc.pid], pgids=[pgid] if pgid else [])
        else:
            terminate_pids([], pgids=[pgid] if pgid else [])
        return task

    def cancel_all(self, run_id: int | None = None) -> int:
        tasks = self._store.list_tasks(run_id, active_only=True) if run_id else []
        for task in tasks:
            try:
                self._request_cancel(str(task["id"]))
            except TaskError:
                pass
        return len(tasks)

    def cancel_required(self, run_id: int) -> int:
        """Stop non-detached tasks; detached work is left running by policy."""
        tasks = [
            task
            for task in self._store.list_tasks(run_id, active_only=True)
            if not task.get("detached")
        ]
        for task in tasks:
            try:
                self._request_cancel(str(task["id"]))
            except TaskError:
                pass
        return len(tasks)

    def active_for_item(self, run_id: int, item_id: int) -> list[dict[str, Any]]:
        return [
            task
            for task in self._store.list_tasks(run_id, active_only=True)
            if task.get("item_id") == item_id and not task.get("detached")
        ]

    def has_required(self, run_id: int, item_id: int | None = None) -> bool:
        for task in self._store.list_tasks(run_id, active_only=True):
            if task.get("detached"):
                continue
            if item_id is None or task.get("item_id") == item_id:
                return True
        return False

    @staticmethod
    def public(task: dict[str, Any]) -> dict[str, Any]:
        """API/SSE-safe view: no PIDs, paths, or raw command history."""
        return public_task(task)

    # -- internals ---------------------------------------------------------
    def _prepare_launch_or_error(self, *args: Any, **kwargs: Any):
        try:
            return self._prepare_launch(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - normalize to TaskError
            raise TaskError(str(exc) or exc.__class__.__name__) from exc

    def _pump(
        self, task_id: str, proc: subprocess.Popen, item_id: int | None
    ) -> None:
        task = self._store.get_task(task_id) or {}
        output_path = Path(str(task.get("output_path") or ""))
        try:
            stream = proc.stdout
            if stream is None:
                return
            for raw_line in stream:
                text = self._clean(raw_line.rstrip("\n"))
                text = self._redact(text)
                self._append_output(task_id, output_path, text)
                self._store.update_task(
                    task_id, last_activity=now_iso(), output_bytes=self._sizes.get(task_id, 0)
                )
                self._log(item_id, f"[{task_id}] {text}", "task")
                self._broadcast(
                    "task_output",
                    {
                        "id": task_id,
                        "run_id": task.get("run_id"),
                        "item_id": item_id,
                        "text": text,
                        "ts": now_iso(),
                    },
                )
        except Exception as exc:  # noqa: BLE001 - a task must never kill the run
            self._log(item_id, f"[{task_id}] output error: {exc}", "error")
        finally:
            try:
                stream.close()  # type: ignore[union-attr]
            except Exception:  # noqa: BLE001
                pass

    def _append_output(self, task_id: str, path: Path, text: str) -> None:
        size = self._sizes.get(task_id, 0)
        payload = (text + "\n").encode("utf-8", "replace")
        if size + len(payload) > MAX_OUTPUT_BYTES:
            if size < MAX_OUTPUT_BYTES:
                marker = b"\n[output truncated]\n"
                try:
                    with path.open("ab") as handle:
                        handle.write(marker)
                except OSError:
                    pass
                self._sizes[task_id] = MAX_OUTPUT_BYTES
            return
        try:
            with path.open("ab") as handle:
                handle.write(payload)
            self._sizes[task_id] = size + len(payload)
        except OSError:
            pass

    def _wait(self, task_id: str, proc: subprocess.Popen) -> None:
        try:
            exit_code = proc.wait()
        except Exception:  # noqa: BLE001
            exit_code = None
        with self._lock:
            cancelled = task_id in self._cancel
            self._cancel.discard(task_id)
            self._procs.pop(task_id, None)
            self._threads.pop(task_id, None)
        status = "cancelled" if cancelled else (
            "success" if exit_code == 0 else "failed"
        )
        finished = now_iso()
        note = None
        if cancelled:
            note = "Stopped by user"
        elif status == "failed":
            note = f"Exited with code {exit_code}"
        try:
            self._store.update_task(
                task_id,
                status=status,
                exit_code=exit_code,
                finished_at=finished,
                last_activity=finished,
                note=note,
                output_bytes=self._sizes.get(task_id, 0),
            )
        except Exception:  # noqa: BLE001
            pass
        task = self._store.get_task(task_id) or {"id": task_id, "status": status}
        payload = {
            **self.public(task),
            "exit_code": exit_code,
            "finished_at": finished,
        }
        self._broadcast("task_exit", payload)
        self._broadcast("task_status", self.public(task))
