"""Bundled git-branch-per-run workflow plugin.

The first item of a run moves the working directory onto
``<prefix>run-<run_id>-<slug>``. Later items and retries reuse the branch that
already exists for the run, so one run never scatters its work across several
branches. The plugin never fails a run: outside a git repository, or when git
is unavailable, it logs a warning and lets the handoff continue.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from handoff_runner.plugin_api import BaseWorkflow, WorkflowContext

MAX_SLUG = 40
GIT_TIMEOUT = 30


def _slug(text: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return value[:MAX_SLUG].strip("-") or "handoff"


def branch_prefix(raw: object) -> str:
    """Normalise a configured prefix such as ``agent/`` into valid segments."""
    segments = [_slug(part) for part in str(raw or "").split("/") if part.strip()]
    return "/".join(segments)


def branch_name(prefix: str, run_id: int, filename: str) -> str:
    name = f"run-{run_id}-{_slug(Path(filename).stem)}"
    return f"{prefix}/{name}" if prefix else name


def _git(workdir: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(workdir),
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT,
        check=False,
    )


class GitBranchPerRunWorkflow(BaseWorkflow):
    id = "git-branch-per-run"
    name = "Git branch per run"
    version = "1.0.0"
    description = "Switch the working directory onto a dedicated branch for every run."
    hooks = ["before_item"]
    config_schema = [
        {
            "key": "branch_prefix",
            "label": "Branch prefix",
            "type": "text",
            "default": "agent/",
        },
    ]

    def before_item(self, ctx: WorkflowContext, config: dict) -> None:
        if ctx.stop_event.is_set():
            return None
        workdir = Path(ctx.workdir)
        run_id = int((ctx.run or {}).get("id") or 0)
        prefix = branch_prefix(config.get("branch_prefix") or "agent/")
        run_prefix = f"{prefix}/run-{run_id}-" if prefix else f"run-{run_id}-"
        desired = branch_name(prefix, run_id, ctx.item.get("filename") or ctx.path.name)

        try:
            inside = _git(workdir, "rev-parse", "--is-inside-work-tree")
            if inside.returncode != 0:
                ctx.log("Git branch per run: working directory is not a git repository; skipping.")
                return None

            current = _git(workdir, "rev-parse", "--abbrev-ref", "HEAD")
            if current.returncode == 0 and current.stdout.strip().startswith(run_prefix):
                return None

            existing = _git(
                workdir, "branch", "--list", "--format=%(refname:short)", f"{run_prefix}*"
            )
            branches = [
                line.strip()
                for line in existing.stdout.splitlines()
                if line.strip()
            ] if existing.returncode == 0 else []
            branch = sorted(branches)[0] if branches else desired

            exists = _git(workdir, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")
            if exists.returncode == 0:
                result = _git(workdir, "switch", branch)
            else:
                result = _git(workdir, "switch", "-c", branch)
        except (OSError, subprocess.SubprocessError) as exc:
            ctx.log(f"Git branch per run: git is unavailable ({exc}); skipping.")
            return None

        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()
            ctx.log(f"Git branch per run: could not switch to {branch}: {detail}")
            return None
        ctx.log(f"Working on branch {branch}")
        return None


WORKFLOW = GitBranchPerRunWorkflow()
