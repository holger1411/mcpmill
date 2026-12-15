# Building the server

By now `api/operations.yaml` validates at stage `draft` and the read operations you want
to use are `verified`. The server is the thin part: a handful of tools over a client that
already enforces the documentation.

## What the template gives you

```
<service>-mcp/
  mill.yaml               factory metadata (sources, terms, standards, commands)
  api/operations.yaml     the documentation; loaded by the server as its allowlist
  api/verification.json   written by verify_live.py
  docs/api.md             narrative notes;  docs/endpoints.md is generated
  src/<pkg>/spec.py       the guard: may this operation be called, by this tool?
  src/<pkg>/client.py     the only network path: build, throttle, size limit, masking
  src/<pkg>/auth.py       credentials to headers; implement custom() or login() per service
  src/<pkg>/session.py    session login: narrow HTTP for login(), cookie store outside the repo
  src/<pkg>/config.py     reads ~/.config/mcpmill/<service>/ (.env, permissions.yaml)
  src/<pkg>/probe.py      read-only probe used by the verifier
  src/<pkg>/server.py     the MCP server; you add the tools here
  tests/test_guard.py     proves forbidden calls never reach the network; keep it
```

Leave `spec.py`, `client.py`, `session.py`, `probe.py`, `tests/test_guard.py` and
`tests/test_session.py` as they are unless the
API truly needs something they cannot do. They are the same in every project so that a
fix to the guard can be rolled out across the fleet, and so that a reviewer who knows one
project knows them all. If you must change them, say so in your report.

Do not add a second way to reach the network (no direct `httpx`, `requests` or `urllib`
calls in tools). Everything goes through `api.call("<operation id>", ...)`.

## Designing the tools

Do not mirror the endpoints. A model works better with a few tools shaped like the user's
tasks than with fifty thin wrappers, and each extra tool costs context in every
conversation. Ask what the user will want to do, then design the smallest set that covers
it:

- Combine calls that are always used together (a device and its latest readings).
- Return what is needed to answer a question, not the raw response. Drop internal ids and
  noise, keep ids the model needs for a follow-up call, convert units if the API's are odd.
- Page and limit by default; say in the description how to get more.
- Name tools as verbs on things (`list_devices`, `get_device_status`, `set_target_temp`).
  Names are at most 64 characters; `validate.py` and `check_server.py` enforce it.
- Keep reads and writes in separate tools. A write tool may read first.
- For a write on a record with sensitive fields, send only the changed fields.
- Design only on **verified** read operations. An operation the verifier skipped (an
  empty list gave it no id, for example) cannot be used by a tool yet; `validate.py`
  rejects that at stage `build`. Build the tool without it and note the gap for the user.

Add each tool to the `tools` section of `api/operations.yaml` with the operations it uses.
That mapping is enforced at runtime.

