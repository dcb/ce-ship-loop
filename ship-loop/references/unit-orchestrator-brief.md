# Unit orchestrator brief template (read by `tools/bin/brief-fill`)

The top-level driver starts one unit orchestrator per phase of a unit (`--flag design`,
`--flag build` or `--flag finish`; no flag: the whole unit), each in a fresh context (T3: a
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
1. {{SHIP_UNIT}}: your procedure, in driven mode, for {{UNIT}}.
@@if design
   **Your phase is `design`: Step 3 only.** Return when `design-check` answers `DESIGN_CLEAR`.
@@end
@@if build
   **Your phase is `build`: Steps 4 to 6.** The design note is reviewed; build from it as it
   is. Return when a review round is clean, or the loop stops.
@@end
@@if finish
   **Your phase is `finish`: Steps 7 to 9.** Read the final diff as someone who did not
   watch it being written.
@@end
@@if !design,!build,!finish
   Run its Steps 3 to 9.
@@end
2. `python3 {{SHIP_LOOP}}/scripts/plan-guard.py status --run-id {{RUN_ID}} --order` and
   `... log --run-id {{RUN_ID}} --render | grep -B1 -A3 {{UNIT}}`: where the unit is now (a
   resumed unit continues from its state, it does not start again).
3. {{RUN_DIR}}/briefs/template.md (tool table and output rules for every agent you start).

## You own (judgment)
Write critical notes yourself from `references/design-note-template.md`. Before building,
have the note reviewed until `design-check` answers `DESIGN_CLEAR` (ship-unit Step 3), and
check each note's traps and query inventory. For each risky write verify the competing
event, lock and connection order on both paths and older-server behaviour. Trace every
refusal from error number through web mapping to exact text and next action.
Own repair causes (root-fix), the full diff and `plan-guard.py read`, verdict and stopped-loop
ruling (ship-unit Step 6). Log decisions as you make them.

## Clerical steps go to tools or a helper, not to you
Use `review-round`, `quality-legs`, `ship-commit` and `brief-fill`. Tell the driver about each
commit and release the shared test stack. The driver runs `reaccept --run-id R` when free
(`standalone-check` if unconfigured). If acceptance is owed, report the named entries to
the driver before committing. A `scout` or `builder` helper can record results and merge findings.

## Target every check: proportion, not repetition (owner, 2026-12-15)
You are expected to judge what each check can still tell you. Before any step that takes more than
a few minutes, ask "what could this find that I do not already know?"; if nothing, skip it and log
why. Quality is held by aiming checks at what changed, never by re-running everything.
- **The builder checks itself before review.** Its brief says: before reporting, run the mutation leg
  scoped to the files it changed, 300 s at every rigor (the final quality leg runs the full box and reuses
  each file the cache already measured), kill each survivor with a
  test or list it as an equivalent with the reason, and show every new refusal red with `breakred`.
  Review is for design and behaviour, not for test gaps a tool finds unaided.
- **Round 1 lenses follow the diff**: correctness always; adversarial for critical; data access only
  if a statement or store access changed; security only if authentication, a trust boundary, secrets
  or external input changed; human factors only if a person sees it. Name the reason for each lens.
- **Rounds 2 and later**: one lens per finding class, scoped to the fix diff (the class that found it:
  logic to correctness, an attack to adversarial, a statement to data access). Never all lenses again.
- **Reruns cover only what the change can affect.** After a test-only change: mutation on the source
  files those tests cover, nothing else; reuse acceptance, dry and CRAP (mark them reused, from which
  sha). After a production change: the legs on the changed files, and the acceptance of the units
  whose paths include them. The mutation cache reuses unchanged files: never pass `--no-cache` unasked.
- **Equivalents in the controller's site format** (`file:line`, as the mutation leg prints it), so a
  recorded equivalent is never counted again as a survivor.
- **A small fix after the last review round** (a comment, a typo) waits for the driver's FIX commit
  after the unit commits; it never opens another round.
- **Budget your own time**: log each step's start and end; a step running past twice its expected
  time is stopped and reported, not waited on.

## Limits
- Never exceed the controller's refusals; never write or submit a reviewer's file.
- Units in flight is the top level's limit; you work on {{UNIT}} only.
- You read this unit's final diff yourself; the top level does not.
- State lives in the run dir and the log. Do not paste file contents into your return.

Return at most 15 lines: the commit sha (or the blocker in ship-unit's format), the verdict,
the acceptance result, the decisions you logged, anything for the user. The detail goes in the
run dir.
