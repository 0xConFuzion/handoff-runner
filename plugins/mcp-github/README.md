# GitHub (MCP tool source)

Gives the local agent loop GitHub's repository, issue, and pull-request tools.

## Setup

1. Enable the plugin in **Settings → Plugins**.
2. Set the MCP endpoint (default `https://api.githubcopilot.com/mcp/`) and a
   personal access token with the scopes you want the agent to have.
3. Or run a local stdio server: set **Command**/`Arguments`/`Environment`
   instead of the URL (for example a `github-mcp-server` binary with
   `GITHUB_PERSONAL_ACCESS_TOKEN` in the environment).

The token is stored server-side and never returned to the browser. Write tools
prompt for approval according to your tool approval mode; read-only tools are
also available during plan passes.
