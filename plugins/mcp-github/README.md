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

## Limiting what the agent can do

The PAT's repository list is the outer boundary; these fields narrow it further:

| Field | Header | Effect |
| --- | --- | --- |
| Toolsets | `X-MCP-Toolsets` | Only these toolsets are listed (default `repos,pull_requests`). |
| Excluded tools | `X-MCP-Exclude-Tools` | Hide individual tools by name. |
| Read-only | `X-MCP-Readonly` | Hides every write tool, even if the token allows writes. |

Use a fine-grained PAT scoped to the repositories the agent needs. For branch
work it needs **Contents: Read and write**, **Pull requests: Read and write**,
and the mandatory **Metadata: Read**. Keep the read-only switch on while you
are testing, then turn it off when the agent should push branches or open PRs.

The server's `readOnlyHint` annotations are not trusted by default, so GitHub
tools ask for approval like any write. Turn on **Trust read-only annotations**
(or list specific tools under **Trusted read-only tools**) once you are happy
with the server.
