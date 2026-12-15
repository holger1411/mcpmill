# Audit

An audit answers three questions about an existing project: does the live API still match
the project's documentation, do the vendor's sources say something new, and is the server
still built to current standards? Then it repairs what it safely can.

The server the user runs starts from the project folder. So an audit never changes files
there directly and never switches its branch: unreviewed code would run with the user's
credentials the next time their client starts the server.

## Procedure

1. **Work in a separate copy.**

   ```bash
   cd <project> && git worktree add -q ../<service>-mcp-audit -b audit/$(date +%F)
   ```

   Run every following step against the worktree path.

2. **Standards**: `references/standards.md`. Compare with `mill.yaml: standards`.

   **Terms**: repeat the review from `references/guardrails.md`. If the documents or the
   finding changed since `terms.reviewed_at`, update the record and give the user a new
   responsibility notice with the changed passages. If the finding is now
   `explicitly_prohibited`, stop before the live check and wait for their decision.

3. **Sources**: re-read each entry in `mill.yaml: sources`. For a spec file, diff the new
   version against the stored copy. Look at the vendor's changelog. Note new, changed and
   removed operations that matter for this project's scope.

4. **Live check**: `uv run <skill>/scripts/verify_live.py <worktree>`. See `references/verify.md`
   for the results. If the run aborts, stop the audit for this service and report.

5. **Classify every finding** and act according to the table below.

6. **Run the final checks** from `references/build.md` in the worktree, including
   `check_tier.py --ask-host`. If the project is more exposed than `mill.yaml` says (a
   remote was added, a repository was made public), report that first: the higher tier's
   requirements apply from now on (`references/distribution.md`).

7. **Apply or queue.**
   - If the audit changed only documentation and schemas and all checks pass, commit in
     the worktree and fast-forward the project's branch to it. Then remove the worktree.
   - If it changed code, commit in the worktree, leave it in place and add an item to
     `<fleet>/queue.md` (gate 5) with the diff summary. The user approves; then merge.
   - Never push.

8. **Record** `last_audit` in `mill.yaml` and add a line to the investigation log in
   `docs/api.md`.

## What an audit may change on its own

| Finding | Action |
|---|---|
| New response field on a read operation | Add it to the schema and to `sensitive`; list it for the user to unmask. Documentation only: apply |
| Field type changed, field removed, status changed on a read | Correct the YAML. If a tool depends on it, fix the tool and its tests: code change, queue for approval |
| A read operation was removed or moved | Document it; adapt or remove the tool. Queue |
| New read operation in the vendor's docs, within the project's scope | Document it as `documented`, verify it. A new tool is a code change: queue |
| Anything about a write or destructive operation | Document the finding. Change no code and enable nothing. Queue |
| Authentication changed or fails | Stop. Queue for the user (gate 2) |
| New SDK release or spec revision | Update in the worktree, run all checks. Dependency update is a code change: queue |
| Terms of service changed | Quote the changed passages in a new responsibility notice. Queue (gate 1) only if the use is now explicitly prohibited |

## Report

One report per run, even for `audit --all`. Per service: what was checked, what drifted,
what was applied, what is waiting in the queue and at which gate, and what could not be
checked and why. Lead with the services that need the user.
