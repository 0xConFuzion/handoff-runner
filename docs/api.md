# API reference

All endpoints are local JSON endpoints. Bind the server to `127.0.0.1` unless
you understand the exposure.

## Authentication

Every `/api/*` endpoint - GET, mutating, and the SSE stream - requires the
operator's browser session. The only way to obtain one is the one-time
first-run URL printed in the terminal when the app starts:

- `GET /first-run?bootstrap=<token>` - exchange the token for a session and
  sign the calling browser in.
- `POST /api/auth/logout` - invalidate the session.

The token is high-entropy, single-use (it rotates the moment it is consumed),
and expires if not opened within a few minutes. It is never embedded in the
HTML/JS payload, written to logs or handoffs, or passed to agent subprocesses,
so the agents the app runs cannot mint a session or call the API. Sessions
slide for 12 hours of activity; a signed-in browser keeps working across
reloads. Requests without a session get:

```json
{ "error": "Authentication required. Open the first-run URL printed in the terminal where the app started." }
```

with status `401`. To script the API, capture the `Set-Cookie` from the
first-run exchange (cookie name `hr_session`) and send it on every request.

Mutating routes additionally enforce session-aware CSRF protection: the
`Origin` header, when present, must name this exact deployment (scheme, host,
and port), and a foreign `Sec-Fetch-Site` is rejected with
`{ "error": "Forbidden origin." }` and status `403`.

Every request - authenticated or not - also passes a Host guard: the `Host`
header (bracketed IPv6 included) must be a loopback name (`localhost`,
`127.0.0.1`, `::1`) or a Host value explicitly approved for the deployment.
Anything else is rejected with `{ "error": "Forbidden host." }` and status
`400`. Approving extra Hosts is a deliberate LAN opt-in:

- `--allow-host mynas.lan --allow-host 192.168.1.50` (repeatable), or
- `HANDOFF_ALLOWED_HOSTS=mynas.lan,192.168.1.50`.

Binding `0.0.0.0`/`::` never widens the allowlist, and an allowed Host is not
authentication: unauthenticated requests still get `401`. The variable
`HANDOFF_EXPECTED_ORIGINS=http://mynas.lan:8765` can additionally pin the
origins that mutating requests may carry.

While a run is active, privileged mutations and helper launches (settings
saves, plugin reload/enable/config/actions, the llama.cpp server start/stop,
model downloads, and `GET /api/opencode/models?refresh=1`) return:

```json
{ "error": "A run is in progress. Privileged changes and helper launches are paused until it finishes; status, stream, approvals, and stop still work." }
```

with status `409`. Status reads, the SSE stream, approvals, and stop keep
working so the operator can supervise and abort the run.

### `GET /first-run?bootstrap=<token>`

Exchanges the current one-time token for a session. On success returns `302`
to `/` with `Set-Cookie: hr_session=...; HttpOnly; SameSite=Strict` (no
`Secure` flag on loopback deployments; the session TTL is 12 hours sliding).
A missing, wrong, expired, or already-used token renders an explanation page
with status `403` and no cookie.

### `POST /api/auth/logout`

Deletes the caller's session. Returns `{ "ok": true }` with the session
cookie cleared.

## Errors

Errors use:

```json
{ "error": "Human-readable message" }
```

with an appropriate HTTP status (400, 401, 403, 404, 409, or 500 from Flask).

## State

### `GET /api/state`

Returns the complete initial screen state.

```json
{
  "version": "1.7.0",
  "files": [
    {
      "filename": "01-survey-repository.md",
      "position": 0,
      "enabled": true,
      "mode": "single",
      "steps_importer": "markdown-tasks",
      "steps_mode": "auto",
      "model": "",
      "step_models": {},
      "title": "01 · Survey the repository",
      "size": 926,
      "modified": "2026-12-05T15:18:10-06:00",
      "exists": true,
      "last_run": {
        "run_id": 9,
        "status": "success",
        "note": null,
        "finished_at": "2026-12-05T15:52:10-06:00"
      },
      "changed_since_run": false
    }
  ],
  "runner": {
    "state": "idle",
    "run": null,
    "current_item_id": null,
    "pending_approval": null
  },
  "settings": {},
  "detected": [],
  "llama": {},
  "sandbox": { "available": true },
  "paths": {
    "base": "/path/to/app",
    "data": "/path/to/app/data",
    "backups": "/path/to/app/data/backups"
  }
}
```

