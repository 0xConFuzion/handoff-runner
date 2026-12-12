# Follow-up: per-task GitHub MCP read-only toggle

Status: **not implemented** – planned for a later PR.

The GitHub MCP tool source now supports the restriction headers
`X-MCP-Toolsets`, `X-MCP-Exclude-Tools`, and `X-MCP-Readonly` from its plugin
settings (`plugins/mcp-github/plugin.py`). This follow-up moves the read-only
choice out of global plugin settings and into the queue, so a single run can
be planned read-only while another run is allowed to push branches and open
pull requests.

## Desired behaviour

- A **GitHub: read-only** switch appears in the queue row settings panel and
  in the task import dialog.
- The switch is stored per handoff (queue entry), not per run.
- The effective read-only state is the OR of:
  - the plugin-level `readonly` switch, and
  - the queue entry's flag.
  Restrictions can only narrow what the PAT allows, never widen it.
- Default: off. Entries added by the importer inherit the dialog's value.

## Implementation sketch

### Store (`handoff_runner/store.py`)

- Add `github_readonly INTEGER NOT NULL DEFAULT 0` to the `queue` table
  through the existing `_ensure_columns` migration helper.
- Return the column from `get_queue()`.
- Add `set_queue_github_readonly(filename, enabled)`.

### Queue API (`handoff_runner/web/routes/queue.py`)

- `POST /api/queue/github-readonly` with `{filename, enabled}`, mirroring
  `/api/queue/toggle`, returning `{"files": …}`.

### Import (`handoff_runner/web/routes/importers.py`, `handoff_runner/task_import.py`)

- Accept an optional `github_readonly` boolean in the add/add-substeps
  payloads and pass it to `task_import.add()`.
- `add()` writes it to the new queue rows (or set it right after insertion).

### UI (`templates/index.html`, `static/js/app.js`)

- Add the switch to the queue row settings panel (`renderQueue` /
  `queueModelPanel`) and to the import dialog.
- Wire it to the new endpoint, reusing the existing queue update flow.

### Runner (`handoff_runner/runner.py`)

- In `_run_provider`, after `enabled_tool_sources(provider_options)`, look up
  the queue entry for `item["filename"]` and, when its flag is set, merge
  `{"readonly": "1"}` into the `mcp-github` source config before constructing
  `ProviderContext`.
- Keep the merge per item: do not mutate the shared `provider_options`.

## Tests

- Store migration adds the column to an existing database.
- Queue route round-trips the flag.
- Runner test: the flag reaches the `mcp-github` tool source options while
  other sources are unchanged.
- UI e2e: toggling in the queue row persists after a reload.

## Open questions

- Should the flag be generic (`mcp_readonly`, applied to every tool source) or
  GitHub-specific (`github_readonly`)? The current sketch is GitHub-specific.
- Should planning passes force read-only regardless of the flag? Today the
  planning pass already exposes only read-annotated tools.
