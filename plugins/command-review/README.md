# Command Review

A `service` plugin that reviews shell commands before the approval prompt is
answered. It is disabled by default; enable it in **Plugins → Services**.

## Two stages

1. **Deterministic judge** (no model). Parses with `shlex`, rejects shell
   features it does not model (pipes, redirects, substitutions, globs, env
   assignments), classifies the program, and checks every path-like argument
   against the working directory. A read-only command is allowed only when
   every option it uses is modeled read-only; options that can execute
   programs, write files, or reach the network — `rg --pre`, `sort -o`,
   `find -exec`/`-fls`, `jq -f`, `date -s`, mutating `git branch`/`tag`/
   `remote` forms — are escalated, and unmodeled options are escalated too.
   Destructive, network, and unknown commands are escalated; writes are
   allowed only when enabled and every target resolves inside the working
   directory.
2. **Local model reviewer** (optional). Only for commands the judge could not
   settle. Rates risk / authorization / correctness and returns strict JSON.
   It never auto-allows in `auto` mode.

If no local model is running, stage 2 is skipped and the approval simply falls
back to you.

## Modes

| `review_mode` | Behavior |
| --- | --- |
| `off` | Nothing is reviewed |
| `advise` (default) | A verdict is published; you decide |
| `auto` | The deterministic judge may allow proven-safe commands or deny proven-dangerous ones, up to `auto_max_per_run`. Anything uncertain still asks you. |

`allow_workdir_writes` extends the allow rule to writes and build/test steps
whose targets stay inside the working directory. It is off by default.

## Failure triage

When `triage_failures` is on, a failed `run_command` gets a one-line
explanation (deterministic first, model-enhanced when available) published as a
`review` event and shown in the service status.

## Safety

- The judge never auto-allows a command it could not fully parse.
- `too_destructive` commands are never auto-allowed.
- Model timeouts, malformed JSON, or an unreachable server fall back to you.
- Verdicts are appended to `data/command-review-audit.jsonl` when
  `audit_verdicts` is on.
- The sandbox remains the real boundary; this plugin only decides when to
  interrupt you.

## Web client

Verdicts appear on the approval card: a badge with the decision (allow /
deny / escalate), the risk, confidence, and source (deterministic judge or
local model), and the reason. A delayed model verdict updates the card only
while the same approval is still pending; it never leaks into a later
approval. The plugin row under **Plugins → Services** shows review health:
reviewed / auto-allowed / auto-denied / escalated counts, model availability,
the last verdict, the last triage, and errors — without exposing command
text.
