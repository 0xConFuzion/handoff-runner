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
| bubblewrap confinement | Works when installed | Shipped in the image; compose enables it (see below) |
| OpenCode / other CLIs | Host install and sign-in | Install or mount them into the container |
| Working directory | Any host path | Bind-mounted project folder, `/workspace` by default |
| Data | `./data`, `./models`, `./handoffs` | The same folders as volumes |
| Network | `127.0.0.1`, or `--host 0.0.0.0` + explicit `--allow-host` | Published on `127.0.0.1` only by default |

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

Both compose files define a container `healthcheck` that calls `/healthz` with
Python's standard library every 30 seconds (no `curl` required). `docker ps`
shows `healthy` once the queue database is readable; a stopped llama-server or
missing sensors do not make it unhealthy.

The same per-command confinement works inside the container. The image
ships bubblewrap, and `compose.yaml` runs the service with
`seccomp:unconfined` and `apparmor=unconfined`. Docker's default seccomp
profile blocks the user namespaces bubblewrap needs, and on AppArmor hosts
(Ubuntu) Docker's default profile also denies the mount bubblewrap uses to
make `/` a slave mount - without lifting both, confined runs fail with
`Failed to make / slave: Permission denied`. With them each command is
confined exactly as on bare metal - the working directory writable (or
read-only for a planning pass), and the handoffs, data, backups, models,
and the app's own code mounted read-only.

So there is no bubblewrap setup to do for Docker. If you run the image
without those options (for example a plain `docker run`), add
`--security-opt seccomp:unconfined --security-opt apparmor=unconfined`
yourself - otherwise the app detects that the boundary cannot be built and
refuses confined runs instead of running them loose.

### Hardened AppArmor profile

`apparmor=unconfined` restores the sandbox but drops Docker's AppArmor
profile. If you want AppArmor left enforcing, the repository ships a profile
at `deploy/apparmor/handoff-runner`: it is Docker's `docker-default` with the
mount denial replaced by an allowance (bubblewrap needs to make `/` a slave
mount), while the `/sys`, `/proc/sys` and ptrace restrictions stay in place.
AppArmor is deny-by-default, so the profile cannot be reduced to "mount and
userns only" - the remaining rules are what let the container run at all.

Load it once per boot, then use the overlay:

```bash
sudo apparmor_parser -r deploy/apparmor/handoff-runner
docker compose -f compose.yaml -f deploy/compose.hardened.yaml up -d --build
```

`deploy/compose.hardened.yaml` uses Compose's `!override` tag (Compose v2.24+)
so `security_opt` is replaced rather than appended. The shipped profile
mirrors Docker's template at the time of writing - after a Docker upgrade,
diff it against `profiles/apparmor/template.go` in that release.

### Using your own local mounts

`compose.yaml` maps `/docker/handoff/workspace` to `/workspace` and the app
folders to `/app/...`. To work on an existing host project instead, edit the
volume list:

```yaml
volumes:
  - /home/you/project:/workspace
  - /docker/handoff/data:/app/data
```

`HANDOFF_WORKDIR=/workspace` (set in both compose files) makes that mount the
default **Working directory**, so a fresh install needs no Settings change. If
you mount the project somewhere else, set `HANDOFF_WORKDIR` to the container
path (or change it in Settings). The container path is what the app stores, so
the same setting works on any machine that mounts the same location.

For the opt-in **Performance** tab, add the sensor trees if you want host
temperatures and package power (both are safe to mount read-only):

```yaml
volumes:
  - /sys/class/hwmon:/sys/class/hwmon:ro
  - /sys/class/powercap:/sys/class/powercap:ro
```

Without them the tab still works; those rows show `—`. See
[Performance tracking](performance.md#docker-and-containers).

Permissions: the entrypoint chowns `/workspace` and the default app folders to
`PUID`/`PGID` (default 1000). For an additional custom mount point, either set
`PUID`/`PGID` to your host user's ids, or list the container path in
`HANDOFF_CHOWN_DIRS`:

```yaml
environment:
  - PUID=1000
  - PGID=1000
  - HANDOFF_CHOWN_DIRS=/workspace /mnt/scratch
```

Avoid mounting a folder read-only unless you only want planning runs; code runs
need write access to the working directory.

### One-time container setup

The image's defaults (`/app/handoffs`, `/app/models`, `/app/data`) are already
mounted by `compose.yaml`, and the host project folder is mounted at
`/workspace` with `HANDOFF_WORKDIR=/workspace`, so it is the default **Working
directory** on a fresh install. An existing installation keeps its saved
Working directory; if it still points at the old default (`/app`) it is
migrated to `/workspace` once on startup, otherwise set it in **Settings**.

Settings are stored as absolute paths in `data/app.db`. If you move an existing
installation into Docker, either mount host folders at the same paths or update
the paths in Settings.

### Ownership

The image runs as uid/gid 1000 (`runner`) by default. On startup the entrypoint
creates the `data/`, `models/`, `handoffs/`, and `workspace/` folders (including
bind-mounted ones that Docker created as `root`) and `chown`s them to the app
user, so a first `docker compose up` on a fresh checkout works without manual
permission fixes.

If your host user has a different id, set `PUID` and `PGID` in the environment
instead of overriding the container user, for example:

```yaml
environment:
  - PUID=1001
  - PGID=1001
```

(or run the service with `user: "${UID}:${GID}"` and ensure the bind-mounted
folders are already writable by that user). Backups, logs, and edited files are
then owned by that user.

### Reaching the app from other machines (optional)

`compose.yaml` publishes the ports on `127.0.0.1` only. To serve a LAN
deliberately, publish on every interface and approve the Host values browsers
will use - both changes are required:

```yaml
services:
  handoff-runner:
    ports:
      - "8765:8765"            # was "127.0.0.1:8765:8765"
    environment:
      - HANDOFF_ALLOWED_HOSTS=mynas.lan,192.168.1.50
```

The app binds `0.0.0.0` inside the container either way (so the published
port works); the Host guard and the one-time first-run session are what keep
it operator-only. Without `HANDOFF_ALLOWED_HOSTS`, remote browsers are
rejected even when the port is reachable.

## Test tooling in the image

The image is also the agent's workspace, so it ships the tools a project needs
to test itself: `pip` (kept in `/opt/venv`), `pytest`, and Playwright with a
shared Chromium build in the `runner` user's browser cache. Both the bare and
the Vulkan images inherit this layer.

To use a project's own dependencies, create a virtual environment in the
mounted workspace; it lives on the host and survives container recreates:

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q
```

Playwright reuses the image's Chromium (the default cache path), so no browser
download is needed.

## What is identical

- The UI, queue, steps and sub-steps, engines, approval modes, history, and
  backups - the same SQLite database and the same folders.
- The `--host`, `--port`, and `--no-open` flags, and `--allow-host` for a
  deliberate LAN deployment.
- The security posture: a one-time first-run sign-in gates every API and SSE
  endpoint, and the Host guard keeps it loopback-only unless you explicitly
  approve LAN hosts.
- The sandbox: bubblewrap confines every command the same way in both
  modes (the compose service lifts seccomp and AppArmor so it works inside
  the container).

## Moving between them

Stop the app, copy `data/`, `models/`, and `handoffs/` (and your working
directory), then start the other way. Only absolute paths in the saved settings
may need updating.
