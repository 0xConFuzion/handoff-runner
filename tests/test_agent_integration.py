"""Mock-server integration tests for the local chat clients and the loop."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from handoff_runner.agent.chat import ChatResult
from handoff_runner.agent.loop import AgentLoop
from handoff_runner.agent.tools import TOOL_SPECS, ToolExecutor
from handoff_runner.engines import openai_api
from handoff_runner.engines.llamacpp import LlamaServer

from tests.agent_mock_server import MockOpenAIServer, delta, fragment


def test_openai_api_sse_assembles_split_tool_calls() -> None:
    events = [
        delta(
            tool_calls=[
                fragment(0, call_id="call_a", name="read_", arguments='{"pa'),
                fragment(1, call_id="call_b", name="run_", arguments='{"comm'),
            ]
        ),
        delta(
            tool_calls=[
                fragment(1, name="command", arguments='and":"ls"}'),
                fragment(0, name="file", arguments='th":"a.txt"}'),
            ]
        ),
        delta(finish_reason="tool_calls"),
    ]
    with MockOpenAIServer([events], mode="sse") as server:
        chunks = []
        result = openai_api.chat_stream(
            server.base_url,
            "test-model",
            "do it",
            tools=TOOL_SPECS,
            on_chunk=chunks.append,
        )

    assert isinstance(result, ChatResult)
    assert [call.name for call in result.tool_calls] == ["read_file", "run_command"]
    assert result.tool_calls[0].arguments == '{"path":"a.txt"}'
    assert result.tool_calls[1].arguments == '{"command":"ls"}'
    assert result.finish_reason == "tool_calls"
    request = server.requests[0]
    assert request["tools"] == TOOL_SPECS
    assert request["tool_choice"] == "auto"
    assert request["stream"] is True


def test_openai_api_ndjson_non_streamed_message() -> None:
    events = [
        {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "working",
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "list_dir",
                                    "arguments": '{"path":"."}',
                                },
                            }
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ],
            "usage": {"total_tokens": 11},
        }
    ]
    with MockOpenAIServer([events], mode="ndjson") as server:
        result = openai_api.chat_stream(
            server.base_url, "test-model", "do it", tools=TOOL_SPECS
        )
    assert result.content == "working"
    assert result.finish_reason == "tool_calls"
    assert result.usage == {"total_tokens": 11}
    assert result.tool_calls[0].name == "list_dir"


def test_openai_api_accepts_non_streamed_json_body() -> None:
    event = {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "hello",
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "function": {
                                "name": "read_file",
                                "arguments": {"path": "a"},
                            },
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ]
    }
    with MockOpenAIServer([[event]], mode="json") as server:
        result = openai_api.chat_stream(server.base_url, "m", "hi", tools=TOOL_SPECS)
    assert result.content == "hello"
    assert result.tool_calls[0].arguments == '{"path":"a"}'


def test_openai_api_retries_once_without_tools_on_400() -> None:
    events = [
        delta(content="fallback"),
        delta(finish_reason="stop"),
    ]
    with MockOpenAIServer(
        [events], mode="sse", reject_tools_once=True
    ) as server:
        result = openai_api.chat_stream(
            server.base_url, "m", "hi", tools=TOOL_SPECS
        )

    assert result.tools_unsupported is True
    assert result.content == "fallback"
    assert len(server.requests) == 2
    assert "tools" in server.requests[0]
    assert "tools" not in server.requests[1]
    assert "tool_choice" not in server.requests[1]


def test_openai_api_sse_streams_reasoning_deltas() -> None:
    events = [
        delta(reasoning_content="let me "),
        delta(reasoning_content="think first."),
        delta(content="Hi"),
        delta(finish_reason="stop"),
    ]
    with MockOpenAIServer([events], mode="sse") as server:
        reasoning = []
        chunks = []
        result = openai_api.chat_stream(
            server.base_url,
            "test-model",
            "do it",
            on_chunk=chunks.append,
            on_reasoning=reasoning.append,
        )

    assert reasoning == ["let me ", "think first."]
    assert "".join(chunks) == "Hi"
    assert result.reasoning == "let me think first."
    assert result.content == "Hi"
    assert result.assistant_message["content"] == "Hi"


def test_openai_api_reasoning_in_ndjson_and_json_bodies() -> None:
    events = [
        delta(reasoning_content="ndjson thinking"),
        delta(content="ok"),
        delta(finish_reason="stop"),
    ]
    with MockOpenAIServer([events], mode="ndjson") as server:
        reasoning = []
        result = openai_api.chat_stream(
            server.base_url, "test-model", "do it", on_reasoning=reasoning.append
        )
    assert reasoning == ["ndjson thinking"]
    assert result.reasoning == "ndjson thinking"
    assert result.content == "ok"

    single = {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "json",
                    "reasoning_content": "json thinking",
                },
                "finish_reason": "stop",
            }
        ]
    }
    with MockOpenAIServer([[single]], mode="json") as server:
        reasoning = []
        result = openai_api.chat_stream(
            server.base_url, "test-model", "do it", on_reasoning=reasoning.append
        )
    assert reasoning == ["json thinking"]
    assert result.reasoning == "json thinking"
    assert result.content == "json"


def test_openai_api_truncated_stream_keeps_partial_arguments() -> None:
    events = [
        delta(
            tool_calls=[
                fragment(
                    0,
                    call_id="call_1",
                    name="write_file",
                    arguments='{"path":"x","content":"part',
                )
            ]
        ),
        delta(finish_reason="length"),
    ]
    with MockOpenAIServer([events], mode="sse") as server:
        result = openai_api.chat_stream(
            server.base_url, "m", "hi", tools=TOOL_SPECS
        )
    assert result.finish_reason == "length"
    assert result.tool_calls[0].arguments == '{"path":"x","content":"part'


def test_openai_api_http_error_is_reported() -> None:
    with MockOpenAIServer([], status_code=500) as server:
        with pytest.raises(Exception) as excinfo:
            openai_api.chat_stream(server.base_url, "m", "hi")
    assert "HTTP 500" in str(excinfo.value)


def test_llamacpp_chat_stream_against_mock_server() -> None:
    events = [
        delta(
            tool_calls=[
                fragment(
                    0,
                    call_id="call_1",
                    name="write_file",
                    arguments='{"path":"x","content":"hi"}',
                )
            ]
        ),
        delta(finish_reason="tool_calls"),
    ]
    with MockOpenAIServer([events], mode="sse") as mock:
        server = LlamaServer(lambda *_args: None)
        server._state = "running"
        server._port = mock.port
        try:
            chunks = []
            result = server.chat_stream(
                messages=[{"role": "user", "content": "do it"}],
                tools=TOOL_SPECS,
                on_chunk=chunks.append,
            )
        finally:
            server.stop()
    assert result.tool_calls[0].name == "write_file"
    assert result.finish_reason == "tool_calls"
    assert mock.requests[0]["tools"] == TOOL_SPECS


def test_llamacpp_ndjson_and_retry_without_tools() -> None:
    events = [
        delta(content="fallback"),
        delta(finish_reason="stop"),
    ]
    with MockOpenAIServer(
        [events], mode="ndjson", reject_tools_once=True
    ) as mock:
        server = LlamaServer(lambda *_args: None)
        server._state = "running"
        server._port = mock.port
        try:
            result = server.chat_stream(
                "hi", tools=TOOL_SPECS
            )
        finally:
            server.stop()
    assert result.tools_unsupported is True
    assert result.content == "fallback"
    assert len(mock.requests) == 2
    assert "tools" not in mock.requests[1]


class _OpenAIClient:
    def __init__(self, base_url: str, model: str = "m") -> None:
        self.base_url = base_url
        self.model = model

    def stream(self, messages, **kwargs) -> ChatResult:
        kwargs.pop("timeout", None)
        return openai_api.chat_stream(
            self.base_url, self.model, messages=messages, **kwargs
        )


def test_incident_regression_tool_markup_is_executed_then_final(
    tmp_path: Path,
) -> None:
    """The real HTTP client + loop must execute a text-only tool call."""
    work = tmp_path / "work"
    work.mkdir()
    tool_markup = (
        "<tool_call><function=write_file>"
        "<parameter=path>incident.txt</parameter>"
        "<parameter=content>fixed</parameter>"
        "</function></tool_call>"
    )
    responses = [
        [delta(content=tool_markup), delta(finish_reason="stop")],
        [delta(content="The file was written."), delta(finish_reason="stop")],
    ]
    with MockOpenAIServer(responses, mode="sse") as mock:
        executor = ToolExecutor(work, options={"sandbox_runs": False})
        loop = AgentLoop(_OpenAIClient(mock.base_url), executor, max_steps=5)
        result = loop.run(
            [
                {"role": "system", "content": "You are an agent."},
                {"role": "user", "content": "Create incident.txt."},
            ]
        )
    assert result.status == "success"
    assert result.tool_calls == 1
    assert (work / "incident.txt").read_text(encoding="utf-8") == "fixed"
    assert len(mock.requests) == 2
    # The second request carries the tool result back to the model.
    assert any(
        message.get("role") == "tool"
        for message in mock.requests[1]["messages"]
    )


def test_incident_regression_malformed_markup_fails_loudly(
    tmp_path: Path,
) -> None:
    work = tmp_path / "work"
    work.mkdir()
    responses = [
        [delta(content="<tool_call><function=Bash>ls -la"), delta(finish_reason="stop")]
    ]
    with MockOpenAIServer(responses, mode="sse") as mock:
        executor = ToolExecutor(work, options={"sandbox_runs": False})
        loop = AgentLoop(_OpenAIClient(mock.base_url), executor, max_steps=5)
        result = loop.run([{"role": "user", "content": "List files."}])
    assert result.status == "failed"
    assert "invalid tool call" in result.note
    assert result.tool_calls == 0


def test_openai_api_reports_turn_timing() -> None:
    events = [delta(content="ok"), delta(finish_reason="stop")]
    events[-1]["usage"] = {"prompt_tokens": 12, "completion_tokens": 3}
    events[-1]["timings"] = {
        "prompt_n": 12,
        "prompt_ms": 40.0,
        "prompt_per_second": 300.0,
        "predicted_n": 3,
        "predicted_ms": 60.0,
        "predicted_per_second": 50.0,
    }
    with MockOpenAIServer([events], mode="sse") as server:
        result = openai_api.chat_stream(server.base_url, "m", "hi")

    timing = result.timing
    assert timing is not None
    assert timing["source"] == "server"
    assert timing["ttft_ms"] is not None
    assert timing["wall_ms"] >= timing["ttft_ms"]
    assert timing["prompt_tokens"] == 12
    assert timing["completion_tokens"] == 3
    assert timing["prefill_ms"] == 40.0
    assert timing["decode_tps"] == 50.0


def test_llamacpp_reports_turn_timing() -> None:
    events = [delta(content="ok"), delta(finish_reason="stop")]
    events[-1]["usage"] = {"prompt_tokens": 8, "completion_tokens": 2}
    with MockOpenAIServer([events], mode="sse") as mock:
        server = LlamaServer(lambda *_args: None)
        server._state = "running"
        server._port = mock.port
        try:
            result = server.chat_stream("hi")
        finally:
            server.stop()

    timing = result.timing
    assert timing is not None
    assert timing["source"] == "usage"
    assert timing["prompt_tokens"] == 8
    assert timing["completion_tokens"] == 2
    assert timing["wall_ms"] >= 0
