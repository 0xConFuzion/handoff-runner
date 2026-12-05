# Getting started

## Requirements

- Python 3.10 or newer
- Flask 3.x (installed from `requirements.txt`)
- A browser
- Optional: an agent CLI (OpenCode, Claude Code, Codex, Aider, or your own)
- Optional: Python packages needed by the local llama engine are not required;
  llama.cpp is an external binary.

## Install

```bash
git clone <repository-url> handoffrunner
cd handoffrunner
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
./run.sh
```

The launcher opens **http://127.0.0.1:8765** automatically.

```bash
./run.sh --no-open        # do not open a browser
./run.sh --port 9000      # choose a port
./run.sh --host 0.0.0.0   # expose on the LAN (read the safety notes first)
```

Runtime data is created in `./data/`:

```text
data/app.db             SQLite settings, queue, runs, items, logs
data/backups/           Optional pre-handoff working-directory snapshots
```

The database and backups are ignored by git.

## First run

The repository includes three sample handoffs. You can validate the whole
workflow without invoking a model.

1. Open **Settings → Execution engine**.
2. Choose **Custom CLI**.
3. Use the **Preview (cat)** preset. The command becomes `cat {file}`.
4. Confirm the **Handoff folder** and **Working directory** point where you
   expect.
5. Return to **Queue** and press **Run 3** in the top bar.

The Runner opens, streams the contents of each handoff, and records the run in
**History**. This is the safest smoke test for the queue, streaming, history,
and backup features.

## Add your own handoffs

Any `.md` file in the handoff folder is discovered automatically.

- Drag files anywhere onto the app.
- Use **Choose files** in the queue sidebar.
- Press **New handoff** to compose one in the app.
- Drop files directly into the handoff folder and press **Rescan folder**.

The file picker accepts `.md` only. `.markdown` files are not treated as
handoffs by the server.

A useful handoff usually contains:

```markdown
# Short title

## Context

What has already happened, and what state is the repository in?

## Goal

The one focused outcome this agent should produce.

## Constraints

- What must not change.
- How to verify the result.
- What to report at the end.
```

## Configure a real engine

### OpenCode Go

```bash
opencode auth login
opencode models        # confirm models are available
```

Then in **Settings → Execution engine → OpenCode Go**:

1. Set the `opencode` binary path if it is not on `PATH`.
2. Press **Refresh models**.
3. Choose a `opencode-go/...` model.
4. Set an agent (for example `build`) if your workflow uses one.

The UI shows whether the account is signed in and how many Go models were
found.

### Custom CLI

Choose **Custom CLI** and enter a command template. Use a preset or write your
own:

```bash
claude -p {content}
codex exec {content}
aider --message {content}
cat {file}
```

Use **Preview command** to see the exact shell-quoted command that would run for
the first queued handoff. The preview does not execute anything.

### Local llama.cpp

You need a `llama-server` binary and a GGUF model.

```bash
git clone https://github.com/ggml-org/llama.cpp
cmake -B llama.cpp/build -S llama.cpp
cmake --build llama.cpp/build --config Release -t llama-server
```

In **Settings → Local llama.cpp**:

1. Point **llama-server binary** at the built binary.
2. Scan for models and choose a `.gguf` file.
3. Start the model from the status card.
4. Return to the queue and run a handoff.

The model stays warm between runs until you stop it or the app exits.

## Next steps

- [Queue, runner, and history](queue-and-runs.md)
- [Settings and safety](settings.md)
- [Engines](engines.md)
- [Troubleshooting](troubleshooting.md)