`last_run` is the most recent run item for that filename. It is `null` if the
file has never run. `changed_since_run` compares the file's mtime with the
latest item's `finished_at`; it is `null` when not computable.

`mode` is `single` or `steps`. In steps mode, `steps_importer` and `steps_mode`
select the parser, and `model` / `step_models` hold optional model overrides
(possibly empty). Only parent run items count for `last_run`, so a child step
never becomes the row's latest status.

### `GET /api/system`

```json
{
  "version": "1.7.0",
  "paths": {
    "base": "/path/to/app",
    "data": "/path/to/app/data",
    "backups": "/path/to/app/data/backups"
  },
  "sandbox": { "available": true },
  "backups": {
    "files": 243,
    "bytes": 5062371,
    "runs": 1,
    "archives": 1,
    "zips": 1,
    "tarballs": 0,
    "legacy": 0
  }
}
```

## Health

### `GET /healthz`

Minimal, unauthenticated liveness probe for container healthchecks. The Host
guard still applies. Answers `200` when the queue database is readable, `503`
otherwise. Optional components never fail it:

```json
{ "ok": true, "version": "1.7.0", "db": "ok", "llama": "stopped" }
```

## Performance

Performance endpoints exist only while tracking is enabled (`perf_enabled`);
when it is off they return `{ "enabled": false }` (and `409` for export/reset).
See [Performance tracking](performance.md) for what is recorded and retained.

### `GET /api/performance/summary`

```json
{
  "enabled": true,
  "running": true,
  "status": {
    "running": true,
    "started_at": "2026-01-01T09:00:00+00:00",
    "last_sample_at": "2026-01-01T09:10:05+00:00",
    "last_error": "",
    "samples": 120,
    "db": { "path": ".../data/perf.db", "bytes": 245760, "samples": 120, "runs": 2 }
  },
  "live": { "ts": 1767262205.1, "cpu_pct": 12.5, "rss_bytes": 104857600, "gpu_util": 81, "kv_cache_pct": 27.5, "…": "…" },
  "current": { "run_id": 12, "energy_wh": 0.42, "tokens_per_second": 31.2 },
  "series": { "t": [1767261300], "cpu": [12.5], "rss": [104857600], "gpu": [81], "kv_cache": [27.5] },
  "averages": { "cpu_pct": 15.1, "peak_rss_bytes": 209715200, "kv_cache_pct": 26.0, "sample_count": 120 },
  "totals": { "today": { "runs": 2, "success": 2 }, "all": { "runs": 9 } },
  "runs": [ { "run_id": 12, "engine": "local", "wall_s": 240, "peak_context_tokens": 1200, "context_window": 4096, "models": [ {"model":"qwen","role":"code"} ] } ],
  "models": [ { "model": "qwen", "runs": 4, "avg_tokens_per_second": 31.2, "peak_context_tokens": 1200, "peak_kv_cache_pct": 27.5 } ]
}
```

### `GET /api/performance/series?seconds=900&points=60`

Downsampled trend data. `seconds` is clamped to 60–604800 and `points` to 3–240.

### `GET /api/performance/history?days=14&limit=50`

Tracked runs within the window, newest first. `days` is clamped to 1–3650 and
`limit` to 1–500.

### `GET /api/performance/models?days=30`

Per-model aggregates: runs, success/failure counts, average and max wall time,
average decode tokens/second, average TTFT, and last use.

### `GET /api/performance/export`

Downloads the stored samples, run summaries, and model aggregates as JSON
(`Content-Disposition: attachment`).

### `POST /api/performance/reset`

Deletes every sample, timing, and run summary. Returns `{ "ok": true, "summary": … }`.

## Backups

### `GET /api/backups`

