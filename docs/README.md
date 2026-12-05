# Handoff Runner documentation

Handoff Runner is a local Flask + SQLite app for running ordered markdown
handoffs through an AI coding agent. It has no accounts, no hosted service, and
no frontend build step.

This documentation is organised by what you are trying to do.

## Start here

- **[Getting started](getting-started.md)** — install, configure a workdir, add
  handoffs, and run the safe preview.
- **[Engines](engines.md)** — OpenCode Go, arbitrary CLI commands, and a local
  llama.cpp model.
- **[Queue, runner, and history](queue-and-runs.md)** — the day-to-day workflow,
  queue context, terminal controls, and run history.
- **[Settings and safety](settings.md)** — every setting, backups, bubblewrap,
  `--auto`, and the System panel.
- **[Keyboard shortcuts](keyboard-shortcuts.md)** — the full shortcut list.

## Reference

- **[API reference](api.md)** — JSON endpoints, request bodies, and SSE events.
- **[Architecture](architecture.md)** — components, data model, execution flow,
  and design decisions.
- **[Troubleshooting](troubleshooting.md)** — common setup, engine, and UI
  problems.

## What changed in 1.4

The 1.4 UI pass focused on:

- a compact, contextual shell with the global Run control in the top bar;
- a viewport-bound runner terminal with internal scrolling;
- queue rows that show the last run and “changed since run” state;
- a mobile queue that is readable and reorderable;
- real history filters, search across handoff filenames, and per-run actions;
- accessible dialogs (labelled, focus-trapped, safe initial focus);
- guarded settings with a sticky save bar and save-before-run handling;
- honest refresh/save feedback, toast actions, and undo for handoff delete;
- `PUT /api/files/<name>`, lazy history item logs, `/api/system`, and per-run
  history deletion.

The detailed audit that drove this pass lives outside the app source; the
resulting behaviour is documented here.
