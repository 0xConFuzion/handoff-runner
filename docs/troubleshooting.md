# Troubleshooting

## The page says “operator check-in” / the API returns 401

The app requires a browser session, obtained once from the first-run URL
printed in the terminal at startup.

- Open the **first-run URL** from the terminal output of the running app.
  It is single-use and expires after a few minutes, so an old link will not
  work.
- If you missed it, stop the app and start it again; a fresh URL is printed
  every startup. (`./run.sh --no-open` still prints the URL, it just does not
  open a browser for you.)
- A new browser, a private window, or a cleared cookie store needs a fresh
  link again.
- The token never appears in the page, logs, or agent output; if you suspect
  you lost it, restart is the only way to get one.
- A signed-in browser can be signed out with `POST /api/auth/logout`
  (for example via `curl`), or simply by closing the browser and clearing its
  cookies.
- When a run is active, some actions (saving settings, reloading plugins,
  starting/stopping llama-server, model downloads, model refresh) are paused
  and show “A run is in progress…” — wait for the run to finish or stop it.

## The app opens but the page says “Could not reach the app”

- Confirm the server is running and on the expected port.
- Look at the terminal where `./run.sh` is running.
- Press **Retry** in the error banner.
- Check that another process is not using port 8765:

  ```bash
  ss -ltnp | grep 8765
  ```

  Use `./run.sh --port 9000` if needed.

## A plugin does not appear or is disabled

- Confirm `plugins/<id>/plugin.json` exists and has a valid `id`, `api_version`,
  `kind`, and `entry`.
- Press **Reload plugins** and check the error banner in the Plugins view.
- Manifest IDs must match the `PROVIDER`/`WORKFLOW` object `id`.
- Entry files cannot escape the plugin folder.
- Broken plugins are isolated; they do not crash the app.
- Provider plugins can be disabled; selecting a disabled provider fails the run
  with a clear error. Re-enable it in Plugins.
- Plugins are trusted local Python code; only install code you trust.

## Plan-then-code is not running

- Enable the **Plan then code** workflow in Plugins or the Workspace toggle.
- A workflow failure marks that handoff failed and skips its provider run.
- Plan-then-code writes generated files under the handoff folder and disables
  them so a later queue run does not duplicate the work.

## The queue stays empty

- The handoff folder must contain `.md` files. The server does not scan
  `.markdown` files.
- Confirm **Settings → Handoff folder** points at the folder you expect.
- Press **Rescan folder**.
- If you added a `.markdown` file, rename it to `.md`.

## A file dropped into the app is renamed

The server sanitises filenames and avoids overwriting. A name that already
exists becomes `name (2).md`; a `.markdown` file is not accepted by the picker.
The toast reports the final name.

## “Run” is disabled

All handoffs are paused or the queue is empty. Enable at least one switch or add
a handoff. The button tooltip also explains this.

## “A run is already in progress”

Only one run can be active at a time. Wait for it to finish or press **Stop** in
the top bar. Queue row actions are disabled while a run is active.

## Settings are not saved

- Press **Save settings** in the sticky bar.
- `Ctrl`/`Cmd` + `S` also saves.
- If you switch tabs while dirty, the app asks whether to save.
- Validation errors are shown as toasts. Common causes: the workdir does not
  exist, the model binary is missing, or the model path is not a file.

## OpenCode shows “No credentials” or no models

```bash
opencode auth login
opencode auth list
opencode models
```

- Make sure the binary path in Settings is correct.
- Press **Refresh models**.
- The model must be in `provider/model` form.
- If the account has no `opencode-go` models, the UI says so; you can still type
  another provider/model manually.

## llama.cpp download fails

- GitHub API may be rate-limited. Try again later or open the releases page
  manually.
- Unsupported OS/architecture: use an existing binary via the binary field.
- GPU variant fails to launch: choose CPU or Vulkan, or install the matching
  runtime (CUDA toolkit, ROCm, Vulkan loader).
- Checksum failures are rejected automatically; retry the download.
- Installed binaries live under `data/tools/llama.cpp/` and can be removed
  safely.

## Model browsing or downloads fail

- Public GGUF search requires network access to the source (for example
  `huggingface.co` or `modelscope.cn`).