Returns the backup root, the active retention policy, totals, and one group per
run folder. Snapshots include their format, size, modified timestamp, and inner
file count. `.zip` counts come from the central directory without decompressing;
legacy `.tar.gz` archives report `files: 1`.

```json
{
  "root": "/path/to/data/backups",
  "policy": { "mode": "keep_all", "max_backups": 0, "max_days": 0 },
  "totals": { "runs": 2, "snapshots": 5, "bytes": 123456, "files": 245 },
  "runs": [
    {
      "name": "run-000012-20261205-143000",
      "path": "/path/to/data/backups/run-000012-20261205-143000",
      "run_id": 12,
      "created_at": "2026-12-05T14:30:00+00:00",
      "modified_at": "2026-12-05T15:02:11+00:00",
      "bytes": 5062371,
      "snapshot_count": 3,
      "files": 243,
      "snapshots": []
    }
  ]
}
```

Root-level archives are grouped under a pseudo-run named `"."` with
`"loose": true`. `restore-<timestamp>` folders are listed like runs with a
`null` `run_id`.

### `DELETE /api/backups/<run>`

With no body, deletes every recognised snapshot in the run folder and removes
the folder when it becomes empty. With a body, deletes only the named snapshots:

```json
{ "snapshots": ["01-01-survey.zip", "02-02-plan.zip"] }
```

```json
{
  "deleted": ["run-000012-20261205-143000/01-01-survey.zip"],
  "bytes": 1200344,
  "run_removed": false,
  "backups": { "totals": {}, "runs": [] }
}
```

Run paths are validated against the listing under `BACKUPS_DIR`. Absolute
paths, `..`, symlinks that resolve outside the root, the root itself, and
unrecognised files are rejected.

### `POST /api/backups/<run>/restore`

```json
{ "snapshot": "01-01-survey.zip", "confirm": true }
```

`confirm` must be exactly `true`, and no run may be active. The target is the
saved `workdir` setting. A `restore-<timestamp>/pre-restore.zip` backup is
created first, then the snapshot is merged over the working directory. Files
absent from the snapshot are not deleted.

```json
{
  "restored": { "path": "...", "workdir": "...", "kind": "archive", "format": "zip" },
  "pre_restore": { "path": "..." },
  "backups": { "totals": {}, "runs": [] }
}
```

### `POST /api/backups/prune`

Applies the stored retention policy immediately and returns
`{ "prune": { "mode": "...", "deleted": [], "bytes": 0, "runs_removed": 0 }, "backups": { ... } }`.
The active run's backup folder is protected.

## Plugins

### `GET /api/plugins`

Returns provider/importer/workflow descriptors with enabled/healthy state,
config schema, and redacted config.

### `POST /api/plugins/reload`

Rescans `plugins/*/plugin.json` and returns the refreshed descriptors plus any
per-plugin errors.

### `POST /api/plugins/<id>/enable`

```json
{ "enabled": true }
```

Built-in providers reject this. `plan-then-code` maps to the Workspace
`plan_then_code` setting.

### `POST /api/plugins/<id>/config`

Saves schema fields for an external plugin. Secret fields are blank-preserving
and never returned in plaintext.

```json
{ "endpoint": "http://127.0.0.1:9000", "token": "..." }
```

### `POST /api/plugins/<id>/action`

Runs an optional provider action.

## Importers

Importer endpoints are available only when the plugin is healthy and enabled.
`<id>` is the importer plugin ID, for example `markdown-tasks`.

### `POST /api/importers/<id>/preview`

Parses markdown and returns the tasks the importer found. This is read-only:
nothing is written and the queue is unchanged.

```json
{
  "content": "# Plan\n\n- [ ] First task\n  Details\n",
  "source_name": "plan.md",
  "mode": "auto"
}
```

`mode` is optional: `auto`, `checkbox`, `numbered`, `sections`, or `document`.

