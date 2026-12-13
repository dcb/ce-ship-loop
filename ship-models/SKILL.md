---
name: ship-models
description: |-
  Show, set, or reset Claude Code model routing for ship-loop / ship-unit. Use when the
  operator asks which model a role uses, wants to change orchestrator /
  builder / reviewer / alternate-reviewer / scout / exceptional mapping, or wants to reset routing to compiled-in
  defaults. Not for ordinary spawn — drivers call the bundled script's
  resolve command themselves.
---

# /ship-models — role-to-model routing

This configuration controls Claude Code only. Native Codex workers inherit the driver’s model and effort. For Codex or Antigravity model questions, report the current harness behavior and use its supported model selection tools when requested.

You talk to the operator. The bundled script is the only writer and the only
validator. Do not reimplement catalog, floors, or defaults in this file.

**Script:** `scripts/ship-models.py` next to this skill. Resolve `SKILL_DIR` to
this file's directory. Invoke with `python3`.

**Config:** `~/.claude/ship-models.json`, operator-owned. Show and
resolve must not create it. `SHIP_MODELS_PATH` is a **test override only** —
never set it for the operator, never mention it as a user-facing flag.

**Workers never run `set` or `reset`.** Only an interactive `/ship-models`
session or the orchestrator mutates the file.

## Map intent to the script

Every display and every mutation goes through the script. Line 1 is the status
WORD. Success and operational refusals add compact JSON on line 2; UNREADABLE
has no JSON line. Exit 0 is success; 1 is a refusal; 4 is unreadable state.
Every refusal names `/ship-models` as recovery — surface that.

| Operator said | Invoke |
|---|---|
| show / what am I using / current mapping | `show --harness claude` |
| set / pin / use X then Y for role Z | `set --harness claude --role <r> --model <id>` (repeat `--model` in escalation order) |
| reset this role / this harness / everything | `reset` for the whole mapping, or `reset --harness claude` with optional `--role` |
| what would spawn use | `resolve --harness claude --role <r>` (optional `--step N`, default 1) |

Harness is always `claude` (it is also the default when `--harness` is left out). Role is `orchestrator`, `builder`,
`reviewer`, `alternate-reviewer`, `scout`, or `exceptional`. A cell is an ordered
list. Step 1 is the everyday model; the next `--step` is the escalation. Past the
end, stop — do not substitute another role. `exceptional` is its own list, not a
rung that redirects other roles.

Pass the returned `model` as the `Agent` tool's `model` parameter. It is an alias, and Claude Code resolves it to that family's newest model.

Current values live in `show` / `resolve`, not in this skill. Do not paste a
model table here.

## After the script returns

- `SHOWN` / `RESOLVED` / `SET` / `RESET` — report the JSON in plain language
  (which cells are file vs default; whether the file was unlinked).
- `UNKNOWN_HARNESS`, `UNKNOWN_ROLE`, `CATALOG`, `FLOOR`, `SYNTAX`, `REFUSED` —
  do not retry with a guessed identifier. Tell the operator what was refused
  and that `/ship-models` is the recovery.
- `UNREADABLE` — whole-mapping `reset` (no flags) is the recovery. Do not run a
  scoped reset against a corrupt file.

Do not invent a model the script refused. Do not write the JSON by hand.
