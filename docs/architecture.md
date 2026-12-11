# Architecture

Handoff Runner is intentionally small: Python 3.10+, Flask, SQLite, and a
browser. There is no Node build step and no frontend framework.

## Components

```text
app.py          Flask routes, JSON API, SSE entry point, settings validation
handoff_runner/
  config.py     Filesystem paths, defaults, CLI/llama detection
  store.py      SQLite access: settings, queue, runs, items, logs
  runner.py     Core queue execution, subprocess lifecycle, cancellation
  auth policy   web/auth.py (ControlChannel), envpolicy.py, binary_policy.py
  plugin_api.py Provider/importer/workflow/service interfaces and result types
  plugin_registry.py  Built-in + external extension discovery/validation/config
  task_import.py  Importer sources, rendering, safe writes, queue sync
  file_names.py Safe handoff filename helpers
  agent/        Chat assembly, textual parsers, tool executor, bounded loop
  providers/    Preview, custom CLI, local llama.cpp, local API
  sandbox.py    Path allowlist and optional bubblewrap confinement
  backup.py     Pre-run working-directory snapshots
  engines/      opencode.py, llamacpp.py, openai_api.py
  integrations/ downloads.py, llama_installer.py, huggingface.py
  performance/  Opt-in sampler: probes.py, storage.py, collector.py
plugins/        Bundled OpenCode, Markdown Tasks, plan-then-code, watchdog, perf exporter, extensions
templates/      Single-page shell + first-run check-in page
static/         CSS design system and vanilla JS client
```

## Request flow

```text
Browser
  │  GET /first-run?bootstrap=<token>   (once, at startup)
  ▼
ControlChannel (web/auth.py)
  │  validates the single-use token, sets the hr_session cookie
  │
  │  GET /api/state, /api/history, /api/system
  │  POST queue/run/settings/files      (every request carries the session)
  ▼
Flask app
  │  before_request: session check (401), Host/Origin/Sec-Fetch guards,
  │  run-conflict 409 gate, then validate + resolve paths
  ▼
Store (SQLite)
  │  queue, settings, run records, logs
  ▲
  │  RunManager (worker thread)
  │  subprocess / opencode / llama-server
  ▼
SSE /api/run/stream
  │  snapshot, status, item, log, run, llama
  ▼
Browser
```

The browser is a thin client. The server owns the queue order, run state,
history, and log buffer.

## Data model

```sql
settings(key, value)

queue(filename, position, enabled, mode, steps_importer, steps_mode,
      model, step_models)

runs(id, status, started_at, finished_at,
     total_items, completed_items, total_steps, completed_steps,
     command_template, workdir, engine)

run_items(id, run_id, filename, position, status,
          exit_code, note, started_at, finished_at,
          parent_id, step_index, title, model,
          source_start, source_end)

run_logs(id, run_id, item_id, ts, stream, text)
```

- `queue` is reconciled against the `.md` files on disk on every rescan.
- `queue.mode` is `single` or `steps`; the model columns store only overrides.
- `runs` and `run_items` are the durable record of execution.
- `run_items.parent_id` links a child step to its parent handoff item;
  `step_index` is `0` for a parent and `1..N` for children.
- `run_logs` stores the streamed output. History lazy-loads item logs.
- Parent run items are the source for the queue's “last run” and “changed since
  run” badges, so a child step never appears as a file's latest status.

Performance history is separate, opt-in, and disposable:

```sql
-- data/perf.db (created on first enable, pruned in the background)
samples(id, ts, run_id, item_id, cpu_pct, rss_bytes, pss_bytes, threads, fds,
        sys_mem_used, sys_mem_total, sys_mem_pct, load1, gpu_util,
        gpu_mem_used, gpu_mem_total, gpu_power_w, gpu_temp_c, cpu_temp_c,
        nvme_temp_c, disk_read_bps, disk_write_bps, ai_rss_bytes, ai_cpu_pct,
        app_cpu_pct, ai_processes, model, kv_cache_pct)
run_stats(run_id, engine, started_at, started_ts, finished_at, wall_s, items,
          success, failed, cancelled, skipped, peak_rss_bytes,
          peak_ai_rss_bytes, peak_gpu_mem, peak_gpu_temp_c, peak_cpu_temp_c,
          gpu_power_avg_w, energy_wh, disk_read_bytes, disk_write_bytes,
          prompt_tokens, completion_tokens, tokens_per_second, models,
          peak_context_tokens, context_window, peak_kv_cache_pct)
run_models(run_id, model, role)
timings(id, ts, run_id, item_id, step, model, role, wall_ms, ttft_ms,
        prompt_tokens, completion_tokens, prefill_ms, decode_ms,
        prefill_tps, decode_tps, context_tokens, context_window, kv_cache_pct)
```

