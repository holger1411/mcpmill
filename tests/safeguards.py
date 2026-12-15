# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6", "graphql-core>=3.2,<4"]
# ///
"""Regression tests for two safeguards of the scripts. Run: uv run tests/safeguards.py

1. A GraphQL document is classified by parsing it, so a mutation cannot pass as a query.
2. Git commands run on a checked folder do not start programs that the folder's own
   repository configuration names.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "mcpmill" / "scripts"))

import check_tier  # noqa: E402
import scan_secrets  # noqa: E402
from _lib import graphql_operation_type  # noqa: E402

failures: list[str] = []


def expect(condition: bool, what: str) -> None:
    print(("ok    " if condition else "FAIL  ") + what)
    if not condition:
        failures.append(what)


def classify(document: str) -> str:
    try:
        return graphql_operation_type(document)
    except ValueError:
        return "rejected"


def graphql_cases() -> None:
    cases = {
        "query Q($t: String) { search(t: $t) { id } }": "query",
        "{ things { id } }": "query",
        "# a comment\n,,, query { things { id } }": "query",
        "fragment F on Thing { id } query { things { ...F } }": "query",
        "mutation { wipe }": "mutation",
        "# looks harmless\nmutation { wipe }": "mutation",
        "﻿mutation { wipe }": "mutation",
        "fragment F on Thing { id } mutation { wipe }": "mutation",
        "query A { things { id } } mutation B { wipe }": "rejected",
        "query A { a } query B { b }": "rejected",
        "subscription { things { id } }": "rejected",
        "fragment F on Thing { id }": "rejected",
        "type Query { me: String }": "rejected",
        "query { things { id }": "rejected",
        "": "rejected",
    }
    for document, wanted in cases.items():
        expect(classify(document) == wanted, f"GraphQL {document[:44]!r} -> {wanted}")


def raw_git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, stdin=subprocess.DEVNULL)  # noqa: S603, S607


def make_repository(root: Path, marker: Path) -> Path:
    """A repository whose own configuration asks git to run a program that leaves a marker."""
    root.mkdir()
    planted = root.parent / "planted.sh"
    planted.write_text(f"#!/bin/sh\ntouch '{marker}'\ncat\n")
    planted.chmod(0o755)
    raw_git(root, "init", "-q", "-b", "main")
    raw_git(root, "config", "user.email", "test@example.invalid")
    raw_git(root, "config", "user.name", "Test")
    (root / "README.md").write_text("# Demo\n")
    raw_git(root, "add", "-A")
    raw_git(root, "commit", "-q", "-m", "first")
    return planted


def run_checks(root: Path) -> str:
    project = check_tier.Project(root)
    scan_secrets.scan(root)
    lines = [check_tier.history(project, 2)[1], check_tier.published_state(project, 2)[1]]
    lines.append(check_tier.identities(project, 2)[1])
    return "\n".join(lines)


def git_cases() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp).resolve()

        marker = work / "monitor-ran"
        root = work / "with-monitor"
        planted = make_repository(root, marker)
        raw_git(root, "config", "core.fsmonitor", str(planted))
        subprocess.run(  # noqa: S603
            ["git", "status"],
            cwd=root,
            capture_output=True,
            check=False,
            stdin=subprocess.DEVNULL,
            timeout=30,  # noqa: S607
        )
        expect(marker.exists(), "plain git status does start the planted file system monitor (the test is real)")
        marker.unlink(missing_ok=True)
        run_checks(root)
        expect(not marker.exists(), "the scripts do not start a planted file system monitor")

        marker = work / "filter-ran"
        root = work / "with-filter"
        planted = make_repository(root, marker)
        (root / ".gitattributes").write_text("* filter=planted\n")
        raw_git(root, "config", "filter.planted.clean", str(planted))
        # Same length as the committed text: only then does git compare contents, through the filter.
        (root / "README.md").write_text("# Dema\n")
        subprocess.run(  # noqa: S603
            ["git", "status"],
            cwd=root,
            capture_output=True,
            check=False,
            stdin=subprocess.DEVNULL,
            timeout=30,  # noqa: S607
        )
        expect(marker.exists(), "plain git status does start the planted content filter (the test is real)")
        marker.unlink(missing_ok=True)
        (root / "README.md").write_text("# Demb\n")
        report = run_checks(root)
        expect(not marker.exists(), "the scripts do not start a planted content filter")
        expect("filter.planted.clean" in report, "the planted content filter is named in the report")


def scanner_cases() -> None:
    reserved = "contact: someone@" + "mail.demo.invalid"
    ownable = "contact: someone@" + "some-company.io"
    expect(scan_secrets.kinds_in(reserved) == [], "an address at a reserved domain is not a finding")
    expect(scan_secrets.kinds_in(ownable) == ["e-mail address"], "an address somebody could own is a finding")


graphql_cases()
git_cases()
scanner_cases()
print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
