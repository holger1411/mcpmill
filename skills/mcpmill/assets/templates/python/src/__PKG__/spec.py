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


def graphql_is_single_query(document: str) -> bool:
    """True only for a document that holds exactly one operation and that operation is a query.

    Uses a real parser: the first word of the text says nothing once a comment, a fragment or
    a second operation comes before the mutation."""
    from graphql import FragmentDefinitionNode, GraphQLSyntaxError, OperationDefinitionNode, parse

    try:
        definitions = parse(document, no_location=True).definitions
    except GraphQLSyntaxError:
        return False
    if any(not isinstance(d, OperationDefinitionNode | FragmentDefinitionNode) for d in definitions):
        return False
    operations = [d for d in definitions if isinstance(d, OperationDefinitionNode)]
    return len(operations) == 1 and operations[0].operation.value == "query"


class Spec:
    def __init__(self, data: dict[str, Any], enabled: set[str] | None = None) -> None:
        self.data = data
        self.enabled = set(enabled or ())
        self.operations: dict[str, dict[str, Any]] = data["operations"]
        self.tools: dict[str, dict[str, Any]] = data.get("tools") or {}
        # A read whose GraphQL document is anything but one query is refused: the document is
        # what gets sent, so it decides, not the label next to it.
        self.mislabelled_reads = {
            op_id
            for op_id, op in self.operations.items()
            if op["kind"] == "read"
            and op["request"].get("graphql")
            and not graphql_is_single_query(op["request"]["graphql"]["document"])
        }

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
        if operation_id in self.mislabelled_reads:
            return f"'{operation_id}' is documented as a read, but its GraphQL document is not a single query"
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
