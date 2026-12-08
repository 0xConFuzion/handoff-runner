"""Hugging Face GGUF model search and download planning.

The plugin only talks to the Hugging Face API and describes what to fetch;
the core owns destination paths, resume, checksums, and progress.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from handoff_runner.plugin_api import BaseModelSource, ModelSourceError

API_BASE = "https://huggingface.co/api"
USER_AGENT = "HandoffRunner/1.4"
REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}/[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")
SHARD_RE = re.compile(r"^(?P<prefix>.+)-(?P<index>\d{5})-of-(?P<count>\d{5})\.gguf$", re.I)
QUANT_RE = re.compile(r"(IQ\d+_[A-Z0-9]+|Q\d+_K_[SML]|Q\d+_K|Q\d+_\d|Q\d+_[A-Z0-9]+)", re.I)


class HuggingFaceError(ModelSourceError):
    """A Hugging Face request failed."""


def token(config: dict[str, Any] | None = None) -> str:
    configured = str((config or {}).get("token") or "").strip()
    if configured:
        return configured
    return str(
        os.environ.get("HF_TOKEN")
        or os.environ.get("HUGGING_FACE_HUB_TOKEN")
        or ""
    ).strip()


def _get_json(url: str, config: dict[str, Any] | None = None, timeout: int = 20) -> Any:
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    auth = token(config)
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


def _safe_name(name: str) -> str:
    clean = Path(str(name)).name
    clean = re.sub(r"[^A-Za-z0-9 ._()+-]+", "-", clean).strip(" .-")
    return clean or "model.gguf"


def _resolve_url(repo: str, filename: str, revision: str = "main") -> str:
    safe_repo = validate_repo(repo)
    clean = _safe_name(filename)
    if clean != filename:
        raise HuggingFaceError("Invalid model filename.")
    return (
        "https://huggingface.co/"
        + urllib.parse.quote(safe_repo, safe="/")
        + "/resolve/"
        + urllib.parse.quote(revision or "main", safe="")
        + "/"
        + urllib.parse.quote(clean, safe="")
    )


class HuggingFaceSource(BaseModelSource):
    id = "huggingface"
    name = "Hugging Face"
    version = "1.0.0"
    description = "Search public GGUF repositories on Hugging Face and download models."
    storage_subdir = "huggingface"
    config_schema = [
        {
            "key": "token",
            "label": "Access token",
            "type": "secret",
            "optional": True,
            "placeholder": "hf_…",
        },
    ]

    def search(
        self,
        query: str = "",
        sort: str = "downloads",
        skip: int = 0,
        limit: int = 30,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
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
        data = _get_json(url, config)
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

    def model_detail(
        self, repo_id: str, config: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        repo = validate_repo(repo_id)
        data = _get_json(
            f"{API_BASE}/models/{urllib.parse.quote(repo, safe='/')}?blobs=true", config
        )
        if not isinstance(data, dict):
            raise HuggingFaceError("Unexpected Hugging Face model response.")
        if data.get("private"):
            raise HuggingFaceError("This model is private.")
        gated = data.get("gated") or False
        if gated and not token(config):
            raise HuggingFaceError("This model is gated. Set a Hugging Face token to browse and download it.")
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
            "token_set": bool(token(config)),
        }

    def download_plan(
        self,
        repo_id: str,
        filename: str,
        config: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        repo = validate_repo(repo_id)
        detail = self.model_detail(repo, config)
        selected = next((file for file in detail["files"] if file["name"] == filename), None)
        if selected is None:
            raise HuggingFaceError("That file is not part of this model.")
        if selected["is_mmproj"]:
            raise HuggingFaceError("This is a vision projector file, not a standalone model.")
        files = _shard_group(detail["files"], selected)
        plan = []
        for index, file in enumerate(files):
            plan.append(
                {
                    "url": _resolve_url(repo, file["name"]),
                    "filename": file["name"],
                    "size": int(file["size"] or 0),
                    "sha256": file.get("sha256"),
                    "primary": index == 0,
                }
            )
        return plan


MODEL_SOURCE = HuggingFaceSource()
