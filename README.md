# Handoff Runner

A small local web app for running ordered markdown **handoff** files through an
AI coding agent. Put your handoffs in a folder, arrange the order, press run,
and watch each one stream live. Every run is saved to history with its full
output.

No accounts, no cloud service, no frontend build step — just Flask, SQLite, and
a browser.

**Current version:** 1.7.0 · **[Documentation](docs/README.md)**

---

## Why this exists

Coding agents work best when a larger job is broken into small, explicit
handoffs: survey the repository, plan the change, implement it, verify it. But
running that chain by hand means copying files around, losing track of what
already ran, and having no record of what the model did.

Handoff Runner keeps that workflow in one local window:

- A **queue** of markdown files in a deliberate order.
- **Task import**: turn a markdown plan or checklist into individual queue
  items, with a preview before anything is written.
- Multiple providers: a safe preview, OpenCode Go (bundled plugin), any custom
  CLI, a managed local llama.cpp server, or an existing local OpenAI-compatible
  API. Providers, importers, workflows, and background services are pluggable;
  the queue and safety model stay core.
- A **live runner** with steps, progress, a terminal, and stop/retry controls.
- **History** with every run, per-file notes, full logs, export, and re-run.
- Optional **backups** and **bubblewrap confinement** so agent changes are
  recoverable and contained.

---

