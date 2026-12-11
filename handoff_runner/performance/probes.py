"""Best-effort host and process probes for the performance tab.

Everything here is defensive: a missing file, an unreadable sensor, or a
missing tool returns ``None`` (or an empty mapping) instead of raising. The
collector treats that as "unavailable" and keeps sampling the rest.

Parsers are separated from readers so they can be unit-tested without real
hardware. Linux is the primary target (``/proc``, hwmon, sysfs); macOS and
Windows simply report fewer metrics.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable

PROC_ROOT = Path("/proc")
SYS_ROOT = Path("/sys")

SECTOR_BYTES = 512


# -- CPU / memory ------------------------------------------------------------
def parse_proc_stat(text: str) -> tuple[float, float] | None:
    """Return ``(total_jiffies, idle_jiffies)`` from ``/proc/stat``."""
    for line in text.splitlines():
        if not line.startswith("cpu "):
            continue
        parts = line.split()
        try:
            values = [float(value) for value in parts[1:]]
        except ValueError:
            return None
        if len(values) < 4:
            return None
        idle = values[3] + (values[4] if len(values) > 4 else 0.0)
        return sum(values), idle
    return None


def cpu_percent(
    previous: tuple[float, float] | None,
    current: tuple[float, float] | None,
) -> float | None:
    """Busy percentage between two ``parse_proc_stat`` samples."""
    if previous is None or current is None:
        return None
    total_delta = current[0] - previous[0]
    idle_delta = current[1] - previous[1]
    if total_delta <= 0:
        return None
    return round(max(0.0, min(100.0, 100.0 * (1.0 - idle_delta / total_delta))), 1)


def read_cpu_times(root: Path | str = PROC_ROOT) -> tuple[float, float] | None:
    try:
        return parse_proc_stat((Path(root) / "stat").read_text(encoding="utf-8"))
    except OSError:
        return None


def parse_meminfo(text: str) -> dict[str, int]:
    """Return ``/proc/meminfo`` values in bytes."""
    values: dict[str, int] = {}
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        if not rest:
            continue
        parts = rest.split()
        if not parts:
            continue
        try:
            number = int(parts[0])
        except ValueError:
            continue
        unit = parts[1].lower() if len(parts) > 1 else ""
        values[key.strip()] = number * 1024 if unit == "kb" else number
    return values


def read_memory(root: Path | str = PROC_ROOT) -> dict[str, Any] | None:
    try:
        values = parse_meminfo((Path(root) / "meminfo").read_text(encoding="utf-8"))
    except OSError:
        return None
    total = values.get("MemTotal")
    available = values.get("MemAvailable")
    if not total:
        return None
    if available is None:
        available = values.get("MemFree", 0) + values.get("Buffers", 0) + values.get("Cached", 0)
    used = max(0, total - available)
    return {
        "total": total,
        "available": available,
        "used": used,
        "pct": round(100.0 * used / total, 1) if total else None,
    }


def read_loadavg(root: Path | str = PROC_ROOT) -> float | None:
    try:
        return float((Path(root) / "loadavg").read_text(encoding="utf-8").split()[0])
    except (OSError, ValueError, IndexError):
        return None


# -- processes ---------------------------------------------------------------
def parse_process_stat(text: str) -> dict[str, Any] | None:
    """Return scheduling fields from one ``/proc/<pid>/stat`` line.

    The second field is the executable name in parentheses and may itself
    contain spaces or parentheses, so split only after the final ``)``.
    """
    head, _, rest = text.rpartition(")")
    if not head or not rest:
        return None
    start = head.find("(")
    name = head[start + 1 :] if start >= 0 else ""
    fields = rest.split()
    # fields[0] is state; the numbering below matches proc(5) after removing
    # "pid (comm) " from the front (positions 3..).
    try:
        ppid = int(fields[1])
        utime = int(fields[11])
        stime = int(fields[12])
        threads = int(fields[17])
        vsize = int(fields[20])
        rss_pages = int(fields[21])
    except (IndexError, ValueError):
        return None
    return {
        "name": name,
        "ppid": ppid,
        "utime": utime,
        "stime": stime,
        "threads": threads,
        "vsize": vsize,
        "rss_pages": rss_pages,
    }


def parse_process_io(text: str) -> dict[str, int] | None:
    values: dict[str, int] = {}
    for line in text.splitlines():
        key, _, value = line.partition(":")
        try:
            values[key.strip()] = int(value.strip())
        except ValueError:
            continue
    if not values:
        return None
    return {
        "read_bytes": values.get("read_bytes", values.get("rchar", 0)),
        "write_bytes": values.get("write_bytes", values.get("wchar", 0)),
    }


def _page_size() -> int:
    try:
        return os.sysconf("SC_PAGE_SIZE")
    except (AttributeError, ValueError, OSError):
        return 4096


def _clock_ticks() -> int:
    try:
        return os.sysconf("SC_CLK_TCK")
    except (AttributeError, ValueError, OSError):
        return 100


def read_process(pid: int, root: Path | str = PROC_ROOT) -> dict[str, Any] | None:
    base = Path(root) / str(pid)
    try:
        stat = parse_process_stat((base / "stat").read_text(encoding="utf-8"))
    except OSError:
        return None
    if stat is None:
        return None
    rss_bytes = stat["rss_pages"] * _page_size()
    pss_bytes = None
    rollup = base / "smaps_rollup"
    if rollup.is_file():
        try:
            for line in rollup.read_text(encoding="utf-8").splitlines():
                if line.startswith("Pss:"):
                    pss_bytes = int(line.split()[1]) * 1024
                    break
        except (OSError, ValueError, IndexError):
            pss_bytes = None
    fds = None
    try:
        fds = sum(1 for _ in (base / "fd").iterdir())
    except OSError:
        fds = None
    return {
        "pid": pid,
        "name": stat["name"],
        "threads": stat["threads"],
        "vsize_bytes": stat["vsize"],
        "rss_bytes": rss_bytes,
        "pss_bytes": pss_bytes if pss_bytes is not None else rss_bytes,
        "fds": fds,
        "cpu_seconds": round((stat["utime"] + stat["stime"]) / _clock_ticks(), 3),
    }


def read_process_io(pid: int, root: Path | str = PROC_ROOT) -> dict[str, int] | None:
    try:
        return parse_process_io((Path(root) / str(pid) / "io").read_text(encoding="utf-8"))
    except OSError:
        return None


def _list_pids(root: Path | str = PROC_ROOT) -> list[int]:
    pids: list[int] = []
    try:
        for entry in Path(root).iterdir():
            if entry.name.isdigit():
                pids.append(int(entry.name))
    except OSError:
        return []
    return pids


def read_process_tree(pid: int, root: Path | str = PROC_ROOT) -> list[int]:
    """Return *pid* and every descendant currently under ``/proc``."""
    children: dict[int, list[int]] = {}
    for other in _list_pids(root):
        try:
            stat = parse_process_stat(
                (Path(root) / str(other) / "stat").read_text(encoding="utf-8")
            )
        except OSError:
            continue
        if stat is None:
            continue
        children.setdefault(stat["ppid"], []).append(other)
    result: list[int] = []
    queue = [pid]
    seen: set[int] = set()
    while queue:
        current = queue.pop()
        if current in seen:
            continue
        seen.add(current)
        result.append(current)
        queue.extend(children.get(current, []))
    return result


def process_tree_usage(pid: int, root: Path | str = PROC_ROOT) -> dict[str, Any] | None:
    """Sum RSS and CPU seconds across the app's process tree."""
    pids = read_process_tree(pid, root)
    if not pids:
        return None
    rss = 0
    cpu = 0.0
    count = 0
    for other in pids:
        info = read_process(other, root)
        if info is None:
            continue
        rss += int(info.get("rss_bytes") or 0)
        cpu += float(info.get("cpu_seconds") or 0.0)
        count += 1
    return {"pids": count, "pid_list": pids, "rss_bytes": rss, "cpu_seconds": round(cpu, 3)}


