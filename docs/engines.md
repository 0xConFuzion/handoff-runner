# Engines

Handoff Runner supports multiple providers. Choose one under
**Settings → Execution engine**. Providers are pluggable; the queue and run
lifecycle are core-owned. The bundled OpenCode provider and Plan-then-code
workflow live under `plugins/`. The current engine is shown in the queue
sidebar and on the Runner page.

Each run snapshots the saved engine settings when it starts. Changes made during
a run apply to the next run. If you try to run with unsaved settings, the app
asks whether to save first.

## Preview (cat)

**Best for:** validating the queue and streaming without any model.

Reads the handoff and streams it to the Runner. No command, model, or filesystem
write is performed. This is the safest smoke test.

## OpenCode Go

**Best for:** a paid OpenCode subscription and its model catalogue.

This provider is a bundled plugin. It can be disabled in **Plugins**; its config
still appears under Settings when enabled.

**Requires:** the `opencode` CLI on `PATH` (or an absolute path) and a signed-in
account.

```bash
opencode auth login
opencode auth list
opencode models
```

The model picker is populated from `opencode models`, filtered to the
`opencode-go` provider. You can still type any `provider/model` manually.

**Upgrading from the CLI engine:** if your previous install ran OpenCode
through the Custom CLI engine (its command template was
`opencode run --auto {content}`), the next start promotes the engine to
OpenCode automatically and turns on **Plan first, then code**. Your OpenCode
binary/model/agent settings carry over. Switch back to Custom CLI in
Settings if you prefer the old behaviour.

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
| Plan model | Optional `provider/model` used only for the planning pass |
| Auto-approve | Adds `--auto`; requires confirmation in the UI |
| Attach file | Uses `--file` instead of inlining long content |

### Plan-then-code

When **Plan first, then code** is enabled, the runner:

1. Executes a read-only planning pass with the **Plan agent**, using the
   **Plan model** when one is set.
2. Saves the result as `plan-<timestamp>-<name>.md`.
3. Executes the generated handoff with the normal agent and model.

The generated file is added to the queue disabled, so a later **Run queue** does
not repeat it.

Every engine has an optional **Plan model** field that appears when
**Plan first, then code** is enabled. Leaving it blank uses the normal model.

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
| `{model}` | Effective model for this handoff or sub-step (see below) |

