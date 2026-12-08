# Running in Docker vs bare metal

Both run the same app against the same data layout (`data/`, `models/`,
`handoffs/`, and a working directory). The difference is the boundary around it
and which optional integrations work out of the box.

## At a glance

| | Bare metal | Docker |
| --- | --- | --- |
| Install | Python venv + `pip install -r requirements.txt` | `docker compose up --build` |
| Update | `git pull` + pip | Pull or rebuild the image |
| Python/Flask dependencies | On your host | Baked into the image |
| GPU-accelerated llama.cpp | Native detection + managed install | Vulkan image with `/dev/dri`, or a host `llama-server` through **Local API** |
| bubblewrap confinement | Works when installed | Not used - the container is the boundary |
| OpenCode / other CLIs | Host install and sign-in | Install or mount them into the container |
| Working directory | Any host path | Must be bind-mounted; set it in Settings |
| Data | `./data`, `./models`, `./handoffs` | The same folders as volumes |
| Network | `127.0.0.1` or `--host` | `-p 8765:8765` or host networking |
| Tailscale | On the host | Host Tailscale + published port, or `network_mode: host` |

## Bare metal

The full-feature path: GPU detection, managed llama.cpp installs, bubblewrap
confinement, and your already-signed-in coding CLIs.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
./run.sh
```

Optional extras:

- `bubblewrap` for filesystem confinement (`pacman -S bubblewrap`,
  `apt install bubblewrap`, or `dnf install bubblewrap`).
- A llama.cpp build and a GGUF model - the app can detect, download, and install
  both from Settings.
- The OpenCode CLI signed in to an account.

## Docker

The reproducible path: no Python setup on the host, easy updates, and a clean
boundary for a home server or NAS.

Two image flavors are defined in the `Dockerfile`:

- **`latest` (bare, ~150 MB)** - the app with no GPU userspace. Use it with
  Preview, OpenCode, Custom CLI, or a `llama-server` running on the host through
  the **Local API** engine.
- **`vulkan` (~400 MB)** - adds Mesa's Vulkan drivers for `/dev/dri`
  passthrough, so the Local llama.cpp engine can see an AMD/Intel GPU.

```bash
docker compose up --build         # bare, http://127.0.0.1:8765
docker compose --profile vulkan up -d handoff-runner-vulkan   # Vulkan, :8766
```

In a container the app detects it is containerized and:

- treats the container as the filesystem boundary,
- hides the bubblewrap controls,
- logs `Running in a container · the container is the filesystem boundary.`

So there is no bubblewrap setup to do for Docker, and the image does not
include it.

### One-time container setup

The image's defaults (`/app/handoffs`, `/app/models`, `/app/data`) are already
mounted by `compose.yaml`. The working directory is not: mount the projects the
agent may edit (the compose file maps `./workspace` to `/workspace`) and set
**Settings → Working directory** to `/workspace` before the first real run.

Settings are stored as absolute paths in `data/app.db`. If you move an existing
installation into Docker, either mount host folders at the same paths or update
the paths in Settings.

### Ownership

The image runs as uid/gid 1000 (`runner`). If your host user has a different id,
run the service with `user: "${UID}:${GID}"` (or change the volumes' ownership) so
backups, logs, and edited files are not created as another user.

## What is identical

- The UI, queue, steps and sub-steps, engines, approval modes, history, and
  backups - the same SQLite database and the same folders.
- The `--host`, `--port`, and `--no-open` flags.
- The security posture: no authentication. Keep it on `127.0.0.1`, your LAN, or a
  tailnet in both setups.

## Moving between them

Stop the app, copy `data/`, `models/`, and `handoffs/` (and your working
directory), then start the other way. Only absolute paths in the saved settings
may need updating.
