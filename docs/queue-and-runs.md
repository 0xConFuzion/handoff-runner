# Queue, runner, and history

This is the day-to-day workflow.

## Queue

The queue is the ordered list of `.md` handoffs in the configured handoff
folder.

### Adding handoffs

- Drop `.md` files anywhere on the page. A full-page drop target appears while
  dragging.
- Use **Choose files** or the **+** button in the queue card.
- Press **New handoff** to write one in the app.
- Press **Import tasks** to turn a plan or checklist into individual handoffs.
- Add files directly on disk and press **Rescan folder**.

Uploaded files are copied into the handoff folder. If a name already exists, the
server creates a unique `name (2).md` and reports the final name.

### Importing tasks

**Import tasks** previews the tasks in a markdown document before anything is
written. Choose a file, paste markdown, load an existing handoff, or fetch a
public URL. Checkboxes are detected first, then top-level numbered items, then
`##` sections; the preview also lets you switch detection mode.

Each selected task is written as its own handoff, in source order, and appended
to the queue. The generated file includes its title, source document, task
number, and source line range. Completed `[x]` tasks are skipped by default.
Remote URL loading blocks private/local addresses unless **Allow private-network
URLs** is enabled in the importer settings.

### Reordering

- Drag a row with its grip handle.
- Use the up/down buttons on a row.
- Focus a row and press `Alt+↑` or `Alt+↓`.

The queue order is saved immediately. Reordering is disabled while a run is
active, because the current run already has its own frozen queue.

On mobile, actions wrap onto a second line and the up/down controls stay
available, so touch users are not dependent on HTML5 drag-and-drop.

### Enable / pause

The switch on a row includes or pauses a handoff.

- **Run** in the top bar runs enabled handoffs from top to bottom.
- **Run** on a row runs that handoff even if it is paused.
- Paused rows are dimmed and carry a `Paused` badge.
- When no handoff is enabled `Run` is disabled and explains why.

### Context from previous runs

Each row can show:

- **Ran / Failed / Stopped** badge with the relative time of the latest run.
- **Changed** badge if the file was edited after its latest run finished.

This makes it easy to answer: “Did I already run this?” and “Did I change it
since?”

### Filtering

The **Filter handoffs** field matches filename and title. Clear it with the
inline reset button in the empty result state.

## Running

The Run button lives in the top bar and remains available on every tab. If
Settings contain unsaved changes, the app asks:

- **Save & run** — save first, then run.
- **Run with saved** — ignore the on-screen edits for this run.
- **Cancel**.

While a run is active:

- The queue actions that could affect the run (run/delete/reorder) are
  disabled.
- The browser title becomes `▶ 2/5 · filename — Handoff Runner`.
- The Runner tab shows a live dot.
- **Stop** appears in the top bar and in the Runner controls.

A single run stops on the first failure only when **Stop on failure** is on.
Remaining items are marked **skipped** and their reason is shown inline.

## Runner

The Runner is a viewport-bound workspace.

### Run summary

- Status pill
- Elapsed time
- Current file
- Completed / total
- Engine
- Progress bar
- **Stop**, **Run again**, and **Retry failed** controls
- Step checklist

The step checklist scrolls independently, follows the active step, and shows
failure/skip notes inline. Successful steps show their duration.

### Terminal

The terminal fills the remaining viewport and scrolls internally. Long runs no
longer grow the page.

Toolbar:

| Control | Meaning |
| --- | --- |
| `12:00` | Show/hide timestamps (hidden by default on narrow screens) |
| `Wrap` | Toggle line wrapping |
| `Copy` | Copy the visible output buffer |
| `Save` | Download the current output as a `.log` |
| `Clear` | Clear the visible view (streaming continues) |
| Auto-scroll | Follow new output |

If you scroll up while auto-scroll is on, scrolling pauses and a **Jump to
latest** pill counts new lines. Scroll to the bottom or press the pill to resume.

The terminal keeps at most 4,000 lines in memory. If output is omitted, open
**History** for the full run.

### Completion

When a run finishes:

- The UI updates status, duration, and queue context.
- A toast offers **History**.
- A browser notification is shown if the tab is hidden and permission was
  granted once.
- `Retry failed (n)` becomes available if any items failed.

### Re-running

- **Run again** reruns every file from the last run that still exists.
- **Retry failed** runs only failed filenames.
- History detail has the same re-run action and labels the file count.

## History

History stores every run with:

- status, start/end time, duration
- engine and command template
- working directory
- per-file status, exit code, note, and timestamps
- full stdout/stderr/system logs

### Search and filters

Search matches:

- run id
- status
- engine
- command template
- displayed start date
- every handoff filename in the run
- item notes

Status chips: **All**, **Success**, **Failed**, **Cancelled**, with counts.

The summary becomes `N of M runs shown` while filtering. If nothing matches, a
dedicated **No runs match** state offers **Clear filters** instead of showing the
first-run empty state.

### Run detail

- Run summary with status, start, duration, engine, and working directory.
- **Expand failed**, **Collapse all**, and **Jump to first failure**.
- Each item expands independently. Logs are loaded lazily on first open.
- Per-item duration and exit code.
- **Export log** downloads a `.log` with all items and output.
- **Re-run N files**.
- **Delete run** removes only that run and its output.

### Clearing history

**Clear history** is disabled while a run is active. The confirmation explains
that handoff files are untouched.

## Backups

When **Back up before each handoff** is enabled, the working directory is
compressed into a `.tar.gz` snapshot before every item starts.

```text
data/backups/run-000012-20261205-143000/
  01-01-survey-repository.tar.gz
  02-02-plan-small-change.tar.gz
  03-03-implement-and-verify.tar.gz
```

Snapshots preserve executable permissions and symlinks. Legacy uncompressed
snapshot folders remain supported. The Settings → System card shows the number
of snapshots and total size. Backups are never pruned automatically.

To restore, extract a snapshot into the working directory:

```bash
tar -xzf data/backups/run-000012-20261205-143000/01-01-survey-repository.tar.gz \
  -C /path/to/workdir
```

## Data recovery

If the app is killed mid-run, the next startup marks stale running runs as
failed and their unfinished items as “Interrupted (app restarted)”. The logs
collected before the crash remain in history.

## Local model setup

The Runner does not need a model configuration if you use OpenCode or a custom
CLI. For the local engines:

- **Local llama.cpp** — install a managed llama.cpp build and download a GGUF
  model from **Settings → Local llama.cpp**. The download card shows progress
  and selects the finished model; save Settings before the next run.
- **Local API** — point Settings at an existing LM Studio, Ollama, vLLM, or
  llama.cpp server and press **Load models**. The app does not start or stop
  that server.

See [Engines](engines.md) and [Settings](settings.md) for the full setup.
