"""Local configuration: credentials and permissions live outside the repository."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import yaml

SERVICE = "__SERVICE__"


def service_dir() -> Path:
    override = os.environ.get("MCPMILL_HOME")
    home = Path(override).expanduser() if override else Path.home() / ".config" / "mcpmill"
    return home / SERVICE


def load_env() -> dict[str, str]:
    """Values from <service dir>/.env, overridden by the process environment.

    Plain KEY=VALUE lines, no interpolation, so a password containing `$` stays as typed.
    """
    values: dict[str, str] = {}
    path = service_dir() / ".env"
    if path.is_file():
        if path.stat().st_mode & (stat.S_IRGRP | stat.S_IROTH):
            print(f"warning: {path} is readable by other users; run chmod 600 on it", file=sys.stderr)
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            values[key.strip()] = value
    values.update(os.environ)
    return values


def load_enabled_operations() -> set[str]:
    """Write operations the user has switched on. A missing file means none."""
    path = service_dir() / "permissions.yaml"
    if not path.is_file():
        return set()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {str(item) for item in data.get("enabled_operations") or []}
