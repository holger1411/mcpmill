# `api/operations.yaml`

The project's own documentation of the API, in a form a machine can check and the server
can enforce. `validate.py` checks it, `verify_live.py` tests it, the server loads it as its
allowlist, and `docs/endpoints.md` is generated from it. Narrative that does not fit here
(login flow, quirks, the investigation log) goes in `docs/api.md`.

## Contents

- [Top level](#top-level)
- [Operations](#operations)
- [Kind: read, write, destructive, unknown](#kind)
- [Evidence](#evidence)
- [Request and response](#request-and-response)
- [Probe: how the verifier gets its parameters](#probe)
- [Sensitive fields](#sensitive-fields)
- [Tools](#tools)
- [Complete example](#complete-example)

## Top level

```yaml
mcpmill: 1
service: acme                      # slug, same as in mill.yaml
base_url: https://api.acme.example/v2
auth: {...}                        # see below
limits:                            # enforced by the generated client
  min_interval_seconds: 1.0        # gap between requests; raise it if the docs state a limit
  max_response_bytes: 2000000
  timeout_seconds: 30
operations: {...}
tools: {...}
```

`auth.pattern` is one of:

| Pattern | Use | Extra block |
|---|---|---|
| `api_key` | Static key in a header or query parameter | `api_key: {in: header, name: X-Api-Key, env: ACME_API_KEY}` |
| `bearer_token` | Static, long-lived token | `bearer_token: {env: ACME_TOKEN}` |
| `session` | Login with a form, session cookie, optional CSRF token | `session: {env: [ACME_EMAIL, ACME_PASSWORD], login_hosts: [login.acme.example]}`; implement `auth.login()` in the project |
| `custom` | Anything with a token exchange or refresh | implement `auth.custom()` in the project, list the variables under `env:` |
| `none` | Public API | |

`env` values are variable **names**. Values live in `~/.config/mcpmill/<service>/.env`.

With `session`, the client logs in when it has no session, keeps the cookies in
`~/.config/mcpmill/<service>/session.json`, and logs in again once when the API answers
401, 403 or a redirect. It repeats the call afterwards only if it is a read. Every
request, including each step of the login and every redirect, must go to the host of
`base_url` or to one of `login_hosts`; anything else is refused. List the login hosts you
have actually seen, not a whole domain.

## Operations

One entry per API call the project knows about, including calls it will never make. Ids
are lowercase with underscores (`list_devices`, `get_device`, `rename_device`).

```yaml
operations:
  get_device:
    summary: One device with its current settings
    kind: read
    request:
      method: GET
      path: /devices/{device_id}
    response:
      status: 200
      schema: {...}
    evidence:
      level: documented
      source: official_docs
      ref: "openapi.json#/paths/~1devices~1{id}/get"
      date: "2026-12-05"
    sensitive: [owner_email]
    probe:
      path:
        device_id: {from: list_devices, pointer: /0/id}
    notes: Returns 404, not 403, for devices of other accounts.
```

Document blocked and write operations too. Knowing that `DELETE /account` exists, and
that it is blocked, is part of an honest description of the API. A blocked operation keeps
its real `kind` and adds the category (the list is in `references/guardrails.md`):

```yaml
  delete_account:
    summary: Delete the account and all its devices
    kind: destructive
    blocked: account_deletion
    request: {method: DELETE, path: /account}
    response: {status: 204}
    evidence: {level: documented, source: official_docs, date: "2026-12-05"}
```

No tool may list a blocked operation, and the guard refuses it whatever the permissions say.

## Kind

| Kind | Meaning | Called automatically? |
|---|---|---|
| `read` | Returns data and changes nothing | yes, by the verifier |
| `write` | Creates or changes something, reversibly | never; only when enabled by the user |
| `destructive` | Deletes, or changes something that cannot be undone | never; only when enabled by the user |
| `unknown` | Not yet clear | never; treated as a write |

Classifying a call as `read` is a promise that calling it is harmless. Rules:

- A `GET` is a read only if nothing suggests a side effect. Paths that sound like actions
  (`logout`, `export`, `send`, `trigger`, `mark`, `token`, `confirm` and similar) are
  flagged by `validate.py`; look at what the call does. If it does something (starts an
  export, sends an e-mail, ends the session), its kind is `write` or `destructive` no
  matter what the HTTP method is. If it really only returns data, keep `read` and set
  `side_effect_reviewed: true`.
- A `POST` is a read only when it demonstrably just queries (a search endpoint, a GraphQL
  `query`) and the documentation says so. It also needs `side_effect_reviewed: true`.
- A GraphQL `mutation` is never a read.
- When in doubt, `unknown`. An operation that stays unverified costs nothing; a wrong
  `read` gets called against the user's account.

## Evidence

Every operation states how the project knows about it.

| `level` | Meaning |
|---|---|
| `verified` | Called by this project; status and structure checked. For reads only `verify_live.py` establishes this (it writes `api/verification.json`, and `validate.py` rejects a `verified` read without a record). For writes: after a user-approved test, logged in `docs/api.md`. |
| `observed` | Seen in the real application's traffic, not called by this project |
| `documented` | Stated in documentation or source code, not executed |
| `inferred` | Deduced from patterns or other responses |
| `reported` | A person said so |
| `unknown` | Open |

`source` says where it came from: `official_docs`, `unofficial_docs`, `library`,
`traffic`, `js_bundle`, `human`. `ref` points at the exact place; `date` is when you
established it.

What may be built on what:

- A tool may use a **read** operation only once it is `verified`.
- Code for a **write** operation needs at least `observed` or `documented`. A write that
  is only `inferred` stays in the documentation without code: a guessed request body sent
  to a real account is how devices and records get damaged.
- An operation known only from a `js_bundle` is never called until it has been observed.

## Request and response

```yaml
request:
  method: GET | POST | PUT | PATCH | DELETE
  path: /devices/{device_id}/readings      # {name} placeholders
  query:
    limit: {type: integer, required: false, description: Page size, max 100}
  headers: {Accept-Version: "2"}          # static, non-secret headers only
  body:                                    # present for calls that send one
    content_type: application/json         # or application/x-www-form-urlencoded
    schema: {type: object, properties: {name: {type: string}}}
  graphql:                                 # for GraphQL calls
    operation_type: query
    document: "query Devices { devices { id name } }"
response:
  status: 200
  format: json                             # or text, for HTML and plain-text answers
  schema: {...}
```

With `format: text` the tool receives the body as a string. Nothing can be masked in it,
so a tool that returns such an answer has to pick out what it needs itself.

The generated client sends only what is documented: unknown query parameters are refused,
path values are percent-encoded, and a GraphQL call always sends the document stored here
with the caller's variables. That is why one GraphQL endpoint needs one operation per
query or mutation.

A GraphQL `document` holds exactly one operation, a query or a mutation, plus the fragments
it uses. The validator and the generated server parse the document and go by what it is,
not by `operation_type`: a document with two operations, a subscription, or a mutation
under an operation classified `read` is refused before anything is sent.

**Response schemas** use a small JSON Schema subset the verifier understands: `type`
(a name or a list of names), `properties`, `required`, `items`, `additionalProperties`.
Inline everything; `$ref`, `oneOf`, `anyOf` and `allOf` are reported as unchecked.

Write schemas that survive real data:

- List a field under `required` only if the API's documentation guarantees it or every
  response has it. A field that is absent when empty is not required.
- Give nullable fields `type: [string, "null"]`.
- For objects whose keys are data (a map from id to value), use
  `additionalProperties: {…}` and no `properties`.
- Use invented values in any `description` or example.

## Probe

The verifier calls each read operation once and needs values for path placeholders. They
must come from the live account, never from the file, so that no real id is committed:

```yaml
probe:
  path:
    device_id: {from: list_devices, pointer: /0/id}   # RFC 6901 pointer into the parent's response
  query:
    limit: {value: 1}                                  # fixed, harmless values are fine
  setup: open_device                                   # a read that must run directly before this one
  auto: false                                          # opt this operation out of automatic probing
```

`setup` is for APIs that keep state in the session: a call that only works after another
read has "opened" something. The verifier runs the setup operation again whenever a
different call came in between. Group operations with the same setup together in the
file; that saves requests. A setup operation cannot have a setup of its own.

Use `auto: false` for a read that has a side effect the user would notice, and for reads
the verifier cannot call (it sends no request bodies). Such an operation stays unverified,
so no tool can use it; say in `notes` what would have to be decided or built.

If the parent list is empty the verifier records `skipped_empty_parent`. That is an honest
result, not an error: the operation simply stays unverified until the account has data.

## Sensitive fields

`sensitive: [iban, tax_id, owner_email]` names response fields whose values are replaced
by `[masked]` in tool results, wherever they occur in the response. The client refuses any
request that contains `[masked]`, so a masked value can never be written back over the
real one. A tool that changes a record must therefore send only the fields it changes, or
have the client re-read the record; never round-trip a response through the model.

## Tools

```yaml
tools:
  list_devices: {operations: [list_devices]}
  get_device_status: {operations: [get_device, list_readings]}
  rename_device: {operations: [get_device, rename_device]}
```

The mapping is enforced: a tool can call only the operations listed for it, and it is
offered to the client only when all of them may be called. So `rename_device` does not
exist for the model until the user enables the `rename_device` operation.

A write tool may read first (look something up, then change it). What must not exist is
one tool that reads or writes depending on an argument (`action: list | delete`); both
directories reject that, because a client can no longer tell from the annotations whether
the tool is safe.

## Complete example

See the `api/operations.yaml` of any generated project, and
`assets/templates/python/api/operations.yaml` for the starting point.
