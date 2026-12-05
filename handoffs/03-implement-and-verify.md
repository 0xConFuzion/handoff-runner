# 03 · Implement and verify

## Context

The previous handoff produced a plan for one small, safe improvement. The
working directory is clean and ready for the change.

## Goal

Carry out the plan, then verify it.

1. Make the change, keeping the diff focused and readable.
2. Update or add tests where it makes sense.
3. Run the relevant checks (tests, linter, or a manual smoke test).
4. If something fails, fix it or back the change out and say so.

## Constraints

- Do not touch files that the plan did not call out unless strictly necessary.
- Leave the codebase in a working state — no half-finished refactors.
- Commit nothing; this environment may not even be a git repository.

## Output

A short completion report with:

- What changed and why.
- The exact commands you ran to verify it.
- Anything you deliberately left undone.
