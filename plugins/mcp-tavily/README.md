# Tavily (MCP tool source)

Gives the local agent loop Tavily's web search and extraction tools.

## Setup

1. Enable the plugin in **Settings → Plugins**.
2. Set the MCP endpoint and your Tavily API key.

Some Tavily endpoints expect the key as a query parameter
(`…/mcp/?tavilyApiKey=…`); if yours does, paste the complete URL. Endpoints that
accept a bearer token can use the **API key** field instead.

For a local stdio server, set **Command** (for example `npx`) and **Arguments**
instead of the URL.