The sampler is a single daemon thread owned by `web/deps.py`. Providers push
per-step timings through `performance.emit_timing()`, which is a no-op while
tracking is off. Run summaries are finalized when the run manager's snapshot
turns terminal.

Providers also report live context usage through
`ProviderContext.report_context()`, which the run manager rebroadcasts as a
`context` event (and keeps for reconnecting clients) without requiring
performance tracking to be enabled. Only the local llama.cpp engine reports a
window and KV-cache fill; an engine with no token usage reports nothing.

## Queue context query

For each queue row the API returns:

- the latest run item for that filename (`MAX(id)` per filename), and
- whether the file's mtime is newer than that item's `finished_at`.

This gives users useful context without adding a second state store.

## Execution

`RunManager.start()` freezes the options and filenames for the run, resolves the
selected provider from the plugin registry, expands steps-mode handoffs, creates
the `runs` and `run_items` rows, and starts a worker thread. Steps expansion
happens before the worker starts: two or more parsed tasks become a parent item
plus child items, while zero or one task stays a single item. A parse failure
aborts the start, so a run is never half-expanded.

The worker then:

1. Optionally creates a backup snapshot (once per handoff, or once per child
   when **Back up before each sub-step** is on).
2. Runs enabled workflow `before_item` hooks for each leaf (for example
   Plan-then-code).
3. Executes the leaf through the selected provider.
4. Streams output through the provider context into the in-memory log buffer and
   SQLite.
5. Marks the leaf item and aggregates the parent; when done, marks the run.
6. Broadcasts SSE events.

Providers, importers, workflows, and services are resolved through
`handoff_runner/plugin_registry.py`. Built-in providers always exist; bundled and
external plugins are loaded from `plugins/*/plugin.json` and can be enabled or
disabled in the Plugins view.

Services are long-lived background extensions. `deps.start_services()` starts the
enabled ones after the store and RunManager exist, and `deps.shutdown()` stops
them before the manager shuts down. The bundled watchdog owns two daemon threads
(monitor and notifier), subscribes to RunManager events, and never runs in the
Flask request path. Disabling it stops both threads and hides its options; a
failure inside a service is logged and contained.

Cancellation sets a stop event and terminates the active process. Stale running
runs are marked failed on startup.

## Run tree and sub-steps

A queue row is the durable unit; a run is the execution tree:

```text
queue row: plan.md (mode = steps)
  └─ run_items: parent (parent_id = null, step_index = 0)
       ├─ child step 1 (parent_id = parent.id, step_index = 1)
       ├─ child step 2 (parent_id = parent.id, step_index = 2)
       └─ child step 3 (parent_id = parent.id, step_index = 3)
```

- At start, the row's `steps_importer` and `steps_mode` parse the source file. Two
  or more tasks produce children; zero or one stays a single leaf. Completed
  tasks follow the importer's **Include completed** setting.
- Each child gets a rendered prompt file under
  `data/substeps/run-<run_id>/item-<item_id>.md`. This is transient scratch data,
  removed when the run ends and on the next startup after a crash. Generated
  child plans live under `data/substeps/run-<run_id>/plans/` and never enter the
  queue.
- Child commands read that prompt through `HANDOFF_FILE` and also receive
  `HANDOFF_PARENT_FILE`, `HANDOFF_STEP_INDEX`, and `HANDOFF_STEP_TITLE`.
- Model resolution is layered: a child override wins, then the parent row's
  override, then the model from Settings. Overrides apply only when
  **Per-step model overrides** is on and the provider exposes a model option.
  The effective model is recorded on every `run_item`.
- `runs.total_items` / `completed_items` count top-level handoffs;
  `runs.total_steps` / `completed_steps` count executable leaves.
- **One active leaf invariant.** Children run sequentially under their parent.
  The runner refuses to start a second leaf while another is running, so two
  steps of one file can never overlap. A failed leaf skips its remaining
  siblings and marks the parent failed; stop cancels the active leaf and skips
  the rest.

## Local agent tool loop

The Local API and Local llama.cpp providers build a chat client and run
`handoff_runner/agent/loop.py` instead of doing a single completion. The loop:

```text
ProviderContext
  ├─ max_steps / deadline / read_only
  ├─ request_approval(call) ──► RunManager approval broker ──► POST /api/run/approval
  └─ emit_tool_event(event) ──► SSE "tool" + persisted "tool" log lines
        │
        ▼
AgentLoop(client, ToolExecutor)
  │  stream messages + tools
  │  validate tool calls against the fixed schema
  │  approve mutating calls (auto_safe) or all calls (always)
  │  execute confined reads, atomic writes, or sandboxed commands
  ▼
ProviderResult(success | failed | cancelled)
```

