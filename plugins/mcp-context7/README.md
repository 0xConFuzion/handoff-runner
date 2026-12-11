# Context7 (MCP tool source)

Gives the local agent loop Context7's library-documentation tools.

## Setup

1. Enable the plugin in **Settings → Plugins**.
2. Set the MCP endpoint (default `https://mcp.context7.com/mcp`) and, if you
   have one, an API key.
3. If you prefer a local server, set **Command** instead of the URL:
   `npx` with arguments `-y @upstash/context7-mcp` (the URL is ignored when a
   command is set).

The tools appear to the model as `mcp__mcp-context7__<tool>` and go through the
same approval banner as the built-in tools. Context7's tools are annotated
read-only, so they are also available during plan passes.
