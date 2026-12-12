"""Managed llama.cpp server: local model loading, health, and streaming chat."""
from __future__ import annotations

import json
import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path
from typing import Any, Callable

from handoff_runner.agent.chat import ChatResult, StreamAssembler
from handoff_runner.agent.timing import TurnTimer
from handoff_runner.envpolicy import allowlisted_environ
from handoff_runner.store import now_iso

ANSI_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\)|[@-Z\\-_])"
)


# Flags the app owns: extra args must not be able to rebind the server to a
# public interface, change the port, set an API key, or enable a web UI.
BLOCKED_EXTRA_FLAGS = {
    "--host", "-h",
    "--port", "-p",
    "--api-key", "--api-key-file",
    "--webui", "--no-webui", "--webui-port",
    "--path",
    "--log-file",
}


def validate_extra_args(tokens: list[str]) -> list[str]:
    """Return the blocked flags found in *tokens* (empty when all are fine)."""
    found: list[str] = []
    for token in tokens:
        flag = token.split("=", 1)[0]
        if flag in BLOCKED_EXTRA_FLAGS and flag not in found:
            found.append(flag)
    return found


class LlamaError(RuntimeError):
    """A model could not be loaded or the server failed."""


class LlamaCancelled(LlamaError):
    """The user stopped the run while the model was starting/inferring."""


# Bounds for the model scan: a hostile or huge tree must not hang the app.
MAX_SCAN_DEPTH = 8
MAX_SCAN_ENTRIES = 20000
MAX_SCAN_MODELS = 500


def _bounded_gguf_walk(root: Path):
    """Yield GGUF paths under *root*, bounded by depth and entry count."""
    visited = 0
    stack: list[tuple[Path, int]] = [(root, 0)]
    while stack:
        current, depth = stack.pop()
        try:
            entries = list(current.iterdir())
        except OSError:
            continue
        for entry in entries:
            visited += 1
            if visited > MAX_SCAN_ENTRIES:
                return
            try:
                if entry.is_dir() and not entry.is_symlink():
                    if depth < MAX_SCAN_DEPTH:
                        stack.append((entry, depth + 1))
                elif entry.suffix.lower() == ".gguf" and entry.is_file():
                    yield entry
            except OSError:
                continue


def scan_models(*directories: str | Path) -> list[dict]:
    """Find GGUF files in the given directories (recursive, de-duplicated)."""
    seen: set[str] = set()
    models: list[dict] = []
    for directory in directories:
        if not directory:
            continue
        root = Path(directory).expanduser()
        if not root.is_dir():
            continue
        for path in _bounded_gguf_walk(root):
            key = str(path.resolve())
            if key in seen or not path.is_file():
                continue
            seen.add(key)
            try:
                stat = path.stat()
            except OSError:
                continue
            models.append(
                {
                    "path": str(path),
                    "name": path.name,
                    "directory": str(path.parent),
                    "size": stat.st_size,
                    "modified": stat.st_mtime,
                }
            )
            if len(models) >= MAX_SCAN_MODELS:
                break
    models.sort(key=lambda item: item["name"].lower())
    return models


