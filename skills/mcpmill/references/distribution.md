# Distribution tiers

How much has to hold for a server depends on who can get at it. A script that only its
author runs on their own machine does not need a license file or CI; a public repository
that strangers install with their own credentials needs both, and more. Every project
therefore has one of three tiers, recorded in `mill.yaml: distribution` and in the fleet's
`registry.yaml`.

| Tier | Means | Typical case |
|---|---|---|
| `local` | Lives only on the user's machine. No remote repository, no package, no endpoint others can reach | A server for the user's own account, built last week |
| `private` | Has left the machine, but access is restricted | A private repository on a code host, shared with nobody or with named people |
| `public` | Anyone can get the code or reach the server | A public repository, a published package, a hosted endpoint without the user's own login in front |

Rules for assigning a tier:

- **What is true decides, not what was intended.** A project with a public repository is
  `public`, even if it was meant as a personal experiment.
- **The highest exposure wins.** A private repository whose server is deployed where anyone
  can call it is `public`.
- A new project starts as `local`. **Raising the tier is the user's decision** (gate 6);
  never push, publish or deploy on your own.
- **Meet the higher tier before the first push**, not after. A commit that has been pushed
  can be copied by anyone who had access; history cannot be taken back reliably.
- Several copies of one project (a second checkout that a different client runs) are one
  project with one tier; record every path and say when the copies differ.

## What every tier requires

These do not depend on the tier, because they protect the account, not the audience:

- credentials outside the code, readable only by the user, never committed;
- only read operations called without explicit permission; write operations off until
  the user enables each one; blocked categories never built;
- the terms review and the responsibility notice (`references/guardrails.md`);
- no personal values in files a commit could contain.

## What rises with the tier

`required` blocks "done" and blocks the push. `recommended` is reported, not enforced.

| Requirement | `local` | `private` | `public` |
|---|---|---|---|
| Credential files unreadable for other users of the machine and ignored by git | required | required | required |
| Files free of secrets and personal values (`scan_secrets.py`) | recommended | required | required |
| Git history free of secrets, credential files and personal values | – | required | required |
| Lock file committed | recommended | required | required |
| New dependency releases wait a few days before they are adopted | – | recommended | required |
| README: what the server does and how to set it up | recommended | required | required |
| README: unofficial, not affiliated with the vendor | – | required | required |
| README: the terms finding and that the use is the user's own responsibility | – | recommended | required |
| README lists exactly the tools the server has, with what is off by default | – | recommended | required |
| Tests for the guard and for the shaping of results | optional | recommended | required |
| CI runs tests and linter; the secret scan runs locally before every push | – | – | required |
| License file; licenses of dependencies and of the sources learned from are compatible with it | – | – | required |
| Newest SDK release, both protocol revisions answered (`check_standards.py`, `check_server.py`) | recommended | within the current major version | required, re-checked in every audit |
| Tool quality: annotations, failures flagged as errors, results capped in size | recommended | recommended | required |
| Request throttle; write calls are never retried automatically | required for writes | required | required |
| Name, author and description do not suggest the vendor is behind it; no vendor logos | – | – | required |
| Vendor texts (help texts, documentation) are not copied into the repository | – | required | required |
| The user knows who has access to the repository | – | required | – |
| Commit author addresses are ones the user wants to show publicly | – | – | required |
| What the user's client runs is what is published (no long-lived uncommitted work) | – | recommended | required |
| The untested state of write operations is visible to whoever installs it (`docs/endpoints.md`) | – | recommended | required |

The reason `public` asks for so much more: other people will run the server with their own
accounts. A write call that retries, a README that describes tools which no longer exist,
or a dependency under a license that conflicts with the project's are their problem then,
and each installation adds load on the vendor's API.

## Checking a tier

```bash
uv run <skill>/scripts/check_tier.py <folder> [--tier local|private|public] [--ask-host]
```

The script checks what files and git metadata can show: credential files and their modes,
the secret scan over files and (from `private`) over the whole history, lock file, README
wording, tests, license, CI, commit author addresses, and whether the declared tier fits
the repository. `--ask-host` asks GitHub through `gh` whether the repository is public; a
project declared `private` whose repository is public fails. It works on any server
project, also on one MCPMill did not create and on a folder inside a larger repository.

It prints `ok`, `FAIL` or `look` per check and never a value. `look` means a person has to
decide: commit author addresses, possible personal values in old commits, work that is
not pushed. For a finding in the history that turns out to be a false alarm (an invented
password in an old test), add a line `<path>: <kind>` to `.mcpmill-reviewed` in the
project after looking at it; a finding in a current file is exempted in that line with
`mcpmill: allow` as before. Do not exempt what you have not looked at, and never reword
real data to get past the scanner.

The rows of the table the script cannot check (licenses of dependencies, vendor naming,
README against the tool list, retries, copied vendor texts) you check yourself and report
one by one.

## Raising a tier (gate 6)

1. The user says which tier they want. Put the question in the queue if they have not.
2. Run `check_tier.py <project> --tier <target>` and work through the table for that tier.
3. Fix every `FAIL`. A secret or personal value in the history is fixed before the first
   push by rewriting the local history, which is safe while nothing has been pushed. If
   it was already pushed, tell the user plainly: the value counts as known; rotate the
   secret; rewriting a published history is their decision and does not undo copies.
4. Show the user every `look` item and the unchecked rows, and wait for their go-ahead.
5. The user pushes, or tells you to. Then set `distribution` in `mill.yaml` and in the
   registry.

Lowering a tier (making a repository private again, deleting a remote) does not undo what
was public; say so, and keep treating secrets that were exposed as exposed.

## Existing servers

A server the user built by hand or with another tool can be listed in the registry with
its tier and checked with `check_tier.py`, without rebuilding it. Use the table above as
the checklist for a read-only review: change nothing in such a project, do not start it
with the user's credentials, and report per project what its tier requires and what is
missing, the most exposed projects first.