Every exit is one of the documented states: final text, step-limit, deadline,
invalid tool call, no-progress, denial, stop, empty response, or HTTP error. A
message that only looks like a tool call is never recorded as success without an
executed call. `ProviderContext.read_only` is set for the plan-then-code planning
pass; the executor rejects writes and passes `read_only=True` to commands.

The approval broker stores a single `pending_approval` under a lock and waits on
a `threading.Event`. Stop and item deadlines deny it, and `snapshot()` includes
it so a reload or a second tab reopens the prompt. `allow_all_run` upgrades only
the active run's in-memory mode.

## Task import

Importers are a third extension point beside providers and workflows.

```text
Browser
  │  POST /api/importers/<id>/preview  (read-only)
  ▼
app.py
  │  source validation + size limits
  ▼
importer plugin
  │  parse(text, filename, options) -> ParsedTask[]
  ▼
handoff_runner/task_import.py
  │  canonical handoff rendering + safe filenames
  │  write one .md file per selected task
  ▼
Store.sync_queue()
```

The plugin is pure: it never touches the filesystem, network, or queue. The core
owns source limits, filename sanitisation, unique naming, provenance notes, file
writes, and queue sync. The browser preview receives only task metadata and a
short excerpt; Add re-parses the original content and verifies both the source
hash and a preview fingerprint that binds the importer, version, content, mode,
and parser-affecting configuration.

`POST /api/importers/<id>/fetch` resolves and validates a remote host once,
pins the connection to that address, keeps the original host for HTTPS SNI and
certificate validation, re-validates redirects, and blocks private, loopback,
link-local, and reserved addresses unless the importer setting **Allow
private-network URLs** is enabled.

## Engines

- **OpenCode**: builds `opencode run ...`, optionally with `--file` or `--auto`.
- **Custom CLI**: substitutes shell-quoted placeholders and runs `/bin/bash`.
- **Local**: manages `llama-server`, sends OpenAI-compatible chat requests, and
  streams the response.
- **Local API**: sends the same OpenAI-compatible chat request to a base URL the
  user already runs (LM Studio, Ollama, vLLM, external llama.cpp). No process
  lifecycle is managed by the app.
- **OpenCode**: bundled provider plugin; command construction remains in
  `handoff_runner/engines/opencode.py`.
- **Extensions**: external providers/importers/workflows use the same interfaces
  and are loaded from `plugins/`.

The engine-specific builders live in `handoff_runner/engines/opencode.py` and
`handoff_runner/engines/llamacpp.py`; the
orchestration is in `handoff_runner/runner.py`.

## Managed downloads

`handoff_runner/integrations/llama_installer.py` resolves official GitHub release assets, probes the CPU/GPU,
and exposes CPU/Vulkan/CUDA/ROCm/Metal variants. `handoff_runner/integrations/downloads.py` handles Range
resume, SHA-256 verification, cancellation, disk-space checks, and safe archive
extraction. Installed binaries live under:

```text
data/tools/llama.cpp/<tag>-<variant>/
  payload/...
  install.json
```

`config.find_llama_binary()` discovers these automatically.

`handoff_runner/integrations/model_downloads.py` is source-agnostic: model
source plugins (bundled under `plugins/huggingface/` and `plugins/modelscope/`)
describe *what* to fetch, and the core validates filenames, resolves the
destination inside the models folder, and handles resume, checksums, progress,
and cancellation. Files land under:

```text
models/<source-storage>/<author>/<repo>/<file>.gguf
```

Hugging Face uses `models/huggingface/`; the old `models/hf/` folder is merged
into it at startup and a stored `model_path` is rewritten. Both download
managers publish progress over the existing SSE stream and only allow one
download at a time. The UI can poll their status endpoints after a reconnect.

## Safety model

- All request-derived paths pass through `sandbox.safe_join` and
  `sandbox.ensure_inside`.
- The filesystem root is rejected for handoff/workdir/model folders.
- Bubblewrap, when available and enabled, mounts the machine read-only and makes
  only the working directory (and CLI config dirs) writable. The app's own code
  is additionally mounted read-only (`--ro-bind`) so an agent cannot patch the
  runner, its plugins, templates, or static assets from inside the sandbox.
- Backups snapshot the working directory before each handoff.
- `--auto` is explicit, confirmed in the UI, and marked unsafe.
- Local-model tool calls are schema-validated before execution. Paths are
  confined to the working directory, writes are atomic, and commands use the
  same sandbox and process supervisor as queue runs.
