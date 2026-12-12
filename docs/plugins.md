# Plugins and extension API

Handoff Runner is a **modular monolith**. The core owns the queue, run lifecycle,
history, logs, settings, backups, sandboxing, and the UI shell. Five extension
points sit beside it:

- **Providers** decide how a handoff reaches a model.
- **Importers** decide how a document becomes individual queue tasks.
- **Workflows** decide what happens around a handoff.
- **Services** run in the background on their own thread for the life of the app
  (for example, the bundled watchdog).
- **Model sources** decide where the Models tab browses and downloads GGUF
  files from (Hugging Face and ModelScope are bundled).
- **Tool sources** add extra tools to the local agent tool loop (for example,
  MCP servers such as Context7, Tavily, GitHub, Playwright, or Taskmanager).

The queue remains core-owned. A plugin cannot reorder the queue or write
handoff files directly. Importers return task data; the core renders, names,
writes, and syncs the files.

## Built-in providers

| ID | Provider |
| --- | --- |
| `preview` | Preview (cat) — streams the file without executing anything |
| `cli` | Custom CLI command templates |
| `local` | Managed local llama.cpp |
| `api` | Existing OpenAI-compatible local server |

These are always enabled and cannot be removed.

## Bundled plugins

| ID | Kind | Default |
| --- | --- | --- |
| `opencode` | Provider | Enabled |
| `markdown-tasks` | Importer | Enabled |
| `plan-then-code` | Workflow | Follows the Workspace toggle |
| `git-branch-per-run` | Workflow | Disabled |
| `watchdog` | Service | Disabled |
| `notifications` | Service | Disabled |
| `perf-exporter` | Service | Disabled |
| `huggingface` | Model source | Enabled |
| `modelscope` | Model source | Disabled |
| `mcp-context7` | Tool source | Disabled |
| `mcp-tavily` | Tool source | Disabled |
| `mcp-github` | Tool source | Disabled |
| `mcp-playwright` | Tool source | Disabled |
| `mcp-taskmanager` | Tool source | Disabled |

All bundled plugins live under `plugins/` and use the same interface as
third-party extensions. The Models tab keeps working with no model source
enabled: it still lists local GGUF files, and the source routes answer
`409` with a clear message.

## External plugin layout

```text
plugins/
  my-provider/
    plugin.json
    plugin.py
```

### Provider manifest

```json
{
  "id": "my-provider",
  "name": "My Provider",
  "version": "1.0.0",
  "api_version": 1,
  "kind": "provider",
  "entry": "plugin.py",
  "description": "Runs handoffs through my service.",
  "enabled_by_default": false
}
```

### Provider module

```python
from handoff_runner.plugin_api import BaseProvider, ProviderResult


class MyProvider(BaseProvider):
    id = "my-provider"
    name = "My Provider"
    version = "1.0.0"
    description = "Runs handoffs through my service."
    config_schema = [
        {"key": "endpoint", "label": "Endpoint", "type": "text"},
        {"key": "token", "label": "Token", "type": "secret"},
    ]

    def validate(self, options):
        if not options.get("plugin_config", {}).get(self.id, {}).get("endpoint"):
            raise ValueError("Set the endpoint first.")

    def label(self, options):
        return "My Provider"

    def run(self, ctx, *, system_prompt="", capture=None, read_only=False):
        content = ctx.read_handoff()
        config = (ctx.options.get("plugin_config") or {}).get(self.id, {})
        # Call your service, then stream lines:
        ctx.log("Sending handoff to my service…", "system")
        ctx.log("done")
        return ProviderResult("success", 0)


PROVIDER = MyProvider()
```

External provider configuration is namespaced in settings as:

```text
plugin.<plugin-id>.<field-key>
```

It is passed to the provider in `options["plugin_config"][<plugin-id>]`.

### Importer manifest

```json
{
  "id": "my-importer",
  "name": "My Importer",
  "version": "1.0.0",
  "api_version": 1,
  "kind": "importer",
  "entry": "plugin.py",
  "description": "Turns a document into queue tasks.",
  "enabled_by_default": true
}
```

### Importer module

```python
from handoff_runner.plugin_api import BaseImporter, ParsedTask


class MyImporter(BaseImporter):
    id = "my-importer"
    name = "My Importer"
    version = "1.0.0"
    description = "Turns a document into queue tasks."
    config_schema = []

    def parse(self, text, *, filename, options):
        # Pure parsing only: no file writes, queue changes, or network calls.
        return [
            ParsedTask(
                index=0,
                title="First task",
                body="Details for the first task.",
                start_line=1,
                end_line=3,
                kind="heading",
                completed=False,
                section="Plan",
            )
        ]


IMPORTER = MyImporter()
```

`ParsedTask` fields:

