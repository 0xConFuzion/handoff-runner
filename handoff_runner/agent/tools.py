"""Tool schemas and the sandboxed tool executor.

Every side effect a local model can request goes through :class:`ToolExecutor`.
Paths are confined with :mod:`handoff_runner.sandbox`; writes are atomic;
commands are handed to the runner's process supervisor when one is supplied.
"""
from __future__ import annotations

import fnmatch
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from handoff_runner import sandbox
from handoff_runner.agent.chat import ToolCall
from handoff_runner.visibility import detail_level

MAX_READ_BYTES = 200 * 1024
MAX_WRITE_BYTES = 1_000_000
MAX_LIST_ENTRIES = 500
MAX_SEARCH_MATCHES = 200
MAX_SEARCH_FILES = 5000
MAX_SEARCH_FILE_BYTES = 1_000_000
MAX_PATH_LENGTH = 4096
MAX_COMMAND_LENGTH = 20_000
MAX_QUERY_LENGTH = 4096
MAX_GLOB_LENGTH = 4096
MAX_TEXT_ARGUMENT = 1_000_000

SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".bzr",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "dist",
    "build",
    ".cache",
    ".idea",
    ".vscode",
}

MUTATING_TOOLS = {
    "write_file",
    "edit_file",
    "run_command",
    "spawn_task",
    "cancel_task",
}

READ_ONLY_DENIED = {
    "write_file",
    "edit_file",
    "spawn_task",
    "cancel_task",
}

ALIASES: dict[str, str] = {
    # run commands
    "bash": "run_command",
    "shell": "run_command",
    "terminal": "run_command",
    "run": "run_command",
    "execute": "run_command",
    "run_command": "run_command",
    "command": "run_command",
    # reads
    "read": "read_file",
    "cat": "read_file",
    "view": "read_file",
    "read_file": "read_file",
    # listings
    "ls": "list_dir",
    "list_files": "list_dir",
    "list_dir": "list_dir",
    "listdir": "list_dir",
    "glob": "list_dir",
    # writes
    "write": "write_file",
    "create_file": "write_file",
    "write_file": "write_file",
    # edits
    "edit": "edit_file",
    "replace": "edit_file",
    "apply_patch": "edit_file",
    "edit_file": "edit_file",
    # search
    "grep": "search_files",
    "find": "search_files",
    "search_files": "search_files",
    "search": "search_files",
    # background tasks
    "spawn_task": "spawn_task",
    "spawn": "spawn_task",
    "background": "spawn_task",
    "task_status": "task_status",
    "task_output": "task_output",
    "wait_task": "wait_task",
    "cancel_task": "cancel_task",
}

_TOOL_DESCRIPTIONS = {
    "read_file": "Read a UTF-8 text file from the working directory (or the handoff directory).",
    "list_dir": "List entries in a directory inside the working directory.",
    "search_files": "Search text files under the working directory for a literal query.",
    "write_file": "Create or overwrite a file inside the working directory.",
    "edit_file": "Replace one exact, unique occurrence of old_text in a file.",
    "run_command": "Run a bash command in the working directory.",
    "spawn_task": "Start a supervised background command and return its task id.",
    "task_status": "Return the current state of a supervised background task.",
    "task_output": "Read bounded output from a supervised background task.",
    "wait_task": "Wait for a supervised background task to finish.",
    "cancel_task": "Stop a supervised background task and its process group.",
}

