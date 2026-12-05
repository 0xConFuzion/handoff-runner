# API reference

All endpoints are local JSON endpoints. There is no authentication; bind the
server to `127.0.0.1` unless you understand the exposure.

Errors use:

```json
{ "error": "Human-readable message" }
```

with an appropriate HTTP status (400, 404, 409, or 500 from Flask).

## State

### `GET /api/state`

Returns the complete initial screen state.

```json
{
  "version": "1.4.0",
  "files": [
    {
      "filename": "01-survey-repository.md",
      "position": 0,
      "enabled": true,
      "title": "01 · Survey the repository",
      "size": 926,
      "modified": "2026-12-05T15:18:10-06:00",
      "exists": true,
      "last_run": {
        "run_id": 9,
        "status": "success",
        "note": null,
        "finished_at": "2026-12-05T15:52:10-06:00"
      },
      "changed_since_run": false
    }
  ],
  "runner": {
    "state": "idle",
    "run": null,
    "current_item_id": null
  },
  "settings": {},
  "detected": [],
  "llama": {},
  "sandbox": { "available": true },
  "paths": {
    "base": "/path/to/app",
    "data": "/path/to/app/data",
    "backups": "/path/to/app/data/backups"
  }
}
```

`last_run` is the most recent run item for that filename. It is `null` if the
file has never run. `changed_since_run` compares the file's mtime with the
latest item's `finished_at`; it is `null` when not computable.

### `GET /api/system`

```json
{
  "version": "1.4.0",
  "paths": {
    "base": "/path/to/app",
    "data": "/path/to/app/data",
    "backups": "/path/to/app/data/backups"
  },
  "sandbox": { "available": true },
  "backups": {
    "files": 243,
    "bytes": 5062371,
    "runs": 1
  }
}
```

## Files

### `POST /api/files`

Create a handoff.

```json
{
  "filename": "handoff.md",
  "content": "# Title\n\n..."
}
```

The filename is sanitised and made unique. The response includes the final
filename and the refreshed queue:

```json
{ "filename": "handoff (2).md", "files": [] }
```

Limits: 5 MB content, non-empty content.

### `PUT /api/files/<name>`

Overwrite an existing handoff. Same body and limits as create. The file must
already exist.

```json
{ "content": "# Updated\n\n..." }
```

Response: `{ "filename": "handoff.md", "files": [] }`

### `GET /api/files/<name>/content`

```json
{ "filename": "handoff.md", "content": "..." }
```

### `DELETE /api/files/<name>`

Deletes the markdown file from disk. History is retained.

```json
{ "files": [] }
```

## Queue

### `POST /api/queue/rescan`

Reconciles the queue with the handoff folder.

```json
{ "files": [] }
```

### `POST /api/queue/order`

```json
{ "order": ["01.md", "02.md", "03.md"] }
```

Unknown names are ignored. Any files the client omitted are kept at the end
rather than dropped.

### `POST /api/queue/toggle`

```json
{ "filename": "02.md", "enabled": false }
```

## Runs

### `POST /api/run/start`

Start the enabled queue:

```json
{}
```

Start specific files:

```json
{ "filenames": ["01.md", "03.md"] }
```

Response is a runner snapshot (HTTP 202):

```json
{
  "state": "running",
  "run": {
    "id": 10,
    "status": "running",
    "started_at": "...",
    "finished_at": null,
    "total_items": 3,
    "completed_items": 0,
    "items": []
  },
  "logs": [],
  "current_item_id": null
}
```

A concurrent start returns 409.

### `POST /api/run/stop`

Stop the active run. Returns 409 if nothing is running.

### `GET /api/run/stream`

Server-Sent Events. The first event is a `snapshot`; subsequent event names are:

| Event | Payload |
| --- | --- |
| `snapshot` | state, run, logs, current_item_id |
| `status` | state, run, current_item_id |
| `item` | item, completed_items, current_item_id |
| `log` | run log entry |
| `run` | final run |
| `llama` | local model status |
| `llama_log` | local model log line |

A `: ping` comment is sent during idle periods.

## History

### `GET /api/history?limit=100`

Latest runs, newest first. `limit` is clamped to 1–500. Each run includes counts
and a compact `items` summary:

```json
{
  "runs": [
    {
      "id": 9,
      "status": "success",
      "started_at": "...",
      "finished_at": "...",
      "total_items": 3,
      "completed_items": 3,
      "command_template": "cat {file}",
      "workdir": "/path",
      "success_count": 3,
      "failed_count": 0,
      "cancelled_count": 0,
      "skipped_count": 0,
      "item_count": 3,
      "items": [
        { "filename": "01.md", "status": "success", "note": null }
      ]
    }
  ]
}
```

### `GET /api/history/<id>`

Full run with items and logs.

### `GET /api/history/<id>?lazy=1`

Run and items without logs. Used by the history detail modal; item logs are
loaded separately.

### `GET /api/history/<id>/items/<item>/logs`

```json
{
  "run_id": 9,
  "item_id": 21,
  "logs": [
    {
      "id": 1,
      "run_id": 9,
      "item_id": 21,
      "ts": "2026-12-05T15:52:10-06:00",
      "stream": "stdout",
      "text": "line of output"
    }
  ]
}
```

### `DELETE /api/history/<id>`

Delete one recorded run and its output. Returns 409 if that run is currently
active.

### `DELETE /api/history`

Clear all history. Returns 409 while any run is active.

## Settings

### `GET /api/settings`

```json
{
  "settings": {},
  "detected": [],
  "llama": {},
  "sandbox": { "available": true }
}
```

### `POST /api/settings`

Partial update of allowed settings. Boolean values may be JSON booleans. Numeric
settings are range-checked. Unknown keys are ignored.

```json
{
  "engine": "cli",
  "command_template": "claude -p {content}",
  "stop_on_failure": true,
  "per_file_timeout": 1800
}
```

Response:

```json
{
  "settings": {},
  "files": [],
  "detected": [],
  "llama": {},
  "sandbox": { "available": true }
}
```

Directory settings are resolved and created where appropriate. The working
directory must already exist. The filesystem root is rejected.

## OpenCode

### `GET /api/opencode/models`

Optional `?refresh=1` bypasses the model cache.

```json
{
  "models": [
    { "id": "opencode-go/deepseek-v4-pro", "name": "..." }
  ],
  "total": 31,
  "auth": ["Personal stored"],
  "binary": "/usr/bin/opencode"
}
```

On failure the route returns 400 plus any auth info that could still be read.

## Local llama

### `GET /api/llama/status`

```json
{
  "state": "stopped",
  "message": "",
  "error": "",
  "model": "",
  "binary": "",
  "port": null,
  "pid": null,
  "logs": []
}
```

State values: `stopped`, `loading`, `running`, `stopping`, `error`.

### `POST /api/llama/start`

```json
{ "model_path": "/path/to/model.gguf" }
```

The model loads in a background thread; poll status or use SSE.

### `POST /api/llama/stop`

Stop the managed server.

### `GET /api/models`

Discover GGUF files in the models folder, the bundled `models/` folder, and the
parent folder of the current model path.

```json
{
  "models": [
    { "path": "/path/model.gguf", "name": "model.gguf", "size": 4294967296 }
  ],
  "dirs": ["/path"],
  "selected": "/path/model.gguf"
}
```
