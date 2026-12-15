# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6", "mcp>=2.3,<3"]
# ///
"""Start a project's MCP server over stdio, check the protocol and lint its tools.

    uv run check_server.py <project>

1. Connects twice: once negotiating the newest protocol revision, once with the older
   initialize handshake, because current clients still differ in what they speak.
2. Lints every served tool against the union of the Anthropic and OpenAI directory rules
   and against api/operations.yaml (a read-only tool may only use read operations, etc.).

No tool is called, so no request reaches the upstream API. Exit code 1 on any error.
"""

from __future__ import annotations

import argparse
import asyncio
import re
from pathlib import Path

from mcp import Client, StdioServerParameters

from _lib import child_env, load_yaml, require_project

NAME = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")


async def connect(command: list[str], cwd: Path, mode: str):
    params = StdioServerParameters(command=command[0], args=command[1:], cwd=str(cwd), env=child_env())
    async with Client(params, mode=mode) as client:
        listing = await client.list_tools()
        return client.protocol_version, listing.tools


def lint(tools: list, spec: dict) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    notes: list[str] = []
    ops = spec["operations"]
    documented = spec["tools"]
    served = set()
    for tool in tools:
        name = tool.name
        served.add(name)
        if not NAME.match(name):
            errors.append(f"{name}: name must be 1-64 characters of A-Z a-z 0-9 _ . -")
        annotations = tool.annotations
        title = getattr(tool, "title", None) or (annotations.title if annotations else None)
        if not title:
            errors.append(f"{name}: no title")
        if not (tool.description or "").strip():
            errors.append(f"{name}: no description")
        if annotations is None:
            errors.append(f"{name}: no annotations; set readOnlyHint, destructiveHint and openWorldHint explicitly")
            continue
        hints = {
            "readOnlyHint": annotations.read_only_hint,
            "destructiveHint": annotations.destructive_hint,
            "openWorldHint": annotations.open_world_hint,
        }
        for hint, value in hints.items():
            if value is None:
                errors.append(f"{name}: {hint} is not set; every tool states all three hints explicitly")
        entry = documented.get(name)
        if entry is None:
            errors.append(f"{name}: served but missing from the tools section of api/operations.yaml")
            continue
        kinds = {ops[op_id]["kind"] for op_id in entry["operations"] if op_id in ops}
        only_reads = kinds <= {"read"}
        if hints["readOnlyHint"] is True and not only_reads:
            errors.append(f"{name}: readOnlyHint is true but it uses non-read operations ({sorted(kinds)})")
        if hints["readOnlyHint"] is False and only_reads:
            errors.append(f"{name}: readOnlyHint is false but all its operations are reads")
        if "destructive" in kinds and hints["destructiveHint"] is not True:
            errors.append(f"{name}: uses a destructive operation but destructiveHint is not true")
        if hints["readOnlyHint"] is True and hints["destructiveHint"] is True:
            errors.append(f"{name}: readOnlyHint and destructiveHint cannot both be true")
    for name in sorted(set(documented) - served):
        notes.append(f"{name}: documented but not served (write operations not enabled, or tool not implemented)")
    return errors, notes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project", type=Path)
    args = parser.parse_args()

    paths = require_project(args.project)
    mill = load_yaml(paths["mill"])
    spec = load_yaml(paths["operations"])
    command = mill["server"]["command"]

    errors: list[str] = []
    tools: list = []
    for mode, label in (("auto", "newest revision"), ("legacy", "initialize handshake")):
        try:
            version, tools = asyncio.run(connect(command, paths["root"], mode))
            print(f"protocol ok ({label}): {version}, {len(tools)} tool(s)")
        except Exception as error:  # noqa: BLE001 - report any startup or protocol failure
            errors.append(f"protocol check failed ({label}): {type(error).__name__}: {error}")

    lint_errors, notes = lint(tools, spec) if tools else ([], [])
    if not tools and not errors:
        notes.append("the server serves no tools")
    errors += lint_errors
    for note in notes:
        print(f"note: {note}")
    for error in errors:
        print(f"error: {error}")
    print(f"{len(errors)} error(s)")
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