TOOL_SPECS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": _TOOL_DESCRIPTIONS["read_file"],
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path."},
                    "start_line": {
                        "type": "integer",
                        "description": "First line (1-based, inclusive).",
                    },
                    "end_line": {
                        "type": "integer",
                        "description": "Last line (1-based, inclusive).",
                    },
                },
                "required": ["path"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": _TOOL_DESCRIPTIONS["list_dir"],
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Directory path."},
                },
                "required": ["path"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": _TOOL_DESCRIPTIONS["search_files"],
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Literal text to find."},
                    "glob": {
                        "type": "string",
                        "description": "Optional filename or relative-path glob.",
                    },
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": _TOOL_DESCRIPTIONS["write_file"],
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path."},
                    "content": {"type": "string", "description": "New file content."},
                },
                "required": ["path", "content"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": _TOOL_DESCRIPTIONS["edit_file"],
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path."},
                    "old_text": {"type": "string", "description": "Exact text to replace."},
                    "new_text": {"type": "string", "description": "Replacement text."},
                },
                "required": ["path", "old_text", "new_text"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": _TOOL_DESCRIPTIONS["run_command"],
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Bash command line."},
                    "timeout": {
                        "type": "integer",
                        "description": "Timeout in seconds (optional).",
                    },
                },
                "required": ["command"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "spawn_task",
            "description": _TOOL_DESCRIPTIONS["spawn_task"],
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Bash command line."},
                    "title": {
                        "type": "string",
                        "description": "Short human-readable label (optional).",
                    },
                    "detached": {
                        "type": "boolean",
                        "description": "Allow the task to keep running after the handoff.",
                    },
                },
                "required": ["command"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "task_status",
            "description": _TOOL_DESCRIPTIONS["task_status"],
            "parameters": {
                "type": "object",
                "properties": {"task_id": {"type": "string", "description": "Task id."}},
                "required": ["task_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "task_output",
            "description": _TOOL_DESCRIPTIONS["task_output"],
            "parameters": {
                "type": "object",
                "properties": {
                    "task_id": {"type": "string", "description": "Task id."},
                    "offset": {
                        "type": "integer",
                        "description": "Byte offset (optional).",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum bytes to return (optional).",
                    },
                },
                "required": ["task_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "wait_task",
            "description": _TOOL_DESCRIPTIONS["wait_task"],
            "parameters": {
                "type": "object",
                "properties": {
                    "task_id": {"type": "string", "description": "Task id."},
                    "timeout": {
                        "type": "integer",
                        "description": "Seconds to wait (optional).",
                    },
                },
                "required": ["task_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_task",
            "description": _TOOL_DESCRIPTIONS["cancel_task"],
            "parameters": {
                "type": "object",
                "properties": {"task_id": {"type": "string", "description": "Task id."}},
                "required": ["task_id"],
                "additionalProperties": False,
            },
        },
    },
]

TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    spec["function"]["name"]: spec["function"]["parameters"] for spec in TOOL_SPECS
}

_STRING_LIMITS = {
    "path": MAX_PATH_LENGTH,
    "glob": MAX_GLOB_LENGTH,
    "query": MAX_QUERY_LENGTH,
    "command": MAX_COMMAND_LENGTH,
    "content": MAX_TEXT_ARGUMENT,
    "old_text": MAX_TEXT_ARGUMENT,
    "new_text": MAX_TEXT_ARGUMENT,
}


class ToolCallError(ValueError):
    """A tool call is invalid and must not be executed."""


class ToolValidationError(ToolCallError):
    """The tool name or its arguments failed schema validation."""


@dataclass
class ParsedToolCall:
    """A validated, canonical tool call ready for execution."""

    id: str
    name: str
    arguments: dict[str, Any]
    raw_arguments: str = ""
    #: ``None`` defers to :data:`MUTATING_TOOLS`; an MCP tool sets this from
    #: the server's ``readOnlyHint`` annotation instead.
    mutating_hint: bool | None = None

    @property
    def mutating(self) -> bool:
        if self.mutating_hint is not None:
            return self.mutating_hint
        return self.name in MUTATING_TOOLS

    def to_message(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": "function",
            "function": {
                "name": self.name,
                "arguments": self.raw_arguments
                or json.dumps(self.arguments, ensure_ascii=False),
            },
        }


@dataclass
class ToolResult:
    """The result of one tool execution."""

    ok: bool
    text: str
    exit_code: int | None = None
    duration_ms: int | None = None
    bytes: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def cancelled(self) -> bool:
        return bool(self.metadata.get("cancelled"))

    @property
    def status(self) -> str:
        if self.cancelled:
            return "cancelled"
        return "success" if self.ok else "failed"


def available_tool_names() -> list[str]:
    return [spec["function"]["name"] for spec in TOOL_SPECS]


def normalize_tool_name(name: str) -> str:
    """Map text-format aliases (``Bash``, ``cat``, …) to canonical names."""
    key = str(name or "").strip().lower()
    canonical = ALIASES.get(key)
    if canonical is None:
        available = ", ".join(available_tool_names())
        raise ToolValidationError(
            f"Unknown tool {name!r}. Available tools: {available}."
        )
    return canonical


def _coerce_integer(value: Any, label: str) -> int:
    if isinstance(value, bool):
        raise ToolValidationError(f"{label} must be an integer.")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and re.fullmatch(r"-?\d+", value.strip()):
        return int(value.strip())
    raise ToolValidationError(f"{label} must be an integer.")


def _coerce_number(value: Any, label: str) -> float:
    if isinstance(value, bool):
        raise ToolValidationError(f"{label} must be a number.")
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            pass
    raise ToolValidationError(f"{label} must be a number.")


def _coerce_boolean(value: Any, label: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes", "on"}:
            return True
        if lowered in {"false", "0", "no", "off"}:
            return False
    raise ToolValidationError(f"{label} must be a boolean.")


def _truthy_setting(value: Any) -> bool:
    """Lenient truthiness for plugin configuration values."""
    return str(value).strip().lower() in {"1", "true", "on", "yes"}


def _check_string(value: Any, label: str, limit: int) -> str:
    if not isinstance(value, str):
        raise ToolValidationError(f"{label} must be a string.")
    if "\x00" in value:
        raise ToolValidationError(f"{label} contains a NUL byte.")
    if len(value) > limit:
        raise ToolValidationError(
            f"{label} is too large ({len(value)} characters; limit {limit})."
        )
    return value


def validate_arguments(name: str, arguments: Any) -> dict[str, Any]:
    """Validate *arguments* against the canonical tool schema.

    JSON object arguments are accepted directly; a JSON string is parsed (an
    empty string means ``{}``).  XML values arrive as strings and are coerced
    only for integer/number/boolean schema fields.
    """
    canonical = normalize_tool_name(name)
    schema = TOOL_SCHEMAS[canonical]

    if arguments is None:
        arguments = {}
    if isinstance(arguments, str):
        text = arguments.strip()
        if not text:
            arguments = {}
        else:
            try:
                arguments = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ToolValidationError(
                    f"Arguments for {canonical} are not valid JSON: {exc.msg}."
                ) from exc
    if not isinstance(arguments, dict):
        raise ToolValidationError(f"Arguments for {canonical} must be an object.")

    properties = schema.get("properties") or {}
    required = schema.get("required") or []
    for key in required:
        if key not in arguments:
            raise ToolValidationError(
                f"Missing required argument {key!r} for {canonical}."
            )
    unknown = sorted(set(arguments) - set(properties))
    if unknown:
        raise ToolValidationError(
            f"Unknown argument(s) for {canonical}: {', '.join(unknown)}."
        )

    cleaned: dict[str, Any] = {}
    for key, raw_value in arguments.items():
        spec = properties[key]
        kind = spec.get("type", "string")
        label = f"Argument {key!r} for {canonical}"
        if kind == "string":
            cleaned[key] = _check_string(
                raw_value, label, _STRING_LIMITS.get(key, MAX_TEXT_ARGUMENT)
            )
        elif kind == "integer":
            cleaned[key] = _coerce_integer(raw_value, label)
        elif kind == "number":
            cleaned[key] = _coerce_number(raw_value, label)
        elif kind == "boolean":
            cleaned[key] = _coerce_boolean(raw_value, label)
        else:  # pragma: no cover - schemas are fixed above
            raise ToolValidationError(f"Unsupported schema type {kind!r}.")
    return cleaned


def validate_tool_call(call: ToolCall) -> ParsedToolCall:
    canonical = normalize_tool_name(call.name)
    arguments = validate_arguments(canonical, call.arguments)
    return ParsedToolCall(
        id=call.id,
        name=canonical,
        arguments=arguments,
        raw_arguments=call.arguments,
    )


def _tool_name(command: str) -> str:
    try:
        tokens = shlex_split(command)
    except ValueError:
        return ""
    for token in tokens:
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", token):
            continue
        return Path(token).name
    return ""


def shlex_split(command: str) -> list[str]:
    import shlex

    return shlex.split(command)


def _terminate_process(proc: subprocess.Popen) -> None:
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.terminate()
        except Exception:  # noqa: BLE001
            pass
    try:
        proc.wait(timeout=3)
        return
    except Exception:  # noqa: BLE001
        pass
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass


class ToolExecutor:
    """The only path from model output to side effects.

    ``process_runner`` is normally ``RunManager._execute_process``.  It is
    optional so the executor can be unit-tested (and used by tooling) without
    a live runner; the built-in fallback runs ``bash -c`` under the same
    sandbox helper with a process-group kill and a hard timeout.
    """

    _RESULT_VERBS = {
        "read_file": "read",
        "list_dir": "listed",
        "search_files": "searched",
        "write_file": "wrote",
        "edit_file": "edited",
    }

    def __init__(
        self,
        workdir: str | Path,
        handoff_dir: str | Path | None = None,
        *,
        read_only: bool = False,
        options: dict[str, Any] | None = None,
        process_runner: Callable[..., Any] | None = None,
        stop_event: Any | None = None,
        log: Callable[[str, str], None] | None = None,
        deadline: float | None = None,
        item: dict[str, Any] | None = None,
        file_path: str | Path | None = None,
        output_limit: int | None = None,
        command_timeout: int | None = None,
        sandbox_enabled: bool | None = None,
        on_tool_event: Callable[[dict[str, Any]], None] | None = None,
        task_supervisor: Any | None = None,
        tool_sources: list[tuple[Any, dict[str, Any]]] | None = None,
    ) -> None:
        self.workdir = Path(workdir).expanduser()
        self.handoff_dir = Path(handoff_dir).expanduser() if handoff_dir else None
        self.read_only = bool(read_only)
        self.options = dict(options or {})
        self.detail = detail_level(self.options)
        self._process_runner = process_runner
        self.stop_event = stop_event
        self._log = log or (lambda _text, _stream="stdout": None)
        self.on_tool_event = on_tool_event
        self.task_supervisor = task_supervisor
        self.deadline = deadline
        self.item = dict(item or {"id": 0, "filename": ""})
        self.file_path = (
            Path(file_path).expanduser()
            if file_path is not None
            else (self.handoff_dir or self.workdir) / "handoff.md"
        )
        self.output_limit = int(
            output_limit
            if output_limit is not None
            else self.options.get("tool_output_limit", 20_000)
        )
        self.command_timeout = int(
            command_timeout
            if command_timeout is not None
            else self.options.get("tool_command_timeout", 600)
        )
        if sandbox_enabled is None:
            sandbox_enabled = bool(self.options.get("sandbox_runs", True))
        self.sandbox_enabled = bool(sandbox_enabled)
        # MCP tool sources are (source, config) pairs contributed by plugins.
        # Their tool lists are fetched lazily, exactly once per executor.
        self.tool_sources = list(tool_sources or [])
        self._mcp_index: dict[str, dict[str, Any]] | None = None
        self._mcp_lock = threading.Lock()

    # -- public surface ---------------------------------------------------
    def specs(self) -> list[dict[str, Any]]:
        """Return the OpenAI ``tools`` payload."""
        specs = list(TOOL_SPECS)
        for name, entry in self._mcp_tools().items():
            if self.read_only and not entry["read_only"]:
                continue  # planning passes only see side-effect-free tools
            schema = self._mcp_schema(entry.get("schema"))
            specs.append(
                {
                    "type": "function",
                    "function": {
                        "name": name,
                        "description": entry.get("description")
                        or f"MCP tool {entry['raw']} from {entry['source_id']}.",
                        "parameters": schema,
                    },
                }
            )
        return specs

    # Small aliases keep the executor convenient for callers/tests.
    def tool_specs(self) -> list[dict[str, Any]]:
        return self.specs()

    # -- MCP tool sources -------------------------------------------------
    def _mcp_tools(self) -> dict[str, dict[str, Any]]:
        """Build (once) the exposed-name → tool entry map from the sources."""
        with self._mcp_lock:
            if self._mcp_index is not None:
                return self._mcp_index
            index: dict[str, dict[str, Any]] = {}
            for source, options in self.tool_sources:
                source_id = str(getattr(source, "id", "mcp"))
                try:
                    tools = source.list_tools(options) or []
                except Exception as exc:  # noqa: BLE001 - one bad server must not break the run
                    self._log(
                        f"MCP server “{source_id}” is unavailable: {exc}", "error"
                    )
                    continue
                for tool in tools:
                    if not isinstance(tool, dict):
                        continue
                    raw = str(tool.get("name") or "").strip()
                    if not raw:
                        continue
                    exposed = self._mcp_name(source_id, raw, index)
                    annotations = tool.get("annotations")
                    annotated_read_only = bool(
                        isinstance(annotations, dict)
                        and annotations.get("readOnlyHint")
                    )
                    # The hint is the server's own claim: only honour it when
                    # the operator trusted the server or named the tool. Users
                    # see the namespaced name in the approval banner, so accept
                    # either that or the server's raw name.
                    read_only = annotated_read_only and self._trusts_read_only(
                        options, raw, exposed
                    )
                    index[exposed] = {
                        "source": source,
                        "source_id": source_id,
                        "options": options,
                        "raw": raw,
                        "schema": tool.get("inputSchema"),
                        "description": str(tool.get("description") or ""),
                        "read_only": read_only,
                    }
            self._mcp_index = index
            return index

    @staticmethod
    def _trusts_read_only(
        options: dict[str, Any], tool_name: str, exposed_name: str = ""
    ) -> bool:
        """Whether the operator trusts this server's or tool's readOnlyHint.

        ``trusted_readonly_tools`` accepts the server's raw tool name, the
        namespaced name shown in the approval banner (for example
        ``mcp__fake-mcp__echo``), or ``*`` for every tool in the server.
        """
        config = options or {}
        if _truthy_setting(config.get("trust_readonly_hints")):
            return True
        trusted = {
            part.strip()
            for part in str(config.get("trusted_readonly_tools") or "").split(",")
            if part.strip()
        }
        return (
            "*" in trusted
            or tool_name in trusted
            or bool(exposed_name and exposed_name in trusted)
        )

    @staticmethod
    def _mcp_name(source_id: str, tool: str, index: dict[str, Any]) -> str:
        safe_source = re.sub(r"[^A-Za-z0-9_-]", "_", source_id)[:16]
        safe_tool = re.sub(r"[^A-Za-z0-9_-]", "_", tool)[:40]
        base = f"mcp__{safe_source}__{safe_tool}"[:60]
        name = base
        suffix = 2
        while name in index:
            name = f"{base[:56]}_{suffix}"
            suffix += 1
        return name

    @staticmethod
    def _mcp_schema(schema: Any) -> dict[str, Any]:
        if not isinstance(schema, dict):
            return {"type": "object", "properties": {}}
        # Pass the server's JSON Schema through unchanged: dropping keywords
        # (``$ref``/``$defs``, pattern, minimum, maxLength, format, const, …)
        # silently degrades what the model is told the tool accepts.
        cleaned = dict(schema)
        cleaned.setdefault("type", "object")
        if cleaned.get("type") == "object":
            cleaned.setdefault("properties", {})
        return cleaned

    def _validate_mcp_arguments(
        self, name: str, entry: dict[str, Any], arguments: Any
    ) -> dict[str, Any]:
        if arguments is None:
            arguments = {}
        if isinstance(arguments, str):
            text = arguments.strip()
            if not text:
                arguments = {}
            else:
                try:
                    arguments = json.loads(text)
                except json.JSONDecodeError as exc:
                    raise ToolValidationError(
                        f"Arguments for {name} are not valid JSON: {exc.msg}."
                    ) from exc
        if not isinstance(arguments, dict):
            raise ToolValidationError(f"Arguments for {name} must be an object.")
        schema = self._mcp_schema(entry.get("schema"))
        for key in schema.get("required") or []:
            if key not in arguments:
                raise ToolValidationError(
                    f"Missing required argument {key!r} for {name}."
                )
        try:
            size = len(json.dumps(arguments, ensure_ascii=False))
        except (TypeError, ValueError) as exc:
            raise ToolValidationError(f"Arguments for {name} are not serializable: {exc}") from exc
        if size > MAX_TEXT_ARGUMENT:
            raise ToolValidationError(
                f"Arguments for {name} are too large ({size} characters; "
                f"limit {MAX_TEXT_ARGUMENT})."
            )
        return arguments

    def _call_mcp(self, entry: dict[str, Any], parsed: ParsedToolCall) -> ToolResult:
        text = entry["source"].call_tool(
            entry["raw"], parsed.arguments, entry["options"]
        )
        text = "" if text is None else str(text)
        if self.output_limit > 0 and len(text) > self.output_limit:
            text = text[: self.output_limit] + (
                f"\n… [truncated at {self.output_limit} characters]"
            )
        return ToolResult(
            True,
            text,
            bytes=len(text.encode("utf-8", "replace")),
            metadata={"mcp": entry["source_id"], "tool": entry["raw"]},
        )

    def tools(self) -> list[dict[str, Any]]:
        return self.specs()

    def is_mutating(self, name: str) -> bool:
        try:
            canonical = normalize_tool_name(name)
        except ToolValidationError:
            return False
        return canonical in MUTATING_TOOLS

    def validate(self, call: ToolCall | ParsedToolCall | dict[str, Any]) -> ParsedToolCall:
        if isinstance(call, ParsedToolCall):
            parsed = call
        else:
            if isinstance(call, dict):
                call = ToolCall.from_message(call)
            if not isinstance(call, ToolCall):
                raise ToolValidationError("Invalid tool call object.")
            entry = self._mcp_tools().get(call.name)
            if entry is not None:
                parsed = ParsedToolCall(
                    id=call.id,
                    name=call.name,
                    arguments=self._validate_mcp_arguments(
                        call.name, entry, call.arguments
                    ),
                    raw_arguments=call.arguments,
                    mutating_hint=not entry["read_only"],
                )
            else:
                parsed = validate_tool_call(call)
        if self.read_only and parsed.name in READ_ONLY_DENIED:
            raise ToolValidationError(
                f"{parsed.name} is not available in read-only mode."
            )
        entry = self._mcp_tools().get(parsed.name)
        if self.read_only and entry is not None and not entry["read_only"]:
            raise ToolValidationError(
                f"{parsed.name} is not available in read-only mode."
            )
        return parsed

    def execute(
        self,
        call: ToolCall | ParsedToolCall | dict[str, Any] | str,
        arguments: dict[str, Any] | None = None,
    ) -> ToolResult:
        if isinstance(call, str):
            call = ToolCall(
                id="call_0",
                name=call,
                arguments=json.dumps(arguments or {}, ensure_ascii=False),
            )
        elif isinstance(call, dict):
            call = ToolCall.from_message(call)
        if not isinstance(call, ParsedToolCall):
            try:
                parsed = self.validate(call)
            except ToolCallError as exc:
                return ToolResult(False, str(exc), metadata={"error": str(exc)})
        else:
            parsed = call
            if self.read_only and parsed.name in READ_ONLY_DENIED:
                text = f"{parsed.name} is not available in read-only mode."
                self._emit(
                    "tool_result",
                    f"← denied · {parsed.name} · read-only pass",
                    stream="tool",
                    name=parsed.name,
                )
                return ToolResult(False, text, metadata={"error": text})
            mcp_entry = self._mcp_tools().get(parsed.name)
            if self.read_only and mcp_entry is not None and not mcp_entry["read_only"]:
                text = f"{parsed.name} is not available in read-only mode."
                self._emit(
                    "tool_result",
                    f"← denied · {parsed.name} · read-only pass",
                    stream="tool",
                    name=parsed.name,
                )
                return ToolResult(False, text, metadata={"error": text})

        if self._stopped():
            self._emit(
                "tool_result",
                f"← cancelled · {parsed.name}",
                stream="tool",
                name=parsed.name,
            )
            return ToolResult(
                False,
                "Stopped by user",
                metadata={"cancelled": True},
            )

        handler = {
            "read_file": self._read_file,
            "list_dir": self._list_dir,
            "search_files": self._search_files,
            "write_file": self._write_file,
            "edit_file": self._edit_file,
            "run_command": self._run_command,
            "spawn_task": self._spawn_task,
            "task_status": self._task_status,
            "task_output": self._task_output,
            "wait_task": self._wait_task,
            "cancel_task": self._cancel_task,
        }.get(parsed.name)
        mcp_entry = self._mcp_tools().get(parsed.name)
        if handler is None and mcp_entry is None:  # pragma: no cover - validate() prevents this
            return ToolResult(False, f"Unknown tool: {parsed.name}")
        show = self.detail != "quiet" or parsed.mutating
        if show:
            self._emit(
                "tool_start",
                f"→ {parsed.name} · {self._call_summary(parsed)}",
                name=parsed.name,
            )
        started = time.monotonic()
        try:
            if mcp_entry is not None:
                result = self._call_mcp(mcp_entry, parsed)
            else:
                result = handler(**parsed.arguments)
        except ToolCallError as exc:
            result = ToolResult(False, str(exc), metadata={"error": str(exc)})
        except sandbox.AccessError as exc:
            result = ToolResult(False, str(exc), metadata={"error": str(exc)})
        except OSError as exc:
            result = ToolResult(
                False,
                f"{parsed.name} failed: {exc}",
                metadata={"error": str(exc)},
            )
        except Exception as exc:  # noqa: BLE001 - a tool must never kill the loop
            result = ToolResult(
                False,
                f"{parsed.name} failed: {exc}",
                metadata={"error": str(exc)},
            )
        elapsed_ms = int((time.monotonic() - started) * 1000)
        if show:
            self._emit(
                "tool_result",
                f"← {self._result_summary(parsed, result, elapsed_ms)}",
                stream="tool" if result.ok else "error",
                name=parsed.name,
            )
        return result

    # Convenience aliases for callers that think in tool names.
    def run_tool(
        self, name: str, arguments: dict[str, Any] | None = None
    ) -> ToolResult:
        return self.execute(name, arguments)

    def call_tool(
        self, name: str, arguments: dict[str, Any] | None = None
    ) -> ToolResult:
        return self.execute(name, arguments)

    # -- path handling ----------------------------------------------------
    def _stopped(self) -> bool:
        return bool(self.stop_event is not None and self.stop_event.is_set())

    def _emit(
        self,
        kind: str,
        text: str,
        stream: str = "system",
        **fields: Any,
    ) -> None:
        """Report a structured tool line to the runner or the plain log."""
        event: dict[str, Any] = {"kind": kind, "text": text, "stream": stream}
        event.update(fields)
        if self.on_tool_event is not None:
            self.on_tool_event(event)
        else:
            self._log(text, stream)

    def report(self, kind: str, text: str, stream: str = "tool", **fields: Any) -> None:
        """Emit a loop-level tool line (denied, invalid, …)."""
        self._emit(kind, text, stream, **fields)

    def _call_summary(self, parsed: ParsedToolCall) -> str:
        args = parsed.arguments
        mcp_entry = self._mcp_tools().get(parsed.name)
        if mcp_entry is not None:
            try:
                detail = json.dumps(args, ensure_ascii=False)
            except (TypeError, ValueError):
                detail = str(args)
            return _short(
                f"{mcp_entry['source_id']} · {mcp_entry['raw']} · {detail}", 160
            )
        if parsed.name == "run_command":
            return _short(str(args.get("command") or ""), 160)
        if parsed.name == "read_file":
            path = str(args.get("path") or "")
            start, end = args.get("start_line"), args.get("end_line")
            if start is not None or end is not None:
                return f"{path}:{start if start is not None else 1}-{end if end is not None else '…'}"
            return path
        if parsed.name == "search_files":
            query = json.dumps(str(args.get("query") or ""), ensure_ascii=False)
            glob = str(args.get("glob") or "")
            return f"{query} · {glob}" if glob else query
        if parsed.name == "list_dir":
            return str(args.get("path") or ".")
        if parsed.name == "spawn_task":
            return _short(str(args.get("command") or ""), 160)
        if parsed.name in {"task_status", "task_output", "wait_task", "cancel_task"}:
            return str(args.get("task_id") or "")
        return str(args.get("path") or "")

    @classmethod
    def _result_summary(
        cls, parsed: ParsedToolCall, result: ToolResult, elapsed_ms: int
    ) -> str:
        meta = result.metadata or {}
        if result.cancelled:
            return "cancelled"
        if not result.ok:
            detail = str(meta.get("error") or _first_line(result.text) or "failed")
            return f"error · {_short(detail, 140)}"
        parts: list[str] = []
        verb = cls._RESULT_VERBS.get(parsed.name)
        if verb is None and parsed.name.startswith("mcp__"):
            verb = "called"
        if verb:
            parts.append(verb)
        if meta.get("exit_code") is not None:
            parts.append(f"exit {meta['exit_code']}")
        if meta.get("lines") is not None:
            parts.append(f"{meta['lines']} lines")
        if meta.get("entries") is not None:
            parts.append(f"{meta['entries']} entries")
        if meta.get("matches") is not None:
            parts.append(f"{meta['matches']} matches")
        if meta.get("scanned"):
            parts.append(f"{meta['scanned']} files scanned")
        byte_count = meta.get("bytes", result.bytes)
        if byte_count is not None:
            parts.append(_format_bytes(int(byte_count)))
        if meta.get("truncated"):
            parts.append("truncated")
        parts.append(_format_duration(elapsed_ms))
        return " · ".join(part for part in parts if part)

    def _raw_path(self, raw: Any) -> Path:
        if not isinstance(raw, str):
            raise ToolCallError("Path must be a string.")
        text = raw.strip()
        if not text:
            raise ToolCallError("Path must not be empty.")
        if "\x00" in text:
            raise ToolCallError("Path contains a NUL byte.")
        if len(text) > MAX_PATH_LENGTH:
            raise ToolCallError(
                f"Path is too long ({len(text)} characters; limit {MAX_PATH_LENGTH})."
            )
        path = Path(text).expanduser()
        if ".." in path.parts:
            raise ToolCallError("Path must not contain '..'.")
        return path

    def _confine_read(self, raw: Any) -> Path:
        path = self._raw_path(raw)
        if path.is_symlink():
            raise ToolCallError(f"Refusing to follow symlink: {raw}")
        if path.is_absolute():
            candidates = [path]
        else:
            candidates = [self.workdir / path]
            if self.handoff_dir is not None:
                handoff_candidate = self.handoff_dir / path
                if handoff_candidate.exists() or handoff_candidate.is_symlink():
                    candidates.append(handoff_candidate)
        roots = [self.workdir]
        if self.handoff_dir is not None:
            roots.append(self.handoff_dir)
        last_error: Exception | None = None
        first_confined: Path | None = None
        for candidate in candidates:
            try:
                confined = self._confine(candidate, roots, label="Path")
            except sandbox.AccessError as exc:
                last_error = exc
                continue
            if first_confined is None:
                first_confined = confined
            if candidate.exists() or candidate.is_symlink():
                return confined
        if first_confined is not None:
            return first_confined
        if last_error is not None:
            raise last_error
        raise sandbox.AccessError("Path is outside the allowed folder.")

    def _confine_write(self, raw: Any) -> Path:
        path = self._raw_path(raw)
        target = path if path.is_absolute() else self.workdir / path
        if target.is_symlink():
            raise ToolCallError(f"Refusing to follow symlink: {raw}")
        resolved = sandbox.ensure_inside(target, self.workdir, label="Path")
        if self.handoff_dir is not None and sandbox.is_inside(
            resolved, self.handoff_dir
        ):
            raise ToolCallError("The handoff directory is read-only.")
        return resolved

    @staticmethod
    def _confine(path: Path, roots: Iterable[Path], *, label: str) -> Path:
        for root in roots:
            try:
                if sandbox.is_inside(path, root):
                    return sandbox.ensure_inside(path, root, label=label)
            except (OSError, ValueError):
                continue
        raise sandbox.AccessError(f"{label} is outside the allowed folder.")

    # -- file tools -------------------------------------------------------
    def _read_file(
        self,
        path: str,
        start_line: int | None = None,
        end_line: int | None = None,
    ) -> ToolResult:
        target = self._confine_read(path)
        if not target.exists():
            raise ToolCallError(f"No such file: {path}")
        if not target.is_file():
            raise ToolCallError(f"Not a regular file: {path}")
        try:
            size = target.stat().st_size
        except OSError as exc:
            raise ToolCallError(f"Could not stat {path}: {exc}") from exc
        with target.open("rb") as stream:
            raw = stream.read(MAX_READ_BYTES + 1)
        truncated = len(raw) > MAX_READ_BYTES
        text = raw[:MAX_READ_BYTES].decode("utf-8", "replace")
        lines = text.splitlines()

        if start_line is not None or end_line is not None:
            start = _coerce_line(start_line, 1, "start_line")
            end = _coerce_line(end_line, len(lines) or 1, "end_line")
            if start < 1:
                raise ToolCallError("start_line must be at least 1.")
            if end < start:
                raise ToolCallError("end_line must be >= start_line.")
            lines = lines[start - 1 : end]

        result = "\n".join(lines)
        if truncated:
            result += f"\n… [truncated at {MAX_READ_BYTES} bytes]"
        return ToolResult(
            True,
            result,
            bytes=size,
            metadata={
                "path": str(target),
                "lines": len(lines),
                "truncated": truncated,
            },
        )

    def _list_dir(self, path: str) -> ToolResult:
        target = self._confine_read(path or ".")
        if not target.exists():
            raise ToolCallError(f"No such directory: {path}")
        if not target.is_dir():
            raise ToolCallError(f"Not a directory: {path}")
        entries: list[tuple[str, int, str]] = []
        truncated = False
        with os.scandir(target) as iterator:
            for entry in iterator:
                if len(entries) >= MAX_LIST_ENTRIES:
                    truncated = True
                    break
                try:
                    stat = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if entry.is_symlink():
                    kind = "l"
                elif entry.is_dir(follow_symlinks=False):
                    kind = "d"
                elif entry.is_file(follow_symlinks=False):
                    kind = "f"
                else:
                    kind = "?"
                entries.append((entry.name, int(stat.st_size), kind))
        entries.sort(key=lambda item: (item[2] != "d", item[0].lower()))
        lines = [f"{kind} {size:>9} {name}" for name, size, kind in entries]
        text = "\n".join(lines)
        if truncated:
            text += f"\n… [truncated at {MAX_LIST_ENTRIES} entries]"
        return ToolResult(
            True,
            text,
            bytes=sum(size for _name, size, _kind in entries),
            metadata={
                "path": str(target),
                "entries": len(entries),
                "truncated": truncated,
            },
        )

    def _search_files(self, query: str, glob: str | None = None) -> ToolResult:
        if not query:
            raise ToolCallError("Search query must not be empty.")
        needle = query.lower()
        matches: list[str] = []
        scanned = 0
        truncated = False
        root = self.workdir
        for directory, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = sorted(
                name
                for name in dirnames
                if name not in SKIP_DIRS
                and not (Path(directory) / name).is_symlink()
            )
            for filename in sorted(filenames):
                if scanned >= MAX_SEARCH_FILES:
                    truncated = True
                    break
                candidate = Path(directory) / filename
                if candidate.is_symlink():
                    continue
                try:
                    relative = candidate.relative_to(root)
                except ValueError:
                    continue
                if glob and not _glob_matches(relative, glob):
                    continue
                try:
                    if candidate.stat().st_size > MAX_SEARCH_FILE_BYTES:
                        continue
                    text = candidate.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                scanned += 1
                for number, line in enumerate(text.splitlines(), 1):
                    if needle in line.lower():
                        matches.append(
                            f"{relative.as_posix()}:{number}: {line.strip()[:300]}"
                        )
                        if len(matches) >= MAX_SEARCH_MATCHES:
                            truncated = True
                            break
                if len(matches) >= MAX_SEARCH_MATCHES:
                    break
            if truncated or len(matches) >= MAX_SEARCH_MATCHES:
                break
        if not matches:
            return ToolResult(
                True,
                f"No matches for {query!r}.",
                metadata={"matches": 0, "scanned": scanned},
            )
        text = "\n".join(matches)
        if truncated:
            text += f"\n… [truncated at {MAX_SEARCH_MATCHES} matches]"
        return ToolResult(
            True,
            text,
            metadata={
                "matches": len(matches),
                "scanned": scanned,
                "truncated": truncated,
            },
        )

    def _write_file(self, path: str, content: str) -> ToolResult:
        if self.read_only:
            raise ToolCallError("write_file is not available in read-only mode.")
        target = self._confine_write(path)
        if target.exists() and target.is_dir():
            raise ToolCallError(f"Not a file: {path}")
        data = content.encode("utf-8")
        if len(data) > MAX_WRITE_BYTES:
            raise ToolCallError(
                f"Content is too large ({len(data)} bytes; limit {MAX_WRITE_BYTES})."
            )
        existed = target.exists()
        self._atomic_write(target, content)
        relative = _relative_label(target, self.workdir)
        return ToolResult(
            True,
            f"Wrote {len(data)} bytes to {relative}.",
            bytes=len(data),
            metadata={
                "path": str(target),
                "created": not existed,
                "bytes": len(data),
            },
        )

    def _edit_file(self, path: str, old_text: str, new_text: str) -> ToolResult:
        if self.read_only:
            raise ToolCallError("edit_file is not available in read-only mode.")
        if not old_text:
            raise ToolCallError("old_text must not be empty.")
        target = self._confine_write(path)
        if not target.exists():
            raise ToolCallError(f"No such file: {path}")
        if not target.is_file():
            raise ToolCallError(f"Not a regular file: {path}")
        raw = target.read_bytes()
        if len(raw) > MAX_WRITE_BYTES:
            raise ToolCallError(
                f"File is too large to edit ({len(raw)} bytes; limit {MAX_WRITE_BYTES})."
            )
        text = raw.decode("utf-8", "replace")
        count = text.count(old_text)
        if count == 0:
            raise ToolCallError(f"old_text was not found in {path}.")
        if count > 1:
            raise ToolCallError(
                f"old_text appears {count} times in {path}; make it unique."
            )
        updated = text.replace(old_text, new_text, 1)
        data = updated.encode("utf-8")
        if len(data) > MAX_WRITE_BYTES:
            raise ToolCallError(
                f"Edited file would be too large ({len(data)} bytes; "
                f"limit {MAX_WRITE_BYTES})."
            )
        self._atomic_write(target, updated)
        relative = _relative_label(target, self.workdir)
        diff = _unified_diff(text, updated, relative)
        if self.detail != "quiet":
            for line in diff.splitlines():
                self._emit(
                    "tool_diff",
                    line,
                    name="edit_file",
                    path=relative,
                )
        return ToolResult(
            True,
            f"Edited {relative} ({len(old_text)} → {len(new_text)} chars).",
            bytes=len(data),
            metadata={
                "path": str(target),
                "bytes": len(data),
                "diff": diff,
            },
        )

    def _atomic_write(self, target: Path, text: str) -> None:
        parent = target.parent
        try:
            parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ToolCallError(f"Could not create parent directory: {exc}") from exc
        # A symlinked parent could have appeared after the initial confinement.
        if not sandbox.is_inside(parent, self.workdir):
            raise ToolCallError("Parent directory resolves outside the working directory.")
        handle, temporary = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".tmp", dir=str(parent)
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            try:
                if os.path.exists(temporary):
                    os.unlink(temporary)
            except OSError:
                pass

    # -- background task tools --------------------------------------------
    def _require_supervisor(self) -> Any:
        if self.task_supervisor is None:
            raise ToolCallError(
                "Background tasks are not available for this engine."
            )
        return self.task_supervisor

    def _spawn_task(
        self,
        command: str,
        title: str = "",
        detached: bool = False,
    ) -> ToolResult:
        if not command or not command.strip():
            raise ToolCallError("Command must not be empty.")
        if len(command) > MAX_COMMAND_LENGTH:
            raise ToolCallError("Command is too long.")
        supervisor = self._require_supervisor()
        options = dict(self.options)
        options["sandbox_runs"] = self.sandbox_enabled
        try:
            task = supervisor.spawn_background_task(
                self.item,
                command,
                title=str(title or ""),
                detached=bool(detached),
                options=options,
                workdir=self.workdir,
                file_path=self.file_path,
                engine=str(self.options.get("engine") or "local"),
                read_only=self.read_only,
            )
        except ToolCallError:
            raise
        except Exception as exc:  # noqa: BLE001 - surface a tool error, not a crash
            raise ToolCallError(str(exc) or exc.__class__.__name__) from exc
        label = str(task.get("title") or task.get("id"))
        text = (
            f"Started {task['id']} · {label}\n"
            "Use task_status, task_output, wait_task, or cancel_task with this id."
        )
        return ToolResult(
            True,
            text,
            metadata={"task_id": task["id"], "status": task.get("status")},
        )

    def _task_status(self, task_id: str) -> ToolResult:
        supervisor = self._require_supervisor()
        task = supervisor.get_background_task(str(task_id))
        text = (
            f"{task['id']} · {task['status']} · {task.get('title') or ''}"
            f"{' · detached' if task.get('detached') else ''}"
        )
        if task.get("exit_code") is not None:
            text += f"\nexit code: {task['exit_code']}"
        if task.get("note"):
            text += f"\n{task['note']}"
        return ToolResult(
            task.get("status") != "failed",
            text,
            metadata={"task_id": task["id"], "status": task.get("status")},
        )

    def _task_output(
        self, task_id: str, offset: int = 0, limit: int = 20_000
    ) -> ToolResult:
        supervisor = self._require_supervisor()
        result = supervisor.background_task_output(
            str(task_id),
            offset=max(0, int(offset or 0)),
            limit=max(1, min(int(limit or 20_000), self.output_limit)),
        )
        text = _cap_text(result.get("text") or "", self.output_limit)
        if not text:
            text = "(no output yet)"
        if result.get("truncated"):
            text += f"\n… {result.get('size', 0)} bytes total"
        return ToolResult(
            True,
            text,
            metadata={
                "task_id": task_id,
                "offset": result.get("offset", 0),
                "next_offset": result.get("next_offset", 0),
                "truncated": result.get("truncated", False),
            },
        )

    def _wait_task(self, task_id: str, timeout: int | None = None) -> ToolResult:
        supervisor = self._require_supervisor()
        requested = 60 if timeout is None else int(timeout)
        if requested <= 0:
            raise ToolCallError("timeout must be a positive number of seconds.")
        if self.deadline is not None:
            remaining = int(max(0, self.deadline - time.monotonic()))
            if remaining <= 0:
                return ToolResult(
                    False,
                    "Timed out",
                    metadata={"timed_out": True, "timeout": 0},
                )
            requested = min(requested, remaining)
        task = supervisor.wait_background_task(str(task_id), timeout=requested)
        status = str(task.get("status") or "")
        text = (
            f"{task['id']} · {status}"
            + (f" · exit {task['exit_code']}" if task.get("exit_code") is not None else "")
        )
        return ToolResult(
            status == "success",
            text,
            metadata={"task_id": task.get("id"), "status": status},
        )

    def _cancel_task(self, task_id: str) -> ToolResult:
        supervisor = self._require_supervisor()
        task = supervisor.stop_background_task(str(task_id))
        return ToolResult(
            True,
            f"{task.get('id')} · {task.get('status')}",
            metadata={"task_id": task.get("id"), "status": task.get("status")},
        )

    # -- command tool -----------------------------------------------------
    def _run_command(self, command: str, timeout: int | None = None) -> ToolResult:
        if not command or not command.strip():
            raise ToolCallError("Command must not be empty.")
        if "\x00" in command:
            raise ToolCallError("Command contains a NUL byte.")
        if self._stopped():
            return ToolResult(
                False,
                "Stopped by user",
                metadata={"cancelled": True},
            )
        requested = self.command_timeout if timeout is None else int(timeout)
        if requested <= 0:
            raise ToolCallError("timeout must be a positive number of seconds.")
        if self.deadline is not None:
            remaining = int(max(0, self.deadline - time.monotonic()))
            if remaining <= 0:
                return ToolResult(
                    False,
                    "Timed out",
                    metadata={"timed_out": True, "timeout": 0},
                )
            requested = min(requested, remaining)

        capture: list[str] = []
        started = time.monotonic()
        try:
            outcome = self._call_process_runner(
                command=command,
                timeout=requested,
                capture=capture,
            )
        except Exception as exc:  # noqa: BLE001 - report, never crash the loop
            elapsed = int((time.monotonic() - started) * 1000)
            return ToolResult(
                False,
                f"Could not run command: {exc}",
                duration_ms=elapsed,
                metadata={"error": str(exc), "command": command},
            )
        elapsed = int((time.monotonic() - started) * 1000)

        status = "failed"
        exit_code: int | None = None
        note: str | None = None
        if isinstance(outcome, tuple):
            if len(outcome) >= 1:
                status = str(outcome[0])
            if len(outcome) >= 2:
                exit_code = outcome[1]
            if len(outcome) >= 3:
                note = outcome[2]
        elif isinstance(outcome, dict):
            status = str(outcome.get("status", status))
            exit_code = outcome.get("exit_code")
            note = outcome.get("note")

        output = "\n".join(line for line in capture if line is not None)
        full_bytes = len(output.encode("utf-8"))
        output = _cap_text(output, self.output_limit)
        cancelled = status == "cancelled" or self._stopped()
        if cancelled:
            text = note or "Stopped by user"
            return ToolResult(
                False,
                text,
                exit_code=exit_code,
                duration_ms=elapsed,
                bytes=full_bytes,
                metadata={
                    "cancelled": True,
                    "command": command,
                    "status": "cancelled",
                },
            )

        ok = status == "success"
        if ok:
            text = output or "(no output)"
        else:
            text = _join_note_and_output(note, output, exit_code)
        return ToolResult(
            ok,
            text,
            exit_code=exit_code,
            duration_ms=elapsed,
            bytes=full_bytes,
            metadata={
                "command": command,
                "status": status,
                "timeout": requested,
                "exit_code": exit_code,
                "duration_ms": elapsed,
                "truncated": len(text) < full_bytes,
            },
        )

    def _call_process_runner(
        self,
        *,
        command: str,
        timeout: int,
        capture: list[str],
    ) -> Any:
        kwargs: dict[str, Any] = {
            "item": self.item,
            "command": command,
            "workdir": self.workdir,
            "timeout": timeout,
            "file_path": self.file_path,
            "engine": "local",
            "options": self.options,
            "capture": capture,
            "read_only": self.read_only,
        }
        if self._process_runner is None:
            return self._default_process_runner(**kwargs)
        return _call_with_supported_kwargs(self._process_runner, kwargs)

    def _default_process_runner(
        self,
        *,
        item: dict[str, Any],
        command: str,
        workdir: Path,
        timeout: int,
        file_path: Path,
        engine: str,
        options: dict[str, Any],
        capture: list[str] | None,
        read_only: bool,
    ) -> tuple[str, int | None, str | None]:
        env = {
            **os.environ,
            "HANDOFF_FILE": str(file_path),
            "HANDOFF_FILENAME": str(item.get("filename", "")),
            "HANDOFF_DIR": str(file_path.parent),
            "HANDOFF_RUN_ID": str(options.get("run_id", "")),
            "HANDOFF_ITEM_ID": str(item.get("id", "")),
            "PYTHONUNBUFFERED": "1",
        }
        shell = "/bin/bash" if Path("/bin/bash").exists() else (
            shutil.which("sh") or "/bin/sh"
        )
        wrapped: list[str] | None = None
        if self.sandbox_enabled:
            protected: list[Path] = [file_path.parent]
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
            except Exception:  # noqa: BLE001 - fall back to an unwrapped run
                wrapped = None
            if wrapped is None and sandbox.bwrap_available():
                self._log(
                    "Tool sandbox unavailable for this command; running unconfined.",
                    "error",
                )
        if wrapped is not None:
            launch: Any = wrapped
            launch_options: dict[str, Any] = {"shell": False}
        else:
            launch = command
            launch_options = {"shell": True, "executable": shell}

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
            return "failed", None, f"Could not launch command: {exc}"

        lines: queue.Queue[str | None] = queue.Queue()

        def pump() -> None:
            try:
                assert proc.stdout is not None
                for line in proc.stdout:
                    lines.put(line.rstrip("\r\n"))
            finally:
                try:
                    proc.stdout.close()  # type: ignore[union-attr]
                except Exception:  # noqa: BLE001
                    pass
                lines.put(None)

        reader = threading.Thread(target=pump, daemon=True)
        reader.start()
        deadline = time.monotonic() + timeout
        timed_out = False
        stopped = False
        while True:
            if self._stopped():
                stopped = True
                _terminate_process(proc)
                break
            if time.monotonic() > deadline:
                timed_out = True
                _terminate_process(proc)
                break
            try:
                line = lines.get(timeout=0.1)
            except queue.Empty:
                if proc.poll() is not None and not reader.is_alive():
                    break
                continue
            if line is None:
                break
            if capture is not None:
                capture.append(line)
        while True:
            try:
                line = lines.get_nowait()
            except queue.Empty:
                break
            if line is not None and capture is not None:
                capture.append(line)
        try:
            reader.join(timeout=1)
        except RuntimeError:
            pass
        try:
            exit_code = proc.wait(timeout=3)
        except Exception:  # noqa: BLE001
            _terminate_process(proc)
            exit_code = proc.poll()
        if stopped:
            return "cancelled", exit_code, "Stopped by user"
        if timed_out:
            return "failed", exit_code, f"Timed out after {timeout}s"
        if exit_code == 0:
            return "success", 0, None
        return "failed", exit_code, f"Exited with code {exit_code}"


def _call_with_supported_kwargs(function: Callable[..., Any], kwargs: dict[str, Any]) -> Any:
    """Call *function* with the subset of keyword arguments it accepts."""
    import inspect

    try:
        signature = inspect.signature(function)
    except (TypeError, ValueError):
        return function(**kwargs)
    parameters = signature.parameters
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
        return function(**kwargs)
    filtered = {key: value for key, value in kwargs.items() if key in parameters}
    return function(**filtered)


def _coerce_line(value: Any, default: int, label: str) -> int:
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ToolCallError(f"{label} must be an integer.") from exc


def _glob_matches(relative: Path, pattern: str) -> bool:
    text = relative.as_posix()
    if fnmatch.fnmatch(text, pattern):
        return True
    if "/" not in pattern and fnmatch.fnmatch(relative.name, pattern):
        return True
    try:
        return relative.match(pattern)
    except (ValueError, TypeError):
        return False


def _relative_label(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def _cap_text(text: str, limit: int) -> str:
    if limit <= 0 or len(text) <= limit:
        return text
    return text[:limit] + f"\n… [truncated at {limit} characters]"


def _join_note_and_output(
    note: str | None, output: str, exit_code: int | None
) -> str:
    parts: list[str] = []
    if note:
        parts.append(note)
    elif exit_code is not None:
        parts.append(f"Exited with code {exit_code}")
    if output:
        parts.append(output)
    return "\n".join(parts) if parts else "Command failed."


def _short(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _first_line(text: str) -> str:
    return str(text or "").strip().splitlines()[0] if str(text or "").strip() else ""


def _format_duration(ms: int) -> str:
    return f"{ms} ms" if ms < 1000 else f"{ms / 1000:.1f} s"


def _format_bytes(value: int) -> str:
    amount = float(value)
    for unit in ("B", "KB", "MB", "GB"):
        if amount < 1024 or unit == "GB":
            if unit == "B":
                return f"{amount:.0f} {unit}"
            return f"{amount:.1f} {unit}"
        amount /= 1024
    return f"{amount:.1f} GB"


def _unified_diff(before: str, after: str, label: str) -> str:
    import difflib

    diff = list(
        difflib.unified_diff(
            before.splitlines(),
            after.splitlines(),
            fromfile=f"a/{label}",
            tofile=f"b/{label}",
            lineterm="",
        )
    )
    if len(diff) > 400:
        diff = diff[:400] + ["… [diff truncated]"]
    return "\n".join(diff)
