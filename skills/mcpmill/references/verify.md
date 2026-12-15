# The live verifier

`uv run <skill>/scripts/verify_live.py <project>` calls every read operation once and compares
status and response structure with `api/operations.yaml`. It is the only thing that can
make a read operation `verified`, and it is how an audit notices that an API changed.

## How it works

It starts the project's probe (`mill.yaml: probe.command`) and sends it one request per
line. The probe goes through the same guard, throttle and credentials as the server, and
refuses anything that is not a read. It returns the *shape* of the response: field names
and types, no values. Ids needed for dependent calls are passed along inside the verifier
and never printed. Results go to `api/verification.json`; do not edit that file.

Run it on every build and every audit. It never runs in CI: CI has no credentials, and
should not.

## Results and what to do

| Result | Meaning | Action |
|---|---|---|
| `ok` | Status and structure match | Run with `--promote`, which sets `evidence.level: verified` for these operations |
| `drift_additive` | Undocumented fields appeared | Add them to the schema. Mask them (`sensitive`) unless they are clearly harmless, and list them for the user |
| `drift_breaking` | Wrong status, changed type, or a required field is missing | The documentation is wrong, or the API changed. Find out which, correct the YAML, check every tool that uses the operation |
| `failed` | The call itself failed | Read the finding. `guard`: the YAML is inconsistent. `api` with a 404: wrong path or parameter |
| `skipped_empty_parent` | The list that should provide an id is empty | Leave unverified; note it under open questions |
| `skipped_parent_not_checked` | The parent was skipped or failed | Fix the parent first |
| `skipped_no_params` | A path placeholder has no `probe.path` source | Add one |
| `skipped_setup_failed` | The `probe.setup` call failed this time | Look at the setup operation's own result first |
| `skipped_unreviewed_side_effect` | Classified `read` but looks like an action | Review it; see the classification rules |
| `skipped_js_bundle_only` | Known only from shipped JavaScript | Stays uncalled until observed |
| `skipped_manual` | `probe.auto: false` | Nothing |
| `skipped_graphql_not_a_query` | Classified `read`, but its GraphQL document is not exactly one query | Fix the document or reclassify the operation; `validate.py` names the reason |
| `not_run`, `not_run_request_cap` | The run was aborted, or the request cap was reached | See below |

Exit code 1 means drift or failures; 3 means the run was aborted.

Findings are printed under each operation. A `new_field` finding states the observed type
(`undocumented, observed type string`), so you can document the field without guessing; an
array or object needs one more run to see inside it once it is in the schema. A `not_seen`
finding means a documented, optional field was absent from this response. It does not
count as drift, but look at it: a field the vendor's documentation promises and the API
never sends is a discrepancy worth a line in `docs/api.md`, and no tool should rely on it.

## When the run aborts

On a rate limit, an authentication failure or a bot challenge the verifier stops at once
and prints `ABORTED`. This protects the account, so do not loop on it:

- **Rate limit**: note the limit in `limits`, raise `min_interval_seconds`, and wait
  before the next run. For large APIs verify in parts with `--only`.
- **Authentication**: check that the variables exist (names only). If they do, the key is
  wrong or expired: that is the user's to fix (gate 2).
- **Bot challenge**: stop. Report it to the user; do not try to get past it.

## Limits of the comparison

The verifier checks structure, not meaning. It cannot tell you that a field changed from
watts to kilowatts, or that a list is now paged. Read the vendor's changelog during audits
and write down unit and paging behaviour in `docs/api.md`.

Schemas inferred from one account overfit: a field that happened to be present looks
required, an enum looks complete. Keep schemas as loose as the evidence, and record what
you do not know as an open question rather than as a constraint.
