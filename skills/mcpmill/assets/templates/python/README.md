# __DISPLAY__ MCP server (unofficial)

An MCP server that lets an AI assistant work with your own __DISPLAY__ account.

**Unofficial, for personal use, on your own responsibility.** This project is not
affiliated with, endorsed by or supported by the vendor. It talks to the API with your own
credentials. Whether the vendor's terms permit this use is for you to judge: nobody
guarantees it, neither this project nor the tool it was built with, and what follows from
using it (for example a blocked account) falls on you. What the terms said when the server
was built is recorded in `mill.yaml` under `terms`; read them yourself before you use it.

## What it can do

<!-- List the tools in plain words. State clearly what it cannot and will not do. -->

Write operations are switched off until you enable them one by one (see below).

## Setup

1. Install [uv](https://docs.astral.sh/uv/).
2. Put your credentials in `~/.config/mcpmill/__SERVICE__/.env` (create the file with
   permissions `600`). The variable names are listed in `api/operations.yaml` under `auth`.
   To keep them elsewhere, set `MCPMILL_HOME` for the server process; the file is then
   read from `$MCPMILL_HOME/__SERVICE__/.env`.
3. Register the server with your client.

Claude Code:

```bash
claude mcp add __SERVICE__ --scope user -- uv run --directory /absolute/path/to/__SERVICE__-mcp __SERVICE__-mcp
```

Claude Desktop (`claude_desktop_config.json`) and other clients with a JSON config:

```json
{
  "mcpServers": {
    "__SERVICE__": {
      "command": "uv",
      "args": ["run", "--directory", "/absolute/path/to/__SERVICE__-mcp", "__SERVICE__-mcp"]
    }
  }
}
```

Codex (`~/.codex/config.toml`):

```toml
[mcp_servers.__SERVICE__]
command = "uv"
args = ["run", "--directory", "/absolute/path/to/__SERVICE__-mcp", "__SERVICE__-mcp"]
```

## Enabling write operations

Create `~/.config/mcpmill/__SERVICE__/permissions.yaml`:

```yaml
enabled_operations:
  - some_write_operation
```

Operation names and what each one changes are in `docs/endpoints.md`. A tool only appears
once every operation it needs is enabled. Some categories (payments, account deletion and
similar) are blocked permanently and cannot be enabled here.

## How it is built

The server can only make calls that are described in `api/operations.yaml`. That file is
this project's own, tested documentation of the API; `docs/api.md` has the notes. Built and
maintained with MCPMill.

## Development

```bash
uv sync
uv run pytest
uv run ruff check
```

Tests run offline. They never contact the real API.
