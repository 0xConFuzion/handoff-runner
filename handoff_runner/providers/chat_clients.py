"""Chat client adapters for the local engines.

``openai_api.chat_stream`` and ``LlamaServer.chat_stream`` already speak the
OpenAI chat-completions protocol.  The agent loop only needs a small object
with a ``stream(messages, …)`` method, so these adapters bind the endpoint
configuration once and forward the per-turn arguments.
"""
from __future__ import annotations

from typing import Any, Callable

from handoff_runner.agent.chat import ChatResult
from handoff_runner.engines import openai_api
from handoff_runner.engines.llamacpp import LlamaServer


def _request_timeout(timeout: float | None) -> float:
    if timeout is None or timeout <= 0:
        return 3600.0
    return float(timeout)


class OpenAIChatClient:
    """A chat client for any OpenAI-compatible local server."""

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        api_key: str = "",
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ) -> None:
        self.base_url = base_url
        self.model = model
        self.api_key = api_key
        self.temperature = temperature
        self.max_tokens = max_tokens

    def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        stop_event: Any | None = None,
        on_chunk: Callable[[str], None] | None = None,
        on_reasoning: Callable[[str], None] | None = None,
        timeout: float | None = None,
    ) -> ChatResult:
        return openai_api.chat_stream(
            self.base_url,
            self.model,
            messages=messages,
            api_key=self.api_key,
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            tools=tools,
            tool_choice=tool_choice,
            stop_event=stop_event,
            on_chunk=on_chunk,
            on_reasoning=on_reasoning,
            timeout=_request_timeout(timeout),
        )


class LlamaChatClient:
    """A chat client for the managed ``llama-server`` process."""

    def __init__(
        self,
        server: LlamaServer,
        *,
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ) -> None:
        self.server = server
        self.temperature = temperature
        self.max_tokens = max_tokens

    def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        stop_event: Any | None = None,
        on_chunk: Callable[[str], None] | None = None,
        on_reasoning: Callable[[str], None] | None = None,
        timeout: float | None = None,
    ) -> ChatResult:
        return self.server.chat_stream(
            messages=messages,
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            tools=tools,
            tool_choice=tool_choice,
            stop_event=stop_event,
            on_chunk=on_chunk,
            on_reasoning=on_reasoning,
            timeout=_request_timeout(timeout),
        )