| Field | Meaning |
| --- | --- |
| `index` | Zero-based task index; the core renumbers results |
| `title` | Short task title used for the handoff heading and filename |
| `body` | Markdown body for the generated handoff |
| `start_line` / `end_line` | 1-based source line range shown in the preview |
| `kind` | `checkbox`, `numbered`, `heading`, `document`, or a custom label |
| `completed` | True for `[x]` tasks; completed tasks are skipped by default |
| `section` | Optional parent section shown in the preview and provenance note |

The core writes one file per selected task. A plugin cannot choose an absolute
path or overwrite an existing handoff; the core sanitizes names and adds a
numeric suffix when needed.

The importer preview/add API is documented in [api.md](api.md). The bundled
`markdown-tasks` plugin is a complete example.

### Workflow manifest

```json
{
  "id": "my-workflow",
  "name": "My Workflow",
  "version": "1.0.0",
  "api_version": 1,
  "kind": "workflow",
  "entry": "plugin.py",
  "description": "Runs a custom pre-step.",
  "enabled_by_default": false,
  "hooks": ["before_item"]
}
```

### Workflow module

```python
from handoff_runner.plugin_api import BaseWorkflow, WorkflowResult


class MyWorkflow(BaseWorkflow):
    id = "my-workflow"
    name = "My Workflow"
    version = "1.0.0"
    description = "Runs a custom pre-step."
    hooks = ["before_item"]

    def before_item(self, ctx, config):
        ctx.log("Running pre-step…", "system")
        # Optionally replace the file that the provider will execute:
        # return WorkflowResult(execute_path=path, note="pre-step → file")
        return None


WORKFLOW = MyWorkflow()
```

A workflow may return an error via `WorkflowResult(error="...")`; the core marks
the item failed and skips the provider run for that item.

### Service manifest

```json
{
  "id": "my-service",
  "name": "My Service",
  "version": "1.0.0",
  "api_version": 1,
  "kind": "service",
  "entry": "plugin.py",
  "description": "Runs in the background beside the app.",
  "enabled_by_default": false
}
```

### Service module

```python
import threading

from handoff_runner.plugin_api import BaseService


class MyService(BaseService):
    id = "my-service"
    name = "My Service"
    version = "1.0.0"
    description = "Runs in the background beside the app."
    config_schema = [
        {"key": "interval", "label": "Interval (seconds)", "type": "number", "default": "30"},
    ]
    config_actions = [{"id": "ping", "label": "Send a test ping"}]

    def __init__(self):
        self._stop = threading.Event()
        self._thread = None
        self._ctx = None

    def validate(self, options):
        if float(options.get("interval") or 30) <= 0:
            raise ValueError("Interval must be positive.")

    def status(self, options):
        return {"running": self._thread is not None}

    def action(self, action_id, options):
        if action_id != "ping":
            raise RuntimeError(f"Unknown action: {action_id}")
        return {"ok": True}

    def start(self, ctx):
        self._ctx = ctx
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, args=(self._stop,), daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None

    def _loop(self, stop):
        while not stop.wait(1):
            ctx = self._ctx
            try:
                ctx.store.get_settings()
            except Exception:
                pass


SERVICE = MyService()
```

The context passed to `start()` exposes `store`, `manager`, `config`,
`current_config()`, `data_dir`, `log()`, and `retry_failed()`. Services own their
threads; the app only calls `start()` and `stop()`. Keep work out of the request
path and catch exceptions inside your loop so a service can never take the app
down.

### Tool source manifest

```json
{
  "id": "mcp-context7",
  "name": "Context7",
  "version": "1.0.0",
  "api_version": 1,
  "kind": "tool_source",
  "entry": "plugin.py",
  "description": "Library documentation from Context7.",
  "enabled_by_default": false
}
```

### Tool source module

Most MCP servers need only configuration; `McpToolSource` implements the
JSON-RPC client (stdio child process or streamable HTTP) for you:

```python
from handoff_runner.agent.mcp import McpToolSource

TOOL_SOURCE = McpToolSource(
    id="mcp-context7",
    name="Context7",
    config_schema=[
        {"key": "url", "label": "MCP endpoint", "type": "text",
         "default": "https://mcp.context7.com/mcp"},
        {"key": "api_key", "label": "API key", "type": "secret", "optional": True},
    ],
)
```

For anything non-standard, subclass `BaseToolSource` from
`handoff_runner.plugin_api` and implement `list_tools(options)` and
`call_tool(name, arguments, options)` yourself.

How the core treats contributed tools:

- Names are namespaced as `mcp__<plugin-id>__<tool>` (sanitized and capped at
  64 characters, with numeric suffixes on collision).
- Every call goes through the same approval banner and history as the built-in
  tools. A tool is treated as **mutating** unless the server's tool annotation
  sets `readOnlyHint: true` *and* you have explicitly trusted it: turn on
  **Trust read-only annotations** for that server, or list the tool under
  **Trusted read-only tools**. The list accepts either the server's raw name
  (`echo`) or the namespaced name shown in the approval banner
  (`mcp__<plugin-id>__echo`); use `*` to trust every read-only tool from that
  server. The hint is the server's own claim, so it is not trusted by default.
