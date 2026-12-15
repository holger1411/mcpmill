"""Shared helpers for the MCPMill scripts.

Needs PyYAML; everything else is standard library. Scripts in this folder
declare their dependencies inline (PEP 723) and are run with `uv run`.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any

import yaml

SKILL_DIR = Path(__file__).resolve().parent.parent
SCHEMA_DIR = SKILL_DIR / "assets" / "schemas"
TEMPLATE_DIR = SKILL_DIR / "assets" / "templates"

# Evidence levels that are strong enough to build on.
READ_TOOL_LEVELS = {"verified"}
WRITE_CODE_LEVELS = {"verified", "observed", "documented"}

# A read operation whose path looks like it does something is not probed
# automatically until a human or the agent has reviewed it.
SIDE_EFFECT_HINT = re.compile(
    r"(log-?out|sign-?out|token|refresh|export|download|send|invite|share|delete|remove|"
    r"reset|confirm|consume|mark|ack|trigger|start|stop|cancel|unsubscribe|revoke)",
    re.IGNORECASE,
)

SAFE_KEY = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")


def graphql_operation_type(document: str) -> str:
    """The type of the single operation in a GraphQL document: "query" or "mutation".

    Parsed with a real GraphQL parser. A check on how the text starts is fooled by a leading
    comment, a fragment before the operation or a second operation in the same document, and
    a mutation that passes as a query would be called without the user's permission. Raises
    ValueError for anything that is not exactly one query or one mutation. Needs graphql-core;
    the scripts that call this declare it."""
    from graphql import FragmentDefinitionNode, GraphQLSyntaxError, OperationDefinitionNode, parse

    try:
        definitions = parse(document, no_location=True).definitions
    except GraphQLSyntaxError as err:
        raise ValueError(f"is not a valid GraphQL document: {err.message}") from err
    operations = [d for d in definitions if isinstance(d, OperationDefinitionNode)]
    if any(not isinstance(d, OperationDefinitionNode | FragmentDefinitionNode) for d in definitions):
        raise ValueError("contains definitions that are neither an operation nor a fragment")
    if len(operations) != 1:
        raise ValueError(f"must contain exactly one operation, found {len(operations)}")
    kind = operations[0].operation.value
    if kind not in ("query", "mutation"):
        raise ValueError(f"is a {kind}; only queries and mutations are supported")
    return kind


def fail(message: str, code: int = 2) -> None:
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(code)


def mill_home() -> Path:
    """Where secrets, sessions and permissions live. Never inside a repo."""
    override = os.environ.get("MCPMILL_HOME")
    home = Path(override).expanduser() if override else Path.home() / ".config" / "mcpmill"
    return outside_skill(home, "the MCPMill config folder")


def service_dir(service: str) -> Path:
    return mill_home() / service


def skill_root() -> Path:
    """The skill's own folder, or the plugin repository it is distributed in."""
    repository = SKILL_DIR.parents[1]
    return repository if (repository / ".claude-plugin").is_dir() else SKILL_DIR


def outside_skill(path: Path, what: str) -> Path:
    """The skill is a tool; what it is used on never lives inside it. A fleet folder, a
    project or credentials inside the skill's folder would end up published with the skill."""
    path = path.expanduser().resolve()
    root = skill_root().resolve()
    if path == root or root in path.parents:
        fail(f"{what} ({path}) is inside the MCPMill skill's own folder ({root}); choose a place outside it")
    return path


def fleet_dir(explicit: Path | None = None) -> Path:
    """The central folder for fleet management: registry.yaml and queue.md. Projects can live
    anywhere; the registry records where. Its location is remembered in <mill home>/config.yaml."""
    if explicit is not None:
        return outside_skill(explicit, "the fleet folder")
    config = mill_home() / "config.yaml"
    if config.is_file():
        stored = (load_yaml(config) or {}).get("fleet_dir")
        if stored:
            return outside_skill(Path(stored), "the fleet folder")
    fail("no fleet folder known yet; pass --fleet <folder> once (see 'First use' in SKILL.md)")
    raise AssertionError  # unreachable


def remember_fleet_dir(path: Path) -> None:
    config = mill_home() / "config.yaml"
    data = (load_yaml(config) if config.is_file() else None) or {}
    data["fleet_dir"] = tilde(path)
    config.parent.mkdir(parents=True, exist_ok=True)
    dump_yaml(config, data)


def tilde(path: Path) -> str:
    """Paths in the registry are written relative to the home folder, without the user's name."""
    try:
        return "~/" + str(path.resolve().relative_to(Path.home()))
    except ValueError:
        return str(path.resolve())


def load_yaml(path: Path) -> Any:
    with path.open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def dump_yaml(path: Path, data: Any) -> None:
    with path.open("w", encoding="utf-8") as handle:
        yaml.safe_dump(data, handle, sort_keys=False, allow_unicode=True)


def project_paths(project: Path) -> dict[str, Path]:
    project = project.resolve()
    return {
        "root": project,
        "mill": project / "mill.yaml",
        "operations": project / "api" / "operations.yaml",
        "verification": project / "api" / "verification.json",
        "endpoints": project / "docs" / "endpoints.md",
        "narrative": project / "docs" / "api.md",
    }


def require_project(project: Path) -> dict[str, Path]:
    paths = project_paths(project)
    for key in ("mill", "operations"):
        if not paths[key].is_file():
            fail(f"{paths[key]} not found; is {project} an MCPMill project?")
    return paths


def safe_key(key: str) -> str:
    """Field names can be attacker-controlled or personal (map keys). Print only harmless ones."""
    return key if SAFE_KEY.match(key) else "<key>"


def child_env() -> dict[str, str]:
    """Environment for a project's own commands. The script's private virtualenv must not
    leak into `uv run` inside the project."""
    env = os.environ.copy()
    env.pop("VIRTUAL_ENV", None)
    return env