With **Plan first, then code** enabled, the planning pass substitutes the
**Plan model** here (and in `HANDOFF_MODEL`); the coding pass uses the normal
model.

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
HANDOFF_MODEL
HANDOFF_STEP_KEY
HANDOFF_STEP_INDEX        (sub-steps only)
HANDOFF_STEP_TITLE        (sub-steps only)
```

`HANDOFF_MODEL` carries the effective per-step model override (empty when none),
and `HANDOFF_STEP_KEY` the stable task fingerprint, so a wrapper script can
consume them even without the `{model}` placeholder.

stdout and stderr stream into the Runner terminal line by line.

Use **Preview command** to inspect the final quoted command before running it.
The preview does not execute anything and substitutes `{content}` with a
placeholder.

## Local llama.cpp

**Best for:** fully local execution and no API account.

The app can install llama.cpp for you. The toolchain card in Settings detects the
OS, architecture, GPU vendor, VRAM (when available), and available acceleration
runtimes.

### Automatic llama.cpp install

1. Open **Settings → Local llama.cpp**.
2. Choose an acceleration variant:
   - **CPU** — works everywhere.
   - **Vulkan** — NVIDIA, AMD, and Intel GPUs with Vulkan drivers.
   - **CUDA 12.x / 13.x** — NVIDIA; choose the bundled-runtime build if the CUDA
     toolkit/runtime is not installed.
   - **ROCm** — AMD with ROCm tooling.
   - **Metal** — automatically selected on macOS.
3. Press **Download llama.cpp**.
4. The app downloads the official GitHub release asset, verifies its SHA-256,
   safely extracts it under `data/tools/llama.cpp/`, and tests
   `llama-server --version` plus `--list-devices`.
5. GPU installs set GPU layers to `99`; CPU installs set it to `0`.

Downloaded binaries are discovered automatically on restart. You can still
enter an existing `llama-server` path manually.

### Automatic model download

Open the **Models** tab (or press **Browse models** in the local panel):

- Search any enabled model source (Hugging Face is bundled and enabled by
  default; ModelScope can be enabled in Plugins).
- View file sizes, quantization, license, and recommendation.
- See an estimated “fits GPU / may exceed VRAM” label using detected VRAM and
  context size.
- Download single-file or split-shard models with progress, resume, and SHA-256
  verification.
- The selected model is placed in the Settings model field after completion.

Models are saved under the configured models folder:

```text
models/<source>/<author>/<repo>/<file>.gguf
```

For Hugging Face that is `models/huggingface/...`; installs that used the old
`models/hf/...` folder are migrated automatically at startup. Gated/private
Hugging Face models need a token configured in the plugin (or `HF_TOKEN` in the
environment). Vision projector (`mmproj`) files are marked separately; split
models download all shards together.

**Requires:** a `llama-server` binary and a GGUF model.

### Build llama-server

```bash
git clone https://github.com/ggml-org/llama.cpp
cmake -B llama.cpp/build -S llama.cpp
cmake --build llama.cpp/build --config Release -t llama-server
```

### Configure

1. Set **llama-server binary**.
2. Set **Model file** (or press **Scan models**), and optionally a **Plan
   model** — a smaller GGUF loaded only for the planning pass. Switching models
   stops and restarts the managed server, so keep both files on fast storage.
3. Adjust port, context, GPU layers, threads, or extra arguments if needed.
4. Press **Start** in the model status card.

The server is managed by the app:

- It loads once and stays warm between handoffs.
- **Stop** unloads it.
- Changing the binary, model, port, or context stops a running server so the
  next run starts with the new configuration.
- The Runner shows a local-model strip with status and a start/stop control.
- While a run is active, `llama-server` output is stored in that run's history
  (stream `llama`). **Data & backups** has a toggle to disable it and a per-run
  line cap (default 5000). Run detail scans the stored output for load failures,
  OOM, GPU/CUDA errors, unexpected server exits, context pressure, and
  unparseable tool calls, and shows them as an issue list above the step logs.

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

### Tool loop

Local models execute handoffs through the bounded agent loop. The default tool
set is `read_file`, `list_dir`, `search_files`, `write_file`, `edit_file`, and
`run_command`. Paths are confined to the working directory, writes are atomic,
and commands use the same process supervisor and sandbox as queue runs.

- `local_max_steps` (default 25, range 0–200) caps tool-call steps. Set it to
  `0` to remove the cap and let the loop run until it finishes, hits the
  deadline, or is stopped.
- `tool_approval_mode` is `auto_safe` by default (reads automatic, writes and
  commands ask), `always` (every tool asks), or `never` (unattended).
- Approvals appear in the Runner as **Allow**, **Allow for this run**, and
  **Deny**. **Allow for this run** is in-memory only.
- Tool activity is logged with `→ tool · target` / `← result` lines.
- At the default **Normal** detail level every model turn ends with a timing
  line such as
  `⏱ step 2 · 2.4s · 1.2k→180 tok · prefill 900ms · 62 tok/s · ttft 1.5s`,
  and the handoff ends with an `⏱ N steps · …` total. llama.cpp reports its own
  prefill/decode split; other OpenAI-compatible servers report token usage and
  the client fills in wall time and time to first output.
- When the managed server has to load a different model (for example between
  the plan and code passes), it logs `Model loaded in Xs` before the first
  timing line, so swap cost is separate from generation time.

Servers that support native OpenAI tool calls stream `delta.tool_calls`.
Servers that reject `tools` are retried once without them, and common textual
formats (Qwen, Hermes, Mistral, Llama) are parsed. See
[Settings and safety](settings.md#local-tool-loop).

### Plan-then-code

The local engine uses the same planning prompt. The model is asked to work
read-only and to return a complete markdown handoff. When a **Plan model** is
set, the runner swaps the managed server to it for this pass and back to the
code model afterwards; the Runner log shows
`Plan pass model: <path>` so the switch is visible. The planning pass uses a
read-only tool executor: `write_file` and `edit_file` are rejected, and
`run_command` still honours the approval mode. Bubblewrap confinement, if
enabled and available, provides the hard read-only guarantee; otherwise the
prompt is advisory.


## Local API

**Best for:** an existing model server you already run and manage.

Use this engine when LM Studio, Ollama, vLLM, or another server already exposes
an OpenAI-compatible API.

- **Base URL** — for example `http://127.0.0.1:1234` (LM Studio) or
  `http://127.0.0.1:11434` (Ollama). `/v1` is added automatically.
- **Model** — press **Load models** to query `/v1/models`, or type an id.
- **Plan model** — optional second id for the planning pass. The app never
  starts or stops this server, so the endpoint must be able to switch or serve
  that model itself.
- **API key** — optional bearer token, stored server-side and never returned to
  the browser.
- **System prompt / temperature / max tokens** — sent with each handoff.

The runner posts to `{base}/v1/chat/completions`, streams SSE or NDJSON output,
and cancels through the same Stop control as the other engines.

### Tool loop

This engine uses the same bounded tool loop, tool set, limits, and approval
banner as the managed llama.cpp engine. See
[Tool loop](engines.md#tool-loop) above and
[Settings and safety](settings.md#local-tool-loop). Native tool calls work best
with LM Studio, vLLM, Ollama `/v1`, and llama.cpp servers that run with
`--jinja` and a tool-capable chat template.