- Mutating tools are approval-gated by default (`auto_safe`); `never` is explicit
  and marked unsafe. The plan pass is read-only.
- Tool arguments and output are untrusted text; the UI renders them with
  `textContent`, never as HTML.

## Control channel

The control API is operator-only. `handoff_runner/web/auth.py`
(`ControlChannel`) mints a high-entropy, single-use bootstrap token at startup
(10-minute TTL); the app prints the resulting first-run URL in the terminal.
Exchanging it at `GET /first-run` rotates the token and sets the `hr_session`
cookie (HttpOnly, SameSite=Strict, 12-hour sliding). Every `/api/*` endpoint
and the SSE stream require a valid session; the unauthenticated root URL serves
an explanation page that never contains the token.

Defense in depth around the API:

- **Host guard** (`web/deployment.py`) – the `Host` header (bracketed IPv6
  parsed correctly) must be a loopback name or a value explicitly approved for
  the deployment via `--allow-host` / `HANDOFF_ALLOWED_HOSTS`. Binding
  `0.0.0.0`/`::` never widens the allowlist, an allowed Host is not
  authentication, and a spoofed `Host` from a forwarded port cannot impersonate
  the local app.
- **Origin / Sec-Fetch guards** – mutating requests must come from this exact
  deployment (`Origin` == `scheme://request.host`, optionally pinned by
  `HANDOFF_EXPECTED_ORIGINS`) and a foreign `Sec-Fetch-Site` is rejected.
- **Run-conflict gate** – while a run is active, privileged mutations and
  helper launches (settings saves, plugin reload/enable/config/actions,
  llama-server start/stop, model downloads, `opencode models` refresh) return
  409. Status, stream, approvals, and stop stay open so the operator can still
  supervise and abort.
- **Binary policy** (`binary_policy.py`) – helper binaries configured in
  settings are resolved canonically and rejected if they live under a folder
  the app controls (workdir, handoff dir, data/backups/models dirs, the app
  root), so an agent cannot point the app at code it wrote. The one exception
  is `llama_binary` inside `data/tools/llama.cpp`, where the managed installer
  writes its checksum- and version-verified builds.
- **Environment allowlist** (`envpolicy.py`) – every helper subprocess
  (OpenCode CLI, llama-server, installer probes) runs with a scrubbed
  environment; only a fixed allowlist plus `HANDOFF_`/`OPENCODE_`/`LLAMA_`
  prefixed variables are passed through, so tokens, DSNs, and shell state
  never reach agent commands.

## SSE

`GET /api/run/stream` sends an initial `snapshot`, then events from the run
manager's subscriber queue. A 15-second timeout emits a comment ping. The client
rebuilds its terminal from the snapshot on reconnect and clears it when a new run
ID appears. `snapshot`, `status`, and the dedicated `approval` event carry
`pending_approval`, so a reload reopens an active prompt. `tool` events carry
structured tool activity; the same lines are persisted with `stream: "tool"`.
A `perf` event carries throttled live performance samples while the opt-in
sampler is enabled, and a `{"run_finished": id}` marker when a run summary is
finalized.

The start response is an older snapshot than the live stream. The client ignores
it once SSE has reported running state for the same run, so a fast approval
prompt cannot be cleared by the POST response.

## Frontend

- One HTML shell, one CSS file, one vanilla JS module.
- State lives in a small `S` object.
- Modals are generated from a single `openModal()` implementation with focus
  trapping, labels, inert background, and focus restore.
- The terminal batches incoming log lines on `requestAnimationFrame` and caps the
  DOM at 4,000 lines.
- Preferences such as theme, auto-scroll, timestamps, and wrap are stored in
  `localStorage`.

## Testing

Repeatable pytest tests live in `tests/` (see the README's Testing
section): SQLite migrations, queue, plugin discovery, downloads, settings
migration, and Playwright end-to-end tests covering the runner terminal
(stop and retry-failed), the history panel (detail, lazy logs, export,
delete), the settings dirty guard with plugin enablement and the mocked
Hugging Face model browser, the mobile layout at 390px, the theme cycle
and its persistence, and the original Preview run. Run them with
`.venv/bin/pytest`; add `-m "not e2e"` to skip the browser tests.

The automated suite is a safety net, not a substitute for a manual smoke
pass. Before releasing a change, still verify it by hand:

- `python3 -m py_compile app.py handoff_runner/store.py`
- `node --check static/js/app.js`
- A safe `cat {file}` run through the queue
- Playwright or a browser at desktop (≥1440px) and mobile (390px) widths,
  light and dark, keyboard-only where possible

The 1.4 verification pass covered queue, runner, history, settings, dialogs,
mobile layouts, long logs, filters, keyboard navigation, and error paths.