# -- temperatures ------------------------------------------------------------
def classify_temps(sensors: Iterable[dict[str, Any]]) -> dict[str, float | None]:
    cpu: list[float] = []
    cpu_preferred: list[float] = []
    gpu: list[float] = []
    gpu_edge: list[float] = []
    nvme: list[float] = []
    for sensor in sensors:
        name = str(sensor.get("name") or "").lower()
        label = str(sensor.get("label") or "").lower()
        try:
            value = float(sensor.get("temp_c"))
        except (TypeError, ValueError):
            continue
        if name in {"coretemp", "k10temp", "zenpower", "cpu_thermal", "soc_thermal"}:
            cpu.append(value)
            if any(word in label for word in ("package", "tctl", "tdie", "physical id")):
                cpu_preferred.append(value)
        elif name in {"amdgpu", "radeon", "nouveau"}:
            gpu.append(value)
            if "edge" in label or not label:
                gpu_edge.append(value)
        elif name.startswith("nvme") or name in {"drivetemp"}:
            nvme.append(value)
    def _pick(values: list[float], preferred: list[float]) -> float | None:
        chosen = preferred or values
        return round(max(chosen), 1) if chosen else None
    return {
        "cpu_c": _pick(cpu, cpu_preferred),
        "gpu_c": _pick(gpu, gpu_edge),
        "nvme_c": round(max(nvme), 1) if nvme else None,
    }