class LlamaServer:
    """Owns a llama-server child process and talks to its OpenAI-style API."""

    def __init__(
        self,
        publish: Callable[[str, Any], None],
        *,
        line_sink: Callable[[str], None] | None = None,
    ) -> None:
        self._publish = publish
        self._line_sink = line_sink
        self._lock = threading.RLock()
        self._lifecycle = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._reader: threading.Thread | None = None
        self._state = "stopped"  # stopped | loading | running | stopping | error
        self._message = ""
        self._error = ""
        self._model = ""
        self._binary = ""
        self._port: int | None = None
        self._logs: deque[str] = deque(maxlen=400)
        self._stopping = False

    # -- status -----------------------------------------------------------
    def _status_locked(self) -> dict:
        return {
            "state": self._state,
            "message": self._message,
            "error": self._error,
            "model": self._model,
            "binary": self._binary,
            "port": self._port,
            "pid": self._proc.pid if self._proc else None,
            "logs": list(self._logs)[-30:],
        }

    def status(self) -> dict:
        with self._lock:
            return self._status_locked()

    def _publish_status(self) -> None:
        with self._lock:
            snapshot = self._status_locked()
        self._publish("llama", snapshot)

    def _set_state(self, state: str, message: str = "", error: str = "") -> None:
        with self._lock:
            self._state = state
            self._message = message
            self._error = error
        self._publish_status()

    def _append_log(self, text: str) -> None:
        text = ANSI_RE.sub("", text).replace("\x00", "").rstrip()
        if not text:
            return
        text = text[:2000]
        with self._lock:
            self._logs.append(text)
        self._publish("llama_log", {"text": text, "ts": now_iso()})
        if self._line_sink is not None:
            try:
                self._line_sink(text)
            except Exception:  # noqa: BLE001 - logging must not stop the server
                pass

    # -- lifecycle --------------------------------------------------------
    def ensure_running(self, config: dict, stop_event: threading.Event | None = None) -> dict:
        """Load the configured model if needed, returning the current status."""
        binary = str(config.get("binary") or "").strip()
        model = str(config.get("model_path") or "").strip()
        port = int(config.get("port") or 8090)

        with self._lock:
            same = (
                self._state == "running"
                and self._binary == binary
                and self._model == model
                and self._port == port
            )
            health_url = f"http://127.0.0.1:{self._port}/health" if self._port else ""
        if same and health_url and self._health(health_url):
            return self.status()

        with self._lifecycle:
            # Another caller may have loaded it while we waited for the lock.
            with self._lock:
                same = (
                    self._state == "running"
                    and self._binary == binary
                    and self._model == model
                    and self._port == port
                )
            if same and self._health(f"http://127.0.0.1:{port}/health"):
                return self.status()
            self._stop_locked()
            self._start_locked(config, stop_event)
        return self.status()

    def _start_locked(
        self, config: dict, stop_event: threading.Event | None = None
    ) -> None:
        binary = str(config.get("binary") or "").strip()
        if not binary:
            raise LlamaError(
                "llama-server was not found. Set the binary path in Settings or "
                "install llama.cpp first."
            )
        binary_path = Path(binary).expanduser()
        if not binary_path.is_file():
            raise LlamaError(f"llama-server not found at: {binary_path}")

        model = str(config.get("model_path") or "").strip()
        if not model:
            raise LlamaError("Choose a GGUF model file in Settings.")
        model_path = Path(model).expanduser()
        if not model_path.is_file():
            raise LlamaError(f"Model file not found: {model_path}")

        try:
            port = int(config.get("port") or 8090)
            ctx = int(config.get("ctx") or 0)
        except (TypeError, ValueError) as exc:
            raise LlamaError("Port and context size must be numbers.") from exc

        stop_event = stop_event or threading.Event()
        args = [
            str(binary_path),
            "-m",
            str(model_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--alias",
            "handoff-local",
            "--no-webui",
        ]
        if ctx > 0:
            args += ["-c", str(ctx)]
        gpu_layers = str(config.get("gpu_layers") or "").strip()
        if gpu_layers and gpu_layers.lower() != "auto":
            args += ["-ngl", gpu_layers]
        threads = str(config.get("threads") or "").strip()
        if threads:
            args += ["-t", threads]
        extra = str(config.get("extra_args") or "").strip()
        if extra:
            try:
                parsed = shlex.split(extra)
            except ValueError as exc:
                raise LlamaError(f"Could not parse extra llama.cpp arguments: {exc}") from exc
            blocked = validate_extra_args(parsed)
            if blocked:
                raise LlamaError(
                    "These extra arguments are not allowed: "
                    + ", ".join(blocked)
                    + ". The app controls the host, port, API key, and web UI."
                )
            args += parsed

        with self._lock:
            self._logs.clear()
            self._model = str(model_path)
            self._binary = str(binary_path)
            self._port = port
            self._error = ""
            self._stopping = False
            self._state = "loading"
            self._message = f"Loading {model_path.name}…"
        self._publish_status()
        self._append_log(f"$ {shlex.join(args)}")

        # The server is a helper launched by the privileged Flask process, so
        # it gets the same scrubbed environment as agent commands: the app's
        # API keys and cloud credentials stay in the parent.
        child_env = {**allowlisted_environ(), "PYTHONUNBUFFERED": "1"}
        library_dir = str(binary_path.parent)
        if os.name == "posix":
            key = "DYLD_LIBRARY_PATH" if sys.platform == "darwin" else "LD_LIBRARY_PATH"
            existing = child_env.get(key, "")
            child_env[key] = library_dir + (os.pathsep + existing if existing else "")

        try:
            proc = subprocess.Popen(
                args,
                cwd=str(model_path.parent),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                start_new_session=True,
                env=child_env,
            )
        except OSError as exc:
            self._set_state("error", f"Could not launch llama-server: {exc}", str(exc))
            raise LlamaError(f"Could not launch llama-server: {exc}") from exc

        with self._lock:
            self._proc = proc
        self._reader = threading.Thread(
            target=self._read_output, args=(proc,), daemon=True, name="llama-server-log"
        )
        self._reader.start()

        health_url = f"http://127.0.0.1:{port}/health"
        deadline = time.monotonic() + float(config.get("load_timeout") or 900)
        while True:
            if stop_event.is_set():
                self._stop_locked()
                raise LlamaCancelled("Stopped while loading the model.")
            if proc.poll() is not None:
                detail = self._recent_logs()
                message = f"llama-server exited with code {proc.returncode}"
                if detail:
                    message += f": {detail}"
                self._set_state("error", message, message)
                raise LlamaError(message)
            if self._health(health_url):
                self._set_state(
                    "running", f"{model_path.name} ready on port {port}"
                )
                return
            if time.monotonic() > deadline:
                self._stop_locked()
                message = "Timed out waiting for llama-server to load the model."
                self._set_state("error", message, message)
                raise LlamaError(message)
            time.sleep(0.5)

    def _recent_logs(self, count: int = 3) -> str:
        with self._lock:
            return " | ".join(list(self._logs)[-count:])

    def stop(self) -> None:
        with self._lifecycle:
            self._stop_locked()

    def _stop_locked(self) -> None:
        with self._lock:
            proc = self._proc
            self._stopping = True
            if proc is None:
                if self._state in {"loading", "running", "stopping", "error"}:
                    self._state = "stopped"
                    self._message = ""
                self._publish_status()
                return
            self._state = "stopping"
            self._message = "Stopping local model…"
        self._publish_status()

        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.terminate()
            except Exception:
                pass
        try:
            proc.wait(timeout=10)
        except Exception:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                try:
                    proc.kill()
                except Exception:
                    pass
            try:
                proc.wait(timeout=5)
            except Exception:
                pass

        if self._reader is not None:
            try:
                self._reader.join(timeout=2)
            except RuntimeError:
                pass
            self._reader = None
        with self._lock:
            self._proc = None
            self._state = "stopped"
            self._message = ""
            self._error = ""
            self._port = None
            self._stopping = False
        self._publish_status()

    def shutdown(self) -> None:
        self.stop()

    # -- inference --------------------------------------------------------
    def chat_stream(
        self,
        content: str = "",
        *,
        system_prompt: str = "",
        temperature: float = 0.3,
        max_tokens: int = 4096,
        stop_event: threading.Event | None = None,
        on_chunk: Callable[[str], None] | None = None,
        on_reasoning: Callable[[str], None] | None = None,
        messages: list[dict[str, Any]] | None = None,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        timeout: float = 3600,
    ) -> ChatResult:
        with self._lock:
            if self._state != "running" or not self._port:
                raise LlamaError("The local model is not running.")
            port = self._port

        if messages is None:
            payload_messages: list[dict[str, Any]] = []
            if system_prompt.strip():
                payload_messages.append(
                    {"role": "system", "content": system_prompt.strip()}
                )
            payload_messages.append({"role": "user", "content": content})
        else:
            payload_messages = [dict(message) for message in messages]

        payload: dict[str, Any] = {
            "model": "handoff-local",
            "messages": payload_messages,
            "stream": True,
            "temperature": float(temperature),
        }
        if max_tokens and max_tokens > 0:
            payload["max_tokens"] = int(max_tokens)
        tools_sent = bool(tools)
        if tools_sent:
            payload["tools"] = list(tools or [])
            payload["tool_choice"] = tool_choice or "auto"

        def send() -> Any:
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/v1/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Accept": "text/event-stream",
                },
                method="POST",
            )
            return urllib.request.urlopen(request, timeout=timeout)

        timer = TurnTimer()
        tools_unsupported = False
        try:
            response = send()
        except urllib.error.HTTPError as exc:
            if tools_sent and exc.code == 400:
                try:
                    exc.read()
                except Exception:  # noqa: BLE001 - retry is the point
                    pass
                payload.pop("tools", None)
                payload.pop("tool_choice", None)
                tools_unsupported = True
                try:
                    response = send()
                except urllib.error.HTTPError as retry_exc:
                    body = retry_exc.read().decode("utf-8", "replace")[:600]
                    raise LlamaError(
                        f"llama-server returned HTTP {retry_exc.code}: {body}"
                    ) from retry_exc
                except (urllib.error.URLError, TimeoutError, OSError) as retry_exc:
                    raise LlamaError(
                        f"Lost connection to llama-server: {retry_exc}"
                    ) from retry_exc
            else:
                body = exc.read().decode("utf-8", "replace")[:600]
                raise LlamaError(
                    f"llama-server returned HTTP {exc.code}: {body}"
                ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if stop_event is not None and stop_event.is_set():
                raise LlamaCancelled("Stopped by user") from exc
            raise LlamaError(f"Lost connection to llama-server: {exc}") from exc

        assembler = StreamAssembler(on_first_output=timer.mark)
        try:
            with response:
                content_type = ""
                headers = getattr(response, "headers", None)
                if headers is not None:
                    content_type = str(headers.get("Content-Type") or "")
                json_body = (
                    "application/json" in content_type
                    and "event-stream" not in content_type
                    and "ndjson" not in content_type
                )
                if json_body:
                    body = response.read().decode("utf-8", "replace")
                    if stop_event is not None and stop_event.is_set():
                        raise LlamaCancelled("Stopped by user")
                    try:
                        event = json.loads(body)
                    except json.JSONDecodeError:
                        for line in body.splitlines():
                            self._consume_stream_line(
                                assembler, line, stop_event, on_chunk, on_reasoning
                            )
                    else:
                        piece = assembler.consume(event)
                        if assembler.reasoning_delta and on_reasoning is not None:
                            on_reasoning(assembler.reasoning_delta)
                        if piece and on_chunk is not None:
                            on_chunk(piece)
                else:
                    for raw in response:
                        if stop_event is not None and stop_event.is_set():
                            raise LlamaCancelled("Stopped by user")
                        self._consume_stream_line(
                            assembler,
                            raw.decode("utf-8", "replace"),
                            stop_event,
                            on_chunk,
                            on_reasoning,
                        )
            if stop_event is not None and stop_event.is_set():
                raise LlamaCancelled("Stopped by user")
            result = assembler.result()
            result.tools_unsupported = tools_unsupported
            result.timing = timer.summary(result.usage, assembler.server_timings())
            return result
        except LlamaCancelled:
            raise
        except LlamaError:
            raise
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:600]
            raise LlamaError(f"llama-server returned HTTP {exc.code}: {body}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if stop_event is not None and stop_event.is_set():
                raise LlamaCancelled("Stopped by user") from exc
            raise LlamaError(f"Lost connection to llama-server: {exc}") from exc

    @staticmethod
    def _consume_stream_line(
        assembler: StreamAssembler,
        line: str,
        stop_event: threading.Event | None,
        on_chunk: Callable[[str], None] | None,
        on_reasoning: Callable[[str], None] | None = None,
    ) -> None:
        if stop_event is not None and stop_event.is_set():
            raise LlamaCancelled("Stopped by user")
        line = line.strip()
        if not line or line.startswith(":"):
            return
        if line.startswith("data:"):
            chunk = line[5:].strip()
        else:
            chunk = line
        if chunk == "[DONE]":
            return
        try:
            event = json.loads(chunk)
        except json.JSONDecodeError:
            return
        piece = assembler.consume(event)
        if assembler.reasoning_delta and on_reasoning is not None:
            on_reasoning(assembler.reasoning_delta)
        if piece and on_chunk is not None:
            on_chunk(piece)

    @staticmethod
    def _health(url: str) -> bool:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                return 200 <= response.status < 300
        except urllib.error.HTTPError as exc:
            return exc.code == 200
        except Exception:
            return False

    def _read_output(self, proc: subprocess.Popen) -> None:
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                self._append_log(line)
        except Exception:
            pass
        finally:
            try:
                proc.stdout.close()  # type: ignore[union-attr]
            except Exception:
                pass
        if self._stopping:
            return
        with self._lock:
            if self._state not in {"loading", "running"}:
                return
        try:
            code = proc.wait(timeout=3)
        except Exception:
            return
        message = f"llama-server stopped unexpectedly (exit code {code})."
        self._append_log(message)
        self._set_state("error", message, message)
