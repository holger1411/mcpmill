# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6"]
# ///
"""Check a server project against the requirements of its distribution tier.

    uv run check_tier.py <folder> [--tier local|private|public] [--ask-host]

local    lives only on the user's machine
private  leaves the machine, access restricted (a private remote repository)
public   anyone can get it (a public repository or package) or reach it (a hosted endpoint)

Without --tier the tier is read from `mill.yaml: distribution`. To prepare a move to a higher
tier (gate 6), pass the target tier and fix every FAIL before the first push: what is pushed
cannot be taken back.

Works on any server project, not only on ones MCPMill created, and may be a folder inside a
larger repository. Reads file names, modes and git metadata; file contents only through the
secret scanner, which reports the kind of a finding and never the value. No network, except
with --ask-host, which asks GitHub (through `gh`) whether the repository is public.

Results: ok, FAIL, or look (a person has to decide). A false alarm from the history scan
can be recorded, after looking at it, as a line `<path>: <kind>` in `.mcpmill-reviewed`.
The requirements a script cannot check are listed in references/distribution.md.
Exit code 1 if anything fails.
"""

from __future__ import annotations

import argparse
import re
import stat
import subprocess
from pathlib import Path

from _lib import load_yaml
from scan_secrets import (
    SAFE_DIFF,
    SKIP_DIRS,
    SKIP_NAMES,
    config_filters,
    git_output,
    inside_git,
    is_credential_file,
    kinds_in,
    scan,
)

TIERS = ["local", "private", "public"]
LOCK_FILES = ["uv.lock", "poetry.lock", "requirements.lock", "package-lock.json", "pnpm-lock.yaml", "yarn.lock"]
HARD_KINDS = {"JWT", "bearer token", "cookie value", "quoted secret"}
UNOFFICIAL = re.compile(r"unofficial|not affiliated|no affiliation|inoffiziell|nicht verbunden", re.IGNORECASE)
RESPONSIBILITY = re.compile(r"terms|responsib|own risk|nutzungsbedingungen|verantwortung|eigene gefahr", re.IGNORECASE)
TEST_FILE = re.compile(r"(^|/)(tests?/.+|test_[^/]+\.py|[^/]+\.(test|spec)\.[cm]?[jt]sx?)$")
CI_FILE = re.compile(r"^(\.github/workflows/[^/]+\.ya?ml|\.gitlab-ci\.yml|\.circleci/config\.yml)$")

Result = tuple[str, str]  # (ok | FAIL | look, detail)


def git(root: Path, *args: str) -> str:
    """Read-only git, hardened against what the checked repository's own configuration could start."""
    return git_output(root, *args) or ""


def files_on_disk(root: Path) -> list[str]:
    return [
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.is_file() and not (set(p.relative_to(root).parts) & SKIP_DIRS)
    ]


class Project:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.git = inside_git(root)
        self.top = Path(git(root, "rev-parse", "--show-toplevel").strip()) if self.git else root
        self.tracked = set(git(root, "ls-files").splitlines()) if self.git else set()
        # Files a commit could contain: for a folder without git, everything in it.
        self.files = set(git(root, "ls-files", "-co", "--exclude-standard").splitlines()) if self.git else None
        self.on_disk = files_on_disk(root)
        self.remotes = sorted(set(re.findall(r"^\S+\s+(\S+)", git(root, "remote", "-v"), re.MULTILINE)))
        self.reviewed = set()
        note = root / ".mcpmill-reviewed"
        if note.is_file():
            self.reviewed = {line.strip() for line in note.read_text(encoding="utf-8").splitlines() if line.strip()}

    def has(self, pattern: re.Pattern[str]) -> bool:
        return any(pattern.search(name) for name in (self.files if self.files is not None else self.on_disk))

    def readme(self) -> str:
        for name in ("README.md", "README.rst", "README.txt", "README"):
            if (self.root / name).is_file():
                return (self.root / name).read_text(encoding="utf-8", errors="replace")
        return ""


def credential_files(p: Project, tier: int) -> Result:
    problems, present = [], []
    for name in p.on_disk:
        if not is_credential_file(name):
            continue
        present.append(name)
        if stat.S_IMODE((p.root / name).stat().st_mode) & 0o077:
            problems.append(f"{name}: readable by other users of this machine (chmod 600)")
        if name in p.tracked:
            problems.append(f"{name}: tracked by git")
        elif p.files is not None and name in p.files:
            problems.append(f"{name}: not ignored by git")
    if problems:
        return "FAIL", "; ".join(problems)
    if present:
        return "ok", f"{len(present)} credential file(s) in the folder, private and ignored; safer outside the project"
    return "ok", "none in the folder"