## Quick start

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
./run.sh
```

The app opens at **http://127.0.0.1:8765**. Handoffs live in `./handoffs/`;
runtime data (the SQLite queue/history database) lives in `./data/`.

Useful flags:

```bash
./run.sh --no-open          # don't launch a browser
./run.sh --port 9000        # use a different port
./run.sh --host 0.0.0.0     # reachable from other machines (see Safety)
```

Three sample handoffs are included. They are written so you can try the whole
flow safely with the **Preview (cat)** runner, which only prints each file.

---

## The interface

### Queue

- Add `.md` files by dropping them anywhere on the page, choosing them from the
  file picker, or composing a new handoff in the app.
- **Import tasks** from a markdown plan or checklist. The preview shows the
  detected tasks, their source lines, and their sections; add one task or a
  selection, and each task becomes its own handoff. Choose **Add as sub-steps**
  instead to write one combined handoff that runs as a set of sub-steps.
- Toggle **Steps** on a row (the spark icon, shown with a `Steps` badge) to run
  that handoff as sequential sub-steps. The chevron opens a read-only preview of
  the detected tasks, their source line ranges, and (when enabled) a model field
  per task. A file with fewer than two detected tasks still runs as one step.
- Drag rows to reorder, or use the up/down buttons. `Alt+↑` / `Alt+↓` also work
  from a focused row.
- Each row shows the file title, size, edit age, and **last run** status. A
  `Changed` badge appears after a handoff is edited following a run.
- Pause a handoff with its switch. Run the enabled queue from the top bar or run
  one row directly.
- Filter the queue with the search box. The empty-state actions are fully
  wired, including choosing files and composing a new handoff.

### Runner

- The runner is a viewport-bound workspace: the terminal scrolls internally and
  the page does not grow with the log.
- Use the terminal toolbar to toggle timestamps, toggle line wrapping, copy all
  output, download the current log, or clear the visible view.
- **Auto-scroll** can be paused by scrolling up; a “Jump to latest” pill appears
  when new output arrives.
- Failed and skipped steps show their note inline.
- A handoff in **Steps** mode appears as a parent row with indented child steps.
  The runner reports progress in both steps and files, and only one step runs at
  a time. A failed step skips the rest of that handoff and marks the parent
  failed; **Stop on failure** then decides whether later handoffs run.
- **Retry failed** retries only the failed items: a failed sub-step is retried on
  its own, a failed single handoff as a whole. Tick **Whole handoff** to rerun
  every step of the affected files instead, which is safer when steps depend on
  each other. **Run again** reruns the whole run.
- The browser tab title updates while a run is active, and a browser
  notification is sent when a run finishes while the tab is hidden (after
  permission is granted once).

### History

- Search by run id, status, engine, command, date, or handoff filename.
- Filter by status with the All / Success / Failed / Cancelled chips.
- Open a run for a summary, working directory, per-item durations, and lazy
  loading of each item's log.
- Export a run as a `.log` file, re-run its files, or delete a single run.
- Clear all history from the page head; it is disabled while a run is active.

### Settings

- Engine, workspace, safety, local-model, and system sections.
- A sticky save bar keeps **Save** and **Discard** available while scrolling.
  Unsaved changes are guarded when switching tabs or closing the page, and Run
  asks whether to save first.
- `Ctrl`/`Cmd` + `S` saves settings.
- Safety settings are explicit: `--auto` requires confirmation and is marked
  unsafe; bubblewrap availability is shown before trusting the confinement
  toggle.
- The System card shows the app version, data/backups paths, backup size, and
  sandbox availability.
- Advanced local-model fields are folded under **Advanced model options**.

### Keyboard shortcuts

| Shortcut | Action |
| -------- | ------ |
| `Ctrl/Cmd` + `Enter` | Run the enabled handoffs |
| `Ctrl/Cmd` + `.` | Stop the active run |
| `Ctrl/Cmd` + `S` | Save settings |
| `Alt` + `↑` / `↓` | Move the focused handoff |
| `Enter` / `Space` | Preview a focused handoff |
| `R` | Run the focused handoff |
| `Delete` | Delete a focused handoff (with confirmation) |
| `?` | Open the shortcuts dialog |
| `Esc` | Close a dialog |

Press `?` in the app for the same list.

---

## Providers

Pick an engine under **Settings → Execution engine**.

### Preview (cat)

Streams the handoff file without running a model or command. This is the safest
way to validate queue order, backups, streaming, and history.

### OpenCode Go — bundled plugin

Runs each handoff through the [OpenCode](https://opencode.ai) CLI using a model
from a paid **opencode-go** subscription. OpenCode is shipped as a bundled
provider plugin and can be disabled in **Plugins**.

- Requires `opencode` on your `PATH` (or set its full path in Settings) and a
  signed-in account. Check with `opencode auth list`.
- The model list is read from `opencode models` and filtered to the
  `opencode-go` provider. You can type any `provider/model` by hand if you want
  a different provider.
- When **Plan first, then code** is enabled, the **Plan agent** field (default
  `plan`) is used for the read-only first pass; the regular **Agent** field is
  used for the code pass.
- Commands are built as:

  ```text
  opencode run --model <model> [--agent <agent>] [--auto] <handoff text>
  ```

  With **Attach file** enabled it passes `--file <path>` and a short instruction
  instead of inlining the whole document — better for long handoffs.

**Live output.** Turn on **Settings → Workspace → Stream OpenCode output in a
terminal** when the CLI's progress does not appear until the run finishes. It
runs the CLI under a pseudo-terminal so it flushes as it works. Leave it off if
the output looks noisy with terminal control characters.

### Custom CLI

Any command that reads a handoff. Placeholders are substituted and **shell
quoted** for you:

| Placeholder   | Value                                            |
| ------------- | ------------------------------------------------ |
| `{file}`      | Absolute path to the handoff markdown file       |
| `{filename}`  | File name only                                   |
| `{content}`   | Full file contents                               |
| `{dir}`       | Directory containing the handoff                 |
| `{workdir}`   | The configured working directory                 |

Examples:

```bash
cat {file}                                  # safe preview
claude -p {content}                         # Claude Code
codex exec {content}                        # Codex
aider --message {content}                   # Aider
```

Use **Preview command** in Settings to see the exact shell-quoted command for
the first queued handoff without executing anything.

The process also receives these environment variables:

```text
HANDOFF_FILE, HANDOFF_FILENAME, HANDOFF_DIR, HANDOFF_RUN_ID, HANDOFF_ITEM_ID
```

Commands run through `/bin/bash` in the configured **working directory**. Their
combined stdout/stderr streams into the Runner tab line by line.

### Local llama.cpp

Runs a GGUF model on this machine through a managed `llama-server` process.

The app can install llama.cpp for you:

1. Open **Settings → Local llama.cpp**.
2. The toolchain card detects the OS and GPU and recommends a compatible build:
   CPU, Vulkan (NVIDIA/AMD/Intel), CUDA 12/13 (NVIDIA), ROCm (AMD), or Metal
   (macOS).
3. Press **Download llama.cpp**. The asset is downloaded from the official
   GitHub release, verified with SHA-256, extracted under
   `data/tools/llama.cpp/`, and tested with `--version` and `--list-devices`.
4. GPU installs set **GPU layers** to `99`; CPU installs set it to `0`.

You can still point the binary field at an existing `llama-server` instead.

For models:

- Press **Browse Hugging Face models** to search public GGUF repositories, view
  file sizes/quantizations, see a VRAM fit estimate, and download with progress,
  resume, and checksum verification.
- Or place `.gguf` files in `./models/` and press **Scan models**.

Press **Start** to load the model. It stays warm between runs until you stop it
or the app exits.

Each handoff is sent as a user message to the server's OpenAI-compatible
`/v1/chat/completions` endpoint and streamed back token by token. The system
prompt, temperature, and max tokens are configurable.

### Local API

Use an existing OpenAI-compatible server instead of managing llama.cpp:

- LM Studio
- Ollama (`/v1` endpoint)
- vLLM
- an existing llama.cpp server

In **Settings → Local API**:

1. Set the base URL, for example `http://127.0.0.1:1234` or
   `http://127.0.0.1:11434`.
