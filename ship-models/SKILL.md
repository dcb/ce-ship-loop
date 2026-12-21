---
name: ship-models
description: |-
  Show, set, or reset ship-loop / ship-unit model routing. Use when the
  operator asks which model a role uses, wants to change orchestrator /
  builder / reviewer / alternate-reviewer / scout / exceptional mapping, or wants to reset routing to compiled-in
  defaults. Not for ordinary spawn — drivers call the bundled script's
  resolve command themselves.
---

# /ship-models — role-to-model routing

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
| what would spawn use in T3 | `resolve --harness claude --role <r> --t3`: for `alternate-reviewer` and `exceptional` the answer adds `provider_rule: other-than-author` and the resolver to run (`ship-loop/scripts/t3-review-target.py`); the alias is the fallback when T3 has no second provider |
| set a role on a T3 provider | `set --harness t3 --role reviewer --model antigravity:neon@high` (entry is `<driver>:<alias>[@<effort>]`; drivers `claudeAgent`, `codex`, `antigravity`; effort `low` to `max`) |
| resolve a T3 role to a delegate target | `resolve --harness t3 --role <r> --roster <saved orchestrator_capabilities JSON>`: returns `target` (`providerInstanceId`, `model`, `options`) for `delegate_task` |
| which family is this model | `family --model <slug>` |

Harness is `claude` in Claude Code and `t3` when the run delegates through T3 Code (`openai` and `pi` are the other hosts). Role is `orchestrator`, `builder`,
`reviewer`, `alternate-reviewer`, `scout`, or `exceptional`. A cell is an ordered
list. Step 1 is the everyday model; the next `--step` is the escalation. Past the
end, stop — do not substitute another role. `exceptional` is its own list, not a
rung that redirects other roles.

In T3 the provider is a second dimension for `exceptional` (the takeover after three review rounds) and
`alternate-reviewer`: a provider other than the author's, chosen from the live T3 catalog by
`t3-review-target.py`. A harness with one provider (plain Claude Code, native Codex) keeps its per-harness
default and the accounting says the takeover was same-provider.

A `t3` cell holds aliases and an optional effort, never model ids: the live catalog supplies the id at resolve time. With no catalog file, or an alias the catalog does not list (`NO_MATCH` names the `search` call to re-run), resolve refuses; an effort the model's options do not accept refuses too.

For native Claude Code, pass the returned alias to `Agent` for that family's newest model. In T3, supply the current catalog restricted to accounts allowed for this task. Resolve at each dispatch, including repairs. The newest enabled version across eligible instances wins, with catalog order breaking ties. Pass the returned `target` to `delegate_task`. Keep exact versions in execution records only.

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