def working_tree(p: Project, tier: int) -> Result:
    findings = [f for f in scan(p.root) if "must not be committable" not in f]
    if not findings:
        return "ok", "no finding"
    shown = "; ".join(findings[:8]) + (f"; and {len(findings) - 8} more" if len(findings) > 8 else "")
    return ("FAIL" if tier else "look"), f"{len(findings)} finding(s): {shown}"


def readme(p: Project, tier: int) -> Result:
    text = p.readme()
    if not text:
        return ("FAIL" if tier else "look"), "no README"
    if tier and not UNOFFICIAL.search(text):
        return "FAIL", "the README does not say that the project is unofficial or not affiliated with the vendor"
    if tier and not RESPONSIBILITY.search(text):
        status = "FAIL" if tier == 2 else "look"
        return status, "the README says nothing about the vendor's terms or whose responsibility the use is"
    return "ok", "present"


def tier_matches(p: Project, tier: int, ask_host: bool) -> Result:
    if not p.remotes:
        return "ok", "no remote" if tier == 0 else "no remote yet; the requirements apply before the first push"
    where = ", ".join(re.sub(r"(https?://)[^/@]*@", r"\1", url) for url in p.remotes)
    if tier == 0:
        return "FAIL", f"declared local but has a remote ({where})"
    if not ask_host:
        return "look", f"remote {where}; whether it is public was not asked (--ask-host)"
    slug = re.search(r"github\.com[:/]([^/\s]+/[^/\s]+?)(?:\.git)?$", p.remotes[0])
    if not slug:
        return "look", f"remote {where} is not on GitHub; check its visibility yourself"
    done = subprocess.run(  # noqa: S603, S607
        ["gh", "repo", "view", slug.group(1), "--json", "visibility", "-q", ".visibility"],
        capture_output=True,
        text=True,
        check=False,
    )
    actual = done.stdout.strip().lower()
    if actual not in ("public", "private", "internal"):
        return "look", "GitHub did not answer; check the visibility yourself"
    if actual == "public" and tier < 2:
        return "FAIL", "declared private, but the repository is public"
    return "ok", f"the repository is {actual}"


def history(p: Project, tier: int) -> Result:
    if not p.git:
        return ("ok", "no git history") if tier == 0 else ("FAIL", "not a git repository")
    added = set(git(p.root, "log", "--all", "--diff-filter=A", "--name-only", "--format=", "--", ".").splitlines())
    prefix = p.root.relative_to(p.top).as_posix()
    files = sorted(n for n in added if n and is_credential_file(n) and f"{n}: credential file" not in p.reviewed)
    hard: dict[str, str] = {}
    soft: dict[str, int] = {}
    path, commit = None, ""
    for line in git(
        p.root, "log", "--all", "-p", *SAFE_DIFF, "--no-color", "--unified=0", "--format=commit %h", "--", "."
    ).splitlines():
        if line.startswith("commit "):
            commit = line[7:]
        elif line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
            if path and (Path(path).name in SKIP_NAMES or set(Path(path).parts) & SKIP_DIRS):
                path = None
        elif path and line.startswith("+"):
            for kind in kinds_in(line[1:]):
                shown = path.removeprefix(prefix + "/") if prefix != "." else path
                if f"{shown}: {kind}" in p.reviewed:
                    continue
                if kind in HARD_KINDS:
                    hard.setdefault(f"{shown}: {kind}", commit)
                else:
                    soft[kind] = soft.get(kind, 0) + 1
    problems = [f"credential file was committed: {name}" for name in files]
    problems += [f"{entry} (commit {first})" for entry, first in sorted(hard.items())]
    if problems:
        shown = "; ".join(problems[:8]) + (f"; and {len(problems) - 8} more" if len(problems) > 8 else "")
        return "FAIL", f"{len(problems)} finding(s) in the history: {shown}"
    if soft:
        counts = ", ".join(f"{count}x {kind}" for kind, count in sorted(soft.items()))
        return "look", f"added lines in the history that may be personal values: {counts}"
    return "ok", "no finding in the history"