```json
{
  "source": {
    "name": "plan.md",
    "hash": "sha256...",
    "bytes": 39,
    "lines": 4
  },
  "mode": "checkbox",
  "preview_hash": "sha256...",
  "tasks": [
    {
      "index": 0,
      "title": "First task",
      "kind": "checkbox",
      "completed": false,
      "start_line": 3,
      "end_line": 4,
      "section": "Plan",
      "excerpt": "Details"
    }
  ],
  "completed": 0,
  "warnings": []
}
```

Returns `400` for empty/invalid content or an unknown mode, `413` for an
oversized request/source, `403` for a disabled importer, and `404` for an
unknown importer. Sources are limited to 5 MB / 20,000 lines.

### `POST /api/importers/<id>/add`

Re-parses the same content, verifies `source_hash`, writes one handoff per
selected task, and returns the new queue.

```json
{
  "content": "# Plan\n\n- [ ] First task\n  Details\n",
  "source_name": "plan.md",
  "source_hash": "sha256...",
  "preview_hash": "sha256...",
  "indexes": [0],
  "mode": "auto",
  "include_completed": false,
  "enabled": true
}
```

- `source_hash` and `preview_hash` must both come from the preview. A
  mismatch, missing preview, changed mode/configuration, or changed source
  returns `409`.
- `enabled: false` adds the new handoffs paused.
- Completed tasks require `include_completed: true`.
- `enabled` and `include_completed` must be JSON booleans; indexes must be
  whole numbers.
- Invalid indexes and empty selections return `400`. Sources are limited to
  5 MB / 20,000 lines.

```json
{
  "added": [
    { "filename": "plan-01-First-task.md", "title": "First task", "index": 0 }
  ],
  "files": []
}
```

### `POST /api/importers/<id>/add-substeps`

Write the selected tasks as **one** combined handoff in steps mode. The request
body is the same as `add` (`content`, `source_name`, `source_hash`,
`preview_hash`, `indexes`, `mode`, `include_completed`), and both hashes are
verified the same way.

Only the bundled Markdown Tasks importer supports this; another importer returns
`400`. The new file is written with a `-steps.md` suffix, added to the queue, and
marked `mode: "steps"` with checkbox parsing.

```json
{
  "added": [
    { "filename": "plan-steps.md", "tasks": 3 }
  ],
  "files": []
}
```

### `POST /api/importers/<id>/fetch`

Fetches markdown over http/https and returns it to the browser so it can be
reviewed and previewed locally.

```json
{ "url": "https://example.com/plan.md" }
```

Response: `{ "content": "...", "source_name": "plan.md", "hash": "...", "bytes": 123 }`

The server resolves the host once, validates the address, and connects only to
that pinned IP; HTTPS keeps the original SNI/certificate host. Private,
loopback, link-local, and reserved addresses are blocked by default. Set
**Allow private-network URLs** in the importer settings to opt in. Redirects
are re-validated and the whole fetch has a time and size budget.

## Files

### `POST /api/files`

Create a handoff.

```json
{
  "filename": "handoff.md",
  "content": "# Title\n\n..."
}
```

The filename is sanitised and made unique. The response includes the final
filename and the refreshed queue:

```json
{ "filename": "handoff (2).md", "files": [] }
```

Limits: 5 MB content, non-empty content.

### `PUT /api/files/<name>`

Overwrite an existing handoff. Same body and limits as create. The file must
already exist.

```json
{ "content": "# Updated\n\n..." }
```

Response: `{ "filename": "handoff.md", "files": [] }`

### `GET /api/files/<name>/content`

```json
{ "filename": "handoff.md", "content": "..." }
```

### `GET /api/files/<name>/steps`

Read-only preview of the sub-steps in one handoff. Nothing is written and the
queue is unchanged. Optional `?mode=auto|checkbox|numbered|sections|document`
overrides the parser mode; the default is `auto`.

```json
{
  "filename": "plan.md",
  "mode": "checkbox",
  "source": {
    "name": "plan.md",
    "hash": "sha256...",
    "bytes": 96,
    "lines": 8
  },
  "preview_hash": "sha256...",
  "tasks": [
    {
      "index": 0,
      "key": "0123456789abcdef",
      "title": "First task",
      "kind": "checkbox",
      "completed": false,
      "start_line": 3,
      "end_line": 4,
      "section": "Plan",
      "excerpt": "Details for the first task."
    }
  ],
  "completed": 0,
  "warnings": []
}
```

