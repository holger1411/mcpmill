# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Scan the files a commit could contain for credentials and personal data.

    uv run scan_secrets.py <project>

Looks at tracked and untracked-but-not-ignored files (or all files if the folder is not
a git repository yet). Prints file, line and the kind of finding, never the value.
A line can be exempted with the comment `mcpmill: allow` after a human has looked at it.
Exit code 1 if anything is found.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
from pathlib import Path

PATTERNS = {
    "e-mail address": re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"),
    "JWT": re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}"),
    "bearer token": re.compile(r"Bearer\s+[A-Za-z0-9._~+/=\-]{20,}"),
    "cookie value": re.compile(r"(?i)\b(?:set-)?cookie\s*[:=]\s*[\"']?[A-Za-z0-9_\-]+=[^\s;\"']{12,}"),
    "quoted secret": re.compile(
        r"(?i)(?:password|passwd|secret|api[_-]?key|token|client[_-]?secret)[\"']?\s*[:=]\s*[\"'][^\"'\s]{8,}[\"']"
    ),
    "long hex string": re.compile(r"\b[A-Fa-f0-9]{32,}\b"),
    "long base64 string": re.compile(r"\b[A-Za-z0-9+/]{40,}={0,2}"),
    "IBAN": re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b"),
}
# Addresses nobody can own: the documentation domains and the reserved top-level domains.
ALLOWED_EMAIL = re.compile(
    r"@(example\.(com|org|net)|[a-z0-9.\-]+\.(invalid|example|test|localhost)|users\.noreply\.github\.com)$|^noreply@",
    re.IGNORECASE,
)
SKIP_NAMES = {"uv.lock", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock"}
SKIP_DIRS = {".git", ".venv", "node_modules", "__pycache__", "dist", "build", ".ruff_cache", ".pytest_cache"}
FORBIDDEN_FILES = re.compile(r"(^|/)(\.env(\..*)?|.*\.har|captures?/.*|session([._-][^/]*)?\.json)$")
# Values nobody would mistake for a real secret: documentation placeholders and test dummies.
PLACEHOLDER = re.compile(
    r"(?i)your|dein|example|beispiel|placeholder|changeme|change[_-]me|dummy|fake|invented|synthetic|redacted|"
    r"x{4,}|\*{3,}|\.{3,}|<[^>]*>|\$\{|\{\{|^(test|secret|password|passwort|token)[\w\-]*$"
)
IN_URL = re.compile(r"https?://[^\s\"'<>]*$")
# A long hex string right after one of these is a pinned version or a checksum, not a secret.
PINNED = re.compile(r"(@|sha\d*[:=\-]\s?|rev\s*[:=]\s*[\"']?|commit\s+)$", re.IGNORECASE)


def looks_random(text: str) -> bool:
    """Tell an encoded secret from a long path or identifier: mixed case, digits, few slashes."""
    return (
        any(c.islower() for c in text)
        and any(c.isupper() for c in text)
        and any(c.isdigit() for c in text)
        and text.count("/") <= 3
    )


# Git reads the configuration of the repository it runs in, and that configuration can name
# programs for git to start: a file system monitor, hooks, a pager, a signature checker. The
# folder being checked may be a repository someone else prepared, so these are overridden on
# every call. Diff and text conversion helpers are switched off where a diff is asked for
# (SAFE_DIFF), and content filters are handled by the caller (see config_filters).
SAFE_GIT = [
    "git",
    "-c",
    "core.fsmonitor=false",
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.pager=cat",
    "-c",
    "log.showSignature=false",
]
SAFE_DIFF = ["--no-ext-diff", "--no-textconv"]


def git_output(root: Path, *args: str) -> str | None:
    """Run a read-only git command in `root` and return what it printed, or None if it failed."""
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_EXTERNAL_DIFF", "GIT_DIR", "GIT_WORK_TREE")}
    env.update({"GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat"})
    done = subprocess.run(  # noqa: S603
        [*SAFE_GIT, *args], cwd=root, capture_output=True, check=False, env=env, stdin=subprocess.DEVNULL
    )
    return done.stdout.decode("utf-8", errors="replace") if done.returncode == 0 else None


def config_filters(root: Path) -> list[str] | None:
    """Content filters defined by the repository itself, or None if that could not be found out.

    Git runs such filters when it compares files with the index (git status, git diff), and
    no option switches that off, so a caller must not run those commands when this returns
    anything but an empty list. None means the configuration could not be listed (an old git,
    a broken configuration): unknown is treated like "there may be filters"."""
    listing = git_output(root, "config", "--list", "--show-scope", "--name-only")
    if listing is None:
        return None
    found, saw_repository_scope = set(), False
    for line in listing.splitlines():
        scope, _, key = line.partition("\t")
        if scope in ("local", "worktree"):
            saw_repository_scope = True
            if re.fullmatch(r"filter\..+\.(clean|smudge|process)", key):
                found.add(key)
    # Every repository has settings of its own; a listing without any was not understood.
    return sorted(found) if saw_repository_scope else None


def inside_git(root: Path) -> bool:
    """True for a repository and for a folder inside one (a server kept in a larger repository)."""
    return (git_output(root, "rev-parse", "--is-inside-work-tree") or "").strip() == "true"


def candidate_files(root: Path) -> list[Path]:
    if inside_git(root):
        listing = git_output(root, "ls-files", "-co", "--exclude-standard")
        if listing is None:
            raise SystemExit("error: git could not list the files of this folder")
        return [root / line for line in listing.splitlines() if line]
    return [p for p in root.rglob("*") if p.is_file() and not (set(p.relative_to(root).parts) & SKIP_DIRS)]


def is_credential_file(relative: str) -> bool:
    return bool(FORBIDDEN_FILES.search(relative)) and not relative.endswith((".env.example", ".env.sample"))


def kinds_in(line: str) -> list[str]:
    """The kinds of finding in one line of text. Never returns the matched value."""
    if "mcpmill: allow" in line:
        return []
    found = []
    for kind, pattern in PATTERNS.items():
        match = pattern.search(line)
        if not match:
            continue
        if kind == "e-mail address" and ALLOWED_EMAIL.search(match.group(0)):
            continue
        if kind == "long base64 string" and (not looks_random(match.group(0)) or IN_URL.search(line[: match.start()])):
            continue
        if kind == "quoted secret" and PLACEHOLDER.search(re.split(r"[\"']", match.group(0))[-2]):
            continue
        if kind == "long hex string" and (PINNED.search(before := line[: match.start()]) or IN_URL.search(before)):
            continue
        found.append(kind)
    return found


def scan(root: Path) -> list[str]:
    findings: list[str] = []
    for path in candidate_files(root):
        relative = path.relative_to(root).as_posix()
        if is_credential_file(relative):
            findings.append(f"{relative}: this kind of file must not be committable (add it to .gitignore)")
            continue
        if path.name in SKIP_NAMES or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            findings += [f"{relative}:{number}: {kind}" for kind in kinds_in(line)]
    return findings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project", type=Path)
    args = parser.parse_args()

    findings = scan(args.project.resolve())
    for finding in findings:
        print(finding)
    print(f"{len(findings)} finding(s)")
    if findings:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
