"""Unit tests for streamed/non-streamed tool-call assembly (Phase 1)."""
from __future__ import annotations

from handoff_runner.agent.chat import ChatResult, StreamAssembler, ToolCall


def test_stream_assembler_marks_first_output_once_and_keeps_timings() -> None:
    marks: list[str] = []
    assembler = StreamAssembler(on_first_output=lambda: marks.append("first"))

    assembler.consume({"choices": [{"delta": {}}]})
    assert marks == []

    assembler.consume({"choices": [{"delta": {"reasoning_content": "think"}}]})
    assert marks == ["first"]

    timings = {"prompt_n": 10, "predicted_n": 2}
    assembler.consume(
        {
            "choices": [{"delta": {"content": "hi"}}],
            "timings": timings,
        }
    )

    assert marks == ["first"]
    assert assembler.server_timings() == timings
    result = assembler.result()
    assert result.content == "hi"
    assert result.reasoning == "think"


def test_stream_assembler_marks_tool_calls_as_output() -> None:
    marks: list[str] = []
    assembler = StreamAssembler(on_first_output=lambda: marks.append("first"))
    assembler.consume(
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call_1",
                                "function": {
                                    "name": "read_file",
                                    "arguments": '{"path":"x"}',
                                },
                            }
                        ]
                    }
                }
            ]
        }
    )
    assert marks == ["first"]
    assert assembler.tool_calls()[0].name == "read_file"


def test_tool_call_message_round_trip() -> None:
    call = ToolCall(id="call_1", name="read_file", arguments='{"path":"x"}')
    message = call.to_message()
    assert message == {
        "id": "call_1",
        "type": "function",
        "function": {"name": "read_file", "arguments": '{"path":"x"}'},
    }
    assert ToolCall.from_message(message) == call


def test_stream_assembler_concatenates_split_fragments() -> None:
    assembler = StreamAssembler()
    assembler.consume(
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call_a",
                                "type": "function",
                                "function": {"name": "read_", "arguments": '{"pa'},
                            }
                        ]
                    }
                }
            ]
        }
    )
    assembler.consume(
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "function": {
                                    "name": "file",
                                    "arguments": 'th":"notes.txt"}',
                                },
                            }
                        ]
                    }
                }
            ]
        }
    )
    assembler.consume(
        {
            "choices": [
                {"delta": {}, "finish_reason": "tool_calls"}
            ],
            "usage": {"prompt_tokens": 3, "completion_tokens": 4},
        }
    )

    result = assembler.result()
    assert result.content == ""
    assert result.finish_reason == "tool_calls"
    assert result.usage == {"prompt_tokens": 3, "completion_tokens": 4}
    assert result.tool_calls == [
        ToolCall(
            id="call_a",
            name="read_file",
            arguments='{"path":"notes.txt"}',
        )
    ]
    assert result.assistant_message["tool_calls"][0]["function"]["name"] == "read_file"


def test_stream_assembler_multiple_interleaved_indexes() -> None:
    assembler = StreamAssembler()
    assembler.consume(
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call_0",
                                "function": {"name": "read_", "arguments": '{"pa'},
                            },
                            {
                                "index": 1,
                                "id": "call_1",
                                "function": {"name": "run_", "arguments": '{"comm'},
                            },
                        ]
                    }
                }
            ]
        }
    )
    assembler.consume(
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 1,
                                "function": {
                                    "name": "command",
                                    "arguments": 'and":"ls -la"}',
                                },
                            },
                            {
                                "index": 0,
                                "function": {
                                    "name": "file",
                                    "arguments": 'th":"a.txt"}',
                                },
                            },
                        ]
                    }
                }
            ]
        }
    )

    calls = assembler.result().tool_calls
    assert [call.name for call in calls] == ["read_file", "run_command"]
    assert calls[0].arguments == '{"path":"a.txt"}'
    assert calls[1].arguments == '{"command":"ls -la"}'


