"""The API documentation as a runtime allowlist.

`api/operations.yaml` decides what this server may call. This module answers one question:
may this operation be called right now, by this tool? Keep the rules here in step with the
MCPMill skill (references/operations-spec.md); do not loosen them per project.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from . import config

WRITE_EVIDENCE = {"verified", "observed", "documented"}


class GuardError(Exception):
    """A call was refused before it reached the network."""


class Spec:
    def __init__(self, data: dict[str, Any], enabled: set[str] | None = None) -> None:
        self.data = data
        self.enabled = set(enabled or ())
        self.operations: dict[str, dict[str, Any]] = data["operations"]
        self.tools: dict[str, dict[str, Any]] = data.get("tools") or {}

    @property
    def base_url(self) -> str:
        return str(self.data["base_url"]).rstrip("/")

    @property
    def auth(self) -> dict[str, Any]:
        return self.data["auth"]

    @property
    def limits(self) -> dict[str, Any]:
        return self.data.get("limits") or {}

    def refusal(self, operation_id: str, *, tool: str | None = None, probe: bool = False) -> str | None:
        """Return why the call is refused, or None if it may go ahead."""
        op = self.operations.get(operation_id)
        if op is None:
            return f"'{operation_id}' is not documented in api/operations.yaml"
        if op.get("blocked"):
            return f"'{operation_id}' is permanently blocked ({op['blocked']})"
        evidence = op["evidence"]
        if evidence["source"] == "js_bundle" and evidence["level"] not in ("verified", "observed"):
            return f"'{operation_id}' is only known from shipped JavaScript and has never been observed"
        if probe:
            if op["kind"] != "read":
                return f"'{operation_id}' is not a read operation; the probe only reads"
            return None
        if tool is None:
            return f"'{operation_id}' was called outside of a tool"
        if operation_id not in (self.tools.get(tool) or {}).get("operations", []):
            return f"tool '{tool}' is not documented as using '{operation_id}'"
        if op["kind"] != "read":
            if evidence["level"] not in WRITE_EVIDENCE:
                return f"'{operation_id}' is a write with only '{evidence['level']}' evidence"
            if operation_id not in self.enabled:
                return (
                    f"'{operation_id}' is a write operation and is not enabled. The user can enable it in "
                    f"{config.service_dir() / 'permissions.yaml'}"
                )
        return None

    def check(self, operation_id: str, *, tool: str | None = None, probe: bool = False) -> dict[str, Any]:
        reason = self.refusal(operation_id, tool=tool, probe=probe)
        if reason:
            raise GuardError(reason)
        return self.operations[operation_id]

    def tool_available(self, tool: str) -> bool:
        """A tool is offered only if every operation it needs may be called."""
        entry = self.tools.get(tool)
        if not entry:
            return False
        return all(self.refusal(op_id, tool=tool) is None for op_id in entry["operations"])


def spec_path() -> Path:
    checkout = Path(__file__).resolve().parents[2] / "api" / "operations.yaml"
    return checkout if checkout.is_file() else Path(__file__).with_name("_operations.yaml")


def load_spec() -> Spec:
    data = yaml.safe_load(spec_path().read_text(encoding="utf-8"))
    return Spec(data, config.load_enabled_operations())