2. Press **Load models** to query `/v1/models`, or type a model id manually.
3. Optionally add an API key. It is stored server-side and never returned to
   the browser.
4. Tune the system prompt, temperature, and max tokens.

Handoffs stream from `{base}/v1/chat/completions`. The Local API engine works
with both SSE and NDJSON streaming responses.

### Local tool loop

The Local API and Local llama.cpp engines can edit files and run commands
through a bounded agent loop:

- **Reads** — `read_file`, `list_dir`, `search_files`.
- **Writes** — `write_file`, `edit_file` (atomic, confined to the working
  directory; the handoff folder is read-only).
- **Commands** — `run_command`, under the same sandbox and process supervisor as
  queue runs.

Configure it in **Settings → Workspace**:

| Setting | Default | Meaning |
| --- | --- | --- |
| **Max tool steps** | `25` | Tool-call steps per handoff (`0` = unlimited) |
| **Tool approval** | `auto_safe` | `auto_safe` asks before writes/commands; `always` asks for every tool; `never` is unattended |

The **Live output detail** setting controls what the model's working shows in
the Runner terminal:

| Detail | What appears in the Runner terminal |
| --- | --- |
| **Quiet** | Final answer text plus write/edit/command tool lines. |
| **Normal** (default) | Adds read-only tool lines (`→ read_file · path`, `← read N lines`) and `· step N/M` markers. |
| **Verbose** | Adds reasoning/thinking lines and token-level partial lines while the model writes. |

Partial lines are live previews only and are never saved to history — only
complete lines are.

When approval is needed, the Runner shows the tool name, arguments or exact
command, and **Allow**, **Allow for this run**, and **Deny**. **Allow for this
run** only changes the active run in memory; the saved setting is untouched. A
denial is returned to the model as `Denied by user.`, and the item fails with
`tool call denied` if no later tool succeeds.

Tool activity appears in the live output as `→ tool · target` and
`← result` lines. The plan-then-code planning pass runs with a read-only tool
executor, so writes are rejected while `run_command` still obeys the approval
mode.

> **Security:** `never` lets a local model modify files and run commands without
> asking. Use it only on handoffs and workspaces you trust. Model output is
> untrusted input: tool names and arguments are schema-validated, paths are
> confined, and commands are sandboxed, but the sandbox limits filesystem writes,
> not network access.

### Tool-loop troubleshooting

- **The model answers without using tools.** Check that the server supports
  native tool calls. For llama.cpp, run `llama-server` with `--jinja` and a
  tool-capable chat template. LM Studio, vLLM, and Ollama `/v1` usually work.
- **The server rejects `tools` with HTTP 400.** The app retries once without
  tools and parses common textual formats (Qwen, Hermes, Mistral, Llama). If the
  model writes prose and a tool example together, the example is not executed.
- **`tool step limit reached`.** Raise **Max tool steps** or split the handoff.
- **`no progress`.** The model repeated the same tool call three times. Reword
  the handoff or raise the step limit.
- **`tool call was truncated`.** Raise **Max tokens** or ask for a smaller step.
- **The approval prompt never appears.** Confirm the run is using a local
  engine, `tool_approval_mode` is not `never`, and the browser is connected to
  `/api/run/stream` (the Live badge in the top bar).
- **`run_command` cannot write files.** The run is in a read-only planning pass,
  or bubblewrap is enforcing the working-directory boundary.

---

## Plan-then-code mode

Enable **Settings → Workspace → Plan first, then code** to give each handoff two
passes:

