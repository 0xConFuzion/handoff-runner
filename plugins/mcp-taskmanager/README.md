# Taskmanager (MCP tool source)

Gives the local agent loop a Taskmanager MCP server's planning and task tools.

## Setup

1. Enable the plugin in **Settings → Plugins**.
2. Set **Server command** to the executable that starts your Taskmanager MCP
   server (for example `taskmanager-mcp`), plus any arguments and environment
   variables it needs.

The server runs as a stdio child process with a scrubbed environment: only
`PATH`, `HOME`, locale/XDG variables, proxies, and the variables you enter in
the plugin settings are visible to it. Its tools appear as
`mcp__mcp-taskmanager__<tool>` and go through the normal approval flow.