`key` is a 16-character lowercase hex fingerprint of the task's title and body;
it is the `step_key` used by `/api/queue/step-model`. Returns `400` for a
missing/invalid name, an oversized source, or an unknown mode, `404` for a file
that does not exist, and `409` when the Markdown Tasks importer is unavailable.

### `DELETE /api/files/<name>`

Deletes the markdown file from disk. History is retained.

```json
{ "files": [] }
```

## Queue

### `POST /api/queue/rescan`

Reconciles the queue with the handoff folder.

```json
{ "files": [] }
```

### `POST /api/queue/order`

```json
{ "order": ["01.md", "02.md", "03.md"] }
```

Unknown names are ignored. Any files the client omitted are kept at the end
rather than dropped.

### `POST /api/queue/toggle`

```json
{ "filename": "02.md", "enabled": false }
```

### `POST /api/queue/mode`

Switch one handoff between single and steps mode.

```json
{
  "filename": "plan.md",
  "mode": "steps",
  "importer": "markdown-tasks",
  "steps_mode": "checkbox"
}
```

`mode` is exactly `single` or `steps`. `importer` and `steps_mode` are optional;
supplying them updates the stored parser without losing the other field.
`steps_mode` accepts the same values as the import preview. Unknown files return
`404`; an invalid mode, importer, or steps mode returns `400`.

Response: `{ "files": [] }` with the refreshed queue.

### `POST /api/queue/model`

Set or clear the model override for one handoff.

```json
{ "filename": "plan.md", "model": "provider/model", "engine": "opencode" }
```

`model` must be a string of at most 200 characters and is stripped. An empty
string clears the override, so the handoff uses the model from Settings.
`engine` is optional: it records which engine the model belongs to (an empty
string means any engine). An override saved for another engine is ignored at
run time with a log line instead of being passed to the wrong engine. The
override is ignored while **Per-step model overrides** is off or when the engine
has no model setting.

Response: `{ "files": [] }`.

### `POST /api/queue/step-model`

Set or clear the model override for one sub-step.

```json
{
  "filename": "plan.md",
  "step_key": "0123456789abcdef",
  "model": "provider/model",
  "engine": "opencode"
}
```

`step_key` must be exactly 16 lowercase hexadecimal characters and comes from
the task's `key` in `GET /api/files/<name>/steps`. An empty model clears that
step's override. `engine` is optional and works as above. Invalid keys, unknown
engines, or overlong models return `400`.

Response includes the queue and the updated map:

```json
{
  "files": [],
  "steps": { "0123456789abcdef": { "model": "provider/model", "engine": "opencode" } }
}
```

## Runs

### `POST /api/run/start`

Start the enabled queue:

```json
{}
```

Start specific files:

```json
{ "filenames": ["01.md", "03.md"] }
```

Response is a runner snapshot (HTTP 202):

```json
{
  "state": "running",
  "run": {
    "id": 10,
    "status": "running",
    "started_at": "...",
    "finished_at": null,
    "total_items": 3,
    "completed_items": 0,
    "total_steps": 5,
    "completed_steps": 0,
    "items": []
  },
  "logs": [],
  "current_item_id": null,
  "pending_approval": null,
  "context": null
}
```

`total_items` counts top-level handoffs and `total_steps` counts executable
leaves. For a steps-mode handoff, the run is expanded before the worker starts:
the handoff gets one parent `run_item` (`parent_id: null`) and one child per
task (`parent_id` set, `step_index` 1..N). Items carry `title`, `model`,
`step_key`, `source_start`, and `source_end`. A handoff whose steps cannot be
parsed is marked failed in the new run while the other files still run; if no
selected file can be parsed, the request returns `400` and creates no run.

A concurrent start returns 409.

### `POST /api/run/retry`

Retry failed items from a finished run:

```json
{ "run_id": 10, "item_ids": [42, 43], "whole": false }
```

