"""Minimal MCP (Model Context Protocol) client and tool-source bridge.

The agent loop can only reach side effects through :class:`~handoff_runner.agent.tools.ToolExecutor`.
This module lets a plugin contribute extra tools to that executor by speaking
JSON-RPC 2.0 to an MCP server, over a stdio child process or streamable HTTP.

Everything here is bounded on purpose: request timeouts, capped message sizes,
process-group cleanup, and a scrubbed environment for stdio servers (the same
policy helper subprocesses get).
"""
from __future__ import annotations

import json
import os
import queue
import re
import shlex
import signal
import subprocess
import threading
import time
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlparse

from handoff_runner.envpolicy import allowlisted_environ
from handoff_runner.plugin_api import BaseToolSource

MCP_PROTOCOL_VERSION = "2025-06-18"
MAX_LINE_BYTES = 4 * 1024 * 1024
MAX_RESULT_CHARS = 60_000
DEFAULT_TIMEOUT = 30.0
MAX_TIMEOUT = 600.0

# ``readOnlyHint`` is the server's own claim about a tool, so the executor
# only treats a tool as side-effect-free when the operator has explicitly
# trusted the server or named the tool.
TRUST_CONFIG_FIELDS = [
    {
        "key": "trust_readonly_hints",
        "label": "Trust read-only annotations (skip approval)",
        "type": "switch",
        "default": "0",
    },
    {
        "key": "trusted_readonly_tools",
        "label": "Trusted read-only tools (raw or mcp__ names; * = all)",
        "type": "text",
        "optional": True,
    },
]


class McpError(RuntimeError):
    """An MCP server could not be reached, started, or answered."""


class _HttpStatusError(McpError):
    """An HTTP transport request returned a non-success status."""

    def __init__(self, code: int, detail: str) -> None:
        self.code = code
        super().__init__(f"MCP endpoint returned HTTP {code}: {detail}")


def _timeout(options: dict[str, Any]) -> float:
    try:
        value = float(options.get("timeout") or DEFAULT_TIMEOUT)
    except (TypeError, ValueError):
        value = DEFAULT_TIMEOUT
    return max(1.0, min(MAX_TIMEOUT, value))


def _split_args(raw: Any) -> list[str]:
    text = str(raw or "").strip()
    if not text:
        return []
    try:
        return shlex.split(text)
    except ValueError as exc:
        raise McpError(f"Could not parse the MCP server arguments: {exc}") from exc


