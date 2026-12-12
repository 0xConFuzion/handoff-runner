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
from handoff_runner.performance import emit_timing, probes
from handoff_runner.plugin_api import ProviderContext, ProviderResult
from handoff_runner.providers.common import LineEmitter
from handoff_runner.visibility import detail_level


def _local_engine(options: dict[str, Any]) -> bool:
    """Only the managed llama.cpp engine exposes a context window and KV stats."""
    return str((options or {}).get("engine") or "") == "local"


def context_window(options: dict[str, Any]) -> int | None:
    """The configured llama.cpp context size, when it is usable."""
    if not _local_engine(options):
        return None
    try:
        value = int((options or {}).get("llama_ctx") or 0)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def kv_cache_pct(ctx: ProviderContext) -> float | None:
    """KV-cache fill from llama-server's metrics, local engine only.

    Every step of every engine calls this, so a non-local engine returns
    immediately and a missing/unresponsive server is treated as unavailable.
    """
    if not _local_engine(ctx.options):
        return None
    llama = getattr(ctx, "llama", None)
    if llama is None:
        return None
    try:
        status = llama.status() or {}
        if str(status.get("state") or "") not in {"running", "starting"}:
            return None
        metrics = probes.llama_metrics(status.get("port"))
    except Exception:  # noqa: BLE001 - telemetry must never break a run
        return None
    ratio = (metrics or {}).get("kv_cache")
    if isinstance(ratio, bool) or ratio is None:
        return None
    try:
        value = float(ratio)
    except (TypeError, ValueError):
        return None
    if value < 0:
        return None
    return round(min(1.0, value) * 100.0, 1)


def context_payload(
    ctx: ProviderContext,
    *,
    step: int,
    model: str,
    role: str,
    timing: dict[str, Any],
    window: int | None = None,
    kv_pct: float | None = None,
) -> dict[str, Any] | None:
    """Build the runner context event for one turn, or None without data."""
    prompt = timing.get("prompt_tokens")
    completion = timing.get("completion_tokens")
    tokens = timing.get("context_tokens")
    if tokens is None and (prompt is not None or completion is not None):
        tokens = int(prompt or 0) + int(completion or 0)
    if tokens is not None and not isinstance(tokens, bool):
        try:
            tokens = max(0, int(tokens))
        except (TypeError, ValueError):
            tokens = None
    else:
        tokens = None
    if tokens is None and kv_pct is None:
        return None
    return {
        "run_id": ctx.run_id,
        "item_id": ctx.item.get("id"),
        "step": step,
        "model": model,
        "role": role,
        "context_tokens": tokens,
        "context_window": window,
        "kv_cache_pct": kv_pct,
    }


def _model_label(value: Any) -> str:
    """Turn a model path into the short name the UI shows."""
    text = str(value or "").strip()
    if not text:
        return ""
    if "/" in text or "\\" in text:
        return text.replace("\\", "/").rsplit("/", 1)[-1]
    return text


def _llama_model(llama: Any) -> str:
    try:
        return str(llama.status().get("model") or "")
    except Exception:  # noqa: BLE001 - telemetry must never break a run
        return ""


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
        task_supervisor=ctx.task_supervisor,
        tool_sources=getattr(ctx, "tool_sources", None) or [],
    )
    level = detail_level(ctx.options)
    timing_total: dict[str, Any] = {}
    on_step = None
    if level in {"normal", "verbose"}:
        on_step = lambda step, total: ctx.log(
            f"· step {step}" if total <= 0 else f"· step {step}/{total}",
            "system",
        )

    role = "plan" if ctx.options.get("_plan_pass") else "code"
    model = _model_label(
        ctx.options.get("_effective_model")
        or ctx.item.get("model")
        or _llama_model(ctx.llama)
    )
    window = context_window(ctx.options)

    def on_timing(step: int, timing: dict[str, Any]) -> None:
        append(timing_total, timing)
        if level in {"normal", "verbose"}:
            ctx.log(format_step(step, timing), "system")
        kv_pct = kv_cache_pct(ctx)
        payload = context_payload(
            ctx, step=step, model=model, role=role, timing=timing,
            window=window, kv_pct=kv_pct,
        )
        if payload is not None:
            try:
                ctx.report_context(payload)
            except Exception:  # noqa: BLE001 - the runner view must not fail a run
                pass
        emit_timing(
            {
                "run_id": ctx.run_id,
                "item_id": ctx.item.get("id"),
                "step": step,
                "model": model,
                "role": role,
                **{key: timing.get(key) for key in (
                    "wall_ms",
                    "ttft_ms",
                    "prompt_tokens",
                    "completion_tokens",
                    "context_tokens",
                    "prefill_ms",
                    "decode_ms",
                    "prefill_tps",
                    "decode_tps",
                )},
                "context_window": window,
                "kv_cache_pct": kv_pct,
            }
        )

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