- Gated Hugging Face models need a token in **Plugins → Hugging Face →
  Configure** (or `HF_TOKEN` / `HUGGING_FACE_HUB_TOKEN` in the environment).
- If the Models tab says no source is enabled, turn the source on in Plugins.
  A source that fails to load shows its error in the Plugins banner.
- Split models download all shards as a group; wait for the whole group.
- `mmproj` files are vision projectors, not standalone text models.
- Large downloads need free disk space; the app checks before starting.
- Cancelled downloads keep a `.part` file and can be resumed.
- If a model does not appear in the Models tab, press **Refresh**.

## Local API engine cannot connect

- Confirm the base URL is reachable from the machine running Handoff Runner.
- Press **Load models** to test `/v1/models`.
- LM Studio default: `http://127.0.0.1:1234`.
- Ollama default: `http://127.0.0.1:11434` (the app adds `/v1`).
- The model id must match exactly what the server reports.
- If the server requires a key, enter it in Settings; it is stored server-side.
- The Local API engine expects an OpenAI-compatible
  `/v1/chat/completions` endpoint with streaming responses.

## The local model does not use tools

- Native tool calls need a tool-capable model and server. For llama.cpp, run
  `llama-server` with `--jinja` and a chat template that supports tools.
- LM Studio, vLLM, and Ollama `/v1` usually support native tool calls.
- Some servers reject the `tools` payload with HTTP 400. The app retries once
  without tools and parses common textual formats (Qwen, Hermes, Mistral,
  Llama). Prose and a tool example in the same message are treated as text, so
  the example is never executed.
- If the item fails with `tool step limit reached`, raise **Max tool steps** or
  set it to `0` for unlimited steps, or split the handoff. `no progress` means
  the same call repeated three times.
- `tool call was truncated` means the response hit **Max tokens**; raise it or
  ask for a smaller step.

## MCP tools are missing

- Enable the tool source in **Settings → Plugins**; the plugins ship disabled
  until you configure them.
- Check the transport: a **Command** means a stdio server, otherwise the
  **URL** is used. Context7 and Tavily can run either way; GitHub defaults to
  its remote endpoint; Playwright and Taskmanager are stdio.
- The runner log shows `MCP server “<id>” is unavailable: <reason>` when a
  server cannot start or answer. Common causes: the command is not on `PATH` of
  the app process, the URL is unreachable, or the server needs an API key.
- Stdio servers only see a scrubbed environment. Put required variables in the
  plugin's **Environment** field (`KEY=VALUE` per line).
- Tools are namespaced `mcp__<plugin-id>__<tool>`; a name collision gets a
  numeric suffix.
- Write-capable MCP tools are hidden during plan passes and prompt for approval
  like `write_file`/`run_command`. Tools the server annotates `readOnlyHint`
  run without prompts in `auto_safe` mode.

## No approval prompt appears

- The approval prompt applies to the Local API and Local llama.cpp engines.
- Check **Settings → Workspace → Tool approval**. `never` runs tools without
  asking; `auto_safe` only asks for writes and commands.
- Confirm the Live badge in the top bar is connected; the prompt arrives over
  `/api/run/stream`.
- Reloading the page is safe: `pending_approval` is part of `/api/state` and the
  initial SSE snapshot, so the banner reopens if the run is still waiting.
- A denied call is returned to the model as `Denied by user.` If no later tool
  succeeds, the item fails with `tool call denied`.

## llama-server will not start

- In Docker, rebuild the image after upgrading: it ships the OpenMP and
  brotli runtime libraries the managed llama.cpp downloads need. An error such
  as `libgomp.so.1: cannot open shared object file` means the image is older
  than the downloaded release.
- Confirm the binary path is an executable file.
- Confirm the model path is a `.gguf` file.
- Check the port is free.
- Watch the local model card and the Runner terminal for the last log line.
- On CPU-only machines, set GPU layers to `0`.
- If the model is too large for RAM, reduce context or choose a smaller file.
- On a Radeon GPU with both ROCm and Vulkan installed, the **Vulkan** variant is
  usually faster and uses much less power; ROCm is the better pick for Instinct
  cards. If a ROCm build behaves oddly on RDNA4 (`gfx120x`), try Vulkan or set
  `ROCBLAS_USE_HIPBLASLT=0` in the environment before starting the app.