def identities(p: Project, tier: int) -> Result:
    counts: dict[str, int] = {}
    for address in git(p.root, "log", "--all", "--format=%ae", "--", ".").split():
        name, _, domain = address.partition("@")
        masked = f"{name[:1]}***@{domain}"
        counts[masked] = counts.get(masked, 0) + 1
    if not counts:
        return "ok", "no commits"
    shown = ", ".join(f"{address} ({count})" for address, count in sorted(counts.items(), key=lambda item: -item[1]))
    return "look", f"commit author addresses, visible to everyone: {shown}"


def published_state(p: Project, tier: int) -> Result:
    if not p.git:
        return "ok", "no git"
    notes = []
    filters = config_filters(p.root)
    if filters is None:
        notes.append(
            "uncommitted changes not checked, because the repository's configuration could not be read "
            "and may define programs that git would run"
        )
    elif filters:
        # git status would run these programs; nothing here is worth that.
        notes.append(
            "uncommitted changes not checked, because the repository's own configuration defines "
            f"content filters ({', '.join(filters)}) that git would run; look at them before you use git here"
        )
    else:
        status = git(p.root, "status", "--porcelain", "--ignore-submodules=all", "--", ".")
        dirty = len([line for line in status.splitlines() if line])
        if dirty:
            notes.append(f"{dirty} uncommitted change(s)")
    counts = git(p.root, "rev-list", "--left-right", "--count", "HEAD...@{u}").split()
    if len(counts) == 2 and (counts[0] != "0" or counts[1] != "0"):
        notes.append(f"{counts[0]} ahead of and {counts[1]} behind the remote")
    return ("look", "what runs here is not what is published: " + ", ".join(notes)) if notes else ("ok", "in sync")


def lock_file(p: Project, tier: int) -> Result:
    found = [name for name in LOCK_FILES if (p.root / name).is_file()]
    if not found:
        return ("FAIL" if tier else "look"), "no lock file; the dependencies of the next install are unknown"
    if p.git and found[0] not in p.tracked:
        return ("FAIL" if tier else "look"), f"{found[0]} exists but is not committed"
    return "ok", found[0]


def tests(p: Project, tier: int) -> Result:
    if p.has(TEST_FILE):
        return "ok", "present"
    return ("FAIL" if tier == 2 else "look"), "no tests"


def license_file(p: Project, tier: int) -> Result:
    names = [n for n in ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING") if (p.root / n).is_file()]
    return ("ok", names[0]) if names else ("FAIL", "no license file; without one nobody may use or change the code")


def ci(p: Project, tier: int) -> Result:
    names = git(p.top, "ls-files").splitlines() if p.git else p.on_disk
    return ("ok", "present") if any(CI_FILE.search(n) for n in names) else ("FAIL", "no CI configuration")


# (title, lowest tier it applies to, check)
CHECKS = [
    ("credential files", 0, credential_files),
    ("secrets and personal values in the files", 0, working_tree),
    ("README", 0, readme),
    ("lock file", 0, lock_file),
    ("secrets and personal values in the git history", 1, history),
    ("published state", 1, published_state),
    ("tests", 1, tests),
    ("license", 2, license_file),
    ("CI", 2, ci),
    ("commit identities", 2, identities),
]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--tier", choices=TIERS)
    parser.add_argument(
        "--ask-host", action="store_true", help="ask GitHub through gh whether the repository is public"
    )
    args = parser.parse_args()

    root = args.folder.expanduser().resolve()
    if not root.is_dir():
        raise SystemExit(f"error: {root} is not a folder")
    declared = None
    if (root / "mill.yaml").is_file():
        declared = (load_yaml(root / "mill.yaml") or {}).get("distribution")
    name = args.tier or declared
    if name not in TIERS:
        raise SystemExit("error: no tier known; pass --tier local|private|public or set mill.yaml: distribution")
    tier = TIERS.index(name)

    project = Project(root)
    results = [("declared tier matches the repository", tier_matches(project, tier, args.ask_host))]
    results += [(title, check(project, tier)) for title, lowest, check in CHECKS if tier >= lowest]
    print(f"tier: {name}" + (f" (mill.yaml says {declared})" if declared and declared != name else ""))
    for title, (status, detail) in results:
        print(f"{status:<4}  {title}: {detail}")
    failed = sum(1 for _, (status, _) in results if status == "FAIL")
    looks = sum(1 for _, (status, _) in results if status == "look")
    print(
        f"{failed} failed, {looks} to look at; the requirements no script can check are in references/distribution.md"
    )
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
