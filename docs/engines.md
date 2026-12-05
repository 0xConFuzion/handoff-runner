# Engines

Handoff Runner supports three execution engines. Choose one under
**Settings → Execution engine**. The current engine is shown in the queue
sidebar and on the Runner page.

Each run snapshots the saved engine settings when it starts. Changes made during
a run apply to the next run. If you try to run with unsaved settings, the app
asks whether to save first.

## OpenCode Go

**Best for:** a paid OpenCode subscription and its model catalogue.

**Requires:** the `opencode` CLI on `PATH` (or an absolute path) and a signed-in
account.

```bash
opencode auth login
opencode auth list
opencode models
```

The model picker is populated from `opencode models`, filtered to the
`opencode-go` provider. You can still type any `provider/model` manually.

Command shape:

```text
opencode run --model <model> [--agent <agent>] [--auto] <handoff text>
```

With **Attach file instead of inlining**:

```text
opencode run --model <model> [--agent <agent>] [--auto] --file <path> "Read the attached handoff and carry it out."
```

### Fields

| Field | Meaning |
| --- | --- |
| `opencode` binary | Command or absolute path |
| Go model | `provider/model` |
| Agent | Optional agent name for the code pass |
| Plan agent | Agent used for the read-only planning pass |
| Auto-approve | Adds `--auto`; requires confirmation in the UI |
| Attach file | Uses `--file` instead of inlining long content |

### Plan-then-code

When **Plan first, then code** is enabled, the runner:

1. Executes a read-only planning pass with the **Plan agent**.
2. Saves the result as `plan-<timestamp>-<name>.md`.
3. Executes the generated handoff with the normal agent.

The generated file is added to the queue disabled, so a later **Run queue** does
not repeat it.

## Custom CLI

**Best for:** Claude Code, Codex, Aider, a wrapper script, or a local command.

Placeholders are replaced with shell-quoted values using `shlex.quote`:

| Placeholder | Value |
| --- | --- |
| `{file}` | Absolute path to the handoff |
| `{filename}` | File name only |
| `{content}` | Full file contents |
| `{dir}` | Directory containing the handoff |
| `{workdir}` | Configured working directory |

Examples:

```bash
cat {file}                 # safe preview
claude -p {content}
codex exec {content}
aider --message {content}
my-agent --handoff {file} --cwd {workdir}
```

The process runs through `/bin/bash` in the working directory and receives:

```text
HANDOFF_FILE
HANDOFF_FILENAME
HANDOFF_DIR
HANDOFF_RUN_ID
HANDOFF_ITEM_ID
```

stdout and stderr stream into the Runner terminal line by line.

Use **Preview command** to inspect the final quoted command before running it.
The preview does not execute anything and substitutes `{content}` with a
placeholder.

## Local llama.cpp

**Best for:** fully local execution and no API account.

**Requires:** a `llama-server` binary and a GGUF model.

### Build llama-server

```bash
git clone https://github.com/ggml-org/llama.cpp
cmake -B llama.cpp/build -S llama.cpp
cmake --build llama.cpp/build --config Release -t llama-server
```

### Configure

1. Set **llama-server binary**.
2. Set **Model file** (or press **Scan models**).
3. Adjust port, context, GPU layers, threads, or extra arguments if needed.
4. Press **Start** in the model status card.

The server is managed by the app:

- It loads once and stays warm between handoffs.
- **Stop** unloads it.
- Changing the binary, model, port, or context stops a running server so the
  next run starts with the new configuration.
- The Runner shows a local-model strip with status and a start/stop control.

### Generation settings

| Field | Meaning |
| --- | --- |
| System prompt | Sent with every handoff |
| Temperature | `0`–`2` |
| Max tokens | `-1` for the server default |
| Context | Context window in tokens |
| GPU layers | `auto` or a number |
| Extra args | Passed through to `llama-server` |

Advanced fields are folded under **Advanced model options** in Settings.

### Plan-then-code

The local engine uses the same planning prompt. The model is asked to work
read-only and to return a complete markdown handoff. Bubblewrap confinement, if
enabled and available, provides the hard read-only guarantee; otherwise the
prompt is advisory.