- Flash attention, quantized KV cache, and prefix reuse are not added by the
  app. For faster local runs, add extra args such as
  `-fa on -ctk q8_0 -ctv q8_0 --cache-reuse 256`.

## The local model reloads between plan and code

With **Plan first, then code** and a **Plan model** set, the managed
`llama-server` restarts between passes so only one model is resident. That is
expected. To avoid reloads, leave the plan model blank, or point the Local API
engine at a server that can host both models.

## Bubblewrap is unavailable

The Settings page shows an amber note: “bubblewrap was not found. Runs continue
without confinement, even when this is on.” The app does not fail the run.

- Install bubblewrap through your package manager to enable confinement.
- Or turn the toggle off and accept the normal working-directory scope.
- This is separate from backups; backups still work.

## A handoff failed

- Open **History** and choose the failed run.
- Failed items open automatically and load their logs lazily.
- Check the item note (exit code or failure reason).
- Use **Retry failed** on the Runner, or **Re-run N files** in history.
- If the agent changed files unexpectedly, restore the appropriate backup.

## Backups are large

Backups capture the working directory before every handoff. Settings → System
shows the snapshot count and size, and the **Backups** panel lists each run for
copying or deleting.

Backups are never pruned automatically until you choose a retention policy:

- **Keep last N runs** keeps the newest run folders and deletes older ones.
- **Keep snapshots for N days** deletes snapshots older than the threshold.
- **Apply policy now** prunes immediately; **Never prune** keeps everything.

The active run's backup folder is always protected. You can also select
snapshots in the Backups panel and delete them directly. New snapshots are
`.zip`; legacy `.tar.gz` archives and uncompressed snapshot folders are still
recognised and can be deleted the same way.

## I need to roll back a handoff

- Open Settings → System → **Backups** and expand the run before the handoff
  that misbehaved.
- Use **Copy path** to find the snapshot, or **Restore…** to restore it after
  checking the confirmation box.
- Restore **merges** the snapshot into the saved working directory: files in
  the snapshot overwrite their counterparts, while later files that are absent
  from the snapshot are left alone.
- A `restore-<timestamp>/pre-restore.zip` backup is created first, so the
  restore itself can be undone.
- Manual restore: `unzip data/backups/<run>/<snapshot>.zip -d /path/to/workdir`.

If a restore is rejected, check that no run is active and that the snapshot
still exists under the backups folder.

## History is slow to open for a large run

History detail uses lazy item logs: opening the run loads items only, and each
item's output loads on expansion. Exporting the full log fetches the complete
run once.

The live terminal keeps at most 4,000 lines. The complete output remains in
history.

## The terminal does not follow output

- Check **Auto-scroll** in the terminal header.
- If you scrolled up, auto-scroll pauses. Press **Jump to latest**.
- If the tab was in the background, return to a run and the terminal will jump
  to the latest output when auto-scroll is enabled.

## No completion notification

- The browser must grant notification permission once.
- Notifications are only shown when the tab is hidden.
- If permission was dismissed, the app does not ask again. Re-enable it in the
  browser's site settings.

## Theme does not follow the system

The appearance button cycles **System → Light → Dark**. Select the monitor icon
for System. A manual selection is remembered in `localStorage`.

## Text is too small or the layout is cramped

- Use browser zoom (`Ctrl`/`Cmd` + `+`).
- On mobile, the queue and settings stack vertically; the runner places the
  terminal first so live output is visible immediately.
- At widths under 600px, terminal timestamps are hidden by default to preserve
  horizontal space; use the `12:00` toolbar toggle to show them.

## Reset the app

Runtime state lives in `data/`:

```text
data/app.db       settings, queue order, history
data/backups/     working-directory snapshots
```

Stop the app, back up `data/`, then remove `data/app.db` to reset settings and
history. Handoff files are untouched.

## “unable to open database file” in Docker

The bind-mounted `data/` folder was created by Docker as `root` and is not
writable by the app (uid 1000). Current images fix this at startup via the
entrypoint; rebuild with `docker compose up --build`. If you pinned an older
image or overrode the container user, either let the entrypoint run as root or
`chown -R 1000:1000 data/` on the host.

## Still stuck

Collect:

- the app terminal output
- the browser console error (if any)
- the failing run in History, exported as a `.log`
- the engine and settings involved