def read_hwmon_temps(sys_root: Path | str = SYS_ROOT) -> dict[str, float | None]:
    root = Path(sys_root) / "class/hwmon"
    sensors: list[dict[str, Any]] = []
    try:
        folders = list(root.glob("hwmon*"))
    except OSError:
        folders = []
    for folder in folders:
        try:
            name = (folder / "name").read_text(encoding="utf-8").strip()
        except OSError:
            continue
        for temp in folder.glob("temp*_input"):
            try:
                millidegrees = int(temp.read_text(encoding="utf-8").strip())
            except (OSError, ValueError):
                continue
            label = ""
            label_path = temp.with_name(temp.name.replace("_input", "_label"))
            try:
                label = label_path.read_text(encoding="utf-8").strip()
            except OSError:
                label = ""
            sensors.append({"name": name, "label": label, "temp_c": millidegrees / 1000.0})
    return classify_temps(sensors)


# -- disk I/O ----------------------------------------------------------------
_PHYSICAL_DISK = ("sd", "nvme", "vd", "xvd", "hd")


def parse_diskstats(text: str) -> dict[str, tuple[int, int]]:
    """Return physically-backed devices and their cumulative byte counters.

    Partition rows and virtual devices (``loop``, ``ram``, ``zram``, ``dm-``)
    are skipped so summing counters does not double-count the same I/O.
    """
    devices: dict[str, tuple[int, int]] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 10:
            continue
        name = parts[2]
        if name.startswith(("loop", "ram", "zram", "dm-", "sr")):
            continue
        if not name.startswith(_PHYSICAL_DISK):
            continue
        # A partition suffix (sda1, nvme0n1p1) is not a separate physical device.
        if name.startswith("nvme"):
            if "p" in name.rsplit("n", 1)[-1]:
                continue
        elif any(character.isdigit() for character in name):
            continue
        try:
            sectors_read = int(parts[5])
            sectors_written = int(parts[9])
        except ValueError:
            continue
        devices[name] = (sectors_read * SECTOR_BYTES, sectors_written * SECTOR_BYTES)
    return devices


def read_diskstats(root: Path | str = PROC_ROOT) -> dict[str, tuple[int, int]]:
    try:
        return parse_diskstats((Path(root) / "diskstats").read_text(encoding="utf-8"))
    except OSError:
        return {}


def io_rates(
    previous: dict[str, tuple[int, int]] | None,
    current: dict[str, tuple[int, int]] | None,
    seconds: float,
) -> dict[str, float] | None:
    """Aggregate read/write bytes per second between two counter snapshots."""
    if not previous or not current or seconds <= 0:
        return None
    read_bytes = 0
    write_bytes = 0
    for name, (read, write) in current.items():
        old = previous.get(name)
        if old is None:
            continue
        read_bytes += max(0, read - old[0])
        write_bytes += max(0, write - old[1])
    return {
        "read_bytes": read_bytes,
        "write_bytes": write_bytes,
        "read_bps": round(read_bytes / seconds, 1),
        "write_bps": round(write_bytes / seconds, 1),
    }


# -- GPU ---------------------------------------------------------------------
def parse_nvidia_smi(text: str) -> dict[str, Any] | None:
    """Parse ``nvidia-smi --query-gpu=... --format=csv,noheader,nounits``."""
    first = next((line for line in text.splitlines() if line.strip()), None)
    if not first:
        return None
    parts = [part.strip() for part in first.split(",")]

    def _number(index: int) -> float | None:
        if index >= len(parts):
            return None
        try:
            return float(parts[index])
        except ValueError:
            return None

    def _int(index: int) -> int | None:
        number = _number(index)
        return int(number) if number is not None else None

    return {
        "vendor": "nvidia",
        "source": "nvidia-smi",
        "index": _int(0) or 0,
        "name": parts[1] if len(parts) > 1 and parts[1] else "NVIDIA GPU",
        "util": _number(2),
        "mem_used": _size_mb(parts, 3),
        "mem_total": _size_mb(parts, 4),
        "power_w": _number(5),
        "temp_c": _number(6),
    }


def _size_mb(parts: list[str], index: int) -> int | None:
    if index >= len(parts):
        return None
    try:
        return int(float(parts[index]) * 1024 * 1024)
    except ValueError:
        return None


