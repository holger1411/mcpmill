# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6", "jsonschema>=4.21", "graphql-core>=3.2,<4"]
# ///
"""Validate an MCPMill project's own API documentation and render the endpoint overview.

    uv run validate.py <project> [--stage draft|build] [--render]

draft  structure and consistency only; use while the documentation is being written.
build  additionally enforces the evidence rules a server may be built on (default).
--render  writes docs/endpoints.md from api/operations.yaml. Never edit that file by hand.

Exit code 1 if there are errors.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from jsonschema import Draft202012Validator

from _lib import (
    READ_TOOL_LEVELS,
    SCHEMA_DIR,
    SIDE_EFFECT_HINT,
    WRITE_CODE_LEVELS,
    graphql_operation_type,
    load_yaml,
    require_project,
)

PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def schema_errors(data: object, schema_name: str, label: str) -> list[str]:
    schema = json.loads((SCHEMA_DIR / schema_name).read_text(encoding="utf-8"))
    errors = []
    for error in sorted(Draft202012Validator(schema).iter_errors(data), key=lambda e: list(e.path)):
        where = "/".join(str(part) for part in error.path) or "(root)"
        errors.append(f"{label}: {where}: {error.message}")
    return errors


def check(paths: dict[str, Path], stage: str) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    mill = load_yaml(paths["mill"])
    spec = load_yaml(paths["operations"])
    errors += schema_errors(mill, "mill.schema.json", "mill.yaml")
    errors += schema_errors(spec, "operations.schema.json", "api/operations.yaml")
    if errors:
        return errors, warnings  # cross-checks assume a well-formed file

    verification = {}
    if paths["verification"].is_file():
        verification = json.loads(paths["verification"].read_text(encoding="utf-8")).get("operations", {})

    ops: dict[str, dict] = spec["operations"]
    tools: dict[str, dict] = spec["tools"]

    if mill["service"] != spec["service"]:
        errors.append("mill.yaml and api/operations.yaml name different services")

    auth = spec["auth"]
    if auth["pattern"] in ("api_key", "bearer_token", "session") and auth["pattern"] not in auth:
        errors.append(f"auth.pattern is {auth['pattern']} but the auth.{auth['pattern']} block is missing")

    for op_id, op in ops.items():
        request = op["request"]
        kind = op["kind"]
        level = op["evidence"]["level"]
        graphql = request.get("graphql")
        if graphql:
            if graphql["operation_type"] == "mutation" and kind == "read":
                errors.append(f"{op_id}: a GraphQL mutation cannot be kind 'read'")
            try:
                actual = graphql_operation_type(graphql["document"])
            except ValueError as err:
                errors.append(f"{op_id}: graphql.document {err}")
            else:
                if actual != graphql["operation_type"]:
                    errors.append(
                        f"{op_id}: graphql.operation_type says '{graphql['operation_type']}' but the document "
                        f"is a {actual}"
                    )
        if kind == "read":
            suspicious = SIDE_EFFECT_HINT.search(request["path"]) is not None
            non_get = request["method"] != "GET" and not (graphql and graphql["operation_type"] == "query")
            if (suspicious or non_get) and not op.get("side_effect_reviewed"):
                why = "its path looks like an action" if suspicious else f"it uses {request['method']}"
                errors.append(
                    f"{op_id}: classified 'read' but {why}. Check that it has no side effect and set "
                    "side_effect_reviewed: true, or reclassify it."
                )
            if level == "verified" and verification.get(op_id, {}).get("verified_at") is None:
                errors.append(
                    f"{op_id}: evidence level 'verified' without a record in api/verification.json. "
                    "Only verify_live.py may establish 'verified' for read operations."
                )
            placeholders = set(PLACEHOLDER.findall(request["path"]))
            provided = set(op.get("probe", {}).get("path", {}))
            if placeholders - provided and op.get("probe", {}).get("auto", True):
                warnings.append(
                    f"{op_id}: no probe.path source for {sorted(placeholders - provided)}; "
                    "the live verifier will skip it"
                )
        for group in ("path", "query"):
            for name, source in op.get("probe", {}).get(group, {}).items():
                parent = source.get("from")
                if parent is None:
                    continue
                if parent not in ops:
                    errors.append(f"{op_id}: probe.{group}.{name} refers to unknown operation '{parent}'")
                elif ops[parent]["kind"] != "read":
                    errors.append(f"{op_id}: probe.{group}.{name} takes its value from non-read '{parent}'")
        setup = op.get("probe", {}).get("setup")
        if setup is not None:
            if setup not in ops:
                errors.append(f"{op_id}: probe.setup refers to unknown operation '{setup}'")
            elif ops[setup]["kind"] != "read":
                errors.append(f"{op_id}: probe.setup '{setup}' is not a read operation")
            elif ops[setup].get("probe", {}).get("setup"):
                errors.append(f"{op_id}: probe.setup '{setup}' has a setup of its own; chains are not supported")
        if op["response"].get("format") == "text" and op.get("sensitive"):
            warnings.append(f"{op_id}: 'sensitive' has no effect on a text response; the tool must filter it")
        if op.get("blocked") and kind == "read":
            warnings.append(f"{op_id}: blocked operations are normally not reads; check the classification")

    for tool, entry in tools.items():
        if len(tool) > 64:
            errors.append(f"tool {tool}: name longer than 64 characters")
        for op_id in entry["operations"]:
            op = ops.get(op_id)
            if op is None:
                errors.append(f"tool {tool}: unknown operation '{op_id}'")
                continue
            if op.get("blocked"):
                errors.append(f"tool {tool}: uses '{op_id}', which is permanently blocked ({op['blocked']})")
            if stage != "build":
                continue
            level = op["evidence"]["level"]
            if op["kind"] == "read" and level not in READ_TOOL_LEVELS:
                errors.append(f"tool {tool}: read operation '{op_id}' is '{level}'; verify it live first")
            if op["kind"] != "read" and level not in WRITE_CODE_LEVELS:
                errors.append(
                    f"tool {tool}: write operation '{op_id}' is only '{level}'. Code for a write needs "
                    "at least 'observed' or 'documented' evidence."
                )
            if op["kind"] == "unknown":
                errors.append(f"tool {tool}: operation '{op_id}' is still kind 'unknown'; classify it")

    if stage == "build":
        terms = mill["terms"]
        if not terms.get("finding") or not terms.get("reviewed_at") or not terms.get("documents"):
            errors.append(
                "mill.yaml: the terms review is incomplete (documents, reviewed_at and finding are required); "
                "see references/guardrails.md"
            )
        if not terms.get("notice_given_at"):
            errors.append(
                "mill.yaml: terms.notice_given_at is empty; the user has not been told the finding and that "
                "the responsibility for this use is theirs"
            )
        if terms.get("finding") == "explicitly_prohibited" and not terms.get("accepted_by_user"):
            errors.append(
                "mill.yaml: the terms explicitly prohibit this use and terms.accepted_by_user is false; "
                "wait for the user's own go-ahead"
            )
        if "example.com" in spec["base_url"]:
            errors.append("api/operations.yaml: base_url is still the template placeholder")
        leftovers = [op_id for op_id in ops if op_id.startswith("example_")]
        if leftovers:
            errors.append(f"api/operations.yaml: template placeholder operations remain: {leftovers}")
        if not tools:
            warnings.append("no tools defined yet")

    used = {op_id for entry in tools.values() for op_id in entry["operations"]}
    unused_reads = [o for o, op in ops.items() if o not in used and op["kind"] == "read" and not op.get("blocked")]
    if tools and unused_reads:
        warnings.append(f"read operations not used by any tool: {unused_reads}")
    return errors, warnings


def render(paths: dict[str, Path]) -> None:
    spec = load_yaml(paths["operations"])
    verification = {}
    if paths["verification"].is_file():
        verification = json.loads(paths["verification"].read_text(encoding="utf-8")).get("operations", {})
    used_by: dict[str, list[str]] = {}
    for tool, entry in spec["tools"].items():
        for op_id in entry["operations"]:
            used_by.setdefault(op_id, []).append(tool)

    lines = [
        f"# {spec['service']}: endpoint overview",
        "",
        "Generated from `api/operations.yaml` by MCPMill. Do not edit; change the YAML and re-render.",
        "",
        f"Base URL: `{spec['base_url']}` · Auth: `{spec['auth']['pattern']}`",
        "",
        "| Operation | Call | Kind | Evidence | Last verified | Used by | Notes |",
        "|---|---|---|---|---|---|---|",
    ]
    for op_id, op in spec["operations"].items():
        request = op["request"]
        call = f"{request['method']} {request['path']}"
        if request.get("graphql"):
            call += f" (GraphQL {request['graphql']['operation_type']})"
        evidence = op["evidence"]
        record = verification.get(op_id, {})
        notes = []
        if op.get("blocked"):
            notes.append(f"**blocked: {op['blocked']}**")
        elif op["kind"] != "read":
            notes.append("off until enabled in permissions.yaml")
        if op.get("sensitive"):
            notes.append("masks: " + ", ".join(f"`{name}`" for name in op["sensitive"]))
        if record.get("result") and record["result"] != "ok":
            notes.append(f"last check: {record['result']}")
        lines.append(
            f"| `{op_id}` | `{call}` | {op['kind']} | {evidence['level']} ({evidence['source']}, {evidence['date']}) "
            f"| {record.get('verified_at') or 'never'} | {', '.join(used_by.get(op_id, [])) or 'none'} "
            f"| {'; '.join(notes)} |"
        )
    lines += ["", "## Summaries", ""]
    for op_id, op in spec["operations"].items():
        lines.append(f"- `{op_id}`: {op['summary']}")
    paths["endpoints"].parent.mkdir(parents=True, exist_ok=True)
    paths["endpoints"].write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"rendered {paths['endpoints']}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project", type=Path)
    parser.add_argument("--stage", choices=["draft", "build"], default="build")
    parser.add_argument("--render", action="store_true")
    args = parser.parse_args()

    paths = require_project(args.project)
    errors, warnings = check(paths, args.stage)
    for warning in warnings:
        print(f"warning: {warning}")
    for error in errors:
        print(f"error: {error}")
    print(f"{len(errors)} error(s), {len(warnings)} warning(s) at stage '{args.stage}'")
    if errors:
        raise SystemExit(1)
    if args.render:
        render(paths)


if __name__ == "__main__":
    main()
