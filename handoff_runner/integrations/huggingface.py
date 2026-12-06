"""Hugging Face GGUF model search and resumable downloads."""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from handoff_runner.integrations.downloads import DownloadCancelled, DownloadError, download_file

API_BASE = "https://huggingface.co/api"
HOST = "huggingface.co"
USER_AGENT = "HandoffRunner/1.4"
REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}/[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")
SHARD_RE = re.compile(r"^(?P<prefix>.+)-(?P<index>\d{5})-of-(?P<count>\d{5})\.gguf$", re.I)
QUANT_RE = re.compile(r"(IQ\d+_[A-Z0-9]+|Q\d+_K_[SML]|Q\d+_K|Q\d+_\d|Q\d+_[A-Z0-9]+)", re.I)


class HuggingFaceError(RuntimeError):
    """A Hugging Face request failed."""


def token() -> str:
    return str(
        os.environ.get("HF_TOKEN")
        or os.environ.get("HUGGING_FACE_HUB_TOKEN")
        or ""
    ).strip()


def _get_json(url: str, timeout: int = 20) -> Any:
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    auth = token()
    if auth:
        headers["Authorization"] = f"Bearer {auth}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise HuggingFaceError("This model requires a Hugging Face token.") from exc
        if exc.code == 404:
            raise HuggingFaceError("Model or file not found on Hugging Face.") from exc
        if exc.code == 429:
            raise HuggingFaceError("Hugging Face rate limit reached. Try again shortly.") from exc
        raise HuggingFaceError(f"Hugging Face returned HTTP {exc.code}.") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise HuggingFaceError(f"Could not reach Hugging Face: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise HuggingFaceError("Hugging Face returned invalid JSON.") from exc


def validate_repo(repo_id: str) -> str:
    repo = str(repo_id or "").strip().strip("/")
    if not REPO_RE.match(repo):
        raise HuggingFaceError("Invalid Hugging Face repository id.")
    return repo


def search_models(query: str = "", sort: str = "downloads", skip: int = 0, limit: int = 30) -> dict[str, Any]:
    limit = max(1, min(int(limit or 30), 60))
    skip = max(0, int(skip or 0))
    sort_map = {"downloads": "downloads", "likes": "likes", "recent": "lastModified"}
    params = {
        "filter": "gguf",
        "limit": str(limit),
        "skip": str(skip),
        "sort": sort_map.get(sort, "downloads"),
        "direction": "-1",
    }
    if query.strip():
        params["search"] = query.strip()[:120]
    url = API_BASE + "/models?" + urllib.parse.urlencode(params)
    data = _get_json(url)
    if not isinstance(data, list):
        raise HuggingFaceError("Unexpected Hugging Face search response.")
    results = []
    for item in data:
        if not isinstance(item, dict):
            continue
        repo_id = item.get("id") or item.get("modelId")
        if not repo_id:
            continue
        results.append(
            {
                "id": repo_id,
                "author": item.get("author") or str(repo_id).split("/")[0],
                "downloads": item.get("downloads") or 0,
                "likes": item.get("likes") or 0,
                "pipeline_tag": item.get("pipeline_tag") or "",
                "tags": item.get("tags") or [],
                "last_modified": item.get("lastModified") or "",
                "gated": item.get("gated") or False,
                "private": bool(item.get("private")),
                "library": item.get("library_name") or "",
            }
        )
    return {"models": results, "skip": skip, "limit": limit, "has_more": len(results) == limit}


def _file_entry(sibling: dict[str, Any]) -> dict[str, Any] | None:
    name = str(sibling.get("rfilename") or "")
    if not name.lower().endswith(".gguf"):
        return None
    lfs = sibling.get("lfs") or {}
    size = sibling.get("size") or lfs.get("size") or 0
    try:
        size = int(size)
    except (TypeError, ValueError):
        size = 0
    quant = ""
    match = QUANT_RE.search(name)
    if match:
        quant = match.group(1).upper()
    lower = name.lower()
    shard = SHARD_RE.match(name)
    return {
        "name": name,
        "size": size,
        "sha256": (lfs.get("sha256") or "").lower() or None,
        "quant": quant,
        "is_mmproj": "mmproj" in lower,
        "split": bool(shard),
        "shard": shard.groupdict() if shard else None,
    }


def _score_file(file: dict[str, Any]) -> int:
    if file["is_mmproj"] or file["split"]:
        return -1000
    quant = file["quant"].upper()
    scores = {
        "Q4_K_M": 100,
        "Q5_K_M": 95,
        "Q4_K_S": 90,
        "Q5_K_S": 85,
        "Q4_0": 80,
        "Q6_K": 75,
        "Q8_0": 60,
        "IQ4_XS": 88,
        "IQ4_NL": 86,
        "IQ3_XXS": 50,
        "Q3_K_M": 40,
        "Q2_K": 20,
    }
    return scores.get(quant, 10)


def model_detail(repo_id: str) -> dict[str, Any]:
    repo = validate_repo(repo_id)
    data = _get_json(f"{API_BASE}/models/{urllib.parse.quote(repo, safe='/')}?blobs=true")
    if not isinstance(data, dict):
        raise HuggingFaceError("Unexpected Hugging Face model response.")
    if data.get("private"):
        raise HuggingFaceError("This model is private.")
    gated = data.get("gated") or False
    if gated and not token():
        raise HuggingFaceError("This model is gated. Set HF_TOKEN to browse and download it.")
    files = [entry for entry in (_file_entry(item) for item in data.get("siblings", [])) if entry]
    files.sort(key=lambda item: (item["split"], -_score_file(item), item["name"].lower()))
    recommended = None
    for file in files:
        if not file["is_mmproj"] and not file["split"]:
            recommended = file["name"]
            break
    card = data.get("cardData") or {}
    license_name = card.get("license") or ""
    if isinstance(license_name, list):
        license_name = ", ".join(str(part) for part in license_name)
    tags = data.get("tags") or []
    return {
        "id": repo,
        "author": str(repo).split("/")[0],
        "downloads": data.get("downloads") or 0,
        "likes": data.get("likes") or 0,
        "pipeline_tag": data.get("pipeline_tag") or "",
        "license": str(license_name),
        "gated": gated,
        "private": bool(data.get("private")),
        "last_modified": data.get("lastModified") or "",
        "tags": tags[:40],
        "files": files,
        "recommended": recommended,
        "url": f"https://huggingface.co/{repo}",
        "token_set": bool(token()),
    }


def _safe_name(name: str) -> str:
    clean = Path(str(name)).name
    clean = re.sub(r"[^A-Za-z0-9 ._()+-]+", "-", clean).strip(" .-")
    return clean or "model.gguf"


def _resolve_url(repo: str, filename: str, revision: str = "main") -> str:
    safe_repo = validate_repo(repo)
    clean = _safe_name(filename)
    if clean != Path(filename).name:
        raise HuggingFaceError("Invalid model filename.")
    return (
        "https://huggingface.co/"
        + urllib.parse.quote(safe_repo, safe="/")
        + "/resolve/"
        + urllib.parse.quote(revision or "main", safe="")
        + "/"
        + urllib.parse.quote(clean, safe="")
    )


def _model_destination(models_dir: Path, repo: str, filename: str) -> Path:
    author, model = repo.split("/", 1)
    dest = models_dir / "hf" / _safe_name(author) / _safe_name(model) / _safe_name(filename)
    try:
        dest.resolve().relative_to(models_dir.resolve())
    except ValueError as exc:
        raise HuggingFaceError("Model destination escaped the models folder.") from exc
    return dest


def _shard_group(files: list[dict[str, Any]], selected: dict[str, Any]) -> list[dict[str, Any]]:
    shard = selected.get("shard")
    if not shard:
        return [selected]
    prefix = shard["prefix"]
    count = shard["count"]
    group = [
        item for item in files
        if item.get("shard")
        and item["shard"].get("prefix") == prefix
        and item["shard"].get("count") == count
    ]
    group.sort(key=lambda item: item["shard"].get("index") or "")
    return group


class ModelDownloadManager:
    """Owns one model download and publishes progress through a callback."""

    def __init__(self, publish: Callable[[str, Any], None]) -> None:
        self._publish = publish
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._state: dict[str, Any] = {
            "state": "idle",
            "repo": "",
            "file": "",
            "files": [],
            "bytes": 0,
            "total": 0,
            "percent": 0,
            "speed": 0,
            "eta": None,
            "message": "",
            "path": "",
            "started_at": None,
            "updated_at": None,
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def _update(self, **updates: Any) -> dict[str, Any]:
        with self._lock:
            self._state.update(updates)
            self._state["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            snapshot = dict(self._state)
        self._publish("model_download", snapshot)
        return snapshot

    def start(self, repo_id: str, filename: str, models_dir: Path) -> dict[str, Any]:
        repo = validate_repo(repo_id)
        with self._lock:
            if self._state.get("state") in {"resolving", "downloading", "verifying"}:
                raise HuggingFaceError("A model download is already in progress.")
        detail = model_detail(repo)
        selected = next((file for file in detail["files"] if file["name"] == filename), None)
        if selected is None:
            raise HuggingFaceError("That file is not part of this model.")
        if selected["is_mmproj"]:
            raise HuggingFaceError("This is a vision projector file, not a standalone model.")
        files = _shard_group(detail["files"], selected)
        total = sum(int(file["size"]) for file in files)
        self._cancel.clear()
        self._update(
            state="resolving",
            repo=repo,
            file=selected["name"],
            files=[file["name"] for file in files],
            bytes=0,
            total=total,
            percent=0,
            speed=0,
            eta=None,
            message="Preparing download…",
            path="",
            started_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        )
        threading.Thread(
            target=self._run,
            args=(repo, files, models_dir),
            daemon=True,
            name="model-download",
        ).start()
        return self.status()

    def cancel(self) -> dict[str, Any]:
        with self._lock:
            active = self._state.get("state") in {"resolving", "downloading", "verifying"}
        if not active:
            raise HuggingFaceError("No model download is in progress.")
        self._cancel.set()
        self._update(state="cancelling", message="Cancelling download…")
        return self.status()

    def _run(self, repo: str, files: list[dict[str, Any]], models_dir: Path) -> None:
        base_state = self.status()
        total = sum(int(file["size"]) for file in files)
        completed = 0
        primary = ""
        try:
            for file in files:
                destination = _model_destination(models_dir, repo, file["name"])
                url = _resolve_url(repo, file["name"])
                if not primary and not file.get("is_mmproj"):
                    primary = str(destination)
                expected = int(file["size"] or 0) or None
                sha = file.get("sha256")

                def progress(payload: dict[str, Any], offset: int = completed, file_size: int = expected or 0) -> None:
                    received = int(payload.get("bytes") or 0)
                    overall = offset + received
                    percent = round(overall / total * 100, 1) if total else None
                    self._update(
                        state="downloading",
                        repo=repo,
                        file=file["name"],
                        bytes=overall,
                        total=total,
                        percent=percent,
                        speed=payload.get("speed") or 0,
                        eta=round((total - overall) / payload["speed"]) if payload.get("speed") else None,
                        message="Downloading " + file["name"],
                    )

                self._update(state="downloading", message="Downloading " + file["name"])
                download_file(
                    url,
                    destination,
                    expected_size=expected,
                    expected_sha256=sha,
                    label=repo + " · " + file["name"],
                    progress=progress,
                    cancel_event=self._cancel,
                    timeout=120,
                    max_attempts=2,
                )
                completed += int(file["size"] or 0)
                self._update(bytes=completed, total=total, percent=round(completed / total * 100, 1) if total else 100)
            sidecar = {
                "repo": repo,
                "files": [file["name"] for file in files],
                "source": f"https://huggingface.co/{repo}",
                "downloaded_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "primary": primary,
            }
            if primary:
                Path(primary).parent.mkdir(parents=True, exist_ok=True)
                (Path(primary).parent / ".handoff-download.json").write_text(
                    json.dumps(sidecar, indent=2), encoding="utf-8"
                )
            self._update(
                state="done",
                repo=repo,
                path=primary,
                bytes=total,
                total=total,
                percent=100,
                message="Model downloaded.",
            )
        except DownloadCancelled:
            self._update(state="cancelled", message="Download cancelled. Partial data is kept for resume.")
        except (DownloadError, HuggingFaceError) as exc:
            self._update(state="error", message=str(exc))
        except Exception as exc:  # noqa: BLE001
            self._update(state="error", message=f"Download failed: {exc}")
