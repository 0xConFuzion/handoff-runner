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
./run.sh --host 0.0.0.0   # listen on every interface (LAN opt-in below)
./run.sh --host 0.0.0.0 --allow-host mynas.lan
```

### Exposing on the LAN (optional)

Binding `0.0.0.0` (or `::`) only makes the socket reachable; the app still
rejects every request whose `Host` is not a loopback name. To serve a LAN
deliberately, approve the hostnames or IPs you will actually browse with:

- `--allow-host mynas.lan --allow-host 192.168.1.50` (repeatable), or
- the environment variable `HANDOFF_ALLOWED_HOSTS=mynas.lan,192.168.1.50`.

Approved hosts are printed at startup. The one-time first-run sign-in still
applies to every visitor, and the printed URL points at loopback so your own
browser always gets a session; LAN visitors open the first-run URL with their
approved hostname (or you can hand them a second link from a fresh start).
Optional: pin the exact origins you expect with
`HANDOFF_EXPECTED_ORIGINS=http://mynas.lan:8765`.

Runtime data is created in `./data/`:

```text
data/app.db             SQLite settings, queue, runs, items, logs
data/backups/           Optional pre-handoff working-directory snapshots
```

The database and backups are ignored by git.

## Signing in (first run)

The control API is operator-only. When the app starts it prints a
**first-run URL** in the terminal and (unless you pass `--no-open`) opens it
for you:

```text
  First run: open this URL to sign in (single-use, expires in a few minutes):
  http://127.0.0.1:8765/first-run?bootstrap=<token>
```

- Opening the link signs **that browser** in and the link stops working.
- The token expires if nobody opens it within a few minutes.
- If you missed it, close the app and start it again to print a fresh link.

Until a browser is signed in, opening the app shows a short "operator
check-in" page instead of the UI. The link is the only way to get a session:
it never appears in the app's HTML, logs, or the environment of the commands
it runs, so the coding agents cannot sign themselves in or drive the API.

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

You can let the app install llama.cpp and download a model.

1. Open **Settings → Local llama.cpp**.
2. Accept the detected acceleration variant (CPU, Vulkan, CUDA, ROCm, or Metal)
   and press **Download llama.cpp**.
3. Open the **Models** tab, search for a GGUF repository, choose a
   quantization, and download it.
4. Press **Start** to load the model.
5. Return to the queue and run a handoff.

The managed binary is stored under `data/tools/llama.cpp/`. Models are stored
under the configured models folder
(`models/<source>/<author>/<repo>/`; Hugging Face uses `models/huggingface/`).

You can still build llama.cpp yourself and point the binary field at
`llama-server`, or place an existing `.gguf` file in the models folder and press
**Scan models**.

The model stays warm between runs until you stop it or the app exits.

### Local API

If you already run LM Studio, Ollama, vLLM, or another OpenAI-compatible
server, choose **Local API** instead:

1. Set the base URL, for example `http://127.0.0.1:1234`.
2. Press **Load models** and choose an id, or type it manually.
3. Optionally add an API key.
4. Start running handoffs.

The app does not manage that server's process or models.

## Next steps

- [Queue, runner, and history](queue-and-runs.md)
- [Settings and safety](settings.md)
- [Engines](engines.md)
- [Troubleshooting](troubleshooting.md)