Failed sub-steps are retried on their own (matched by `step_key`, keeping the
model they ran with). A failed item without child steps retries its whole
handoff. `whole: true` forces whole-handoff retries, which is safer when the
steps depend on each other. Runs created before `step_key` existed also fall
back to a whole-handoff retry. The response is a runner snapshot (HTTP 202);
`409` if a run is already active, `404` for an unknown run or item.

### `POST /api/run/stop`

Stop the active run. Returns 409 if nothing is running. A pending tool approval
is denied and removed immediately.

### `POST /api/run/approval`

Resolve the active tool-approval prompt. The request must use
`Content-Type: application/json` (otherwise `415`).

```json
{ "id": "approval-1", "decision": "allow" }
```

`decision` is exactly `allow`, `allow_all_run`, or `deny`:

- `allow` executes this one call.
- `allow_all_run` executes it and upgrades the active run's effective mode to
  `never` in memory only. The saved `tool_approval_mode` setting is unchanged.
- `deny` returns `Denied by user.` to the model.

The response is a runner snapshot. A stale or unknown `id` returns `409`; an
invalid decision or missing id returns `400`. Only one approval can be pending
at a time (one run at a time). Approval times out after 300 seconds (or sooner
if the item deadline is closer) and is treated as a denial.

### `GET /api/run/stream`

Server-Sent Events. The first event is a `snapshot`; subsequent event names are:

| Event | Payload |
| --- | --- |
| `snapshot` | state, run, logs, current_item_id, pending_approval, context |
| `status` | state, run, current_item_id, pending_approval, context |
| `approval` | the pending approval object, or `null` when resolved |
| `review` | service plugin review event: `{"kind":"approval","approval_id","item_id","command","verdict"}` or `{"kind":"failure","item_id","run_id","command","triage"}` |
| `tool` | structured tool event (`kind`, `text`, `name`, `item_id`, …) |
| `context` | latest context usage: `{"run_id","item_id","step","model","role","context_tokens","context_window","kv_cache_pct"}` (values may be `null`) |
| `item` | item, completed_items, completed_steps, current_item_id |
| `log` | run log entry (tool lines use `"stream": "tool"`) |
| `run` | final run |
| `llama` | local model status |
| `llama_log` | local model log line |
| `llama_install` | managed llama.cpp install progress |
| `model_download` | model download progress (any model source) |
| `service` | service plugin status: `{"id","status"}` (throttled to 2 s; forced on state changes) |
| `perf` | live sample `{"live":{…},"current":{…}}`, or `{"run_finished":<id>}` when a tracked run ends (throttled to 2 s) |

A `: ping` comment is sent during idle periods.

## History

### `GET /api/history?limit=100`

Latest runs, newest first. `limit` is clamped to 1–500. Each run includes counts
and a compact `items` summary:

```json
{
  "runs": [
    {
      "id": 9,
      "status": "success",
      "started_at": "...",
      "finished_at": "...",
      "total_items": 3,
      "completed_items": 3,
      "total_steps": 5,
      "completed_steps": 5,
      "command_template": "cat {file}",
      "workdir": "/path",
      "success_count": 3,
      "failed_count": 0,
      "cancelled_count": 0,
      "skipped_count": 0,
      "item_count": 3,
      "items": [
        { "filename": "01.md", "status": "success", "note": null }
      ]
    }
  ]
}
```

### `GET /api/history/<id>`

Full run with items and logs. The list's `items` summary contains only top-level
handoffs (`parent_id` null); this endpoint returns every `run_item`, including
child steps. Each item carries `parent_id`, `step_index`, `title`, `model`,
`source_start`, and `source_end`, alongside status, exit code, note, and
timestamps.

### `GET /api/history/<id>?lazy=1`

Run and items without logs. Used by the history detail modal; item logs are
loaded separately.

### `GET /api/history/<id>/items/<item>/logs`

```json
{
  "run_id": 9,
  "item_id": 21,
  "logs": [
    {
      "id": 1,
      "run_id": 9,
      "item_id": 21,
      "ts": "2026-12-05T15:52:10-06:00",
      "stream": "stdout",
      "text": "line of output"
    }
  ]
}
```

