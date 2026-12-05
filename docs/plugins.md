# Plugins and extension API

Handoff Runner is a **modular monolith**. The core owns the queue, run lifecycle,
history, logs, settings, backups, sandboxing, and the UI shell. Two extension
points sit beside it:

- **Providers** decide how a handoff reaches a model.
- **Workflows** decide what happens around a handoff.

The queue remains core-owned. A plugin cannot reorder the queue.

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
| `plan-then-code` | Workflow | Follows the Workspace toggle |

OpenCode and Plan-then-code live under `plugins/` and use the same interface as
third-party extensions.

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
from plugin_api import BaseProvider, ProviderResult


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
from plugin_api import BaseWorkflow, WorkflowResult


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

## Discovery and validation

At startup and on **Reload plugins**, the registry:

- scans `plugins/*/plugin.json`;
- validates the ID, API version, kind, manifest, and entry;
- ensures the entry stays inside the plugin folder;
- imports the module and requires `PROVIDER` or `WORKFLOW`;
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
| `path` | Text input for a path |

Optional fields can set `"optional": true`. Secret values are stored in the
local SQLite settings database and returned only as a `__set` flag.

Providers may additionally implement:

- `status(options)` — status object for UI/diagnostics.
- `field_options(field, options)` — dynamic select/datalist values.
- `action(action_id, options)` — provider-specific actions.

## Security

- Plugins run in-process. Only install code you trust.
- No remote plugin marketplace or automatic plugin installs.
- Entry paths cannot escape the plugin folder.
- Secrets are redacted from API responses.
- Broken or disabled providers fail with a clear run error.
- Plugin view never renders arbitrary plugin HTML; configuration is schema-driven.