**APIs that keep state on the server.** If calls depend on an earlier one ("open the
record, then read its parts"), each tool makes the opening call itself, every time; never
rely on what an earlier tool call left behind, because another tool or a new login may
have changed it. The template runs tools one at a time for this reason.

**A login you implement** (`auth.login()` for `auth.pattern: session`) needs an offline
test with a fake of the login pages: credentials go only to the login host, a refused
password and a demand for a second factor end in a clear error, and no message contains a
credential.

## Writing a tool

```python
@tool("get_device_status", title="Get device status", annotations=READ)
def get_device_status(device_id: str) -> dict[str, Any]:
    """Current settings and the latest readings of one device.

    Get device ids from list_devices. Readings are hourly; values are in kWh.
    """
    device = api.call("get_device", path={"device_id": device_id})
    readings = api.call("list_readings", path={"device_id": device_id})
    return {"device": device, "readings": readings["items"][-24:]}
```

- **Annotations**: use `READ`, `WRITE` or `DESTRUCTIVE` from the template. They set every
  hint explicitly, which both the Anthropic and OpenAI directories require.
  `check_server.py` verifies that the hints match the kinds of the operations used.
- **Description** (the docstring): what it returns, when to use it, where its arguments
  come from, units and limits. Write it for a model that has never seen this API.
- **Errors**: let `GuardError`, `ApiError` and `AuthError` propagate; the decorator turns
  them into error results with a specific message. Do not catch broad exceptions and do
  not put response contents into error messages.
- **Server instructions** (`INSTRUCTIONS`): where to start, which tool answers what, what
  the server cannot do, quotas, and that results may contain personal data. English by
  default; if `mill.yaml` sets `instructions_locale`, write this one text in that language.

## Write operations

Build write tools for operations whose request shape is `documented`, `observed` or
`verified`, and leave them switched off: a tool is only offered once the user lists all
its write operations in `~/.config/mcpmill/<service>/permissions.yaml` (gate 3):

```yaml
enabled_operations:
  - rename_device
```

Edit that file only when the user asks for a named operation in their own message. Tell
them the evidence level when they ask: enabling a write that has never been tested means
the first real call is the test.

A write tool reads first when that makes the change safer, and sends only what changes:

```python
@tool("rename_device", title="Rename device", annotations=WRITE)
def rename_device(device_id: str, new_name: str) -> dict[str, Any]:
    """Give a device a new name. Get device ids from list_devices."""
    before = api.call("get_device", path={"device_id": device_id})   # fails clearly if the id is wrong
    api.call("rename_device", path={"device_id": device_id}, body={"name": new_name})
    return {"device_id": device_id, "old_name": before["name"], "new_name": new_name}
```

In `api/operations.yaml` this tool lists both operations: `{operations: [get_device, rename_device]}`.

**Testing a write** (gate 4) happens only when the user approves it, and then like this:

1. Use a test object created for the purpose, with invented data. Never a real record.
2. If the test needs a cleanup call (delete the test object), get approval for that
   operation in the same step, so nothing is left behind.
3. Call, read back, compare, clean up.
4. Log the run in the investigation log of `docs/api.md` with the date and what it changed.
   Then set the operation's `evidence.level` to `verified`.

If no test object can be created (a physical device, a single account-wide setting), the
operation stays untested. Say so; do not test on the real thing.

## Tests

Keep `tests/test_guard.py`. Every tool that does more than pass a response through needs
an offline test of that logic: trimming, shaping, unit conversion, paging, combining two
calls. This is required, not optional; it is what lets an audit change a tool later
without anyone re-reading it. Build fixtures from the documented schemas with invented
values, and use `httpx.MockTransport` as the guard tests do. Do not write tests that only
restate the YAML or mock the function under test; a tool that returns the response
unchanged needs no test of its own.

## Final checks

All of these must pass; show the user the outcome, not just "done".

```bash
uv run <skill>/scripts/validate.py <project> --render      # stage build + docs/endpoints.md
cd <project> && uv run pytest -q && uv run ruff check
uv run <skill>/scripts/check_server.py <project>            # both protocol revisions + tool lint
uv run <skill>/scripts/scan_secrets.py <project>
```

If `scan_secrets.py` flags something that is not a secret, look at the line, and only then
exempt it with a trailing comment `# mcpmill: allow`. Do not reword real data to get past
the scanner.

Then try the server as a client would. A server that starts but returns nonsense is not
finished, and the account's data is not yours to read. `try_tools.py` solves both: it calls
tools over MCP and prints key names, types and list lengths, no values.

```bash
uv run <skill>/scripts/try_tools.py <project> --call 'list_devices {}' \
    --call 'get_device_status {"device_id": {"from": 0, "pointer": "/devices/0/id"}}'
```

Call every read tool once and read the structure critically: an empty list where data
should be, a result with one key, a list with hundreds of entries (page it or split it
into overview and detail), a field that is always null. Fix what you find and add a test
that pins the real behaviour. Do not call write tools this way.

The server finds credentials and permissions in `~/.config/mcpmill/<service>/`. If this
run used a different config home (`MCPMILL_HOME`), the client that starts the server must
set the same variable, or the server will report missing credentials. Include it in the
registration command or config entry you give the user. Give it for the client the user
actually uses; the project README has the forms for the common ones. For Claude Code, for
example:
`claude mcp add <service> --env MCPMILL_HOME=<path> -- uv run --directory <project> <service>-mcp`.

Complete the project README (what the tools do, what is off, what is blocked, and the
terms finding in one sentence next to the responsibility paragraph), record
`standards` in `mill.yaml`, and commit locally:

```bash
cd <project> && git init -q 2>/dev/null; git add -A && git commit -q -m "Initial <service> MCP server"
```

Then run `uv run <skill>/scripts/check_tier.py <project>`; a new project is `local`.

Never push and never publish a package; that is gate 6. Before the user does, the project
has to meet the tier it is moving to: `references/distribution.md`.
