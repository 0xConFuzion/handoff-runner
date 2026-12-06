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

from handoff_runner.engines.llamacpp import LlamaCancelled, LlamaError


def normalize_base_url(value: str) -> str:
    base = str(value or "").strip().rstrip("/")
    if not base:
        raise LlamaError("Set the local API base URL first.")
    parsed = urlparse(base)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise LlamaError("The local API URL must start with http:// or https://.")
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
    content: str,
    *,
    system_prompt: str = "",
    api_key: str = "",
    temperature: float = 0.3,
    max_tokens: int = 4096,
    stop_event: Any | None = None,
    on_chunk: Callable[[str], None],
) -> None:
    base = normalize_base_url(base_url)
    if not model.strip():
        raise LlamaError("Choose a model for the local API engine.")
    messages: list[dict[str, str]] = []
    if system_prompt.strip():
        messages.append({"role": "system", "content": system_prompt.strip()})
    messages.append({"role": "user", "content": content})
    payload: dict[str, Any] = {
        "model": model.strip(),
        "messages": messages,
        "stream": True,
        "temperature": float(temperature),
    }
    if max_tokens and max_tokens > 0:
        payload["max_tokens"] = int(max_tokens)

    request = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={**_headers(api_key, "text/event-stream"), "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=3600) as response:
            for raw in response:
                if stop_event is not None and stop_event.is_set():
                    raise LlamaCancelled("Stopped by user")
                line = raw.decode("utf-8", "replace").strip()
                if not line or line.startswith(":"):
                    continue
                if line.startswith("data:"):
                    chunk = line[5:].strip()
                else:
                    # Some servers emit NDJSON rather than SSE.
                    chunk = line
                if chunk == "[DONE]":
                    break
                try:
                    event = json.loads(chunk)
                except json.JSONDecodeError:
                    continue
                choices = event.get("choices") or []
                if not choices:
                    continue
                choice = choices[0]
                delta = choice.get("delta") or choice.get("message") or {}
                text = delta.get("content") or ""
                if isinstance(text, list):
                    text = "".join(part.get("text", "") for part in text if isinstance(part, dict))
                if text:
                    on_chunk(str(text))
    except LlamaCancelled:
        raise
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:600]
        raise LlamaError(f"Local API returned HTTP {exc.code}: {body}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        if stop_event is not None and stop_event.is_set():
            raise LlamaCancelled("Stopped by user") from exc
        raise LlamaError(f"Lost connection to the local API: {exc}") from exc
