# For coding agents working on this repository

This repository is MCPMill, an Agent Skill. The skill itself is in `skills/mcpmill/`;
`SKILL.md` there is its entry point. If you were asked to *use* MCPMill, read that file.
The rest of this file is for changing the skill.

- Nothing from a real service belongs here: no service names from someone's own servers,
  no captured responses, no account data, no credentials, not even as examples or test
  fixtures. Use invented services ("Acme Cloud") and invented values.
- All text is English. `SKILL.md` and `references/` are read by agents of different
  vendors: no product-specific tool names or variables, paths relative to the skill folder.
- A rule lives where it is enforced (a script, the template's guard, a schema). Change the
  enforcement and the text that describes it together.
- Before you say a change is done, run the checks in [CONTRIBUTING.md](CONTRIBUTING.md):
  the linter on `skills/mcpmill/scripts` and `tests/smoke.sh`. No test may contact a real
  service.
- Do not commit or push unless the person you work for asks.
