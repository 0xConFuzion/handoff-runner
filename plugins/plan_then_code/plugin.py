"""Bundled plan-then-code workflow plugin."""
from __future__ import annotations

from pathlib import Path

from handoff_runner.plugin_api import BaseWorkflow, WorkflowContext, WorkflowResult

PLAN_SYSTEM_PROMPT = (
    "You are a read-only planning agent. Never modify files. Study the handoff "
    "and reply with a self-contained markdown handoff document for a coding "
    "session, including goal, ordered steps, files to touch, and verification."
)

PLAN_PROMPT = """You are running a planning session only. Do not modify, create, or delete project files. Explore the repository read-only if you need to.

Read the handoff below and produce a new markdown handoff document for a coding session. The new document must be self-contained and include:
- a short title
- the goal and relevant context
- concrete, ordered implementation steps
- the files or areas likely to change
- how to verify the change

Return only the markdown document. Do not wrap it in code fences and do not add commentary before or after it.

--- BEGIN HANDOFF {filename} ---
{content}
--- END HANDOFF ---
"""


class PlanThenCodeWorkflow(BaseWorkflow):
    id = "plan-then-code"
    name = "Plan then code"
    version = "1.0.0"
    description = "Run a read-only planning pass, save the generated handoff, then execute it."
    hooks = ["before_item"]

    def before_item(self, ctx: WorkflowContext, config: dict) -> WorkflowResult | None:
        try:
            content = ctx.path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return WorkflowResult(error=f"could not read the handoff: {exc}")
        prompt = PLAN_PROMPT.format(filename=ctx.item["filename"], content=content)
        data_dir = str(ctx.options.get("data_dir") or "").strip()
        root = Path(data_dir).expanduser() if data_dir else Path(ctx.path.parent)
        prompt_dir = root / "plan-prompts"
        run_id = ctx.run.get("id") if ctx.run else 0
        prompt_path = prompt_dir / f"run-{run_id}-item-{ctx.item['id']}.md"
        try:
            prompt_dir.mkdir(parents=True, exist_ok=True)
            prompt_path.write_text(prompt, encoding="utf-8")
        except OSError as exc:
            return WorkflowResult(error=f"could not prepare the planning prompt: {exc}")

        ctx.log("Planning session started (read-only)…", "system")
        capture: list[str] = []
        try:
            result = ctx.execute_provider(
                prompt_path,
                system_prompt=PLAN_SYSTEM_PROMPT,
                read_only=True,
                capture=capture,
            )
        finally:
            try:
                prompt_path.unlink(missing_ok=True)
            except OSError:
                pass
        if result.status != "success":
            return WorkflowResult(error=result.note or f"planning {result.status}")
        text = "\n".join(capture).strip()
        if not text:
            return WorkflowResult(error="the planning session produced no output")
        ctx.log(f"Planning complete · {len(text)} characters", "system")
        try:
            path = ctx.write_plan_handoff(text)
        except Exception as exc:  # noqa: BLE001
            return WorkflowResult(error=f"could not save the plan handoff: {exc}")
        ctx.log(f"Code handoff created: {path}", "system")
        return WorkflowResult(execute_path=path, note=f"Plan → {path.name}")


WORKFLOW = PlanThenCodeWorkflow()
