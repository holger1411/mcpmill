# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6", "mcp>=2.3,<3"]
# ///
"""Call tools of a finished server the way a client does, and show only the structure of the answers.

    uv run try_tools.py <project> --call 'list_devices {}' \\
        --call 'get_device_status {"device_id": {"from": 0, "pointer": "/devices/0/id"}}'

Each --call is a tool name and its arguments as JSON. An argument of the form
{"from": <number of an earlier call, counting from 0>, "pointer": "<JSON pointer>"} is replaced
by that value from the earlier result, so ids never have to be typed or seen.

Printed per call: key names, value types and list lengths. No values. That is enough to see
whether a tool returns what its description promises (empty lists, missing keys, a list of
hundreds of entries) without the account's data entering the conversation. Error messages
are printed, because they are written by the server for exactly that purpose.

Only tools the server offers can be called; write tools the user has not enabled do not exist.
Do not call an enabled write tool with this script unless the user approved that test.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from mcp import Client, StdioServerParameters

from _lib import child_env, fail, load_yaml, require_project


def skeleton(value: object, depth: int = 0) -> object:
    if isinstance(value, dict):
        if depth >= 3:
            return f"object with {len(value)} keys"
        return {str(key): skeleton(item, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        return f"list of {len(value)}" + (f", each: {json.dumps(skeleton(value[0], depth + 1))}" if value else "")
    return "null" if value is None else type(value).__name__


def pointer(data: object, path: str) -> object:
    for token in path.split("/")[1:] if path else []:
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(data, list) and token.isdigit() and int(token) < len(data):
            data = data[int(token)]
        elif isinstance(data, dict) and token in data:
            data = data[token]
        else:
            return None
    return data


def resolve(arguments: dict, results: list[object]) -> dict:
    resolved = {}
    for name, value in arguments.items():
        if isinstance(value, dict) and set(value) == {"from", "pointer"}:
            source = results[value["from"]] if value["from"] < len(results) else None
            value = pointer(source, value["pointer"])
            if value is None:
                fail(f"argument '{name}': the earlier result has nothing at that pointer")
        resolved[name] = value
    return resolved


async def run(project: Path, command: list[str], calls: list[tuple[str, dict]]) -> None:
    params = StdioServerParameters(command=command[0], args=command[1:], cwd=str(project), env=child_env())
    async with Client(params) as client:
        offered = sorted(tool.name for tool in (await client.list_tools()).tools)
        print("tools offered:", ", ".join(offered) or "none")
        results: list[object] = []
        for number, (name, arguments) in enumerate(calls):
            if name not in offered:
                fail(f"the server does not offer '{name}'")
            result = await client.call_tool(name, resolve(arguments, results))
            if result.is_error:
                message = result.content[0].text if result.content else ""
                print(f"\n[{number}] {name}: ERROR {message[:300]}")
                results.append(None)
                continue
            results.append(result.structured_content)
            print(f"\n[{number}] {name}:")
            print(json.dumps(skeleton(result.structured_content), indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project", type=Path)
    parser.add_argument("--call", action="append", default=[], metavar="'TOOL {json}'")
    args = parser.parse_args()

    paths = require_project(args.project)
    calls = []
    for text in args.call:
        name, _, raw = text.strip().partition(" ")
        try:
            calls.append((name, json.loads(raw or "{}")))
        except ValueError:
            fail(f"arguments of '{name}' are not valid JSON")
    asyncio.run(run(paths["root"], load_yaml(paths["mill"])["server"]["command"], calls))


if __name__ == "__main__":
    main()
