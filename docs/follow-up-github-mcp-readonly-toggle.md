# Follow-up: per-task GitHub MCP read-only toggle

Status: **implemented** on `feat/mcp-tool-sources`.

The GitHub MCP tool source supports the restriction headers
`X-MCP-Toolsets`, `X-MCP-Exclude-Tools`, and `X-MCP-Readonly` from its plugin
settings (`plugins/mcp-github/plugin.py`). The queue toggle moves the
read-only choice per handoff, so one run can be planned read-only while
another is allowed to push branches and open pull requests.

## Behaviour

- The **GitHub read-only** switch lives in the queue row menu and in the
  task import dialog.
- The switch is stored per handoff (`queue.github_readonly`), not per run.
- The effective read-only state is the OR of the plugin-level `readonly`
  switch and the queue entry's flag. Restrictions only narrow what the PAT
  allows, never widen it.
- Default: off. Imported handoffs inherit the dialog's value.

## Implementation

- `handoff_runner/store.py`: `github_readonly` column on `queue` (with the
  `_ensure_columns` migration), returned by `get_queue`/`get_queue_entry`,
  written by `set_queue_github_readonly`.
- `handoff_runner/web/routes/queue.py`: `POST /api/queue/github-readonly`.
- `handoff_runner/web/routes/importers.py` + `handoff_runner/task_import.py`:
  optional `github_readonly` for add/add-substeps.
- `static/js/app.js`: row-menu item, `GitHub RO` badge, import-dialog switch.
- `handoff_runner/runner.py`: `_run_provider` merges `{"readonly": "1"}` into
  the `mcp-github` tool source config when the queue entry is flagged, without
  mutating the shared options.

## Tests

- Store round-trip and migration coverage (`tests/test_queue.py`,
  `tests/test_migrations.py`).
- Queue API round-trip and boolean validation
  (`tests/test_queue_mode_api.py`).
- Importer add/add-substeps (`tests/test_import_api.py`).
- Runner merge into the tool source options (`tests/test_runner_refactor.py`).
- Playwright round-trip through a reload
  (`tests/test_e2e_queue_steps.py`).

## Decisions

- The flag is GitHub-specific (`github_readonly`) rather than generic; it can
  be generalised if another tool source grows a read-only mode.
- Planning passes are unchanged: they already expose only read-annotated tools.
