"""Shared bridge from a provider context to the bounded agent loop."""
from __future__ import annotations

from typing import Any

from handoff_runner.agent.loop import AgentLoop
from handoff_runner.agent.timing import (
    append,
    format_step,
    format_totals,
    totals_summary,
)
from handoff_runner.agent.tools import ToolExecutor
from handoff_runner.plugin_api import ProviderContext, ProviderResult
from handoff_runner.providers.common import LineEmitter
from handoff_runner.visibility import detail_level


def run_agent_loop(
    ctx: ProviderContext,
    client: Any,
    *,
    system_prompt: str = "",
    capture: list[str] | None = None,
    read_only: bool = False,
) -> ProviderResult:
    """Run one handoff through the local tool loop.

    The provider owns the endpoint/client; this helper owns the messages, the
    sandboxed executor, the approval bridge, and the result mapping so both
    local engines behave identically.
    """
    try:
        content = ctx.read_handoff()
    except OSError as exc:
        return ProviderResult("failed", None, f"Could not read handoff: {exc}")

    messages: list[dict[str, Any]] = []
    if system_prompt.strip():
        messages.append({"role": "system", "content": system_prompt.strip()})
    messages.append({"role": "user", "content": content})

    partial = None
    if detail_level(ctx.options) == "verbose":
        partial = lambda text: ctx.log_partial(text, "stdout")
    emitter = LineEmitter(ctx.log, capture, on_partial=partial)
    executor = ToolExecutor(
        ctx.workdir,
        handoff_dir=ctx.path.parent,
        read_only=read_only,
        options=ctx.options,
        process_runner=ctx.run_process,
        stop_event=ctx.stop_event,
        log=ctx.log,
        deadline=ctx.deadline,
        item=ctx.item,
        file_path=ctx.path,
        on_tool_event=ctx.emit_tool_event,
    )
    level = detail_level(ctx.options)
    timing_total: dict[str, Any] = {}
    on_step = None
    on_timing = None
    if level in {"normal", "verbose"}:
        on_step = lambda step, total: ctx.log(f"· step {step}/{total}", "system")

        def on_timing(step: int, timing: dict[str, Any]) -> None:
            append(timing_total, timing)
            ctx.log(format_step(step, timing), "system")

    reasoning = None
    if level == "verbose":
        reasoning = LineEmitter(lambda text: ctx.log(text, "thinking"), None)
    loop = AgentLoop(
        client,
        executor,
        max_steps=ctx.max_steps,
        deadline=ctx.deadline,
        stop_event=ctx.stop_event,
        on_text=emitter.feed,
        on_step=on_step,
        on_timing=on_timing,
        on_reasoning=reasoning.feed if reasoning else None,
        approval=ctx.request_approval,
        approve_all=ctx.approval_mode == "always",
        approval_timeout=300.0,
    )
    result = loop.run(messages)
    if reasoning is not None:
        reasoning.finish()
    emitter.finish()
    totals = format_totals(totals_summary(timing_total))
    if totals:
        ctx.log(totals, "system")

    if result.status == "cancelled":
        return ProviderResult("cancelled", None, result.note or "Stopped by user")
    if result.status == "success":
        return ProviderResult("success", 0, result.note)
    return ProviderResult("failed", None, result.note or "Agent loop failed")