1. **Plan (read-only).** The engine runs a planning session first. With the
   OpenCode engine it uses the configured **Plan agent** (default `plan`), which
   is read-only. With bubblewrap enabled the working directory is mounted
   read-only for this phase, so an unexpected tool call cannot modify files.
   The planner is asked to return a complete markdown handoff.
2. **Code.** The plan is saved as a new handoff in your handoff folder
   (`plan-<timestamp>-<name>.md`) and immediately executed as the code session,
   using the normal agent/command.

Generated handoffs are added to the queue but left **disabled**, so a later
**Run queue** does not repeat the work. Enable one manually if you want to run
it again, and delete ones you do not need.

With the Custom CLI, Local API, or local llama.cpp engines, the same plan prompt
drives phase one. The local tool loop also runs the planning pass with a
read-only executor: `write_file` and `edit_file` are rejected, and `run_command`
uses the sandbox's read-only mode. If bubblewrap is unavailable, the prompt
still asks the model not to edit files, but the filesystem guarantee is weaker.

---

## Queue behaviour

- Handoffs are every `.md` file in the handoff folder.
- **Drag** a row to reorder; the order is persisted. Up/down buttons and
  `Alt+↑` / `Alt+↓` work too.
- The toggle (or the checkbox) includes or pauses a file. **Run** runs the
  enabled files top to bottom.
- **Run** on a single row runs just that handoff.
- Each row shows the most recent run state and whether the file changed since
  that run. The metadata is derived from the run history, so no extra state file
  is needed.
- Adding files: drop them anywhere on the page, choose them, or compose one with
  **New handoff**. The picker accepts `.md` files.
- **Stop on failure** halts the queue after a failed handoff; otherwise the rest
  still run. Remaining files are marked skipped.
- The per-file timeout kills a stuck process (default 30 minutes; `0` disables).

## Importing tasks

Press **Import tasks** in the queue. Choose a `.md` file, paste markdown, load
one of the queued handoffs, or fetch a public URL. The **Markdown Tasks**
importer previews what it found:

- checkboxes (`- [ ] Task`) win over numbered lists, which win over `##`
  sections;
- nested list items stay in the parent task's body;
- completed `[x]` tasks are shown but skipped by default;
- fenced code and YAML front matter are ignored during detection;
- **Whole document** turns the source into one handoff instead.

Nothing is written until you add tasks. Each selected task is saved as a new
`.md` handoff with a source/line note, then appended to the queue. Imported
handoffs are enabled by default; the importer settings can add them paused.
Sources are limited to 5 MB / 20,000 lines.

If an AI is reformatting a messy document for you, this short prompt works well:

```text
Reformat the document below as a markdown task list for Handoff Runner.
Use one top-level checkbox per task, with a short imperative title:

- [ ] Short task title
  Relevant detail, constraints, and verification steps.

Keep code fences and links intact. Do not nest checkboxes under checkboxes;
put shared context under a heading above the list. Return only the markdown.

--- DOCUMENT ---
<paste the document here>
```

## Runner and history

- **Runner** shows the current file, a progress bar, elapsed time, a per-file
  checklist with inline failure notes, and a live terminal. **Stop** cancels the
  active process (or a model load) and marks the run cancelled.
- **History** keeps every run with status, duration, engine, per-file notes, and
  the full log. Open a run to read output per file, export it as a `.log`, run
  the same files again, or delete just that run.
- History detail loads item logs lazily, so opening a large run does not transfer
  every log line up front.
- Interrupted runs (for example, the app was killed mid-run) are recovered on
  startup and marked as failed rather than left hanging.

## Plugins

Open **Plugins** in the top bar to see providers, importers, and workflows.

- **Providers** run handoffs. Built-ins are locked on; bundled/installed plugins
  can be enabled or disabled.
- **Importers** parse a document into queue tasks. **Markdown Tasks** is the
  bundled importer; file writes and queue order remain core-owned.
- **Workflows** run before/after handoffs. Plan-then-code is a bundled workflow;
  queue order remains core-owned.
- **Services** run in the background beside the app on their own thread. The
  bundled **Watchdog** can monitor runs and app health, notify Slack, Discord,
  Telegram, Pushover, Opsgenie, PagerDuty, Gotify, or a generic webhook, and
  optionally stop a stuck run or retry a failed one. It is disabled by default;
  its options only appear in Plugins while it is enabled.