- Read-only (planning) passes only expose trusted read-only tools.
- Arguments are validated against the tool's `inputSchema` (required fields and
  size limits); results are capped to the tool output limit.
- A server that fails to start is logged and skipped; the run continues with
  the built-in tools.
- Stdio servers get a scrubbed environment (see `envpolicy`): only the
  allowlisted variables plus whatever you put in the plugin's `env` field.

## Discovery and validation

At startup and on **Reload plugins**, the registry:

- scans `plugins/*/plugin.json`;
- validates the ID, API version, kind, manifest, and entry;
- ensures the entry stays inside the plugin folder;
- imports the module and requires `PROVIDER`, `WORKFLOW`, `IMPORTER`, or
  `SERVICE` according to the declared kind;
- matches the object ID to the manifest ID;
- reports broken plugins in the Plugins view without crashing the app.

Plugin code is trusted local Python. Installing one is equivalent to running its
code.

## Plugin config schema

Supported field types:

| Type | UI |
| --- | --- |
| `text` | Text input |
| `textarea` | Multiline input |
| `number` | Numeric input |
| `switch` | Toggle |
| `select` | Dropdown with static `options` |
| `secret` | Password input; value never returned by the API |
| `secret_textarea` | Multiline secret input (for example `KEY=VALUE` env blocks); value never returned by the API |
| `path` | Text input for a path |

Optional fields can set `"optional": true`. A field can set `"default"` (for
example `"default": "1"` or `"default": "auto"`); the Plugins UI and the
plugin receive that value until the user saves an override. Secret values are
stored in the local SQLite settings database and returned only as a `__set`
flag.

Providers may additionally implement:

- `status(options)` — status object for UI/diagnostics.
- `field_options(field, options)` — dynamic select/datalist values.
- `action(action_id, options)` — provider-specific actions.

Services may implement:

- `validate(options)` — checked when their configuration is saved.
- `status(options)` — shown under the service in the Plugins view.
- `config_actions` and `action(action_id, options)` — buttons in the config
  modal, such as sending a test notification.

## Formatting a source for the Markdown Tasks importer

Any of these shapes works out of the box:

```markdown
- [ ] Short task title
  Details, constraints, and verification.
```

```markdown
## Phase one

Context for the phase.

## Phase two

Context for the phase.
```

If an AI is cleaning up a messy document, give it this prompt:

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

## Security

- Plugins run in-process. Only install code you trust.
- No remote plugin marketplace or automatic plugin installs.
- Entry paths cannot escape the plugin folder.
- Secrets are redacted from API responses.
- Broken or disabled providers fail with a clear run error.
- Importer output is written only through the core into the handoff folder.
- Remote URL loading resolves once, validates the address, and connects only
  to that pinned IP (HTTPS keeps the original SNI/certificate host). It blocks
  private, loopback, link-local, and reserved addresses by default. The importer
  setting **Allow private-network URLs** is an explicit opt-in for trusted local
  networks.
- Plugin view never renders arbitrary plugin HTML; configuration is schema-driven.

### Model source manifest

```json
{
  "id": "my-source",
  "name": "My source",
  "version": "1.0.0",
  "api_version": 1,
  "kind": "model_source",
  "entry": "plugin.py",
  "description": "Browses and downloads GGUF models from my registry.",
  "enabled_by_default": false
}
```

### Model source module

```python
from handoff_runner.plugin_api import BaseModelSource


class MySource(BaseModelSource):
    id = "my-source"
    name = "My source"
    version = "1.0.0"
    description = "Browses and downloads GGUF models from my registry."
    storage_subdir = "my-source"  # models/<subdir>/<author>/<repo>/<file>
    config_schema = [
        {"key": "token", "label": "Access token", "type": "secret", "optional": True},
    ]

    def search(self, query="", sort="downloads", skip=0, limit=30, config=None):
        # Return {"models": [...], "skip": skip, "limit": limit, "has_more": bool}
        return {"models": [], "has_more": False}

    def model_detail(self, repo_id, config=None):
        # Return at least {"id": repo_id, "files": [...]} for the browser.
        return {"id": repo_id, "files": [], "recommended": None}

    def download_plan(self, repo_id, filename, config=None):
        # The core downloads these entries; never write files yourself.
        return [
            {
                "url": "https://example.com/model.gguf",
                "filename": "model.gguf",
                "size": 123,
                "sha256": None,
                "primary": True,
            }
        ]


MODEL_SOURCE = MySource()
```

The core validates every plan entry (HTTP(S) URL, flat filename), resolves
the destination inside the models folder, and owns resume, checksums,
progress events, cancellation, and the one-download-at-a-time lock. A model
source cannot write files. Configuration is namespaced as
`plugin.<plugin-id>.<field-key>` and passed to each method as ``config``.

Model sources also appear in the **Plugins** tab (Browse, Configure, enable
toggle) and drive the **Models** tab's browser and download card.