### `DELETE /api/history/<id>`

Delete one recorded run and its output. Returns 409 if that run is currently
active.

### `DELETE /api/history`

Clear all history. Returns 409 while any run is active.

## Settings

### `GET /api/settings`

```json
{
  "settings": {},
  "detected": [],
  "llama": {},
  "sandbox": { "available": true }
}
```

### `GET /api/model-profiles`

Reads the per-machine profile file (`data/model-profiles.json` by default; git
ignores it). Unknown or invalid entries are reported, never fatal.

```json
{
  "path": "/app/data/model-profiles.json",
  "active": "local-16gb",
  "profiles": {
    "local-16gb": {
      "label": "Radeon 16 GB",
      "engine": "local",
      "settings": { "model_path": "/models/coder.gguf" }
    }
  },
  "errors": []
}
```

When the file names an `active` profile and its content changed since the last
start, the settings above are copied into the settings table during startup.
See [Settings](settings.md#model-profiles).

### `POST /api/settings`

Partial update of allowed settings. Boolean values may be JSON booleans. Numeric
settings are range-checked. Unknown keys are ignored.

```json
{
  "engine": "cli",
  "command_template": "claude -p {content}",
  "stop_on_failure": true,
  "per_file_timeout": 1800
}
```

Response:

```json
{
  "settings": {},
  "files": [],
  "detected": [],
  "llama": {},
  "sandbox": { "available": true }
}
```

Directory settings are resolved and created where appropriate. The working
directory must already exist. The filesystem root is rejected.

Backup retention settings:

| Key | Type | Default | Meaning |
|---|---|---|---|
| `backup_retention_mode` | `keep_all` \| `keep_last` \| `keep_days` | `keep_all` | Pruning policy |
| `max_backups` | integer 0–1,000,000 | `0` | Newest runs kept in `keep_last` mode |
| `backup_retention_days` | integer 0–1,000,000 | `0` | Age threshold in `keep_days` mode |

`keep_last` requires `max_backups >= 1`; `keep_days` requires
`backup_retention_days >= 1`. `keep_all` ignores both counters. Saving a policy
applies it immediately when no run is active.

## OpenCode

### `GET /api/opencode/models`

Optional `?refresh=1` bypasses the model cache.

```json
{
  "models": [
    { "id": "opencode-go/deepseek-v4-pro", "name": "..." }
  ],
  "total": 31,
  "auth": ["Personal stored"],
  "binary": "/usr/bin/opencode"
}
```

On failure the route returns 400 plus any auth info that could still be read.

## Local llama

### `GET /api/llama/status`

```json
{
  "state": "stopped",
  "message": "",
  "error": "",
  "model": "",
  "binary": "",
  "port": null,
  "pid": null,
  "logs": []
}
```

State values: `stopped`, `loading`, `running`, `stopping`, `error`.

### `POST /api/llama/start`

```json
{ "model_path": "/path/to/model.gguf" }
```

The model loads in a background thread; poll status or use SSE.

### `POST /api/llama/stop`

Stop the managed server.

### `GET /api/models`

Discover GGUF files in the models folder, the bundled `models/` folder, and the
parent folder of the current model path.

```json
{
  "models": [
    { "path": "/path/model.gguf", "name": "model.gguf", "size": 4294967296 }
  ],
  "dirs": ["/path"],
  "selected": "/path/model.gguf"
}
```


## llama.cpp installer

### `GET /api/llama/install-options`

Returns platform/GPU detection, the selected release tag, and compatible
variants.

```json
{
  "platform": { "os": "linux", "arch": "x64", "machine": "x86_64" },
  "gpu": {
    "vendor": "amd",
    "name": "Radeon RX 9070 XT",
    "vram_mb": 16304,
    "vulkan": true,
    "rocm": false,
    "recommended": "vulkan"
  },
  "tag": "b13019",
  "variants": [
    {
      "id": "vulkan",
      "label": "Vulkan",
      "tag": "b13019",
      "asset": "llama-b13019-bin-ubuntu-vulkan-x64.tar.gz",
      "size": 36587626,
      "digest": "sha256:...",
      "recommended": true,
      "installed": false
    }
  ],
  "installed": []
}
```

### `POST /api/llama/install`

```json
{ "variant": "vulkan" }
```

Returns 202 and starts a background install. Progress is streamed as
`llama_install` and is also available from:

### `GET /api/llama/install/status`

```json
{
  "state": "downloading",
  "label": "Vulkan",
  "variant": "vulkan",
  "tag": "b13019",
  "bytes": 12000000,
  "total": 36587626,
  "percent": 32.8,
  "speed": 5400000,
  "eta": 5,
  "message": "Downloading llama.cpp b13019…"
}
```

States: `idle`, `resolving`, `downloading`, `extracting`, `verifying`, `done`,
`cancelled`, `error`.

### `POST /api/llama/install/cancel`

Cancels an active install. Partial download data is kept for resume.

## Local API

### `GET` or `POST /api/localapi/models`

Returns models from an OpenAI-compatible server.

```json
{
  "models": [
    { "id": "mock-small", "name": "mock-small", "owned_by": null }
  ],
  "base_url": "http://127.0.0.1:1234/v1"
}
```

Optional POST body:

```json
{
  "base_url": "http://127.0.0.1:1234",
  "api_key": "..."
}
```

If `api_key` is blank, the saved server-side key is used.

## Model sources

Model sources are plugins (bundled: Hugging Face, ModelScope) that the core
drives through these routes. A source that is missing, disabled, or broken
returns `404`/`409` for browsing routes; the app keeps working. Download
status and cancel stay reachable even while a source is disabled.

### `GET /api/model-sources`

Lists enabled sources plus the current download state.

```json
{
  "sources": [
    {"id": "huggingface", "name": "Hugging Face", "description": "…", "storage_subdir": "huggingface", "config_schema": []}
  ],
  "download": {"state": "idle"}
}
```

### `GET /api/model-sources/<source>/search`

Query params: `q`, `sort=downloads|likes|recent`, `skip`, `limit`.

```json
{
  "models": [
    {
      "id": "bartowski/SmolLM2-135M-Instruct-GGUF",
      "author": "bartowski",
      "downloads": 121477,
      "likes": 24,
      "pipeline_tag": "text-generation",
      "gated": false,
      "private": false,
      "last_modified": "2026-..."
    }
  ],
  "skip": 0,
  "limit": 30,
  "has_more": true
}
```

### `GET /api/model-sources/<source>/models/<author>/<model>`

Returns model metadata and downloadable files with size, checksum,
quantization, split-shard information, and mmproj flags. The exact fields come
from the source plugin; the browser uses `id`, `files[].name`,
`files[].size`, `files[].quant`, `files[].split`, `files[].is_mmproj`,
`recommended`, `license`, `url`, and `gated`.

### `POST /api/model-sources/<source>/download`

```json
{
  "repo_id": "bartowski/SmolLM2-135M-Instruct-GGUF",
  "filename": "SmolLM2-135M-Instruct-Q4_K_M.gguf"
}
```

Downloads into the configured models folder under
`<storage_subdir>/<author>/<repo>/<file>.gguf` (Hugging Face models live under
`huggingface/`). Split shards download as a group. Gated Hugging Face models
need a token configured in Plugins (or `HF_TOKEN` in the environment).

### `GET /api/model-sources/<source>/download/status`

```json
{
  "state": "downloading",
  "source_id": "huggingface",
  "repo": "bartowski/SmolLM2-135M-Instruct-GGUF",
  "file": "SmolLM2-135M-Instruct-Q4_K_M.gguf",
  "bytes": 55000000,
  "total": 105454432,
  "percent": 52.1,
  "speed": 8300000,
  "eta": 6,
  "message": "Downloading SmolLM2..."
}
```

### `POST /api/model-sources/<source>/download/cancel`

Cancels the active download. The `.part` file remains for resume.
