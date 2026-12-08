"""Interfaces shared by built-in providers and external plugins."""
from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol


@dataclass
class ProviderResult:
    status: str
    exit_code: int | None = None
    note: str | None = None
    captured_text: str | None = None


@dataclass
class WorkflowResult:
    execute_path: Path | None = None
    note: str | None = None
    error: str | None = None


@dataclass
class ParsedTask:
    """One task discovered in a source document by an importer plugin."""

    index: int
    title: str
    body: str
    start_line: int
    end_line: int
    kind: str = "task"
    completed: bool = False
    section: str = ""


class ProviderContext:
    """Everything a provider is allowed to know about one handoff execution."""

    def __init__(
        self,
        *,
        run_id: int | None,
        item: dict[str, Any],
        path: Path,
        workdir: Path,
        options: dict[str, Any],
        stop_event: threading.Event,
        llama: Any,
        log: Callable[[str, str], None],
        process_runner: Callable[..., tuple[str, int | None, str | None]],
        max_steps: int = 25,
        deadline: float | None = None,
        read_only: bool = False,
        request_approval: Callable[..., Any] | None = None,
        emit_tool_event: Callable[[dict[str, Any]], None] | None = None,
        log_partial: Callable[[str, str], None] | None = None,
    ) -> None:
        self.run_id = run_id
        self.item = item
        self.path = path
        self.workdir = workdir
        self.options = options
        self.stop_event = stop_event
        self.llama = llama
        self._log = log
        self._process_runner = process_runner
        self.timeout = int(options.get("per_file_timeout", 0) or 0)
        self.max_steps = int(max_steps)
        self.deadline = deadline
        self.read_only = bool(read_only)
        self._request_approval = request_approval
        self._emit_tool_event = emit_tool_event
        self._log_partial = log_partial

    def log(self, text: str, stream: str = "stdout") -> None:
        self._log(text, stream)

    def log_partial(self, text: str, stream: str = "stdout") -> None:
        if self._log_partial is not None:
            self._log_partial(text, stream)

    @property
    def approval_mode(self) -> str:
        return str(self.options.get("tool_approval_mode") or "auto_safe")

    def request_approval(self, call: Any) -> str:
        if self._request_approval is None:
            return "allow"
        return self._request_approval(call)

    def emit_tool_event(self, event: dict[str, Any]) -> None:
        if self._emit_tool_event is not None:
            self._emit_tool_event(event)

    def read_handoff(self) -> str:
        return self.path.read_text(encoding="utf-8", errors="replace")

    def run_process(
        self,
        command: str,
        *,
        engine: str = "cli",
        capture: list[str] | None = None,
        read_only: bool = False,
    ) -> tuple[str, int | None, str | None]:
        return self._process_runner(
            self.item,
            command,
            self.workdir,
            self.timeout,
            self.path,
            engine,
            self.options,
            capture=capture,
            read_only=read_only,
        )


class WorkflowContext:
    """The narrow hook surface exposed to workflow plugins."""

    def __init__(
        self,
        *,
        run: dict[str, Any] | None,
        item: dict[str, Any],
        path: Path,
        workdir: Path,
        options: dict[str, Any],
        stop_event: threading.Event,
        provider: Any,
        log: Callable[[str, str], None],
        execute_provider: Callable[..., ProviderResult],
        write_plan_handoff: Callable[[str], Path],
    ) -> None:
        self.run = run
        self.item = item
        self.path = path
        self.workdir = workdir
        self.options = options
        self.stop_event = stop_event
        self.provider = provider
        self._log = log
        self._execute_provider = execute_provider
        self._write_plan_handoff = write_plan_handoff

    def log(self, text: str, stream: str = "system") -> None:
        self._log(text, stream)

    def execute_provider(
        self,
        prompt_path: Path,
        *,
        system_prompt: str = "",
        read_only: bool = True,
        capture: list[str] | None = None,
    ) -> ProviderResult:
        return self._execute_provider(
            prompt_path,
            system_prompt=system_prompt,
            read_only=read_only,
            capture=capture,
        )

    def write_plan_handoff(self, plan_text: str) -> Path:
        return self._write_plan_handoff(plan_text)

    @property
    def handoff_dir(self) -> Path:
        return Path(self.options.get("handoff_dir") or self.path.parent)


