# From official documentation to a verified `operations.yaml`

Official documentation is the best starting point and still not the truth. Specs lag
behind the service, examples are copied from older versions, and fields are marked
required that are not. So the documentation tells you what to look for, and the live API
decides what goes into the project's own documentation.

## 1. Collect the sources

Find what the vendor publishes: an OpenAPI or Swagger file, a Postman collection, a
developer portal, a changelog, an authentication guide, the stated rate limits. Prefer
machine-readable specs. Save a copy of a spec file in the project under `apidocs/` if its
license allows redistribution; otherwise record only the URL.

Record each source in `mill.yaml` under `sources` with `kind: official_docs`, the URL or
file as `ref`, and `retrieved_at`. Note the API version the documentation describes.

## 2. Choose the scope

Do not document four hundred endpoints because the spec has them. Start from what the
user wants to do, and document:

- every read operation that serves that goal, plus the list operations needed to find ids;
- the write operations the user is likely to want, so they can be enabled later;
- operations in a blocked category that exist in the API, each marked `blocked`, so the
  documentation is honest about what the API can do.

Tell the user what you left out and that it can be added later.

## 3. Draft `api/operations.yaml`

Format: `references/operations-spec.md`. For this starting point:

- `evidence.level` is `documented`, `source` is `official_docs`, `ref` points into the
  spec (`openapi.json#/paths/~1devices/get`) or at the documentation page.
- Classify each operation by what it does, not by its HTTP method.
- Translate response schemas into the supported subset and inline `$ref`s. Be
  conservative with `required`; documentation overstates it.
- Rate limits: the template's one request per second is the default and stays unless
  there is a reason to change it. A documented limit that is **stricter** must be adopted
  (raise `limits.min_interval_seconds`). A documented limit that is more generous does not
  mean you should use it; go faster only if the user's use case needs it, and never faster
  than documented. With a stated quota (for example 300 requests per day), write it into
  `limits.notes` and later into the server's instructions, so the model does not burn it.
- Describe the auth pattern. If tokens are obtained through an exchange (OAuth client
  credentials, username and password for a token), use `pattern: custom`, add the token
  endpoint as an operation, and describe the flow in `docs/api.md`.
- Fill `probe` for every read operation with path parameters.

Run `uv run <skill>/scripts/validate.py <project> --stage draft` and fix what it reports. An
error about a `read` that looks like an action means: look at that operation again.

## 4. Credentials

Now you need gate 2. Tell the user exactly which variables to put in
`~/.config/mcpmill/<service>/.env`, and where in the vendor's portal the key or token is
created if the documentation says. For OAuth flows that need a developer application,
list what the user has to register (redirect URL, scopes: ask for read scopes only at
first). Continue with everything else while you wait.

## 5. Verify and reconcile

Run `uv run <skill>/scripts/verify_live.py <project>` and read `references/verify.md`. For every
difference between the documentation and the live API, the live API wins:

- Correct `api/operations.yaml`.
- Record the discrepancy in `docs/api.md` under "Conventions and quirks" (for example:
  "the spec marks `model` as required; the API omits it for older devices").
- Never "fix" a mismatch by loosening the schema until the check passes. A changed type
  or a missing field means the documentation was wrong about something a tool may rely on.

When read operations come back `ok`, run the verifier with `--promote`; it sets their
`evidence.level` to `verified`. Operations
that were skipped keep their level, with the reason noted in `docs/api.md` under open
questions.

## 6. Write `docs/api.md`

Fill the sections of the template: overview with the examined API version and date,
authentication as it actually behaves, conventions and quirks (paging, formats, error
shape, limits), write operations and where their request shapes come from, open questions,
and the investigation log. Each statement that is not obvious from the YAML carries its
evidence level in brackets, for example "(documented)" or "(verified 2026-12-05)".

Then continue with `references/build.md`.
