# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Report the current MCP spec revision and the newest official SDK releases as JSON.

    uv run check_standards.py

A failed lookup yields null for that field and a message under "errors"; the script still
exits 0, because an unreachable documentation site must not block a build. `age_days`
tells how old a release is, so a release younger than the cooldown can be held back.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import urllib.request

SOURCES = {
    "spec": "https://modelcontextprotocol.io/specification/versioning.md",
    "python": "https://pypi.org/pypi/mcp/json",
    "typescript": "https://registry.npmjs.org/@modelcontextprotocol/server",
}


def fetch(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "mcpmill-standards-check"})  # noqa: S310
    with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310
        return response.read().decode("utf-8")


def age_days(timestamp: str) -> int:
    released = dt.datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    return (dt.datetime.now(dt.timezone.utc) - released).days


def main() -> None:
    report: dict = {
        "checked_at": dt.date.today().isoformat(),
        "spec_revision": None,
        "python_sdk": None,
        "typescript_sdk": None,
        "sources": SOURCES,
        "errors": [],
    }
    try:
        match = re.search(r"current\*\* protocol version is \[\*\*(\d{4}-\d{2}-\d{2})", fetch(SOURCES["spec"]))
        report["spec_revision"] = match.group(1) if match else None
        if not match:
            report["errors"].append("spec: could not find the current revision on the versioning page")
    except Exception as error:  # noqa: BLE001
        report["errors"].append(f"spec: {error}")
    try:
        data = json.loads(fetch(SOURCES["python"]))
        version = data["info"]["version"]
        released = data["urls"][0]["upload_time_iso_8601"]
        report["python_sdk"] = {
            "package": "mcp",
            "version": version,
            "released": released,
            "age_days": age_days(released),
        }
    except Exception as error:  # noqa: BLE001
        report["errors"].append(f"python: {error}")
    try:
        data = json.loads(fetch(SOURCES["typescript"]))
        version = data["dist-tags"]["latest"]
        released = data["time"][version]
        report["typescript_sdk"] = {
            "package": "@modelcontextprotocol/server",
            "version": version,
            "released": released,
            "age_days": age_days(released),
        }
    except Exception as error:  # noqa: BLE001
        report["errors"].append(f"typescript: {error}")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
