<p align="center">
  <img src="static/img/logo-256.png" width="104" alt="Handoff Runner">
</p>

# Handoff Runner

**Run your markdown handoffs in order, through any coding agent, and watch every step live.**

Handoff Runner is a small local web app that turns a folder of markdown handoff documents into an ordered, observable agent pipeline. Arrange the queue, press run, and each handoff streams into a live terminal - with sub-steps, per-step models, approvals, backups, and a full history when you need them.

No accounts, no cloud service, no frontend build step. Flask, SQLite, and a browser.

**Current version:** 1.7.0 · **[Documentation](docs/README.md)**

---

## Why this exists

Coding agents do their best work on small, explicit handoffs: survey the repo, plan the change, implement it, verify it. Running that chain by hand means shuttling files around, losing track of what already ran, and having no record of what the model did.

Handoff Runner keeps that workflow in one local window - a queue you control, engines you choose, and every run recorded.

## Highlights

- **An ordered queue with real sub-steps.** Drop in `.md` handoffs, reorder them, and run the whole queue or a single row. A handoff can expand into sequential sub-steps, each with its own model override.
- **Five engines, one workflow.** Safe preview, OpenCode Go, any custom CLI, managed local llama.cpp, or an existing OpenAI-compatible server. Swap engines without changing your handoffs, give plan-then-code runs a separate, faster planning model on any engine, and keep per-machine model paths in a gitignored profile file.
- **A live runner.** Streamed terminal output, step and file progress, tool activity, stop/retry controls, per-step token and timing lines (wall time, prefill/decode, tok/s), and per-step retry when something fails.
- **History you can use.** Every run with its full log, per-file notes, lazy-loaded detail, export, re-run, and deletion.
- **Safety that's explicit.** Path confinement, optional bubblewrap isolation, per-step backups, and three tool-approval modes.
- **Pluggable by design.** Providers, importers, workflows, background services, and MCP tool sources live in `plugins/` behind a simple manifest - including the bundled Watchdog that can notify you when a run needs attention.

## Quick start

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
./run.sh
```

At startup the app prints a **first-run URL** and opens it in your browser:

```text
  Handoff Runner 1.7.0
  http://127.0.0.1:8765

  First run: open this URL to sign in (single-use, expires in a few minutes):
  http://127.0.0.1:8765/first-run?bootstrap=<token>
```

Opening that one-time link signs the browser in. Every API call - including
reads - then requires the resulting session, so the coding agents the app runs
cannot drive it. If you missed the link, restart the app to print a fresh one.
Handoffs live in `./handoffs/`; runtime data (queue, history, backups) lives in
`./data/`.

```bash
./run.sh --no-open          # don't launch a browser
./run.sh --port 9000        # use a different port
./run.sh --host 0.0.0.0     # listen on every interface (read LAN below)
./run.sh --host 0.0.0.0 --allow-host mynas.lan   # deliberate LAN opt-in
```

LAN exposure is opt-in: binding `0.0.0.0` alone still rejects every Host
except loopback names. Approve the hostnames/IPs you actually use with
`--allow-host` (repeatable) or `HANDOFF_ALLOWED_HOSTS=host1,host2`; each
visitor still needs the one-time first-run sign-in.

Sample handoffs are included - try the whole flow safely with the **Preview (cat)** engine, which only prints each file.

Prefer containers? `docker compose up --build` - see [docs/docker.md](docs/docker.md) for the bare and Vulkan images and what changes inside Docker.

## Engines at a glance

| Engine | What it does | Good for |
| --- | --- | --- |
| **Preview (cat)** | Streams the handoff without a model or command | Dry runs, queue checks |
| **OpenCode Go** | Runs through the OpenCode CLI with a paid Go subscription | Frontier coding models |
| **Custom CLI** | Any command template with shell-quoted placeholders | Claude Code, Codex, Aider, wrappers |
| **Local llama.cpp** | Managed `llama-server` + GGUF models, GPU-aware install | Fully local runs |
| **Local API** | Existing OpenAI-compatible server | LM Studio, Ollama, vLLM |

Full setup for each engine: [docs/engines.md](docs/engines.md).

## Safety first

This app executes commands on your machine. Treat handoffs as code.

- **Operator-only control API.** The app signs in through a single-use first-run URL printed at startup; every API and SSE endpoint requires that browser session, so the agents it runs can neither read nor steer the app. Keep it on `127.0.0.1`; LAN exposure is a deliberate `--allow-host` opt-in on top of that session.
- **Approval modes.** `auto_safe` (default) asks before writes and commands; `always` asks for every tool; `never` runs unattended.
- **Confinement.** With bubblewrap installed, commands can only write inside the working directory; the app's own code and plugins are mounted read-only there too.
- **Backups.** Every handoff - and every sub-step by default - is snapshotted before it runs.
- **Preview engine.** Validate queue order, streaming, and history without invoking a model.

More: [docs/settings.md](docs/settings.md).

## Plugins

Open **Plugins** in the top bar to enable, configure, and inspect extensions.

- **Providers** run handoffs, **importers** turn documents into queue items, **workflows** run before or after each handoff, and **services** run in the background. The bundled **Watchdog** can notify Slack, Discord, Telegram, Pushover, Opsgenie, PagerDuty, Gotify, or a webhook, and optionally stop a stuck run or retry a failed one.
- External extensions live in `plugins/<id>/` with a `plugin.json` manifest. Drop one in, press **Reload plugins**, and configure it.
- Plugins are trusted local Python code. There is no remote marketplace or auto-install.
- Contracts and examples: [docs/plugins.md](docs/plugins.md).

## Development

Requirements: Python 3.10+ and Flask 3.x. Everything else is optional (OpenCode CLI, a llama.cpp build, a GGUF model, bubblewrap).

```text
app.py          Flask app, JSON API, SSE stream, entry point
handoff_runner/ core: config, sandbox, backups, store, runner, plugins, importers, engines
plugins/        bundled OpenCode, Markdown Tasks, plan-then-code, Watchdog, Hugging Face, ModelScope, extensions
templates/      index.html
static/         app.css, app.js, img/ (logo and icons)
tests/          pytest unit and Playwright end-to-end tests
handoffs/       your markdown handoffs (samples included)
data/           app.db, backups/, transient substep prompts
models/         optional GGUF models
docs/           user, operator, and API documentation
```

Run the tests:

```bash
.venv/bin/pytest                # unit + API tests
.venv/bin/pytest -m e2e          # Playwright end-to-end (needs `playwright install chromium`)
```

Every test builds its own database and files in a temp directory; no project data is touched.

## Documentation

- [Documentation index](docs/README.md)
- [Getting started](docs/getting-started.md)
- [Engines](docs/engines.md)
- [Queue, runner, and history](docs/queue-and-runs.md)
- [Settings and safety](docs/settings.md)
- [Keyboard shortcuts](docs/keyboard-shortcuts.md)
- [Plugins and extension API](docs/plugins.md)
- [API reference](docs/api.md)
- [Architecture](docs/architecture.md)
- [Troubleshooting](docs/troubleshooting.md)

---

The UI is a thin client over a small JSON API - see [docs/api.md](docs/api.md) if you want to script it.
