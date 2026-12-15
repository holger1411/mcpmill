# Staying current

MCP moves quickly, and what you remember about it is probably out of date. Before every
build and every audit, look up the current state instead of relying on memory, and record
what you built against in `mill.yaml` under `standards`.

## What to check

1. `uv run <skill>/scripts/check_standards.py` prints the current spec revision and the newest
   releases of the official SDKs with their age in days. Use the newest **stable** SDK
   release; the SDK negotiates older protocol revisions with clients that need them, so
   you do not pick a revision yourself. Do not build on draft revisions, release
   candidates or beta extensions.
2. Query the vendors' documentation servers for anything you are about to rely on: tool
   annotations, structured output, error handling, the SDK's server and tool API. If they
   are connected as MCP servers in this session, use them; otherwise fetch the pages.

| Source | MCP endpoint | Plain-text index |
|---|---|---|
| MCP specification and SDK docs | `https://modelcontextprotocol.io/mcp` | `https://modelcontextprotocol.io/llms.txt` |
| Anthropic: Claude API | `https://platform.claude.com/docs/mcp` | `https://platform.claude.com/llms.txt` |
| Anthropic: Claude Code | `https://code.claude.com/docs/mcp` | `https://code.claude.com/docs/llms.txt` |
| Anthropic: connectors and directory | | `https://claude.com/docs/llms.txt` |
| OpenAI developer docs | `https://developers.openai.com/mcp` | `https://developers.openai.com/llms.txt` |

A documentation site that is down does not block the build. Note in your report what you
could not check, and build against the last recorded state.

## What the template already encodes

These were current when the template was written. If the documentation now says otherwise,
the documentation wins: adapt the project, and tell the user that the template needs an
update.

- Tools carry a `title` and all of `readOnlyHint`, `destructiveHint` and `openWorldHint`
  explicitly (required by both directories; the spec's defaults are pessimistic).
- Tool names are at most 64 characters; no tool mixes reading and writing.
- Anticipated failures are returned as tool errors with a specific message.
- The server answers both the stateless revision and the older `initialize` handshake;
  `check_server.py` tests both.
- Dependencies are locked, and `uv` ignores releases younger than seven days
  (`exclude-newer`), as a cooldown against compromised packages.

## Recording

```yaml
standards:
  spec_revision: "2026-07-28"
  sdk: mcp
  sdk_version: "2.3.0"
  checked_at: "2026-12-05"
```

`sdk_version` is the version actually locked in the project (`uv.lock`), not the newest
one that exists.
