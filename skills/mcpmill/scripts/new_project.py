# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6"]
# ///
"""Create a new MCPMill project from a stack template and register it in the fleet.

    uv run new_project.py --service acme --display-name "Acme Cloud" --stack python \\
        [--path ~/code/acme-mcp] [--fleet ~/mcp-fleet]

The fleet folder holds registry.yaml and queue.md; it is given once with --fleet and
remembered. A project can live anywhere: --path names its folder (default:
<fleet>/<service>-mcp). Also creates the per-service config folder (secrets, session,
permissions) outside of any repository.
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import shutil
from pathlib import Path

from _lib import (
    TEMPLATE_DIR,
    dump_yaml,
    fail,
    fleet_dir,
    load_yaml,
    outside_skill,
    remember_fleet_dir,
    service_dir,
    tilde,
)

TEXT_SUFFIXES = {".py", ".toml", ".yaml", ".yml", ".md", ".json", ".txt", ".cfg", ".gitignore", ""}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--service", required=True, help="lowercase slug, e.g. acme")
    parser.add_argument("--display-name", required=True)
    parser.add_argument("--stack", required=True, choices=["python", "typescript"])
    parser.add_argument("--path", type=Path, help="project folder; default <fleet>/<service>-mcp")
    parser.add_argument("--fleet", type=Path, help="fleet folder; needed once, then remembered")
    parser.add_argument(
        "--source-type",
        default="official_docs",
        choices=["official_docs", "unofficial_source", "login_only"],
    )
    args = parser.parse_args()

    if not re.fullmatch(r"[a-z][a-z0-9-]{1,40}", args.service):
        fail("--service must be a lowercase slug (letters, digits, hyphens)")
    template = TEMPLATE_DIR / args.stack
    if not template.is_dir():
        fail(f"no template for stack '{args.stack}' yet (looked in {template})")

    fleet = fleet_dir(args.fleet)
    target = outside_skill(args.path, "the project folder") if args.path else fleet / f"{args.service}-mcp"
    if target.exists():
        fail(f"{target} already exists")
    registry_path = fleet / "registry.yaml"
    registry = (load_yaml(registry_path) if registry_path.is_file() else None) or {}
    registry = {"mcpmill": 1, "default_stack": args.stack, "projects": {}} | registry
    existing = registry["projects"].get(args.service) or {}
    if existing.get("status", "active") == "active" and existing.get("path"):
        fail(f"'{args.service}' is already registered at {existing['path']}")

    package = args.service.replace("-", "_") + "_mcp"
    replacements = {
        "__SERVICE__": args.service,
        "__PKG__": package,
        "__DISPLAY__": args.display_name,
        "__ENV_PREFIX__": args.service.replace("-", "_").upper(),
        "__SOURCE_TYPE__": args.source_type,
        "__TODAY__": dt.date.today().isoformat(),
    }

    fleet.mkdir(parents=True, exist_ok=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    # Caches and environments left behind by tools run inside the template are not part of it.
    leftovers = shutil.ignore_patterns("__pycache__", ".ruff_cache", ".pytest_cache", ".venv", ".DS_Store")
    shutil.copytree(template, target, ignore=leftovers)
    # Rename placeholder paths deepest-first, then substitute inside text files.
    for path in sorted(target.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if "__PKG__" in path.name:
            path.rename(path.with_name(path.name.replace("__PKG__", package)))
    for path in target.rglob("*"):
        if path.is_file() and (path.suffix in TEXT_SUFFIXES or path.name.startswith(".")):
            text = path.read_text(encoding="utf-8")
            for old, new in replacements.items():
                text = text.replace(old, new)
            path.write_text(text, encoding="utf-8")

    registry["projects"][args.service] = {
        # Keep the pointer to a hand-built predecessor, if the registry had one.
        **{key: existing[key] for key in ("existing",) if key in existing},
        "path": tilde(target),
        "stack": args.stack,
        "source_type": args.source_type,
        "distribution": "local",
        "status": "active",
        "created": replacements["__TODAY__"],
    }
    dump_yaml(registry_path, registry)
    if args.fleet:
        remember_fleet_dir(fleet)

    config = service_dir(args.service)
    config.mkdir(parents=True, exist_ok=True)
    config.chmod(0o700)

    print(f"project:  {target}")
    print(f"registry: {registry_path}")
    print(f"config:   {config}  (put .env and permissions.yaml here; never in the repo)")


if __name__ == "__main__":
    main()