def test_non_streamed_message_tool_calls_and_content() -> None:
    assembler = StreamAssembler()
    assembler.consume(
        {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "working",
                        "tool_calls": [
                            {
                                "id": "call_x",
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
            ]
        }
    )
    result = assembler.result()
    assert result.content == "working"
    assert result.finish_reason == "tool_calls"
    assert result.tool_calls == [
        ToolCall(id="call_x", name="list_dir", arguments='{"path":"."}')
    ]


def test_message_tool_calls_without_index() -> None:
    assembler = StreamAssembler()
    assembler.consume(
        {
            "choices": [
                {
                    "message": {
                        "tool_calls": [
                            {
                                "id": "one",
                                "function": {
                                    "name": "list_dir",
                                    "arguments": {"path": "."},
                                },
                            },
                            {
                                "id": "two",
                                "function": {
                                    "name": "read_file",
                                    "arguments": '{"path":"a"}',
                                },
                            },
                        ]
                    }
                }
            ]
        }
    )
    calls = assembler.result().tool_calls
    assert [call.id for call in calls] == ["one", "two"]
    assert calls[0].arguments == '{"path":"."}'


def test_content_parts_are_joined() -> None:
    assembler = StreamAssembler()
    piece = assembler.consume(
        {
            "choices": [
                {
                    "delta": {
                        "content": [
                            {"type": "text", "text": "hel"},
                            {"type": "text", "text": "lo"},
                        ]
                    }
                }
            ]
        }
    )
    assert piece == "hello"
    assert assembler.result().content == "hello"


def test_missing_ids_are_synthesised_and_unique() -> None:
    assembler = StreamAssembler()
    assembler.consume(
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {"index": 0, "function": {"name": "list_dir", "arguments": "{}"}},
                            {"index": 1, "function": {"name": "list_dir", "arguments": "{}"}},
                        ]
                    }
                }
            ]
        }
    )
    calls = assembler.result().tool_calls
    assert len({call.id for call in calls}) == 2
    assert calls[0].id == "call_0"
    assert calls[1].id == "call_1"


def test_default_finish_reason() -> None:
    assembler = StreamAssembler()
    assembler.consume({"choices": [{"delta": {"content": "hello"}}]})
    assert assembler.result().finish_reason == "stop"
    assert isinstance(assembler.result(), ChatResult)


def test_stream_assembler_extracts_reasoning() -> None:
    assembler = StreamAssembler()
    event = {
        "choices": [{"delta": {"reasoning_content": "let me think", "content": "Hi"}}]
    }
    piece = assembler.consume(event)
    assert assembler.reasoning_delta == "let me think"
    assert piece == "Hi"
    result = assembler.result()
    assert result.reasoning == "let me think"
    assert result.content == "Hi"
    assert "let me think" not in result.assistant_message["content"]


def test_stream_assembler_reasoning_alias_keys() -> None:
    assembler = StreamAssembler()
    assembler.consume({"choices": [{"delta": {"reasoning": "step one"}}]})
    assert assembler.reasoning_delta == "step one"
    assembler.consume({"choices": [{"delta": {"thinking": "step two"}}]})
    assert assembler.reasoning_delta == "step two"
    result = assembler.result()
    assert result.reasoning == "step onestep two"
    assert result.content == ""
    assert "step one" not in result.assistant_message["content"]


def test_stream_assembler_reasoning_content_parts() -> None:
    assembler = StreamAssembler()
    assembler.consume(
        {
            "choices": [
                {
                    "delta": {
                        "reasoning_content": [
                            {"type": "text", "text": "a "},
                            {"type": "text", "text": "b"},
                        ]
                    }
                }
            ]
        }
    )
    assert assembler.reasoning_delta == "a b"
    assembler.consume({"choices": [{"delta": {"content": "x"}}]})
    assert assembler.reasoning_delta == ""
    result = assembler.result()
    assert result.reasoning == "a b"
    assert result.content == "x"


def test_stream_assembler_no_reasoning_field() -> None:
    assembler = StreamAssembler()
    piece = assembler.consume({"choices": [{"delta": {"content": "plain"}}]})
    assert piece == "plain"
    assert assembler.reasoning_delta == ""
    assert assembler.result().reasoning == ""