- External extensions live under `plugins/<id>/` with a `plugin.json` manifest.
  Drop one in, press **Reload plugins**, and configure it in the Plugins view.
- Plugin configuration is schema-driven; secrets are stored server-side and
  redacted from API responses.
- Plugins are trusted local Python code. There is no remote plugin marketplace
  or automatic install in this release.

See [plugins.md](docs/plugins.md) for the provider/importer/workflow contracts
and working examples.

## Settings

| Setting             | Meaning                                              |
| ------------------- | ---------------------------------------------------- |
| Handoff folder      | Where `.md` handoffs are discovered                  |
| Working directory   | Where commands and agents execute                    |
| Per-file timeout    | Seconds before a running handoff is killed (`0` = off) |
| Stop on failure     | Don't continue the queue after a failure             |
| Back up before each handoff | Snapshot the working directory before every file |
| Back up before each sub-step | `backup_per_substep` — also snapshot before every task in a steps handoff |
| Per-step model overrides | `enable_step_models` — let a handoff and its sub-steps pick a different model |
| Suggest models from every engine | `step_models_all_engines` — include OpenCode, Local API, and llama.cpp models in the suggestions |
| Plan first, then code | Run a read-only planning pass and a generated handoff |
| Confine agents      | Use bubblewrap to keep writes inside the working directory |
| Live output detail  | How much activity the local engines show (`quiet`, `normal`, `verbose`) |
| Stream OpenCode output in a terminal | Run the OpenCode CLI under a pseudo-terminal for live progress |

Absolute paths are recommended. Relative paths resolve against the project
folder.

---

## Filesystem safety and backups

The web app only touches the folders it needs: the working directory, the
handoff folder, `data/`, and `models/`. Every path that comes from a request or
from a discovered file is resolved and checked, so `../` names and symlinks
that point outside the handoff folder are rejected. Model discovery only scans
the configured models folder (plus the bundled one), not your whole home.

