"""ModelScope GGUF model search and download planning.

Verified against the public ModelScope hub API:
- search:  GET {endpoint}/openapi/v1/models?search=&library=gguf&sort=...
- files:   GET {endpoint}/api/v1/models/{repo}/repo/files?Revision=master&Recursive=true
- download: GET {endpoint}/api/v1/models/{repo}/repo?Revision=master&FilePath=...

The plugin only describes what to fetch; the core owns destination paths,
resume, checksums, and progress.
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

ENDPOINT = "https://www.modelscope.cn"
USER_AGENT = "HandoffRunner/1.4"
REVISION = "master"
REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}/[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")
SHARD_RE = re.compile(r"^(?P<prefix>.+)-(?P<index>\d{5})-of-(?P<count>\d{5})\.gguf$", re.I)
QUANT_RE = re.compile(r"(IQ\d+_[A-Z0-9]+|Q\d+_K_[SML]|Q\d+_K|Q\d+_\d|Q\d+_[A-Z0-9]+)", re.I)


class ModelScopeError(ModelSourceError):
    """A ModelScope request failed."""


def token(config: dict[str, Any] | None = None) -> str:
    configured = str((config or {}).get("token") or "").strip()
    if configured:
        return configured
    return str(os.environ.get("MODELSCOPE_API_TOKEN") or "").strip()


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
            raise ModelScopeError("This model requires a ModelScope token.") from exc
        if exc.code == 404:
            raise ModelScopeError("Model or file not found on ModelScope.") from exc
        if exc.code == 429:
            raise ModelScopeError("ModelScope rate limit reached. Try again shortly.") from exc
        raise ModelScopeError(f"ModelScope returned HTTP {exc.code}.") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ModelScopeError(f"Could not reach ModelScope: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ModelScopeError("ModelScope returned invalid JSON.") from exc


def validate_repo(repo_id: str) -> str:
    repo = str(repo_id or "").strip().strip("/")
    if not REPO_RE.match(repo):
        raise ModelScopeError("Invalid ModelScope repository id.")
    return repo


def _flat_name(path: str) -> str:
    """Flatten a repo-relative path into one safe destination filename."""
    parts = [part for part in Path(str(path)).parts if part not in {"", "."}]
    if not parts or ".." in parts:
        raise ModelScopeError("Invalid ModelScope file path.")
    name = "__".join(parts)
    return re.sub(r"[^A-Za-z0-9 ._()+-]+", "-", name).strip(" .-") or "model.gguf"


def _file_entry(entry: dict[str, Any]) -> dict[str, Any] | None:
    path = str(entry.get("Path") or entry.get("Name") or "")
    if str(entry.get("Type") or "blob") != "blob" or not path.lower().endswith(".gguf"):
        return None
    try:
        size = int(entry.get("Size") or 0)
    except (TypeError, ValueError):
        size = 0
    name = Path(path).name
    quant = ""
    match = QUANT_RE.search(path)
    if match:
        quant = match.group(1).upper()
    shard = SHARD_RE.match(name)
    return {
        "name": _flat_name(path),
        "path": path,
        "size": size,
        "sha256": (str(entry.get("Sha256") or "").strip().lower() or None),
        "quant": quant,
        "is_mmproj": "mmproj" in name.lower(),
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


def file_download_url(repo: str, path: str, revision: str = REVISION) -> str:
    safe_repo = validate_repo(repo)
    clean = str(Path(path))
    if not clean or ".." in Path(clean).parts:
        raise ModelScopeError("Invalid ModelScope file path.")
    return (
        ENDPOINT
        + "/api/v1/models/"
        + urllib.parse.quote(safe_repo, safe="/")
        + "/repo?Revision="
        + urllib.parse.quote(revision, safe="")
        + "&FilePath="
        + urllib.parse.quote_plus(clean)
    )


class ModelScopeSource(BaseModelSource):
    id = "modelscope"
    name = "ModelScope"
    version = "1.0.0"
    description = "Search GGUF repositories on ModelScope and download models."
    storage_subdir = "modelscope"
    config_schema = [
        {
            "key": "token",
            "label": "Access token",
            "type": "secret",
            "optional": True,
            "placeholder": "ModelScope API token",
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
        sort_map = {"downloads": "downloads", "likes": "likes", "recent": "last_modified"}
        params = {
            "library": "gguf",
            "page_size": str(limit),
            "page_number": str(skip // limit + 1),
            "sort": sort_map.get(sort, "downloads"),
        }
        if query.strip():
            params["search"] = query.strip()[:120]
        url = ENDPOINT + "/openapi/v1/models?" + urllib.parse.urlencode(params)
        payload = _get_json(url, config)
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict) or not isinstance(data.get("models"), list):
            raise ModelScopeError("Unexpected ModelScope search response.")
        total = int(data.get("total_count") or 0)
        results = []
        for item in data["models"]:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            repo_id = str(item["id"])
            tasks = item.get("tasks") or []
            results.append(
                {
                    "id": repo_id,
                    "author": repo_id.split("/")[0],
                    "downloads": item.get("downloads") or 0,
                    "likes": item.get("likes") or 0,
                    "pipeline_tag": str(tasks[0]) if tasks else "",
                    "tags": item.get("tags") or [],
                    "last_modified": item.get("last_modified") or "",
                    "gated": bool(item.get("gated")),
                    "private": bool(item.get("private")),
                    "library": "gguf",
                }
            )
        return {
            "models": results,
            "skip": skip,
            "limit": limit,
            "has_more": bool(total) and skip + len(results) < total,
        }

    def model_detail(
        self, repo_id: str, config: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        repo = validate_repo(repo_id)
        url = (
            f"{ENDPOINT}/api/v1/models/{urllib.parse.quote(repo, safe='/')}"
            f"/repo/files?Revision={REVISION}&Recursive=true"
        )
        payload = _get_json(url, config)
        data = payload.get("Data") if isinstance(payload, dict) else None
        entries = data.get("Files") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            raise ModelScopeError("Unexpected ModelScope model response.")
        files = [entry for entry in (_file_entry(item) for item in entries) if entry]
        files.sort(key=lambda item: (item["split"], -_score_file(item), item["name"].lower()))
        recommended = None
        for file in files:
            if not file["is_mmproj"] and not file["split"]:
                recommended = file["name"]
                break
        return {
            "id": repo,
            "author": str(repo).split("/")[0],
            "downloads": 0,
            "likes": 0,
            "pipeline_tag": "",
            "license": "",
            "gated": False,
            "private": False,
            "last_modified": "",
            "tags": [],
            "files": files,
            "recommended": recommended,
            "url": f"{ENDPOINT}/models/{repo}",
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
            raise ModelScopeError("That file is not part of this model.")
        if selected["is_mmproj"]:
            raise ModelScopeError("This is a vision projector file, not a standalone model.")
        files = _shard_group(detail["files"], selected)
        plan = []
        for index, file in enumerate(files):
            plan.append(
                {
                    "url": file_download_url(repo, file["path"]),
                    "filename": file["name"],
                    "size": int(file["size"] or 0),
                    "sha256": file.get("sha256"),
                    "primary": index == 0,
                }
            )
        return plan


MODEL_SOURCE = ModelScopeSource()