class ServiceContext:
    """The narrow surface a long-lived service plugin runs against.

    Services own their own thread(s); the app only starts and stops them.
    """

    def __init__(
        self,
        *,
        store: Any,
        manager: Any,
        config: dict[str, Any],
        data_dir: Path,
        log: Callable[[str], None],
        retry_failed: Callable[..., Any] | None = None,
        current_config: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.store = store
        self.manager = manager
        self.config = config
        self.data_dir = data_dir
        self._log = log
        self._retry_failed = retry_failed
        self._current_config = current_config

    def log(self, text: str) -> None:
        self._log(text)

    def current_config(self) -> dict[str, Any]:
        if self._current_config is not None:
            return self._current_config()
        return dict(self.config)

    def retry_failed(self, run_id: int, item_ids: list[int], whole: bool = False) -> Any:
        if self._retry_failed is None:
            raise RuntimeError("Retrying runs is not available in this context.")
        return self._retry_failed(run_id, item_ids, whole)


class Provider(Protocol):
    id: str
    name: str
    version: str
    description: str
    config_schema: list[dict[str, Any]]

    def validate(self, options: dict[str, Any]) -> None: ...

    def label(self, options: dict[str, Any]) -> str: ...

    def run(
        self,
        ctx: ProviderContext,
        *,
        system_prompt: str = "",
        capture: list[str] | None = None,
        read_only: bool = False,
    ) -> ProviderResult: ...


class Workflow(Protocol):
    id: str
    name: str
    version: str
    description: str
    hooks: list[str]
    config_schema: list[dict[str, Any]]

    def before_item(
        self,
        ctx: WorkflowContext,
        config: dict[str, Any],
    ) -> WorkflowResult | None: ...


class Importer(Protocol):
    id: str
    name: str
    version: str
    description: str
    config_schema: list[dict[str, Any]]

    def validate(self, options: dict[str, Any]) -> None: ...

    def parse(
        self,
        text: str,
        *,
        filename: str,
        options: dict[str, Any],
    ) -> list[ParsedTask]: ...


class BaseProvider:
    id = "base"
    name = "Base"
    version = "1.0.0"
    description = ""
    model_key = ""
    config_schema: list[dict[str, Any]] = []
    config_actions: list[dict[str, Any]] = []

    def validate(self, options: dict[str, Any]) -> None:
        return

    def label(self, options: dict[str, Any]) -> str:
        return self.name

    def status(self, options: dict[str, Any]) -> dict[str, Any] | None:
        return None

    def field_options(self, field: str, options: dict[str, Any]) -> list[dict[str, Any]]:
        return []

    def action(self, action_id: str, options: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError(f"Unknown action: {action_id}")

    def run(
        self,
        ctx: ProviderContext,
        *,
        system_prompt: str = "",
        capture: list[str] | None = None,
        read_only: bool = False,
    ) -> ProviderResult:
        raise NotImplementedError


class BaseWorkflow:
    id = "base"
    name = "Base workflow"
    version = "1.0.0"
    description = ""
    hooks: list[str] = ["before_item"]
    config_schema: list[dict[str, Any]] = []

    def before_item(
        self,
        ctx: WorkflowContext,
        config: dict[str, Any],
    ) -> WorkflowResult | None:
        return None


class BaseService:
    """Long-lived background extension started once and stopped on exit."""

    id = "base-service"
    name = "Base service"
    version = "1.0.0"
    description = ""
    config_schema: list[dict[str, Any]] = []
    config_actions: list[dict[str, Any]] = []

    def validate(self, options: dict[str, Any]) -> None:
        return

    def status(self, options: dict[str, Any]) -> dict[str, Any] | None:
        return None

    def action(self, action_id: str, options: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError(f"Unknown action: {action_id}")

    def start(self, ctx: ServiceContext) -> None:
        raise NotImplementedError

    def stop(self) -> None:
        return


class BaseImporter:
    """Parse a document into queue tasks.

    Importers are intentionally pure: they only return :class:`ParsedTask`
    objects. The core renders the handoff files, chooses safe filenames, writes
    them, and updates the queue.
    """

    id = "base-importer"
    name = "Base importer"
    version = "1.0.0"
    description = ""
    config_schema: list[dict[str, Any]] = []

    def validate(self, options: dict[str, Any]) -> None:
        return

    def parse(
        self,
        text: str,
        *,
        filename: str,
        options: dict[str, Any],
    ) -> list[ParsedTask]:
        raise NotImplementedError
