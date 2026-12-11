"""Minimal OpenAI-compatible client for existing local model servers.

Supports LM Studio, llama.cpp's server, vLLM, and Ollama's OpenAI-compatible
endpoint. No third-party HTTP library is required.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Callable
from urllib.parse import urlparse

from handoff_runner.agent.chat import ChatResult, StreamAssembler
from handoff_runner.agent.timing import TurnTimer
from handoff_runner.engines.llamacpp import LlamaCancelled, LlamaError


def normalize_base_url(value: str) -> str:
    original = str(value or "")
    if len(original) > 2048:
        raise LlamaError("The local API URL is too long.")
    base = original.strip().rstrip("/")
    if not base:
        raise LlamaError("Set the local API base URL first.")
    parsed = urlparse(base)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise LlamaError("The local API URL must start with http:// or https://.")
    if parsed.username or parsed.password:
        raise LlamaError("URLs with embedded credentials are not supported.")
    if base.endswith("/v1/chat/completions"):
        base = base[: -len("/chat/completions")]
    if not base.endswith("/v1"):
        base += "/v1"
    return base


def _headers(api_key: str, accept: str = "application/json") -> dict[str, str]:
    headers = {"Accept": accept, "User-Agent": "HandoffRunner/1.4"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def list_models(base_url: str, api_key: str = "", timeout: int = 15) -> list[dict[str, Any]]:
    base = normalize_base_url(base_url)
    request = urllib.request.Request(base + "/models", headers=_headers(api_key))
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:400]
        raise LlamaError(f"Model API returned HTTP {exc.code}: {body}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LlamaError(f"Could not reach the local API: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise LlamaError("The local API returned invalid JSON.") from exc

    items = data.get("data") if isinstance(data, dict) else None
    if items is None and isinstance(data, dict):
        items = data.get("models")
    models: list[dict[str, Any]] = []
    for item in items or []:
        if isinstance(item, str):
            models.append({"id": item, "name": item})
        elif isinstance(item, dict):
            model_id = item.get("id") or item.get("name") or item.get("model")
            if model_id:
                models.append(
                    {
                        "id": str(model_id),
                        "name": str(item.get("name") or model_id),
                        "owned_by": item.get("owned_by") or item.get("publisher"),
                    }
                )
    models.sort(key=lambda entry: entry["id"].lower())
    return models


def chat_stream(
    base_url: str,
    model: str,
    content: str = "",
    *,
    system_prompt: str = "",
    api_key: str = "",
    temperature: float = 0.3,
    max_tokens: int = 4096,
    stop_event: Any | None = None,
    on_chunk: Callable[[str], None] | None = None,
    on_reasoning: Callable[[str], None] | None = None,
    messages: list[dict[str, Any]] | None = None,
    tools: list[dict[str, Any]] | None = None,
    tool_choice: str | dict[str, Any] | None = None,
    timeout: float = 3600,
) -> ChatResult:
    """Stream one completion and return the assembled assistant turn.

    ``messages`` supersedes the ``content``/``system_prompt`` pair when given.
    ``tools`` is sent only when non-empty; a server that rejects it with a 400
    gets one retry without tools and the result is marked
    ``tools_unsupported`` so the caller can fall back to the textual parser.
    """
    base = normalize_base_url(base_url)
    if not model.strip():
        raise LlamaError("Choose a model for the local API engine.")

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
        "model": model.strip(),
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
            base + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                **_headers(api_key, "text/event-stream"),
                "Content-Type": "application/json",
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
            except Exception:  # noqa: BLE001 - the retry is the point
                pass
            payload.pop("tools", None)
            payload.pop("tool_choice", None)
            tools_unsupported = True
            try:
                response = send()
            except urllib.error.HTTPError as retry_exc:
                body = retry_exc.read().decode("utf-8", "replace")[:600]
                raise LlamaError(
                    f"Local API returned HTTP {retry_exc.code}: {body}"
                ) from retry_exc
            except (urllib.error.URLError, TimeoutError, OSError) as retry_exc:
                raise LlamaError(
                    f"Could not reach the local API: {retry_exc}"
                ) from retry_exc
        else:
            body = exc.read().decode("utf-8", "replace")[:600]
            raise LlamaError(f"Local API returned HTTP {exc.code}: {body}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        if stop_event is not None and stop_event.is_set():
            raise LlamaCancelled("Stopped by user") from exc
        raise LlamaError(f"Could not reach the local API: {exc}") from exc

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
                    # Some servers label NDJSON as application/json.
                    for line in body.splitlines():
                        _consume_stream_line(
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
                    line = raw.decode("utf-8", "replace")
                    _consume_stream_line(
                        assembler, line, stop_event, on_chunk, on_reasoning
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
        raise LlamaError(f"Local API returned HTTP {exc.code}: {body}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        if stop_event is not None and stop_event.is_set():
            raise LlamaCancelled("Stopped by user") from exc
        raise LlamaError(f"Lost connection to the local API: {exc}") from exc


def _consume_stream_line(
    assembler: StreamAssembler,
    line: str,
    stop_event: Any | None,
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
        # Some servers emit NDJSON rather than SSE.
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
