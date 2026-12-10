"""Platform/GPU detection and managed llama.cpp installation."""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from handoff_runner import config
from handoff_runner.envpolicy import allowlisted_environ
from handoff_runner.integrations.downloads import (
    DownloadCancelled,
    DownloadError,
    download_file,
    find_file,
    safe_extract,
)

REPO = "ggml-org/llama.cpp"
API_BASE = f"https://api.github.com/repos/{REPO}"
USER_AGENT = "HandoffRunner/1.4"
MAX_ARCHIVE_BYTES = 2 * 1024 ** 3
RELEASE_CACHE_SECONDS = 600

_release_cache: dict[str, Any] = {"at": 0.0, "data": None}
_gpu_cache: dict[str, Any] = {"at": 0.0, "data": None}

VARIANT_LABELS = {
    "cpu": "CPU",
    "vulkan": "Vulkan",
    "cuda12": "CUDA 12.x",
    "cuda13": "CUDA 13.x",
    "cuda12-bundled": "CUDA 12.x + runtime",
    "cuda13-bundled": "CUDA 13.x + runtime",
    "rocm": "ROCm",
    "metal": "Metal",
}


class InstallerError(RuntimeError):
    """llama.cpp could not be resolved, downloaded, or installed."""


def _run(args: list[str], timeout: int = 8, env: dict[str, str] | None = None) -> str:
    # Every helper the installer launches (nvidia-smi, llama-server, …) is
    # scrubbed the same way agent commands are; callers may still pass an
    # explicitly extended environment.
    if env is None:
        env = allowlisted_environ()
    try:
        result = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=env,
        )
        return (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")
    except (OSError, subprocess.SubprocessError):
        return ""


def _host_os() -> str:
    system = platform.system().lower()
    if system.startswith("win"):
        return "windows"
    if system == "darwin":
        return "macos"
    return "linux"


def _host_arch() -> str | None:
    machine = platform.machine().lower()
    if machine in {"x86_64", "amd64", "x64"}:
        return "x64"
    if machine in {"aarch64", "arm64"}:
        return "arm64"
    return None


def platform_info() -> dict[str, Any]:
    return {
        "os": _host_os(),
        "arch": _host_arch(),
        "machine": platform.machine(),
        "system": platform.system(),
        "release": platform.release(),
    }


def _nvidia() -> dict[str, Any] | None:
    if not shutil.which("nvidia-smi"):
        return None
    text = _run(["nvidia-smi"], timeout=8)
    if not text:
        return None
    name_match = re.search(r"\|?\s*([^|\n]*?(?:NVIDIA|GeForce|Quadro|Tesla|RTX)[^|\n]*)\s*\|", text)
    name = name_match.group(1).strip() if name_match else "NVIDIA GPU"
    vram_mb = None
    query = _run(
        ["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"],
        timeout=8,
    )
    if query.strip():
        first = query.strip().splitlines()[0].split(",")
        if len(first) >= 3:
            name = first[0].strip()
            try:
                vram_mb = int(float(first[1].strip()))
            except ValueError:
                pass
    cuda_match = re.search(r"CUDA Version:\s*([0-9.]+)", text)
    return {
        "vendor": "nvidia",
        "name": name,
        "vram_mb": vram_mb,
        "driver": None,
        "cuda": cuda_match.group(1) if cuda_match else None,
        "rocm": False,
    }


def _lspci_gpu_name() -> str:
    text = _run(["lspci"], timeout=4)
    for line in text.splitlines():
        if re.search(r"VGA compatible controller|3D controller|Display controller", line, re.I):
            if "controller:" in line.lower():
                name = line.split("controller:", 1)[1].strip()
                name = re.sub(r"^(Advanced Micro Devices, Inc\.?|Intel Corporation)\s*(\[AMD/ATI\])?\s*", "", name, flags=re.I)
                return name
            if ":" in line:
                return line.split(":", 1)[1].strip()
    return ""


def _rocm_available() -> bool:
    return bool(
        shutil.which("rocminfo")
        or shutil.which("rocm-smi")
        or Path("/opt/rocm").is_dir()
    )


def _vulkan_available() -> bool:
    if shutil.which("vulkaninfo"):
        return True
    return Path("/usr/share/vulkan/icd.d").is_dir() and any(
        Path("/usr/share/vulkan/icd.d").glob("*.json")
    )


def _cuda_toolkit_present() -> bool:
    return bool(
        os.environ.get("CUDA_HOME")
        or os.environ.get("CUDA_PATH")
        or Path("/usr/local/cuda").is_dir()
        or shutil.which("nvcc")
    )


def detect_gpu(force: bool = False) -> dict[str, Any]:
    now = time.monotonic()
    if not force and _gpu_cache["data"] and now - _gpu_cache["at"] < 120:
        return dict(_gpu_cache["data"])
    host = platform_info()
    vulkan = _vulkan_available()
    rocm = _rocm_available()
    gpu = _nvidia()
    if gpu is None:
        name = _lspci_gpu_name()
        lower = name.lower()
        if "amd" in lower or "ati" in lower or "radeon" in lower:
            vendor = "amd"
        elif "intel" in lower:
            vendor = "intel"
        elif "nvidia" in lower:
            vendor = "nvidia"
        else:
            vendor = None
        gpu = {
            "vendor": vendor,
            "name": name or ("Apple GPU" if host["os"] == "macos" else "Unknown GPU"),
            "vram_mb": None,
            "driver": None,
            "cuda": None,
            "rocm": rocm,
        }
    gpu["vulkan"] = vulkan
    gpu["rocm"] = rocm if gpu.get("vendor") == "amd" else False
    gpu["cuda_toolkit"] = _cuda_toolkit_present()

    # A managed/installed llama-server can report exact device VRAM even when
    # nvidia-smi/ROCm tooling is not available.
    if not gpu.get("vram_mb"):
        binary = config.find_llama_binary()
        if binary and Path(binary).is_file():
            env = {**allowlisted_environ()}
            key = "DYLD_LIBRARY_PATH" if host["os"] == "macos" else "LD_LIBRARY_PATH"
            folder = str(Path(binary).parent)
            existing = env.get(key, "")
            env[key] = folder + (os.pathsep + existing if existing else "")
            devices = _run([binary, "--list-devices"], timeout=10, env=env)
            match = re.search(r"\((\d+)\s*MiB", devices)
            if match:
                gpu["vram_mb"] = int(match.group(1))
                if not gpu.get("vendor"):
                    lower = devices.lower()
                    gpu["vendor"] = "amd" if "radeon" in lower or "amd" in lower else "nvidia" if "nvidia" in lower else None

    if host["os"] == "macos":
        recommended = "metal"
    elif gpu.get("vendor") == "nvidia":
        if gpu.get("cuda_toolkit"):
            try:
                major = int(float(gpu.get("cuda") or "12").split(".")[0])
            except ValueError:
                major = 12
            recommended = "cuda13" if major >= 13 else "cuda12"
        else:
            try:
                major = int(float(gpu.get("cuda") or "12").split(".")[0])
            except ValueError:
                major = 12
            recommended = "cuda13-bundled" if major >= 13 else "cuda12-bundled"
    elif gpu.get("vendor") == "amd":
        # ROCm pays off on CDNA/Instinct parts; on consumer Radeon (RDNA,
        # including gfx12xx) the Vulkan backend is typically faster and uses
        # far less power, and ROCm builds still hit rocBLASLt gaps there.
        name = str(gpu.get("name") or "").lower()
        datacenter = "instinct" in name or bool(re.search(r"\bmi\d{3}\b", name))
        if rocm and datacenter:
            recommended = "rocm"
        elif vulkan:
            recommended = "vulkan"
        else:
            recommended = "rocm" if rocm else "cpu"
    elif gpu.get("vendor") == "intel":
        recommended = "vulkan" if vulkan else "cpu"
    else:
        recommended = "cpu"

    result = {
        **gpu,
        "platform": host,
        "recommended": recommended,
    }
    _gpu_cache.update({"at": now, "data": result})
    return dict(result)


def _fetch_json(url: str, timeout: int = 20) -> Any:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            raise InstallerError(
                "GitHub API rate limit reached. Try again later or download llama.cpp manually."
            ) from exc
        raise InstallerError(f"GitHub API returned HTTP {exc.code}.") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise InstallerError(f"Could not reach GitHub releases: {exc}") from exc


def _releases(force: bool = False) -> list[dict[str, Any]]:
    now = time.monotonic()
    if not force and _release_cache["data"] and now - _release_cache["at"] < RELEASE_CACHE_SECONDS:
        return list(_release_cache["data"])
    data = _fetch_json(f"{API_BASE}/releases?per_page=12")
    if not isinstance(data, list):
        raise InstallerError("Unexpected GitHub release response.")
    _release_cache.update({"at": now, "data": data})
    return data


def _asset_matches(name: str, variant: str, os_name: str, arch: str) -> bool:
    lower = name.lower()
    if variant == "macos" or (variant == "metal" and os_name == "macos"):
        return bool(re.search(rf"-bin-macos-{arch}\.tar\.gz$", lower))
    if os_name == "linux":
        if arch != "x64" and variant in {"cuda12", "cuda13", "cuda12-bundled", "cuda13-bundled", "rocm"}:
            # The current CUDA/ROCm assets are x64 only.
            return False
        if variant == "cpu":
            return bool(re.search(rf"-bin-ubuntu-{arch}\.tar\.gz$", lower))
        if variant == "vulkan":
            return bool(re.search(rf"-bin-ubuntu-vulkan-{arch}\.tar\.gz$", lower))
        if variant == "rocm":
            return bool(re.search(r"-bin-ubuntu-rocm-[0-9.]+-x64\.tar\.gz$", lower))
        if variant == "cuda12":
            return not lower.startswith("cudart-") and bool(re.search(r"-bin-ubuntu-cuda-12\.[0-9.]+-x64\.tar\.gz$", lower))
        if variant == "cuda13":
            return not lower.startswith("cudart-") and bool(re.search(r"-bin-ubuntu-cuda-13\.[0-9.]+-x64\.tar\.gz$", lower))
        if variant == "cuda12-bundled":
            return bool(re.search(r"^cudart-llama-.*-ubuntu-cuda-12\.[0-9.]+-x64\.tar\.gz$", lower))
        if variant == "cuda13-bundled":
            return bool(re.search(r"^cudart-llama-.*-ubuntu-cuda-13\.[0-9.]+-x64\.tar\.gz$", lower))
    if os_name == "windows":
        if variant == "cpu":
            return bool(re.search(rf"-bin-win-cpu-{arch}\.zip$", lower))
        if variant == "vulkan":
            return bool(re.search(rf"-bin-win-vulkan-{arch}\.zip$", lower))
        if variant == "rocm":
            return bool(re.search(r"-bin-win-rocm-[0-9.]+-x64\.zip$", lower))
        if variant == "cuda12":
            return not lower.startswith("cudart-") and bool(re.search(r"-bin-win-cuda-12\.[0-9.]+-x64\.zip$", lower))
        if variant == "cuda13":
            return not lower.startswith("cudart-") and bool(re.search(r"-bin-win-cuda-13\.[0-9.]+-x64\.zip$", lower))
        if variant == "cuda12-bundled":
            return bool(re.search(r"^cudart-llama-bin-win-cuda-12\.[0-9.]+-x64\.zip$", lower))
        if variant == "cuda13-bundled":
            return bool(re.search(r"^cudart-llama-bin-win-cuda-13\.[0-9.]+-x64\.zip$", lower))
    return False


def _pick_variant_asset(
    release: dict[str, Any], variant: str, os_name: str, arch: str
) -> dict[str, Any] | None:
    for asset in release.get("assets", []):
        name = str(asset.get("name") or "")
        if _asset_matches(name, variant, os_name, arch):
            return asset
    return None


def _installed_manifests() -> list[dict[str, Any]]:
    base = config.TOOLS_DIR / "llama.cpp"
    manifests: list[dict[str, Any]] = []
    if not base.is_dir():
        return manifests
    for path in sorted(base.glob("*/install.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        binary = Path(str(data.get("binary") or ""))
        data["installed"] = binary.is_file()
        data["manifest"] = str(path)
        manifests.append(data)
    return manifests


def install_options(force: bool = False) -> dict[str, Any]:
    host = platform_info()
    if not host.get("arch"):
        raise InstallerError(f"Unsupported architecture: {host.get('machine')}")
    gpu = detect_gpu(force)
    releases = _releases(force)
    chosen_release = None
    variants: list[dict[str, Any]] = []
    for release in releases:
        if not release.get("assets"):
            continue
        candidate_variants = [
            "cpu",
            "vulkan",
            "metal",
            "cuda12",
            "cuda13",
            "cuda12-bundled",
            "cuda13-bundled",
            "rocm",
        ]
        found = []
        for variant in candidate_variants:
            asset = _pick_variant_asset(release, variant, host["os"], host["arch"] or "x64")
            if asset:
                found.append((variant, asset))
        if found:
            chosen_release = release
            variants = found
            break
    if chosen_release is None:
        raise InstallerError("No compatible llama.cpp release asset was found for this system.")

    tag = str(chosen_release.get("tag_name") or "")
    installed = {(item.get("tag"), item.get("variant")): item for item in _installed_manifests()}
    options = []
    for variant, asset in variants:
        option = {
            "id": variant,
            "label": VARIANT_LABELS.get(variant, variant),
            "tag": tag,
            "asset": asset.get("name"),
            "size": int(asset.get("size") or 0),
            "url": asset.get("browser_download_url"),
            "digest": asset.get("digest"),
            "recommended": variant == gpu.get("recommended"),
            "installed": bool(installed.get((tag, variant), {}).get("installed")),
            "path": installed.get((tag, variant), {}).get("binary"),
        }
        options.append(option)
    options.sort(key=lambda item: (not item["recommended"], item["label"]))
    return {
        "platform": host,
        "gpu": gpu,
        "tag": tag,
        "variants": options,
        "installed": _installed_manifests(),
    }


def _verify_binary(binary: Path, gpu_variant: bool) -> dict[str, Any]:
    result: dict[str, Any] = {"ok": False, "version": "", "devices": ""}
    if not binary.is_file():
        return result
    child_env = {**allowlisted_environ()}
    library_dir = str(binary.parent)
    key = "DYLD_LIBRARY_PATH" if platform.system().lower() == "darwin" else "LD_LIBRARY_PATH"
    existing = child_env.get(key, "")
    child_env[key] = library_dir + (os.pathsep + existing if existing else "")
    try:
        proc = subprocess.run(
            [str(binary), "--version"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
            env=child_env,
        )
        version = (proc.stdout or "") + (proc.stderr or "")
        result["ok"] = proc.returncode == 0
        if version.strip():
            result["version"] = version.strip().splitlines()[0][:300]
    except (OSError, subprocess.SubprocessError) as exc:
        result["version"] = str(exc)[:300]
    if gpu_variant:
        try:
            proc = subprocess.run(
                [str(binary), "--list-devices"],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
                env=child_env,
            )
            devices = (proc.stdout or "") + (proc.stderr or "")
            if devices.strip():
                result["devices"] = devices.strip()[:3000]
        except (OSError, subprocess.SubprocessError):
            pass
    return result


def install_variant(
    variant: str,
    *,
    progress: Callable[[dict[str, Any]], None] | None = None,
    cancel_event: Any | None = None,
    force: bool = False,
) -> dict[str, Any]:
    options = install_options(force=force)
    selected = next((item for item in options["variants"] if item["id"] == variant), None)
    if selected is None:
        raise InstallerError(f"llama.cpp variant “{variant}” is not available for this system.")
    tag = options["tag"]
    folder_name = f"{tag}-{variant}"
    base = config.TOOLS_DIR / "llama.cpp" / folder_name
    base.mkdir(parents=True, exist_ok=True)
    asset_name = str(selected["asset"])
    archive = base / asset_name
    digest = selected.get("digest") or ""
    expected_sha = digest.split(":", 1)[1] if ":" in digest else None
    if progress:
        progress({"state": "downloading", "label": f"llama.cpp {tag} · {selected['label']}", "variant": variant, "tag": tag, "percent": 0})
    try:
        downloaded = download_file(
            str(selected["url"]),
            archive,
            expected_size=int(selected["size"] or 0) or None,
            expected_sha256=expected_sha,
            label=f"llama.cpp {tag} · {selected['label']}",
            progress=progress,
            cancel_event=cancel_event,
        )
        if progress:
            progress({"state": "extracting", "label": f"llama.cpp {tag} · {selected['label']}", "variant": variant, "tag": tag, "percent": 100})
        payload = base / "payload"
        if payload.exists():
            shutil.rmtree(payload, ignore_errors=True)
        safe_extract(
            archive, payload, max_bytes=MAX_ARCHIVE_BYTES, cancel_event=cancel_event
        )
        binary = find_file(payload, {"llama-server", "llama-server.exe"})
        if binary is None:
            raise InstallerError("The downloaded archive did not contain llama-server.")
        try:
            binary.chmod(0o755)
        except OSError:
            pass
        if platform.system().lower() == "darwin":
            _run(["xattr", "-dr", "com.apple.quarantine", str(binary.parent)], timeout=10)
        verification = _verify_binary(binary, variant != "cpu")
        if not verification.get("ok"):
            raise InstallerError(
                "Downloaded llama-server could not start: "
                + (verification.get("version") or "unknown error")
            )
        manifest = {
            "tag": tag,
            "variant": variant,
            "label": selected["label"],
            "asset": asset_name,
            "sha256": downloaded.get("sha256"),
            "bytes": downloaded.get("bytes"),
            "url": selected["url"],
            "binary": str(binary.resolve()),
            "payload": str(payload),
            "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "verification": verification,
        }
        (base / "install.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        archive.unlink(missing_ok=True)
        if progress:
            progress(
                {
                    "state": "done",
                    "label": f"llama.cpp {tag} · {selected['label']}",
                    "variant": variant,
                    "tag": tag,
                    "percent": 100,
                    "binary": manifest["binary"],
                    "verification": verification,
                }
            )
        return manifest
    except DownloadCancelled:
        if progress:
            progress({"state": "cancelled", "label": f"llama.cpp {tag} · {selected['label']}", "variant": variant, "tag": tag})
        raise
    except (DownloadError, InstallerError) as exc:
        if progress:
            progress({"state": "error", "label": f"llama.cpp {tag} · {selected['label']}", "variant": variant, "tag": tag, "message": str(exc)})
        raise InstallerError(str(exc)) from exc



