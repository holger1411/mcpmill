#!/usr/bin/env bash
# End-to-end check of the skill's scripts and the Python template, without any service:
# create a project in a temporary folder and run every check that needs no credentials.
# Run from anywhere: tests/smoke.sh
set -euo pipefail

skill="$(cd "$(dirname "$0")/../skills/mcpmill" && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
export MCPMILL_HOME="$work/config"
project="$work/fleet/acme-mcp"

step() { printf '\n== %s\n' "$*"; }

before="$(git -C "$skill" status --porcelain --untracked-files=all 2>/dev/null || true)"

step "safeguards: GraphQL classification and hardened git"
uv run -q "$(dirname "$0")/safeguards.py"

step "every script answers --help"
for script in "$skill"/scripts/[!_]*.py; do
  uv run -q "$script" --help >/dev/null
done

step "create a project"
uv run -q "$skill/scripts/new_project.py" --service acme --display-name "Acme Cloud" \
  --stack python --source-type official_docs --fleet "$work/fleet"

step "the untouched template is a valid draft"
uv run -q "$skill/scripts/validate.py" "$project" --stage draft

step "the untouched template must not pass as a finished build"
if uv run -q "$skill/scripts/validate.py" "$project" --stage build >/dev/null 2>&1; then
  echo "validate.py accepted template placeholders at stage 'build'" >&2
  exit 1
fi

step "the project's own linter and tests"
(cd "$project" && uv sync -q && uv run -q ruff check && uv run -q pytest -q)

step "the server starts and answers both protocol revisions"
uv run -q "$skill/scripts/check_server.py" "$project"

step "secret scan and tier check"
uv run -q "$skill/scripts/scan_secrets.py" "$project"
uv run -q "$skill/scripts/check_tier.py" "$project"

step "nothing was written into the skill's folder"
after="$(git -C "$skill" status --porcelain --untracked-files=all 2>/dev/null || true)"
if [ "$before" != "$after" ]; then
  echo "the run changed files inside the skill:" >&2
  git -C "$skill" status --short >&2
  exit 1
fi

printf '\nsmoke test passed\n'
