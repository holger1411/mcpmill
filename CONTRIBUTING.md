# Contributing

Issues and pull requests are welcome. Three things to know first.

## Nothing from a real service belongs in this repository

This repository is the skill. What you build with it lives elsewhere: your fleet folder,
your generated projects, your credentials. Do not add names of services you built servers
for, captured responses, account data or anything from a concrete project, not even as
an example or a test fixture. Use invented services ("Acme Cloud") and invented values.
The scripts refuse to write into the skill's folder, and `.gitignore` is the second net.

## Checks

You need [uv](https://docs.astral.sh/uv/) and git.

```bash
cd skills/mcpmill/scripts
uvx ruff check --isolated --select E,F,I,B --line-length 120 .
uvx ruff format --isolated --line-length 120 --check .
cd ../../..
tests/smoke.sh
```

The smoke test runs the regression tests for the safeguards (`tests/safeguards.py`), then
creates a project from the template in a temporary folder and runs every check that needs
no credentials. CI runs the same commands. No test may contact a real
service.

## Writing for agents

`SKILL.md` and the files in `references/` are read by coding agents of different vendors.
Keep them free of anything only one agent has: no tool names of a particular product, no
product-specific variables, plain paths relative to the skill folder. Explain why a rule
exists; an agent that knows the reason applies it to cases the text did not foresee.

If you change behaviour, change the place that enforces it (a script, the template's
guard, a schema) and the text that describes it in the same pull request.