def _read_int(path: Path) -> int | None:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def _read_amdgpu(sys_root: Path) -> dict[str, Any] | None:
    import re

    for card in sorted((sys_root / "class/drm").glob("card[0-9]*")):
        device = card / "device"
        try:
            vendor = (device / "vendor").read_text(encoding="utf-8").strip().lower()
        except OSError:
            continue
        if vendor not in {"0x1002", "0x8086"}:
            continue
        name = "AMD GPU" if vendor == "0x1002" else "Intel GPU"
        try:
            product = (device / "product_name").read_text(encoding="utf-8").strip()
            if product:
                name = product
        except OSError:
            pass
        util = _read_int(device / "gpu_busy_percent")
        mem_used = _read_int(device / "mem_info_vram_used")
        mem_total = _read_int(device / "mem_info_vram_total")
        power = None
        temp = None
        for hwmon in sorted((device / "hwmon").glob("hwmon*")):
            micro = _read_int(hwmon / "power1_average")
            if micro is not None:
                power = round(micro / 1_000_000, 1)
            milli = _read_int(hwmon / "temp1_input")
            if milli is not None:
                temp = round(milli / 1000.0, 1)
        if util is None and mem_used is None and power is None and temp is None:
            # A DRM node with no useful counters (or no permission): keep the
            # name/VRAM pair so the card is visible, but do not fake usage.
            if mem_total is None:
                continue
        return {
            "vendor": "amd" if vendor == "0x1002" else "intel",
            "source": "sysfs",
            "index": re.sub(r"\D", "", card.name) or "0",
            "name": name,
            "util": util,
            "mem_used": mem_used,
            "mem_total": mem_total,
            "power_w": power,
            "temp_c": temp,
        }
    return None


def read_gpu(
    sys_root: Path | str = SYS_ROOT,
    runner: Callable[..., Any] | None = None,
    timeout: float = 1.0,
) -> dict[str, Any] | None:
    """Return one GPU's live usage, preferring NVIDIA's query tool."""
    process_runner = runner or subprocess.run
    binary = shutil.which("nvidia-smi")
    if binary:
        try:
            completed = process_runner(
                [
                    binary,
                    "--query-gpu=index,name,utilization.gpu,memory.used,memory.total,power.draw,temperature.gpu",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
            parsed = parse_nvidia_smi(completed.stdout or "")
            if parsed is not None:
                return parsed
        except (OSError, subprocess.SubprocessError):
            pass
    return _read_amdgpu(Path(sys_root))


def read_rapl_energy_uj(sys_root: Path | str = SYS_ROOT) -> int | None:
    """Total package energy in microjoules, when RAPL is readable."""
    total = 0
    found = False
    for path in sorted((Path(sys_root) / "class/powercap").glob("intel-rapl:[0-9]*/energy_uj")):
        value = _read_int(path)
        if value is None:
            continue
        total += value
        found = True
    return total if found else None


# -- llama.cpp ---------------------------------------------------------------
def parse_prometheus(text: str) -> dict[str, float]:
    """Parse the subset of Prometheus text we need, summing duplicate series."""
    values: dict[str, float] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, _, rest = line.partition(" ")
        if not name or not rest:
            continue
        # Drop labels: metric{foo="bar"} 12
        name = name.split("{", 1)[0]
        try:
            value = float(rest.split()[0])
        except (ValueError, IndexError):
            continue
        values[name] = values.get(name, 0.0) + value
    return values


def _pick_metric(values: dict[str, float], *suffixes: str) -> float | None:
    for suffix in suffixes:
        for key, value in values.items():
            if key.endswith(suffix):
                return value
    return None


def llama_metrics(
    port: int | str | None,
    timeout: float = 0.5,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any] | None:
    """Scrape llama-server's Prometheus ``/metrics`` endpoint."""
    try:
        port_number = int(port)
    except (TypeError, ValueError):
        return None
    if not 0 < port_number < 65536:
        return None
    url = f"http://127.0.0.1:{port_number}/metrics"
    open_url = opener or urllib.request.urlopen
    try:
        with open_url(url, timeout=timeout) as response:
            text = response.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, OSError, ValueError):
        return None
    values = parse_prometheus(text)
    if not values:
        return None
    return {
        "prompt_tokens": _pick_metric(values, "prompt_tokens_total", "prompt_tokens"),
        "predicted_tokens": _pick_metric(
            values, "tokens_predicted_total", "tokens_predicted", "predicted_tokens_total"
        ),
        "requests": _pick_metric(values, "requests_processing", "slots_processing"),
        "kv_cache": _pick_metric(values, "kv_cache_usage_ratio"),
    }
