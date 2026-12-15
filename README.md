![MCPMill Skill: a line drawing of a windmill](assets/cover.png)

# MCPMill

An agent skill that builds MCP servers for services that do not offer one, and keeps your
MCP servers working.

Many services have an API, a device cloud or a web app, but no MCP server. MCPMill lets
your coding agent build one for the accounts you have access to: you give it a service and
your credentials, it writes its own documentation of the API, tests that documentation
against the live API with read-only calls, and builds an MCP server that can do only what
the documentation describes. Later, an audit re-checks the API, the vendor's docs and the
current MCP standards, and repairs what drifted.

It also looks after servers it did not build: it reviews the MCP servers you already have
and tells you what each one is missing before it is shared or published.

If a vendor already offers an official MCP server, MCPMill tells you and recommends that
one instead.

It is a plain [Agent Skill](https://agentskills.io): instructions, Python scripts and a
project template. It works in any coding agent that loads Agent Skills and can run shell
commands.

**Status: early.** Two starting points work for Python servers: official API documentation,
and unofficial sources (community docs, open-source clients, a server you built by hand),
including services you log in to with a session. Reconstructing an API from browser
traffic and a TypeScript template are planned.

**You are responsible for how you use a service.** MCPMill reads a service's terms, tells
you whether they forbid, allow or do not mention this kind of access, and quotes the
passages. That is a reading of the text, not legal advice, and no guarantee that the use
is permitted. When the terms are silent or unclear, MCPMill tells you so and carries on;
it stops and waits for you only when they forbid the use. That it carries on is not an
approval. You are the account holder: using a service this way is your decision, and the
consequences, such as a blocked account, are yours.

## Why another MCP generator

Generators that turn an OpenAPI file into one tool per endpoint are fast and produce
servers that are hard for a model to use and silently wrong when the spec is. MCPMill
takes a different route:

- **Own documentation as the single source of truth.** `api/operations.yaml` records every
  operation with its evidence: verified by a live call, seen in traffic, merely documented,
  or inferred. Vendor docs are an input, not the truth.
- **The documentation is the allowlist.** The server loads that file at start. A call that
  is not documented cannot be made; a write that you have not enabled cannot be sent.
- **Read-only by default.** Only read operations are ever called automatically. Write
  tools exist but stay invisible until you enable each operation.
- **A few task-level tools** instead of an endpoint mirror.
- **Maintenance is part of the design.** A live verifier compares the API with the
  documentation; an audit fixes documentation drift itself and queues code changes for you.

## What you do, and what it does

Your part is six decisions: go ahead or not when a service's terms forbid this use,
provide credentials, enable write operations, approve write tests, approve code changes
from an audit, and push or publish. Everything else is the agent's job.

How much a server has to prove depends on who can get at it. A project is `local` (only
on your machine), `private` (a repository with restricted access) or `public`, and the
requirements rise in that order: a public server needs a clean git history, a license,
CI, a README that matches its tools and more, before the first push. `check_tier.py`
checks this for any server project, including ones you built without MCPMill.

Some things are never built, whatever you ask: payments, legally binding submissions,
account deletion, credential changes, granting access or sending messages to third
parties, locks and alarms, bulk deletion.

## Safety model

- The agent never sees credential values. They live in `~/.config/mcpmill/<service>/.env`.
- No personal values in a generated repository: field names, types and invented examples.
- Sensitive response fields are masked and cannot be written back.
- Requests run one at a time with a minimum gap; a rate limit, auth failure or bot
  challenge aborts the run.
- No bypassing of bot protection, CAPTCHAs, rate limits, paywalls or DRM.

Details: [`skills/mcpmill/references/guardrails.md`](skills/mcpmill/references/guardrails.md).

## Install

MCPMill needs [uv](https://docs.astral.sh/uv/), Python 3.11+ and git on the machine your
agent runs on, and an agent that can run shell commands and read web pages.

**With an installer.** Both ask which agents to install for:

```bash
gh skill install holger1411/mcpmill mcpmill --scope user   # GitHub CLI (gh skill is in preview)
npx skills add holger1411/mcpmill -g                       # the skills CLI
```

**As a Claude Code plugin** (one step in Claude Code 2.1.275 or later):

```
/plugin install mcpmill --marketplace holger1411/mcpmill
```

In older versions, run `/plugin marketplace add holger1411/mcpmill` and then
`/plugin install mcpmill@mcpmill`.

**By hand.** Clone the repository and link the skill folder into the folder your agent
reads:

```bash
git clone https://github.com/holger1411/mcpmill.git
mkdir -p ~/.agents/skills
ln -s "$PWD/mcpmill/skills/mcpmill" ~/.agents/skills/mcpmill
```

| Agent | User-level skill folder |
|---|---|
| Codex, GitHub Copilot, Gemini CLI, Cursor, OpenCode | `~/.agents/skills/` |
| Claude Code | `~/.claude/skills/` |

These are the folders the agents' own documentation named in December 2026. Many other
agents load Agent Skills too; look up the folder in your agent's documentation.

### Starting it

Most agents pick the skill on their own when you ask for an MCP server. You can always
name it: `/mcpmill` in Claude Code (`/mcpmill:mcpmill` when installed as a plugin),
`$mcpmill` in Codex, the `/` menu in Cursor. Codex CLI lists skills by name only unless
you change that, so naming it there is the reliable way.

### Tested with

| Agent | State |
|---|---|
| Claude Code | Developed and used with it |
| GitHub Copilot CLI | Checked in a dry run: finds the skill unprompted and resolves the script paths |
| Others | Not tested yet. Reports are welcome |

## Use

Ask your agent in your own words, for example:

```
Build an MCP server for the Acme Cloud API. The OpenAPI spec is at <url>.
I have a login for Acme Home but there is no official API. There is an open-source client at <url>.
Audit my acme MCP server.
Audit all my MCP servers.
Check my existing MCP servers: which of them could I publish?
```

The first time, the agent asks where your fleet folder should live: one folder with a
list of all your servers and the decisions that are waiting for you. The servers
themselves can live anywhere, each in its own repository.

## Layout

```
skills/mcpmill/
  SKILL.md              entry point: rules, gates, the three modes (new, audit, review)
  references/           one file per phase, loaded when needed
  scripts/              deterministic helpers (validate, verify, check, scan)
  assets/schemas/       JSON Schemas for operations.yaml and mill.yaml
  assets/templates/     project templates per stack
  agents/openai.yaml    optional display metadata for Codex
tests/smoke.sh          end-to-end check without any service
```

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md). Report vulnerabilities privately as described in
[SECURITY.md](SECURITY.md).

## License

MIT. See [LICENSE](LICENSE). MCPMill is not affiliated with any service you use it on.
