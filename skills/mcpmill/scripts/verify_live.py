# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6", "graphql-core>=3.2,<4"]
# ///
"""Check every read operation of a project against the live API and record the result.

    uv run verify_live.py <project> [--only op1,op2] [--max-requests 150] [--promote]

--promote sets evidence.level to `verified` in api/operations.yaml for every read operation
that came back `ok` in this run. Nothing else in the file is touched.

The script drives the project's own probe command (mill.yaml: probe.command), so every
request goes through the project's guard, throttle and auth. It never prints response
values: only operation ids, results and field names. Values needed to chain calls (ids
taken from list responses) stay inside this process.

Results are written to api/verification.json. Exit codes:
  0  everything checked was ok (or skipped for a stated reason)
  1  drift or failures were found
  3  the run was aborted to protect the account (rate limit, auth failure, bot challenge)
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
from pathlib import Path

from _lib import (
    SIDE_EFFECT_HINT,
    child_env,
    fail,
    graphql_operation_type,
    load_yaml,
    require_project,
    safe_key,
)

PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
ABORT_KINDS = {"rate_limit", "auth", "challenge"}


def compare(shape: dict, schema: dict | None, path: str, out: list[dict]) -> None:
    """Compare an observed shape with the documented JSON Schema (subset: type, properties,
    required, items, additionalProperties). Anything else is reported as unchecked."""
    if not schema:
        return
    if any(key in schema for key in ("$ref", "oneOf", "anyOf", "allOf")):
        out.append({"path": path or "/", "kind": "unchecked", "detail": "schema uses $ref/oneOf/anyOf/allOf"})
        return
    documented = schema.get("type")
    if documented:
        allowed = {documented} if isinstance(documented, str) else set(documented)
        if "number" in allowed:
            allowed.add("integer")
        for observed in shape["types"]:
            if observed not in allowed:
                out.append(
                    {
                        "path": path or "/",
                        "kind": "type_mismatch",
                        "detail": f"got {observed}, documented {sorted(allowed)}",
                    }
                )
    if "object" in shape["types"]:
        keys = shape.get("keys", {})
        properties = schema.get("properties") or {}
        additional = schema.get("additionalProperties")
        if not properties and isinstance(additional, dict):
            for sub in keys.values():  # a map: keys are data, not field names
                compare(sub, additional, f"{path}/*", out)
        else:
            for name in schema.get("required", []):
                if name not in keys or keys[name].get("optional"):
                    out.append({"path": f"{path}/{name}", "kind": "missing_required", "detail": "not in response"})
            for name, sub in keys.items():
                if name in properties:
                    compare(sub, properties[name], f"{path}/{safe_key(name)}", out)
                elif properties or additional is False:
                    observed = "/".join(sub["types"])  # types are not values; safe to print
                    out.append(
                        {
                            "path": f"{path}/{safe_key(name)}",
                            "kind": "new_field",
                            "detail": f"undocumented, observed type {observed}",
                        }
                    )
            for name in properties:
                if name not in keys and name not in schema.get("required", []):
                    out.append(
                        {
                            "path": f"{path}/{safe_key(name)}",
                            "kind": "not_seen",
                            "detail": "documented but absent from this response (fine if optional)",
                        }
                    )
    if "array" in shape["types"] and shape.get("items") and schema.get("items"):
        compare(shape["items"], schema["items"], f"{path}/[]", out)


def dedupe(findings: list[dict]) -> list[dict]:
    seen, unique = set(), []
    for finding in findings:
        key = (finding["path"], finding["kind"], finding["detail"])
        if key not in seen:
            seen.add(key)
            unique.append(finding)
    return unique


def eligibility(op_id: str, op: dict) -> str | None:
    """Return a skip reason, or None if the operation may be probed automatically."""
    request = op["request"]
    if op["kind"] != "read":
        return "skipped_not_read"
    if op.get("blocked"):
        return "skipped_blocked"
    probe = op.get("probe", {})
    if probe.get("auto") is False:
        return "skipped_manual"
    graphql = request.get("graphql")
    if graphql:
        # Do not trust the declared type: what is sent is the document.
        try:
            if graphql_operation_type(graphql["document"]) != "query":
                return "skipped_graphql_not_a_query"
        except ValueError:
            return "skipped_graphql_not_a_query"
    non_get = request["method"] != "GET" and not (graphql and graphql["operation_type"] == "query")
    if (non_get or SIDE_EFFECT_HINT.search(request["path"])) and not op.get("side_effect_reviewed"):
        return "skipped_unreviewed_side_effect"
    evidence = op["evidence"]
    if evidence["source"] == "js_bundle" and evidence["level"] not in ("verified", "observed"):
        return "skipped_js_bundle_only"
    if set(PLACEHOLDER.findall(request["path"])) - set(probe.get("path", {})):
        return "skipped_no_params"
    return None


def order(ops: dict[str, dict], selected: list[str]) -> list[str]:
    """Parents before children; parents of selected operations are included."""
    result: list[str] = []
    visiting: set[str] = set()

    def visit(op_id: str) -> None:
        if op_id in result:
            return
        if op_id in visiting:
            fail(f"probe dependency cycle at {op_id}")
        visiting.add(op_id)
        probe = ops[op_id].get("probe", {})
        if probe.get("setup"):
            visit(probe["setup"])
        for group in ("path", "query"):
            for source in probe.get(group, {}).values():
                if "from" in source:
                    visit(source["from"])
        visiting.discard(op_id)
        result.append(op_id)

    for op_id in selected:
        visit(op_id)
    return result


def promote(path: Path, confirmed: set[str]) -> list[str]:
    """Rewrite `level: <x>` to `level: verified` inside the evidence of the given operations.
    Works on the text so comments, anchors and layout of the file stay as they are."""
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if line.rstrip() == "operations:"), None)
    changed: list[str] = []
    current, in_evidence = None, False
    for index in range((start or 0) + 1, len(lines)):
        line = lines[index]
        if line.strip() and not line.startswith(" "):
            break  # the next top-level key ends the operations block
        head = re.match(r"^  ([a-z][a-z0-9_]*):\s*(#.*)?$", line)
        if head:
            current, in_evidence = head.group(1), False
            continue
        if current not in confirmed:
            continue
        if re.match(r"^    evidence:", line):
            in_evidence = True
        elif re.match(r"^    \S", line):
            in_evidence = False
        if in_evidence and re.search(r"\blevel:\s*[a-z]+", line) and "level: verified" not in line:
            lines[index] = re.sub(r"\blevel:\s*[a-z]+", "level: verified", line, count=1)
            changed.append(current)
    if changed:
        path.write_text("".join(lines), encoding="utf-8")
    return changed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project", type=Path)
    parser.add_argument("--only", default="", help="comma-separated operation ids")
    parser.add_argument("--promote", action="store_true", help="mark read operations that are ok as verified")
    parser.add_argument("--max-requests", type=int, default=150)
    args = parser.parse_args()

    paths = require_project(args.project)
    mill = load_yaml(paths["mill"])
    spec = load_yaml(paths["operations"])
    ops: dict[str, dict] = spec["operations"]

    selected = [o for o in args.only.split(",") if o] or [o for o, op in ops.items() if op["kind"] == "read"]
    unknown = [o for o in selected if o not in ops]
    if unknown:
        fail(f"unknown operations: {unknown}")
    plan = order(ops, selected)

    # Which pointers must each parent hand to its children?
    wanted: dict[str, set[str]] = {}
    for op_id in plan:
        for group in ("path", "query"):
            for source in ops[op_id].get("probe", {}).get(group, {}).values():
                if "from" in source:
                    wanted.setdefault(source["from"], set()).add(source["pointer"])

    previous = {}
    if paths["verification"].is_file():
        previous = json.loads(paths["verification"].read_text(encoding="utf-8")).get("operations", {})

    process = subprocess.Popen(  # noqa: S603 - command comes from the project's own mill.yaml
        mill["probe"]["command"],
        cwd=paths["root"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env=child_env(),
    )
    today = dt.date.today().isoformat()
    extracted: dict[str, dict[str, object]] = {}
    results: dict[str, dict] = {}
    sent = 0
    aborted: str | None = None

    def resolve(op_id: str) -> tuple[dict[str, dict[str, object]], str | None]:
        """Probe parameters for an operation, or the reason it has to be skipped."""
        params: dict[str, dict[str, object]] = {"path": {}, "query": {}}
        for group in ("path", "query"):
            for name, source in ops[op_id].get("probe", {}).get(group, {}).items():
                if "value" in source:
                    params[group][name] = source["value"]
                    continue
                parent = results.get(source["from"], {})
                if parent.get("result") not in ("ok", "drift_additive", "drift_breaking"):
                    return params, "skipped_parent_not_checked"
                value = extracted.get(source["from"], {}).get(source["pointer"])
                if value is None:
                    return params, "skipped_empty_parent"
                params[group][name] = value
        return params, None

    def send(op_id: str, params: dict[str, dict[str, object]]) -> dict | None:
        nonlocal sent
        message = {
            "operation": op_id,
            "path": params["path"],
            "query": params["query"],
            "extract": sorted(wanted.get(op_id, [])),
        }
        process.stdin.write(json.dumps(message) + "\n")
        process.stdin.flush()
        line = process.stdout.readline()
        sent += 1
        return json.loads(line) if line else None

    # Session state: which setup operation ("open this record") is currently in effect.
    setups = {op.get("probe", {}).get("setup") for op in ops.values()} - {None}
    in_effect: str | None = None

    try:
        for op_id in plan:
            op = ops[op_id]
            record = {"result": None, "checked_at": today, "verified_at": previous.get(op_id, {}).get("verified_at")}
            results[op_id] = record
            if aborted:
                record["result"] = "not_run"
                continue
            reason = eligibility(op_id, op)
            if reason:
                record["result"] = reason
                continue
            params, reason = resolve(op_id)
            if reason:
                record["result"] = reason
                continue

            setup = op.get("probe", {}).get("setup")
            if setup and in_effect != setup:
                # Something else ran in between; put the session back into the state this call needs.
                setup_params, reason = resolve(setup)
                if reason is None and results.get(setup, {}).get("result") not in ("ok", "drift_additive"):
                    reason = "skipped_parent_not_checked"
                if reason is None and sent < args.max_requests:
                    reply = send(setup, setup_params)
                    if not reply or not reply.get("ok"):
                        reason = "skipped_setup_failed"
                        if reply and reply.get("kind") in ABORT_KINDS:
                            aborted = f"{reply['kind']} on {setup}"
                    else:
                        in_effect = setup
                if reason:
                    record["result"] = reason
                    continue
            if sent >= args.max_requests:
                record["result"] = "not_run_request_cap"
                continue

            reply = send(op_id, params)
            in_effect = op_id if op_id in setups else (setup or None)
            if reply is None:
                aborted = "probe process ended unexpectedly"
                record["result"] = "failed"
                record["findings"] = [{"path": "/", "kind": "probe", "detail": aborted}]
                continue
            if not reply.get("ok"):
                kind = reply.get("kind", "error")
                record["result"] = "failed"
                record["findings"] = [{"path": "/", "kind": kind, "detail": str(reply.get("error", ""))[:200]}]
                if kind in ABORT_KINDS:
                    aborted = f"{kind} on {op_id}"
                continue

            extracted[op_id] = reply.get("extracted", {})
            findings: list[dict] = []
            if reply["status"] != op["response"]["status"]:
                findings.append(
                    {
                        "path": "/",
                        "kind": "status_mismatch",
                        "detail": f"got {reply['status']}, documented {op['response']['status']}",
                    }
                )
            compare(reply["shape"], op["response"].get("schema"), "", findings)
            findings = dedupe(findings)
            breaking = [f for f in findings if f["kind"] in ("status_mismatch", "type_mismatch", "missing_required")]
            additive = [f for f in findings if f["kind"] == "new_field"]
            if breaking:
                record["result"] = "drift_breaking"
            elif additive:
                record["result"] = "drift_additive"
            else:
                record["result"] = "ok"
                record["verified_at"] = today
            if findings:
                record["findings"] = findings
    finally:
        if process.stdin:
            process.stdin.close()
        process.wait(timeout=30)

    merged = dict(previous)
    merged.update(results)
    paths["verification"].write_text(
        json.dumps({"generated_by": "mcpmill verify_live", "run_at": today, "operations": merged}, indent=2) + "\n",
        encoding="utf-8",
    )

    width = max(len(op_id) for op_id in results)
    for op_id, record in results.items():
        print(f"{op_id.ljust(width)}  {record['result']}")
        for finding in record.get("findings", []):
            print(f"{' ' * width}    {finding['kind']} at {finding['path']}: {finding['detail']}")
    print(f"\n{sent} request(s) sent; results in {paths['verification']}")
    if args.promote:
        confirmed = {op_id for op_id, record in results.items() if record["result"] == "ok"}
        promoted = promote(paths["operations"], confirmed)
        print(f"promoted to verified: {', '.join(promoted) or 'none (all ok operations already were)'}")

    if aborted:
        print(f"ABORTED to protect the account: {aborted}. Do not retry until the cause is understood.")
        raise SystemExit(3)
    if any(r["result"] in ("drift_breaking", "drift_additive", "failed") for r in results.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
