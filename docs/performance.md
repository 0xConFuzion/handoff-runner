# Performance tracking

The **Performance** view records how the app, the local AI, and the host behave
while handoffs run. It is **opt-in**: nothing is sampled, and no database is
created, until you enable it in **Settings → Performance**.

## What it measures

| Area | Metrics | Source |
| --- | --- | --- |
| App | RSS/PSS, CPU share, threads, file descriptors | `/proc/<pid>` |
| AI | Combined RSS and CPU of llama.cpp and agent subprocesses, process count | `/proc` process tree |
| Host | CPU busy %, memory used, load average | `/proc/stat`, `/proc/meminfo`, `/proc/loadavg` |
| GPU | Utilisation, VRAM, power, temperature | `nvidia-smi`, or AMD/Intel sysfs |
| Power | GPU watts and RAPL package energy | `nvidia-smi`, `/sys/class/powercap` |
| Temperatures | CPU package, GPU edge, NVMe | `/sys/class/hwmon` |
| Disk | Read/write throughput of physical devices plus per-run process I/O | `/proc/diskstats`, `/proc/<pid>/io` |
| AI server | Prompt/completion tokens, KV-cache use | llama.cpp `/metrics` |

Per-run summaries add wall time, item counts, peak memory and GPU usage, token
totals, throughput, energy, and the models used (including a separate plan
model when plan-then-code is on). Per-step timings come from the provider's own
`TurnTimer`, so they are recorded even when **Live output detail** is *Quiet*.

Missing hardware is not an error: each probe degrades to `unavailable` and the
rest keeps sampling.

## Enabling it

1. Open **Settings → Performance**.
2. Turn on **Track performance**.
3. Pick a sample interval (5 seconds by default), how long to keep samples, and
   an optional storage cap.
4. Save. A **Performance** tab appears in the top navigation.

Turning tracking off stops the sampler immediately. The history stays in
`data/perf.db` so you can re-enable it later; deleting that file clears it.

The Performance tab shows:

- live cards for system CPU, app memory, AI memory, and GPU;
- a 15-minute trend strip for CPU, RAM, GPU, power, temperatures, and disk;
- **Models in use** — runs, success rate, average run time, tokens/second,
  TTFT, and last use per model;
- **Health** — sampler state, storage size, and llama.cpp state;
- **Run history** — per-run peaks and totals, linking into History.

**Export** downloads the latest samples and summaries as JSON. **Reset** deletes
all performance history after a confirmation.

## Storage and retention

Performance data lives in its own SQLite file, `data/perf.db`, separate from the
queue and run history in `data/app.db`. It is pruned at most once a minute:

- samples older than **Keep N days** (default 14) are deleted;
- when **Storage cap MB** (default 512) is exceeded, the oldest samples are
  dropped until the file fits;
- `0` in the cap field disables the size limit.

Rough sizing: at the default 5-second interval a full day is about 17,000 rows,
on the order of a few megabytes including SQLite's WAL file.

## Docker and containers

CPU, memory, disk, and process metrics come from `/proc`, which containers
already see. For host **temperatures** and **package power**, mount the sysfs
trees read-only into the service:

```yaml
volumes:
  - /sys/class/hwmon:/sys/class/hwmon:ro
  - /sys/class/powercap:/sys/class/powercap:ro
```

GPU metrics for NVIDIA need the driver tooling (`nvidia-smi`) inside the
container or on the host PATH, which the CUDA image provides. The Vulkan image
typically reports through AMD sysfs only if `/sys` is mounted; without these
mounts the Performance tab simply shows those rows as `—`.

Inside a container, host-wide CPU and disk numbers describe the container's
view of `/proc` (usually the host namespace unless a PID namespace limits it).
Treat them as host values, and use the AI/app rows for the container's own use.

## Health endpoint

`GET /healthz` is a minimal, unauthenticated liveness probe for container
healthchecks. It answers `200` when the queue database is readable and `503`
otherwise. A stopped llama-server or missing sensors do **not** fail it:

```json
{ "ok": true, "version": "1.7.0", "db": "ok", "llama": "stopped" }
```

The Host guard still applies, so the probe must use `127.0.0.1`/`localhost` or
an approved host.

## API

The Performance tab is backed by `/api/performance/*` (authenticated like every
other API route). See the [API reference](api.md#performance) for payloads.

## Notes

- Tracking is best-effort: a probe failure never fails a run, a settings save,
  or the app.
- The sampler is one daemon thread and starts only when tracking is enabled.
- Model names come from the run record and provider timings; a model path is
  shortened to its file name for display.
