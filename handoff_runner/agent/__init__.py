"""Local agent tool loop.

This package is intentionally independent of the runner and the providers: it
contains the small, testable pieces the local engines need to run a real tool
loop.

* :mod:`handoff_runner.agent.chat` — ``ToolCall``/``ChatResult`` and streamed
  tool-call assembly.
* :mod:`handoff_runner.agent.tools` — tool schemas and the sandboxed executor.
* :mod:`handoff_runner.agent.parsing` — strict textual tool-call parsers.
* :mod:`handoff_runner.agent.loop` — the bounded agent loop.
"""
from handoff_runner.agent.chat import (
    ChatClient,
    ChatResult,
    StreamAssembler,
    ToolCall,
)
from handoff_runner.agent.loop import AgentLoop, AgentResult, run
from handoff_runner.agent.parsing import (
    ToolParseError,
    contains_tool_call,
    detect_tool_calls,
    has_tool_markup,
    parse_tool_calls,
)
from handoff_runner.agent.tools import (
    MUTATING_TOOLS,
    TOOL_SPECS,
    ParsedToolCall,
    ToolCallError,
    ToolExecutor,
    ToolResult,
    ToolValidationError,
    normalize_tool_name,
    validate_arguments,
    validate_tool_call,
)

__all__ = [
    "AgentLoop",
    "AgentResult",
    "ChatClient",
    "ChatResult",
    "MUTATING_TOOLS",
    "ParsedToolCall",
    "StreamAssembler",
    "TOOL_SPECS",
    "ToolCall",
    "ToolCallError",
    "ToolExecutor",
    "ToolParseError",
    "ToolResult",
    "ToolValidationError",
    "contains_tool_call",
    "detect_tool_calls",
    "has_tool_markup",
    "normalize_tool_name",
    "parse_tool_calls",
    "run",
    "validate_arguments",
    "validate_tool_call",
]
