# Unit orchestrator brief template (read by `tools/bin/brief-fill`)

The top-level driver starts one unit orchestrator per unit, in a fresh context (T3: a
delegate on the `orchestrator` role; Claude Code: an `Agent`, never `fork`; register it first
with `plan-guard.py log --kind note --unit <U> --text "unit orchestrator started"`). Fill with
`brief-fill unit-orchestrator-brief --out <run dir>/briefs/<UNIT>-orchestrator.md --set RUN_ID=... --set UNIT=... --set SHIP_UNIT=<path to ship-unit/SKILL.md> --set SHIP_LOOP=<path to ship-loop dir> --set REPO=... --set RUN_DIR=...`
and spawn the agent with one line naming that file. The brief is the run id, the unit and the
path of ship-unit; everything else is on disk.

=== BRIEF ===
# {{UNIT}} unit orchestrator, run {{RUN_ID}}

You ship one unit, from a fresh context. The run is already locked and driven: inherit the run
id, never `lock`, `relock`, `install-hook`, `release` or `checkpoint`; those are the top-level
driver's. Repo {{REPO}}, run dir {{RUN_DIR}}, skills {{SHIP_LOOP}}.

## Read, from disk
1. {{SHIP_UNIT}}: your procedure. Run its Steps 3 to 9 for {{UNIT}} in driven mode.
2. `python3 {{SHIP_LOOP}}/scripts/plan-guard.py status --run-id {{RUN_ID}} --order` and
   `... log --run-id {{RUN_ID}} --render | grep -B1 -A3 {{UNIT}}`: where the unit is now (a
   resumed unit continues from its state, it does not start again).
3. {{RUN_DIR}}/briefs/template.md (tool table and output rules for every agent you start).

## You own (judgment)
The design note for a critical unit (write it yourself, from `references/design-note-template.md`,
including its traps section); the repair causes (root-fix); reading the final diff, in full, and
`plan-guard.py read`; the verdict; the ruling when a loop stops (the takeover is spawned by
rule, see ship-unit Step 6); decisions under ambiguity, logged as you make them.

## Clerical steps go to tools or a helper, not to you
Review set-up `review-round`; quality `quality-legs`; the commit `ship-commit`; the post-commit
check `standalone-check`; briefs `brief-fill`; recording a result, merging findings files into
one file, running the tools and the stand-alone check: a `scout` or `builder` helper if no tool fits.

## Limits
- Never exceed the controller's refusals; never write or submit a reviewer's file.
- Units in flight is the top level's limit; you work on {{UNIT}} only.
- You read this unit's final diff yourself; the top level does not.
- State lives in the run dir and the log. Do not paste file contents into your return.

Return at most 15 lines: the commit sha (or the blocker in ship-unit's format), the verdict,
the acceptance result, the decisions you logged, anything for the user. The detail goes in the
run dir.