When **Confine agents to the working directory** is on and
[bubblewrap](https://github.com/containers/bubblewrap) is installed, each
command runs with the machine mounted read-only and only the working directory
writable. Handoff files and backups stay read-only, and the tool's own config
folders (for example `~/.config/opencode`) are the only extra writable places.
If bubblewrap is not available the run continues without confinement and says
so in the log. The UI shows bubblewrap availability in Settings and marks it
clearly if confinement cannot be enforced.

When **Back up before each handoff** is on, the working directory is snapshotted
before every file in the queue starts. A run creates one folder per run and one
deflated `.zip` snapshot per handoff inside it:

```text
data/backups/run-000012-20261205-143000/
  01-01-survey-repository.zip
  02-02-plan-small-change.zip
  03-03-implement-and-verify.zip
```

A handoff in **Steps** mode is snapshotted before every step by default, so you
can roll back a failed step without replaying the handoff. Turn **Back up before
each sub-step** off to snapshot only once before the first step; the snapshots
are numbered per file and step, for example
`01-01-plan.zip`, `01-02-plan.zip`, `01-03-plan.zip`.

That way you can restore the exact state from just before the handoff that
misbehaved instead of losing the work of the earlier steps. Each snapshot
preserves Unix permissions (including executable bits), empty directories, and
symlinks, skips reproducible folders such as `node_modules`, `.venv`, and
`__pycache__`, and writes a `.handoff-backup.json` manifest with the file count,
size, and any errors. Snapshots are written to a `.zip.tmp` file and atomically
renamed, so a crash never leaves a half-written archive in the listing.

To restore one snapshot by hand, unzip it over the working directory:

```bash
unzip data/backups/run-000012-20261205-143000/01-01-survey-repository.zip \
  -d /path/to/workdir
```

Restore **merges**: files in the snapshot overwrite their counterparts, while
files created later and absent from the snapshot are left alone.

Settings → System shows the backup count and size, plus a **Backups** panel with
one expandable row per run and per snapshot. It can copy any path and delete
selected snapshots or a whole run. The optional **Restore…** action asks for
explicit confirmation and creates a `restore-<timestamp>/pre-restore.zip` backup
first. Backups are **never pruned automatically until you choose a retention
policy**:

- **Never prune** (`keep_all`) is the default and preserves existing behaviour.
- **Keep last N runs** deletes older run folders after a run finishes.
- **Keep snapshots for N days** deletes snapshots older than N days.

The active run's backup folder is always protected. Legacy `.tar.gz` archives
and uncompressed snapshot folders from older versions are still listed,
restorable, and deletable. Backups live under `data/`, which is git-ignored.

---

## Project layout

```text
app.py          Flask app, JSON API, SSE stream, entry point
handoff_runner/
  config.py     Paths, defaults, CLI/llama-server detection
  sandbox.py    Path allowlist and bubblewrap confinement for runs
  backup.py     Pre-run working-directory snapshots
  store.py      SQLite: settings, queue, runs, items, logs
  runner.py     Core queue execution, streaming, cancellation, workflows
  plugin_api.py Provider/importer/workflow/service interfaces and contexts
  plugin_registry.py  Built-in + external extension discovery and config
  task_import.py  Core importer service: sources, rendering, file writes, queue sync
  file_names.py Safe handoff filename helpers
  providers/    Built-in preview, CLI, local llama, and local API providers
  engines/      opencode.py, llamacpp.py, openai_api.py
  integrations/ downloads.py, llama_installer.py, huggingface.py
plugins/        Bundled OpenCode, Markdown Tasks, plan-then-code, watchdog, extensions
templates/      index.html
static/         app.css, app.js
tests/          pytest unit tests (migrations, queue, plugins, downloads, settings)
handoffs/       Your markdown handoffs (three samples included)
data/           app.db, backups/, and transient substeps/ run prompts
models/         Optional GGUF models
docs/           User, operator, and API documentation
```

## API sketch

The UI is a thin client over a small JSON API. See
[`docs/api.md`](docs/api.md) for request/response details.

```text
GET    /api/state                     files, runner, settings, plugins, detection
GET    /api/plugins                   providers, workflows, configs, errors
POST   /api/plugins/reload            rescan plugins/ manifests
POST   /api/plugins/<id>/enable       enable or disable a plugin
POST   /api/plugins/<id>/config       save plugin schema config
POST   /api/plugins/<id>/action       run a plugin action (e.g. test notification)
POST   /api/importers/<id>/preview    preview tasks (read-only)
POST   /api/importers/<id>/add        write selected tasks and sync queue
POST   /api/importers/<id>/add-substeps  write one combined steps handoff
POST   /api/importers/<id>/fetch      fetch a remote markdown URL
GET    /api/system                    version, paths, backup usage, sandbox
GET    /api/backups                   backup runs, snapshots, retention policy
DELETE /api/backups/<run>             delete a run or selected snapshots
POST   /api/backups/<run>/restore     restore with confirmation + pre-backup
POST   /api/backups/prune             apply the retention policy now
POST   /api/files                     create a handoff
PUT    /api/files/<name>              overwrite a handoff
GET    /api/files/<name>/content      read a handoff
GET    /api/files/<name>/steps        preview a handoff's sub-steps
DELETE /api/files/<name>              delete a handoff
POST   /api/queue/order|toggle|rescan reorder / enable / rescan
POST   /api/queue/mode|model|step-model  steps mode and model overrides
POST   /api/run/start|stop            control the queue
POST   /api/run/retry                 retry failed items (per step by default)
POST   /api/run/approval              allow/deny a pending local tool call
GET    /api/run/stream                SSE: snapshot/status/approval/tool/log/item/run/…
GET    /api/history[/<id>]            run history and detail (?lazy=1)
GET    /api/history/<id>/items/<item>/logs  lazy item output
DELETE /api/history/<id>              delete one run
DELETE /api/history                   clear history
GET    /api/settings                  read settings
POST   /api/settings                  save settings
GET    /api/opencode/models           opencode-go models + auth
GET    /api/llama/status              local model state
POST   /api/llama/start|stop          load / unload the local model
GET    /api/llama/install-options     platform/GPU + llama.cpp variants
POST   /api/llama/install             download/install llama.cpp
GET    /api/llama/install/status      install progress
POST   /api/llama/install/cancel      cancel install
GET    /api/localapi/models           models from an OpenAI-compatible server
GET    /api/huggingface/search        search GGUF repositories
GET    /api/huggingface/models/<id>   model files, sizes, hashes, fit data
POST   /api/models/download           download a Hugging Face GGUF
GET    /api/models/download/status    model download progress
POST   /api/models/download/cancel    cancel model download
GET    /api/models                    discover GGUF files
```

## Documentation

- [Documentation index](docs/README.md)
- [Getting started](docs/getting-started.md)
- [Engines](docs/engines.md)
- [Queue, runner, and history](docs/queue-and-runs.md)
- [Settings and safety](docs/settings.md)
- [Plugins and extension API](docs/plugins.md)
- [API reference](docs/api.md)
- [Architecture](docs/architecture.md)
- [Troubleshooting](docs/troubleshooting.md)

## Testing

Repeatable pytest unit tests live in `tests/`:

- **SQLite schema and migrations** — fresh databases, the legacy pre-`engine`
  database gaining the `runs.engine` column, data preservation, and
  idempotent re-migration.
- **Queue** — `sync_queue` reconciliation with the handoff directory,
  `set_order` drag ordering, enable/disable toggles, removal, and the
  per-file last-run context shown in the queue.
- **Plugins** — manifest validation (JSON shape, id pattern, api_version,
  kind, entry), duplicate ids, entry path traversal, and import failures
  (a bad plugin must never break discovery of the others).
- **Task import** — checkbox/numbered/section detection, fenced code and front
  matter, nested tasks, completed tasks, source hash checks, safe filenames,
  queue sync, paused imports, and remote URL allow/block behaviour.
- **Steps mode** — steps expansion into a parent/child run tree, child prompt
  files and environment, sequential execution and the one-active-leaf
  invariant, failure/cancel aggregation, per-step model resolution, and
  per-child backups and workflows.
- **Downloads** — resumable transfers against a local Range-capable HTTP
  server, SHA-256 verification (fresh and existing files), cancellation
  between chunks, retry behaviour, and safe archive extraction (path
  escapes, escaping symlinks/hardlinks, size limits).
- **Settings migration** — legacy installs that ran OpenCode through the
  generic CLI engine are promoted to `engine=opencode` with the
  plan-then-code workflow enabled, applied exactly once per database;
  fresh installs and other engines are left untouched.
- **End-to-end (runner)** — Playwright drives headless Chromium against
  the real Flask app, booted on a temp database and handoff directory:
  it selects the CLI engine, streams a live run into the terminal, stops
  the run mid-flight (the active item is cancelled and the remainder
  skipped), and retries failed runs until they succeed.
- **End-to-end (steps)** — toggles steps mode and previews tasks in the queue,
  saves task-level model overrides, renders nested step rows in the runner and
  history, and re-runs a parent handoff once instead of once per child.
- **End-to-end (history)** — opens a run's detail with lazily loaded
  per-item logs, exports a run log through a real browser download and
  checks its contents, deletes a run through the confirmation dialog,
  and reports when a run has no failed step to jump to.
- **End-to-end (settings and plugins)** — guards unsaved settings when a
  run starts and when leaving the tab (save and discard both persist
  correctly), toggles plugin enablement, saves a plugin's configuration
  modal, and browses Hugging Face models with the network layer
  monkeypatched so no real download ever starts.
- **End-to-end (layout and theme)** — at a 390px phone viewport asserts
  no horizontal overflow across all five tabs, that the New-handoff
  modal fits, and that the appearance cycle (system → light → dark →
  system) follows the OS color scheme in system mode and survives a
  reload.
- **End-to-end (Preview run)** — the original e2e: selects the Preview
  engine, runs the queue from the top bar, and checks the streamed
  terminal output and the run recorded in the database.

These tests are marked `e2e` — run them with `pytest -m e2e`, or skip
them with `pytest -m "not e2e"`. They need the `playwright` package and
Chromium (`playwright install chromium`); without it they skip cleanly.

The suite is self-contained: each test builds its own database and files in
a temp directory and touches no project data.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/pytest
```

## Safety notes

This app **executes commands** on your machine and, with `--auto`, lets an agent
act without confirmation. Treat handoffs as code.

- Keep the server on `127.0.0.1` unless you understand the exposure. There is no
  authentication.
- Only run handoffs you trust, and point the working directory at a project you
  are willing to let an agent modify.
- The **Preview (cat)** command is a safe way to validate the queue without
  invoking a model.

## Requirements

- Python 3.10+ and Flask 3.x
- Optional: the OpenCode CLI and an opencode-go subscription
- Optional: a llama.cpp `llama-server` build and a GGUF model — the app can
  download both a GPU-aware llama.cpp build and GGUF models from Hugging Face
- Optional: an existing OpenAI-compatible local API (LM Studio, Ollama, vLLM)
- Optional: bubblewrap for agent confinement