def _parse_env(raw: Any) -> dict[str, str]:
    env: dict[str, str] = {}
    for line in str(raw or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            env[key] = value.strip()
    return env


_HEADER_NAME = re.compile(r"[A-Za-z0-9!#$%&'*+.^_`|~-]+")


def _parse_headers(raw: Any) -> dict[str, str]:
    headers: dict[str, str] = {}
    for line in str(raw or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if _HEADER_NAME.fullmatch(key):
            headers[key] = value.strip()
    return headers


_CREDENTIAL_HEADER = re.compile(
    r"(authorization|proxy-authorization|token|api[-_]?key|secret)", re.IGNORECASE
)


def _is_loopback_host(host: str) -> bool:
    return host in {"localhost", "::1"} or host.startswith("127.")


def _header_carries_credentials(name: str) -> bool:
    return bool(_CREDENTIAL_HEADER.search(name))


def _content_text(result: dict[str, Any]) -> str:
    """Flatten an MCP ``tools/call`` result into plain text."""
    parts: list[str] = []
    for block in result.get("content") or []:
        if not isinstance(block, dict):
            continue
        kind = str(block.get("type") or "")
        if kind == "text":
            parts.append(str(block.get("text") or ""))
        elif kind == "resource":
            resource = block.get("resource") or {}
            text = resource.get("text")
            if text is not None:
                parts.append(str(text))
            else:
                parts.append(f"[resource: {resource.get('uri') or 'embedded'}]")
        elif kind == "image":
            parts.append(f"[image: {block.get('mimeType') or 'unknown'}]")
        elif kind == "audio":
            parts.append(f"[audio: {block.get('mimeType') or 'unknown'}]")
        else:
            parts.append(f"[{kind or 'unknown'} content]")
    text = "\n".join(part for part in parts if part)
    if result.get("isError"):
        return "MCP tool error: " + (text or "the server reported an error")
    return text or "(no content)"


def _rpc_error(message: dict[str, Any]) -> McpError:
    error = message.get("error") or {}
    if isinstance(error, dict):
        detail = f"{error.get('code')}: {error.get('message')}"
        data = error.get("data")
        if data:
            detail += f" ({str(data)[:300]})"
    else:
        detail = str(error)
    return McpError(f"MCP server error: {detail}")


class _StdioClient:
    """Newline-delimited JSON-RPC over a child process's stdin/stdout."""

    def __init__(self, command: str, args: list[str], env: dict[str, str]) -> None:
        self.command = command
        self.args = args
        self.env = env
        self._proc: subprocess.Popen | None = None
        self._lines: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._reader: threading.Thread | None = None
        self._lock = threading.RLock()
        self._next_id = 0
        self._initialized = False

    # -- lifecycle -------------------------------------------------------
    def _spawn(self) -> None:
        env = allowlisted_environ()
        env.update(self.env)
        try:
            self._proc = subprocess.Popen(
                [self.command, *self.args],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                start_new_session=True,
                env=env,
            )
        except OSError as exc:
            raise McpError(f"Could not start MCP server {self.command!r}: {exc}") from exc
        lines = queue.Queue()
        self._lines = lines
        self._reader = threading.Thread(
            target=self._read_lines, args=(self._proc, lines), daemon=True, name="mcp-stdio"
        )
        self._reader.start()

    def _read_lines(self, proc: subprocess.Popen, lines: queue.Queue) -> None:
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                line = line.strip()
                if not line or len(line) > MAX_LINE_BYTES:
                    continue
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message, dict):
                    lines.put(message)
        except Exception:  # noqa: BLE001 - the reader must never crash the app
            pass
        finally:
            lines.put(None)

    # -- protocol --------------------------------------------------------
    def request(self, method: str, params: dict[str, Any] | None = None, timeout: float = DEFAULT_TIMEOUT) -> dict[str, Any]:
        with self._lock:
            self._ensure_ready(timeout)
            return self._roundtrip(method, params, timeout)

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        with self._lock:
            self._ensure_ready(DEFAULT_TIMEOUT)
            payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
            if params is not None:
                payload["params"] = params
            self._write(payload)

    def _ensure_ready(self, timeout: float) -> None:
        if self._proc is not None and self._proc.poll() is not None:
            self._reset()
        if self._proc is None:
            self._spawn()
        if self._initialized:
            return
        self._roundtrip(
            "initialize",
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "handoff-runner", "version": "1.0"},
            },
            timeout,
        )
        self._write({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self._initialized = True

    def _write(self, payload: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise McpError("MCP server is not running.")
        try:
            proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        except OSError as exc:
            self._reset()
            raise McpError(f"MCP server stopped accepting input: {exc}") from exc

    def _answer_server_request(self, message: dict[str, Any]) -> None:
        """Answer a request the server sent to us (MCP is bidirectional).

        Servers may ask for roots during startup and wait for the answer
        before serving anything else, so an unanswered request would deadlock
        the next call. We advertise no capabilities, so roots is empty and
        anything else is declined politely.
        """
        request_id = message.get("id")
        method = str(message.get("method") or "")
        if request_id is None:
            return  # a notification: nothing to answer
        if method == "ping":
            self._write({"jsonrpc": "2.0", "id": request_id, "result": {}})
            return
        if method == "roots/list":
            self._write(
                {"jsonrpc": "2.0", "id": request_id, "result": {"roots": []}}
            )
            return
        self._write(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32601, "message": f"Method not supported: {method}"},
            }
        )

    def _roundtrip(self, method: str, params: dict[str, Any] | None, timeout: float) -> dict[str, Any]:
        self._next_id += 1
        request_id = self._next_id
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            payload["params"] = params
        self._write(payload)
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise McpError(f"MCP server timed out after {timeout:.0f}s on {method}.")
            try:
                message = self._lines.get(timeout=remaining)
            except queue.Empty:
                raise McpError(f"MCP server timed out after {timeout:.0f}s on {method}.") from None
            if message is None:
                self._reset()
                raise McpError("MCP server exited before answering.")
            if "method" in message:
                self._answer_server_request(message)
                continue
            if message.get("id") != request_id:
                continue  # notifications or unrelated responses
            if "error" in message:
                raise _rpc_error(message)
            result = message.get("result")
            return result if isinstance(result, dict) else {}

    def close(self) -> None:
        with self._lock:
            self._reset()

    def _reset(self) -> None:
        """Drop a dead server so the next call spawns and initializes a new one."""
        proc = self._proc
        reader = self._reader
        self._proc = None
        self._initialized = False
        self._reader = None
        # A fresh queue: the old reader must not poison the new session with
        # its end-of-stream marker.
        self._lines = queue.Queue()
        if proc is not None:
            self._stop_process(proc)
        if reader is not None and reader is not threading.current_thread():
            try:
                reader.join(timeout=2)
            except RuntimeError:
                pass

    @staticmethod
    def _stop_process(proc: subprocess.Popen) -> None:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.terminate()
            except Exception:  # noqa: BLE001
                pass
        try:
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
            try:
                proc.wait(timeout=3)
            except Exception:  # noqa: BLE001
                pass


class _HttpClient:
    """Streamable HTTP JSON-RPC transport (JSON or SSE responses)."""

    def __init__(self, url: str, headers: dict[str, str]) -> None:
        self.url = url
        self.headers = headers
        self._lock = threading.RLock()
        self._next_id = 0
        self._session_id = ""
        self._initialized = False
        self._protocol_version = MCP_PROTOCOL_VERSION

    def request(self, method: str, params: dict[str, Any] | None = None, timeout: float = DEFAULT_TIMEOUT) -> dict[str, Any]:
        with self._lock:
            self._ensure_ready(timeout)
            try:
                return self._roundtrip(method, params, timeout)
            except _HttpStatusError as exc:
                # A 404 with a session id means the server forgot the session.
                # Start a fresh one and retry the request once; a request that
                # was not answered by a live session was not executed.
                if exc.code != 404 or not self._session_id:
                    raise
                self._reset()
                self._ensure_ready(timeout)
                return self._roundtrip(method, params, timeout)

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        with self._lock:
            self._ensure_ready(DEFAULT_TIMEOUT)
            payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
            if params is not None:
                payload["params"] = params
            try:
                self._post(payload, DEFAULT_TIMEOUT, expect_id=None)
            except _HttpStatusError as exc:
                if exc.code == 404:
                    self._reset()
            except McpError:
                pass  # notifications are best-effort

    def _ensure_ready(self, timeout: float) -> None:
        if self._initialized:
            return
        result = self._roundtrip(
            "initialize",
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "handoff-runner", "version": "1.0"},
            },
            timeout,
        )
        self._protocol_version = str(
            result.get("protocolVersion") or MCP_PROTOCOL_VERSION
        )
        # The version header applies to every request after the initialize
        # response, including the initialized notification.
        self._initialized = True
        try:
            self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, timeout, expect_id=None)
        except McpError:
            pass

    def _roundtrip(self, method: str, params: dict[str, Any] | None, timeout: float) -> dict[str, Any]:
        self._next_id += 1
        request_id = self._next_id
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            payload["params"] = params
        message = self._post(payload, timeout, expect_id=request_id)
        if "error" in message:
            raise _rpc_error(message)
        result = message.get("result")
        return result if isinstance(result, dict) else {}

    def _post(self, payload: dict[str, Any], timeout: float, expect_id: int | None) -> dict[str, Any]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            **self.headers,
        }
        if self._initialized:
            headers["MCP-Protocol-Version"] = self._protocol_version
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        request = urllib.request.Request(
            self.url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                session_id = response.headers.get("Mcp-Session-Id")
                if session_id:
                    self._session_id = session_id
                content_type = str(response.headers.get("Content-Type") or "")
                body = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            try:
                detail = exc.read().decode("utf-8", "replace")[:300]
            except Exception:  # noqa: BLE001
                detail = ""
            raise _HttpStatusError(exc.code, detail) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise McpError(f"Could not reach the MCP endpoint: {exc}") from exc

        if expect_id is None:
            return {}
        if "text/event-stream" in content_type:
            for data in _sse_payloads(body):
                try:
                    message = json.loads(data)
                except ValueError:
                    continue
                if isinstance(message, dict) and message.get("id") == expect_id:
                    return message
            raise McpError("MCP endpoint closed the stream without a response.")
        try:
            message = json.loads(body)
        except ValueError as exc:
            raise McpError(f"MCP endpoint returned invalid JSON: {exc}") from exc
        if isinstance(message, list):
            for item in message:
                if isinstance(item, dict) and item.get("id") == expect_id:
                    return item
            raise McpError("MCP endpoint returned no matching response.")
        if not isinstance(message, dict):
            raise McpError("MCP endpoint returned an unexpected payload.")
        return message

    def close(self) -> None:
        self._reset()

    def _reset(self) -> None:
        """Drop the session state so the next call starts a fresh one."""
        self._session_id = ""
        self._initialized = False
        self._protocol_version = MCP_PROTOCOL_VERSION


def _sse_payloads(body: str):
    for event in body.split("\n\n"):
        data_lines = [
            line[5:].strip()
            for line in event.splitlines()
            if line.startswith("data:")
        ]
        if data_lines:
            yield "\n".join(data_lines)


def _stdio_headers(options: dict[str, Any]) -> tuple[str, list[str], dict[str, str]]:
    command = str(options.get("command") or "").strip()
    args = _split_args(options.get("args"))
    env = _parse_env(options.get("env"))
    return command, args, env


class McpToolSource(BaseToolSource):
    """A plugin-facing tool source backed by one MCP server.

    Config fields (all optional, per plugin schema): ``command``, ``args``,
    ``env`` (KEY=VALUE lines), ``url``, ``api_key``, ``headers`` (KEY=VALUE
    lines), ``timeout``.  A ``command`` selects the stdio transport; otherwise
    ``url`` selects HTTP.  Subclasses may override :meth:`http_headers` to map
    friendly config fields onto request headers.
    """

    version = "1.0.0"
    config_schema = [
        {"key": "command", "label": "Server command", "type": "text", "optional": True},
        {"key": "args", "label": "Command arguments", "type": "text", "optional": True},
        {"key": "env", "label": "Environment (KEY=VALUE per line)", "type": "secret_textarea", "optional": True},
        {"key": "url", "label": "HTTP endpoint", "type": "text", "optional": True},
        {"key": "api_key", "label": "API key", "type": "secret", "optional": True},
        {"key": "headers", "label": "Extra HTTP headers (KEY=VALUE per line)", "type": "textarea", "optional": True},
        {"key": "timeout", "label": "Timeout (seconds)", "type": "number", "default": "30"},
    ]

    def __init__(
        self,
        *,
        id: str,
        name: str,
        description: str = "",
        config_schema: list[dict[str, Any]] | None = None,
        defaults: dict[str, str] | None = None,
    ) -> None:
        self.id = id
        self.name = name
        self.description = description
        if config_schema is not None:
            self.config_schema = config_schema
        self.defaults = dict(defaults or {})
        self._lock = threading.RLock()
        self._client: Any | None = None
        self._signature: tuple[Any, ...] | None = None

    # -- config ----------------------------------------------------------
    def _options(self, options: dict[str, Any]) -> dict[str, Any]:
        merged = dict(self.defaults)
        merged.update({key: value for key, value in (options or {}).items() if value not in (None, "")})
        return merged

    def http_headers(self, options: dict[str, Any]) -> dict[str, str]:
        """Headers sent with every HTTP request; subclasses may extend this."""
        return _parse_headers(options.get("headers"))

    def _client_for(self, options: dict[str, Any]) -> Any:
        merged = self._options(options)
        command, args, env = _stdio_headers(merged)
        url = str(merged.get("url") or "").strip()
        # ``token`` is an accepted alias for servers whose schema names it that.
        api_key = str(merged.get("api_key") or merged.get("token") or "").strip()
        headers = self.http_headers(merged)
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if not command and url:
            parsed_url = urlparse(url)
            host = (parsed_url.hostname or "").lower()
            carries_credentials = bool(api_key) or any(
                _header_carries_credentials(name) for name in headers
            )
            if (
                carries_credentials
                and parsed_url.scheme.lower() != "https"
                and not _is_loopback_host(host)
            ):
                raise McpError(
                    f"MCP server “{self.id}” must use an https:// URL when sending "
                    "credentials (http:// is allowed only for localhost)."
                )
        signature = (
            command,
            tuple(args),
            tuple(sorted(env.items())),
            url,
            tuple(sorted(headers.items())),
        )
        with self._lock:
            if self._client is not None and self._signature == signature:
                return self._client
            if self._client is not None:
                try:
                    self._client.close()
                except Exception:  # noqa: BLE001 - replacing a client must not fail
                    pass
                self._client = None
            if command:
                self._client = _StdioClient(command, args, env)
            elif url:
                self._client = _HttpClient(url, headers)
            else:
                raise McpError(
                    f"MCP server “{self.id}” has no command or URL configured."
                )
            self._signature = signature
            return self._client

    # -- BaseToolSource --------------------------------------------------
    def validate(self, options: dict[str, Any]) -> None:
        merged = self._options(options)
        if not str(merged.get("command") or "").strip() and not str(merged.get("url") or "").strip():
            raise ValueError(
                f"MCP server “{self.id}” needs a command (stdio) or a URL (HTTP)."
            )

    def list_tools(self, options: dict[str, Any]) -> list[dict[str, Any]]:
        client = self._client_for(options)
        result = client.request("tools/list", {}, _timeout(self._options(options)))
        tools = result.get("tools")
        if not isinstance(tools, list):
            return []
        return [tool for tool in tools if isinstance(tool, dict)]

    def call_tool(self, name: str, arguments: dict[str, Any], options: dict[str, Any]) -> str:
        client = self._client_for(options)
        result = client.request(
            "tools/call",
            {"name": name, "arguments": arguments or {}},
            _timeout(self._options(options)),
        )
        text = _content_text(result)
        if len(text) > MAX_RESULT_CHARS:
            text = text[:MAX_RESULT_CHARS] + "\n… [truncated]"
        return text

    def close(self) -> None:
        with self._lock:
            if self._client is not None:
                try:
                    self._client.close()
                except Exception:  # noqa: BLE001
                    pass
                self._client = None
                self._signature = None
