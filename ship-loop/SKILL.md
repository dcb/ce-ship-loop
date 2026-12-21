---
name: ship-loop
description: |-
  Builds a plan of any size autonomously, area by area, handing control back only
  on a hard blocker. Before anything is built, the driver checks the plan against
  what the user asked for (size, design, data access); a plan that does not match
  the request is a blocker, a plan that does is locked and built. Each unit goes
  through the ship-unit skill (design note, build, clean-context review, root-fix,
  acceptance on realistic data, the driver reads the diff, certified commit); each
  finished area is tested end to end by the driver before the next one starts. It
  measures each round of agents and turns repeated work into tools for the project.
  Finishes with ce-compound and one final accounting.
---

## T3 Code execution

When T3 Code's orchestration tools are available, read
[T3 delegation](references/t3-delegation.md) before probing the tier,
whichever harness leads. Use it for model selection, dispatch,
cross-provider review, the takeover and waiting. Lock the run with
`--delegation t3` (the controller then requires a takeover and its verify review
to name a provider other than the author's). Pass that mode and the live T3
capabilities snapshot to each unit orchestrator. A T3-delegated reviewer has a shell in
the shared checkout: its brief carries its key and it runs
`plan-guard.py submit --key` itself, for its findings and its verdict. The
driver never writes or submits a reviewer's file.

## Native Codex and Antigravity execution

Read this section before applying the Claude Code examples below. Load sibling
skills from the same installation and Compound Engineering references from the
active Compound Engineering plugin's skills directory. Run the same controller commands and
record the same artifacts, including results, findings and conformance.

- Probe for an authorized spawn tool, shell and git hook. With native
  `collaboration.spawn_agent`, tier A uses `fork_turns: "none"` and a self-contained
  message naming the repository, role, files and packet. Keep the shared checkout
  and file claims. Wait for the final report with the collaboration tools and
  validate it against the actual tree. For a repair that calls for the same
  worker, use `collaboration.followup_task`; every fresh review gets a new agent.
  If spawning is unavailable or disallowed, use tier B when the shell is available.
- A reviewer in any harness is keyed (`review-round`, or `spawn --role review`)
  and submits its own findings and verdict through its own shell with
  `plan-guard.py submit --key`; the driver never transcribes a report into a
  reviewer's file.
- Native Codex workers inherit the driver's model and effort. Skip the Claude
  `ship-models.py` commands and model flags. Report the actual model relationship
  in the accounting. If a distinct model is required for alternate review or a
  takeover, use the harness's supported delegation tool only when authorized
  with a specific model. If that model is unavailable, report the unit blocked
  at that step and continue any units it does not gate.
- In Antigravity, use `invoke_subagent` with the inherited workspace for tier A
  and include the role, repository, packet and file claims in the prompt. Use
  a fresh invocation for each independent review and `send_message` to reawaken
  the builder for a repair. Use the actual model tiers exposed by Antigravity.
  Apply the same tier B fallback and escalation rules above when required
  capabilities are unavailable.
- Use the harness's progress tool and shell calls for the controller.
  Resolve quality tools from the installed skills directory's sibling
  `skills.wonderful-ce-tools`, or from `QUALITY_TOOLS_DIR` when configured.

# /ship-loop: build a plan autonomously, area by area

You are the **driver**, the top level. You own what spans units: the plan check, the lock,
the order, the area checks, the decision log and the final accounting. **One unit is a
fresh `unit orchestrator`'s job**: at Step 4 you start one per unit (a new context; in T3 a
delegate, in Claude Code an `Agent`) and it runs `ship-unit` Steps 3 to 9 for that unit:
the design note, the build, the reviews, reading the unit's diff, the verdict and the commit.
You read its summary, not its files.

**Judgment and clerical steps.** The strongest model is spent only on judgment. Everything
clerical goes to a tool or, where no tool fits, to a `scout`- or `builder`-tier helper.

| judgment (the `orchestrator` role) | clerical (a tool, or a `scout`/`builder` helper) |
|---|---|
| the plan check and its cuts; the lock, order and area checks | recording a result (`plan-guard.py result`), merging a round's findings files into one |
| design notes of critical units; the cause of every blocking finding (root-fix) | filling a brief from its template (`review-round`, `brief-fill`) |
| reading the unit's final diff, `read` and the verdict | the review set-up (`review-round`), the quality legs (`quality-legs`) |
| rulings under ambiguity; what goes to the user | the commit (`ship-commit`), the post-commit check (`reaccept` or `standalone-check`) |
| the accounting and the review checklist | running measured rounds (`mine`), compound's legwork |

Resolve every skill named here against the host's available-skills list and invoke that
exact entry (some hosts namespace it, e.g. `compound-engineering:ce-plan`). The names used
are `ship-unit`, `root-fix`, `ship-models`, `ce-compound` and `ce-plan`.

## What this skill is for

The goal is working software that does what the user asked, built correctly, without the
user having to watch. A plan followed to the letter is not the goal: plans are written by
the same kind of agent that builds them, they grow, and a faithfully built over-sized or
wrongly designed plan is still a failure. So:

- **The plan is checked before it is trusted** (Step 1), against the user's own words.
- **"Done" means it works on realistic data**, through its real entry points, within the
  project's budgets. Tests that are thorough on tiny data prove much less than that.
- **Every unit's diff is read in full by its unit orchestrator** before it is certified. Agents' reports,
  including the output of your own scripts, are claims; the code is the evidence.
- **Nothing is passed to the user to test or review.** You build it, review it and test
  it. The user is asked only for decisions that are theirs, and for what needs hands
  (hardware, a real parcel, a login only they hold).
- **Each finished area is tested end to end by you** (Step 5) before the next one starts.

## Autonomy: the loop runs until done or hard-blocked

Invoking `/ship-loop` is the instruction to build the whole plan **in one turn, without
handing control back**: no status reports, no check-ins between units or areas, no
"good checkpoint" pauses. The turn ends in exactly two cases, and **never while an agent
you started is still working** (wait for it in-turn first, see below):

1. **Every unit is shipped**: compound, release, account (Steps 6-7).
2. **A hard blocker**, one of:
   - the plan check (Step 1) finds the plan does not match the request: built beyond it,
     short of it, or with a design that will produce defects the user would not accept;
   - a missing credential or service you cannot obtain or substitute;
   - a plan that contradicts itself or the code where the plan, code, docs and memory do
     not settle the reading;
   - a decision that is the user's by nature: pushing, publishing, spending money,
     external resources, a business rule nobody stated, destroying work you did not
     create;
   - uncommitted changes in the plan's files whose owner is unclear;
   - no plan for non-trivial work (`ce-plan` comes first).

   Name it in one or two lines when it appears, then **keep building every unit it does
   not gate** (build against an interface, keep the tests, leave `// TODO(<blocker>)`
   naming the open decision). End the turn only when nothing unblocked remains, with the
   blocker in `ship-unit`'s format: plan section, the blocker, what you tried, two or
   three options with their trade-offs.

Not a reason to stop: finishing a unit or an area, wanting to show progress, a long
session, context pressure (delegate, and rely on the log and git), a unit that keeps
failing review (climb the ladder), "security-sensitive" (it decides who builds, not
whether), permission to commit (invoking the loop gives it), no git remote (commit
locally, never push), ordinary technical ambiguity (decide as a careful colleague would
and log it).

**Waiting.** In Claude Code, background `Agent` calls report through completion
notifications. Do not poll and do not use `TaskOutput`. Until every running agent has
reported, end each message with one line saying what is running. Log each wait:
`plan-guard.py log --run-id <id> --kind note --unit <U> --text "waited 4m on the U3 builder" --because "completion notification"`.
If waits reach 15% of the run's wall clock, the run is polling: fix the wait.
The same holds inside every agent: a test run, a build or a CI wait of more than a minute is
started as a background command (Claude Code: `run_in_background`) and the message ends; the
harness calls the agent again when the command exits. `waitfor` is for a harness without
that notification: one call per job, never a loop of them.

## Inputs

- `$ARGUMENTS`: a plan file path (prefer `<root>/plans/…`) or a feature description with a
  matching plan file. No plan for non-trivial work is a hard blocker.
- `--from-unit U7`: start at that stable U-ID (never address a unit by position).
- `--no-compound`: skip `ce-compound`.
- `--no-guard`: no mechanical gates; say in the accounting that nothing was certified.

<!-- ce-docs-root:start -->
**Resolve the CE artifact root `<root>` before composing any artifact path.**

- **Read** `docs_root` from `<repo-root>/.compound-engineering/config.yaml` only (`<repo-root>` = `git rev-parse --show-toplevel`). Do not read it from `config.local.yaml`. Unset -> `<root>` is `docs`, exactly as before.
- **Validate** a set value: a repo-relative directory whose real, symlink-resolved path stays inside the repo and is neither the repo root nor under `.git/`. Otherwise stop with an error naming `docs_root` and the value -- never fall back to `docs`.
- **Use** `<root>` as the sole artifact location: create it if absent, compose each path as `<root>/<subdir>` with this skill's own subdirectory, and never also read `docs`.
<!-- ce-docs-root:end -->

**Compound Engineering is the `compound-engineering` Claude Code plugin.** A path cited as
`ce-work/references/<file>` (or `ce-plan/…`) is that file under `<installPath>/skills/`,
where `<installPath>` is recorded for `compound-engineering@compound-engineering-plugin` in
`~/.claude/plugins/installed_plugins.json`. `plan-guard.py` finds it on its own.

**The guard is a controller, not advice.** `scripts/plan-guard.py` (beside this file)
hashes the plan, cuts each unit's brief from it verbatim, takes findings and verdicts only
from the reviewers it registered, refuses a verdict until you have recorded reading the
final diff, refuses the next area until the last one was tested end to end, and installs a `commit-msg` hook so an
uncertified commit is rejected by git. Every refusal prints its recovery command.

What the controller cannot tell is whether a file was written by the agent it names. You
could write a verdict or findings file yourself and submit it with a reviewer's key. That
is a forged certificate, and so is a script that does it for you. Never do it. If a
reviewer's return is unusable, spawn a new reviewer.

## Step 1: check the plan against the request

Use [ship-plan](../ship-plan/SKILL.md) before locking. Reuse its check and reviews.
Keep its validated `<plan-slug>-tests.json` beside each multi-unit plan.
For multi-unit plans pass `--reviews <plan-slug>-reviews.json` to lock and changed
relock. The check at `<root>/plans/<plan-slug>-check.md` has four short sections.

- `## Request`: the user's own words of what they asked for, quoted, including the limits
  they set ("lightweight", "mostly what the old one did", "no new language").
- `## Size`: units, areas, and what the plan builds beyond the request: new tables or
  schemas, frameworks, infrastructure, rewrites of things that work, machinery (rule
  engines, trigger layers, values kept current by triggers, generic platforms). Compare it
  with the request in one sentence.
  Also here: every unit is **one operation end to end** (its statement, its handler, its
  tests) with a `**Size:**` estimate of at most `UNIT_MAX_LINES` (1,500) hand-written
  lines; a larger one is split in the plan. An area whose units are built side by side
  starts with a `**Kind:** contract` unit the others depend on: the API definitions,
  tables, error codes and signatures they share, and no behaviour.
- `## Design risks` records the review findings and their resolution.
- `## Cuts proposed`: what you would remove or defer so the plan matches the request, and
  what the user loses with each cut; `none` when it matches.

Then decide:

- **The plan matches the request** (no cuts proposed, no design risk left unsettled):
  lock it with the check (Step 2) and build. No question to the user.
- **It does not match**: that is a hard blocker. Change what you can settle from the
  user's own words and the project's rules (a design risk with an obvious right answer:
  fix it in the plan before the closure pass). What only the user can settle (cut
  a part they asked for, or build something far larger than they asked) goes to them as
  the blocker, with the check file and one question. A plan is not right because it is
  written down, and a yes to many small recommendations is not a yes to their total.

When the user has already approved this plan's size after a check, pass their words with
`--approval`. Skipping the check (`--no-plan-check "<reason>"`) is for a plan the user
wrote themselves or a one-unit change; it is logged and shown in the audit.

## Step 2: lock, equip, order

1. **Mode.** Probe once: an `Agent` tool means spawn yes (tier A); a shell means exec yes.
   Say the mode in one line and log it as a decision. Roles: `ship-unit`'s Delegation
   section. Role to model: run `python3` on `../ship-models/scripts/ship-models.py resolve --harness claude --role <role>`
   (path relative to this skill's folder) and pass the returned alias as the `Agent`
   call's `model`. Never cache the mapping.
2. **Lock.** `plan-guard.py lock --plan <path> --run-id <slug-YYYYMMDD-HHMM> --plan-check <file> [--approval "<the user's words>"]`,
   then `install-hook --run-id <id>` unless `--no-guard`. `RESUMED` = same plan, same run.
   `REFUSED` = the plan changed: `relock --acknowledge "<reason>"`. The lock refuses an
   area of more than `AREA_MAX_UNITS` units (default 12): split it in the plan (an
   `**Area:**` field per unit, or `## ` headings under `## Implementation Units`) so each
   area is small enough to finish and test end to end before the next one builds on it.
   A large plan is many areas, not large areas. The lock also refuses a unit with no
   `**Size:**` or one over `UNIT_MAX_LINES`, a review checklist over its limit (Step 6),
   and a plan it would misread: a unit-like heading it does not parse (`U8a`), a dependency
   on a unit the plan lacks (another plan's unit is `S2U4`, never a bare `U4`), a cycle.
   The reply lists the run's **gates** (`ci`, `design`, `candidate`, `size`, `checklist`,
   `freeze`, `lint`) and `skill_changed`: skill files that differ from the project's last run. If
   that list is not empty, register the change as a trial before the first unit ("Between
   rounds"). A run locked before a gate existed runs without it.
3. **What is shipped** comes from git (`Plan-Unit:` trailers, `plan-guard.py audit`),
   never from the plan body. Skip shipped units. The plan file is read-only during the
   run: progress lives in commits; a scope change goes through `relock`.
4. **Git state.** Branch off the default branch. Uncommitted changes outside the plan's
   files are left alone; inside them, with an unclear owner, they are a hard blocker.
5. **Equip** (`references/run-tooling.md` owns the details):
   - the CPU budget (`tools/bin/cpu cores`; `CPU_BUDGET`, `CPU_AFFINITY`, and
     `HOST_HEALTH_CMD` when production shares the host);
   - **the acceptance command** (`ACCEPTANCE_COMMAND`, `run-tooling.md` section 8): it
     runs a unit's real entry points on realistic data and checks the project's budgets.
     Build it now, for this project, and prove it both ways (it fails on a planted fault
     and passes on correct code) before any unit relies on it;
   - the project tools of section 2 (lookup, impact-aware test runner, finish, throwaway
     databases), built by a `builder` and reviewed by you;
   - **the commit check** (`CANDIDATE_CHECK_COMMAND`): the command CI runs for a push
     (lint, build, the fast tests; under ten minutes). `ship-commit` runs it on a clean
     checkout of the exact tree before every commit. Without it no unit starts
     (`CANDIDATE_CHECK_MISSING`); a project with nothing to run says why in
     `CANDIDATE_GAP_REASON`;
   - **CI**: ask the user once, with the plan check, whether the run may push its branch.
     Yes: push after every commit, and before the first unit when the branch is new. No:
     `CI_GAP_REASON=<their words>`. `packet` starts no new unit while the branch's newest
     finished CI run is red (`CI_RED`), while units are committed and CI never ran
     (`CI_NOT_RUN`), or while more than `CI_MAX_UNITS_BEHIND` (2) committed units have
     not been through it (`CI_STALE`). A red run is repaired before any other work, as a
     driver fix. State comes from `tools/bin/ci-status` (GitHub) or `CI_STATUS_COMMAND`;
   - `plan-guard.py equip-check --run-id <id> --sample <a file the plan changes> --measure`;
   - the brief template of section 7, as a file every brief starts from, and the
     templates in `references/` (`review-brief`, `design-review-brief`, `takeover-brief`,
     `unit-orchestrator-brief`, `role-briefs`, `design-note-template`), filled by
     `review-round` and `tools/bin/brief-fill`; each ends with "Return at most 15 lines; the
     detail goes in your result/findings file.";
   - the project review checklist (Step 6 says what goes in it).
6. **Order.** `plan-guard.py status --run-id <id> --order`: areas in plan order; inside an
   area, the units with most dependents first.

## Step 3: reuse reviewed decisions

Read the packet against the actual code. Record rigor before routing. Never invent business
rules. Bring unresolved owner decisions back. A changed requirement goes through plan review.

For a locked, approved ship-plan with closed reviews, the orchestrator runs
`plan-guard.py design-scope --run-id R --unit U --mode covered|focus --anchor "<exact unit passage>" --reason "<evidence>"`.
Cite the decision, matching implementation and acceptance checks. Keep this comparison
short. Do not copy the plan into another document.

- **DESIGN_COVERED**. Normal work fully specified and unchanged. Use the packet as the
  design note. Go straight to build. If the builder discovers a gap, stop and switch to focus.
- **DESIGN_FOCUS**. An open implementation question, material departure within scope,
  explicit security or required design review, or critical work (money, authentication,
  isolation, migrations, deletion). State the precise risk in the reason. Write only the
  affected decisions, failure cases and tests. The orchestrator owns critical notes.
  After restart add `--from-run OLD --design-note FILE` to reuse a clear focus review
  only for identical evidence, decision, note and clean commit.
  Use one independent specialist covering the affected lenses, more for distinct risks
  or a configured minimum. Keep all required code reviews.
- Without eligible evidence, use the full design-note template and independent data and
  failure reviewers, plus usability for visible changes. Trivial units remain exempt.

Review immutable notes. Pre-render each design-review-brief with dummy KEY and real inputs.
With umask 077 redirect `spawn --role design --design-note FILE` output directly into a
new private file. Fill the protected brief from it before removing it. Never print keys.
For an undelivered registration use `retire-spawn --design --spawn INDEX --reason WHY`
and replace it. Each reviewer submits their own findings.

Run `design-check --note FILE` before editing. DESIGN_CLEAR opens build. DESIGN_FINDINGS
gets one correction and one independent recheck of the findings and regressions only.
At DESIGN_ESCALATE the driver resolves outstanding issues before one final reviewer
(`spawn --resolution "<specific decision>"`). DESIGN_STOPPED holds the unit for the
owner. Never restart to clear findings.

Only with explicit owner approval, preserve the stopped note and run
`design-decision --run-id R --unit U --approval "owner's words" --resolution "agreed corrections" --note NEW`.
Register one independent reviewer of NEW with `--design-note NEW`. Check only those
corrections and regressions. Remaining blockers stop the unit.

## Step 4: ship each unit through `ship-unit`

Start a fresh **unit orchestrator** for each phase of a unit: a new context (T3: a delegate
on the `orchestrator` role; Claude Code: an `Agent`, never `fork`), whose brief is
[`references/unit-orchestrator-brief.md`](references/unit-orchestrator-brief.md) filled by
`brief-fill` with the run id, the unit, `ship-unit`'s path and one phase flag:
`--flag design` (Step 3, return the routing or review outcome), `--flag build` (Steps 4 to 6, until a clean
review round or a stopped loop), `--flag finish` (Steps 7 to 9). A coordinator costs its
context times its turns, so none lives longer than a phase; the next one starts from
`status` and the log, which hold everything the last one knew. Each returns at most 15 lines:
where the unit stands, the commit sha and verdict when there is one, the decisions logged
and anything for the user. State lives in the run dir and the log, never
in your context: after each report read that summary and `status --order`, not the unit's files.
What stays yours:

- **Units in flight are limited by `MAX_PARALLEL_UNITS`** (default 2), one orchestrator each.
  Raise it only with a logged reason. Parallel builders each get their own worktree
  (`run-tooling.md` section 6); files are claimed per unit. A unit starts beside another
  one only once its area's contract unit is committed (`CONTRACT_FIRST`).
- **A unit that outgrew its plan is split, not reviewed whole.** The first code review is
  refused above one and a half times `UNIT_MAX_LINES` (`UNIT_TOO_LARGE`): keep the part that
  stands alone, move the rest to a new unit and `relock`. `size-accept --reason` is for a
  unit that truly cannot be split, and the reason is on the record.
- **Every agent is recorded** with `plan-guard.py spawn` before it starts (the unit
  orchestrator does this for its unit's agents). Review and verify spawns return a key: it goes
  in that reviewer's brief and nowhere else.
- **The unit orchestrator reads its unit's final diff** and records it:
  `plan-guard.py read --run-id <id> --unit <U> --note "<what you checked>"`. The note says
  what it looked at: the data each statement reads, the states handled, what it would
  refuse. The verdict is refused without a read of the current content. You read a diff
  yourself only when a summary or the audit gives a reason.
- **After each commit, compound the unit** before the next unit's design note is written.
  Group the unit's blocking findings into defect classes and compare them with the earlier
  units' (`reviews/` in the run dir). A class seen in an earlier unit is a repeat: the guard
  was missing. For each repeat, add the cheapest check that fails on its own (a test, a lint
  rule, a shared helper, proven both ways) as a driver fix; only when no check can catch it,
  one checklist row under Step 6's rules. Log it with `log --kind decision`. Whether it
  worked is read from `metrics`, not from the text you added.
- **After every commit**, fixes included, the driver runs `tools/bin/reaccept --run-id R`
  when the shared test stack is free. Run it once at the start to establish the baseline.
  With direct inputs configured, the runner retries failures first, then fits checks
  by changed direct files per minute into the remaining commit budget. It prints each
  deferral with its cost and reason. Only the scheduled checks and failures hold the
  next unit commit. Split any single oversized direct check. Unknown times and repeated
  passes are refused. Pass an explicit owner decision as `--reason` for the audit.
  Without direct inputs, clear all owed checks except `REACCEPT_AREA_ENTRIES` before
  the next unit commit. Record a driver fix with `fix-commit`, then use `ship-commit --unit FIX-<n>`
  with the run and message file. The same candidate check applies.
  Without the two `REACCEPT_*` keys, keep using
  `tools/bin/standalone-check --units "<units committed so far>"` after each commit.
- **The unit cycle's tools** are one call each (`ship-unit` says where each is used):
  `review-round` (the diff, the interdiff and one keyed brief per lens), `quality-legs` (the
  quality legs and `quality.json`; it does not record), `ship-commit` (commit by path, with
  the trailers, refusing a path the unit does not cover) and the configured post-commit check. Do
  these steps by hand only when a tool refuses and says why.
- **CI changes get a CI lens.** When a unit changes CI configuration (workflows, pipeline
  or check scripts), its review also runs the `ci` lens (`review-round --lens ci`): every
  step proves something, nothing passes vacuously, caches and path filters are right, actions
  are pinned to full SHAs, permissions are the least that work.
- **Your context is the run's scarcest resource.** Read the unit orchestrators' summaries,
  not their files or transcripts. Batch steps into one call. A repeated ritual of five or more calls is a tool
  to make (`mine` proposes it).
- **Escalation, not hand-back, and no review loop.** After the third review round with
  blocking findings (`MAX_REVIEW_ROUNDS`, default 3), or at any earlier loop signal, the
  controller's route is `escalate`: a takeover by a different provider at high effort decides
  whether the design is the cause and redesigns it (`ship-unit` Step 6). No review and no
  repair is spawned until it is recorded. Do not grind the same brief.
- **Idle agents.** An agent silent for 30 minutes outside a recorded long job is stopped
  and restarted with its brief and its diff. `status --order` raises the alerts; read
  them after each report.

## Step 5: area check, then go on

When the last unit of an area is committed, push (when the run may) and wait for CI with
`waitfor`: the checkpoint is refused until a green CI run holds every unit of the area
(`CI_NOT_GREEN`). Then:

1. **Test the area yourself.** In a clean worktree of `HEAD`, run the acceptance command
   for the scheduled checks. With `REACCEPT_FULL_AT=run`, intermediate checkpoints
   require the same direct checks and failures as commits. Keep all deferred work
   visible in status. Once all units have landed, run `reaccept --run-id R --step-end`
   before the last plan checkpoint. Otherwise run `reaccept --run-id R --area` per
   area. Repeat the same sweep command after repairs. With direct inputs configured,
   only failed checks and checks whose direct files changed reopen. Omit `--units`
   below so the same checks run only once.
   Drive the area's paths end to end as a person would
   use them (the screens through a browser tool, the commands, the calls), on realistic
   data, in every form factor the project targets. Keep the evidence: screenshots, the
   numbers, the outputs.
   When the budget adapter already timed these targets, use the recorded minutes.
   Otherwise **time the CI in the same worktree.** `tools/bin/standalone-check --units "<the area's
   units>" --times <root>/plans/<plan-slug>-ci-<area>.tsv --prev <the previous area's .tsv>`
   runs every CI target (`STANDALONE_COMMANDS` is the list) and prints each one's seconds.
   Put the times in the area report. A target 20% slower than at the previous area
   (`SLOWER`), or over the project's `CI_BUDGET_SECONDS` (`OVER-BUDGET`; optional), is a
   finding for you with a proposed fix: a cache, a path filter, a split job, affected-only
   tests. Repair it like a unit, and time it again.
2. **Fix what it finds before going on.** A failure here is a defect of the area: find
   its cause (often between units, where no unit review looked), repair it as a unit
   would be repaired, and test the area again.
3. **Write the area report** to `<root>/plans/<plan-slug>-area-<area>.md`: what now works, with the
   evidence; what was measured (times, data read against data shown); the decisions made
   under ambiguity; the findings accepted without a fix; what is not verified and why.
4. **Record it and go on**, in the same turn:
   `plan-guard.py checkpoint --run-id <id> --area <name> --report <that file>`; the controller
   keeps a copy in the run as `areas/<name>.md`.
   The next area's units are refused until it is recorded. The reports go into the final
   accounting; nothing is shown to the user now.

`CHECKPOINT` in `.plan-guard.conf`: `area` (default) is the above; `user` also stops the
turn at each area for the user's decision (pass their words with `--approval`), for a
user who asks for that; `none` turns the area gate off. `EARLY_BUILD=on`, only on the user's
word, lets a later area's unit be **built** before the earlier areas are tested; the controller
then refuses its review, verdict and override until their checkpoints are recorded. Use it for
pieces that need nothing uncommitted (`allow-dependency` records each early start).
`AREA_GATE=dependencies` makes a unit wait only for the earlier areas that hold one of its plan
dependencies (directly or through other units); `order` (default) waits for every earlier area.
Start deferred checks after each commit in the background. Use the queue in `status`.
For deferred mutation use a clean detached checkout of the unit tip, with
`quality-run.py mutation --base <unit-base> --watch-ref refs/heads/<unit-branch>`
and the usual run, plan, repo, rigor and unit flags. The runner cancels when that
branch advances. Never mutate a checkout in use. Keep elapsed-time assertions exclusive. Report remaining
minutes, failures and gaps. `DEFERRED_HOLDS_CHECKPOINT=off` leaves unpaid checks in audit.

`MERGE_FREE_PATHS` (comma-separated globs; an entry ending in `/` is a folder) names files every
unit only adds to: a table list, a data map, an enum of error codes, a shared message catalogue.
With `GENERATED_PATHS`, these are never blocked by another unit's claim: each unit edits its own
worktree, and the later commit merges the additions and regenerates. Give each unit its own range
in an enum so two additions never take the same value.

**Claims give way by area and by parking**, so no unit waits on the driver for a file:
- A unit that stops to wait on another unit's commit runs `plan-guard.py park --run-id <id> --unit <U> --reason "<what it waits on>"`.
  Its claims then give way to any working unit that needs the file: `claim` and `result` release them on
  the record (`taken` in the answer, a logged decision) and the parked unit merges onto that unit's commit.
  Its own next `claim` or `result`, or `park --undo`, resumes it.
- A claim of a unit in a later area gives way to a unit of an earlier area the same way: the earlier
  area commits first under area gating anyway. The commit gate lets either through.
- A unit that still meets `CLAIM_CONFLICT` (the holder is working, in the same or an earlier area)
  writes its change as a patch in the run dir, reports it, and goes on with what is not blocked. The
  driver needs to act only on that report.

**A database or service the units share** (one test cluster for every worktree) is set up only by the
unit about to run its acceptance, right after the driver rebuilds it. A unit never applies its own
uncommitted migrations to a shared one: the next unit's set-up then fails on a gap, and acceptance gets
skipped or faked. Units test against databases they build from their own tree.

## When the user corrects you

A correction that names a class of defect ("queries in a loop", "it reads everything",
"you invented that rule") is the most valuable signal a run gets, and the easiest to
waste. In this order:

1. **Stop starting work.** Running agents finish their current file; nothing new starts.
2. **Find the cause, not the instance.** It is usually in the design or the process: the
   plan asked for it, a design note allowed it, a check could not see it, no review lens
   looked. Say which, with evidence.
3. **Find every instance** in all the code built so far, with a check proven both ways
   (it catches a planted case and does not flag correct code). Report the real count.
4. **Fix the cause first** (the design, the note template, the check, the lens), then the
   instances, area by area, each reviewed and accepted like any unit.

Do not answer with promises, new prose rules or more agents. Do not say it cannot happen
again unless a proven check now makes it fail. Apologies are not progress; the fix and
its evidence are. If the correction shows the plan is wrong, go back to Step 1 for the
remaining areas.

## Checks you build are code

Every check the run relies on (lint rules, speed or data-read checks, certification
scripts, self-tests) is proven both ways before use: it fails on a planted fault and
passes on correct code. A check that reports success while its tool reported errors is
the worst defect a run can have. A check's exception list is reviewed like code: each
line says why, and an exception list that grows during the run is a finding for you to
read, not a way to get green.

## Between rounds: measure and improve the run

**Three numbers per unit are the target**: blocking findings in the first code review per
1,000 lines added, hours from start to certified, and test minutes. The controller keeps
them from its own record: `plan-guard.py metrics --run-id <id>`, written to the project's
metrics folder at every `packet` and checkpoint, so they outlive the run and the next run
starts with a baseline. Read them once per round; report them at each area check.

**A process change is a trial, and a trial that does not measure better is undone.** Before
you change a skill's text, a brief, a check, the checklist or the config during a run:
`plan-guard.py trial --run-id <id> --name "<short>" --change "<what, where>" --metric <first_review_per_kloc|hours_to_clean|test_minutes> [--units 3]`.
`metrics` compares the units started after the change with the last ones certified before
it. `KEEP`: it stays. `REVERT`: undo it in the same round and log that; a change that did
not move its number is cost. At most three trials run at once (`TRIAL_LIMIT`): more, and no
number says which one worked. A change you cannot name a number for waits until the run ends.

**The skill is frozen while a run is going.** For an explicit owner-approved rollout,
hold new units, test separately, register one trial and use the same arguments with
`--join` for sibling locks. Preserve all submissions and resume after verifying hashes.
Otherwise nobody in the run edits the skill's files
(`SKILL.md`, the references and brief templates, the controller, the tools). A defect or an
improvement in the loop is logged (`log --kind note --text "skill proposal: <what>" --because "<the measure>"`)
and left for a separate session between runs, which makes at most three changes; each is a
trial in the next run. The controller holds the run to it: with skill files that differ from
the ones the run was locked with, or from the project's last run, no unit starts
(`SKILL_CHANGED`) until the change is undone or on trial.

For the cost of the run itself, `run-tooling.md` section 1: run `tools/bin/mine` on the
round's transcripts with `--compare`; it also writes the report's **Cost** section (tokens,
turns, median context and an estimated cost per model and per agent, and your share of the
total). Act on each proposal (a tool, a brief line, a hook rewrite, a background wait) and on
the driver-share one: over 35% of the cost is "move work out of the driver: batch steps into
tools, read summaries not files"; log each action, check that last round's tools were
adopted. Read `status --order` once per round.

## The decision log

Every decision under ambiguity goes in the log as you make it:
`plan-guard.py log --run-id <id> --kind decision --unit <U> --text "<what>" --because "<why>"`.
The transcript is compacted first; the log is append-only and hash-chained. Never reverse
a logged decision without logging the reversal. A decision that sets a business rule is
not yours to make: it is a question for the user.

## Step 6: compound, and the review checklist

Unless `--no-compound`, run `ce-compound` in the same turn. A `scout` may do the legwork;
the synthesis and the written file are yours.

Then, even under `--no-compound`, settle the project review checklist (`REVIEW_CHECKLIST`
in `.plan-guard.conf`, else `docs/review-checklist.md`; one top-level list item per row).
Group the run's blocking findings, and the non-blocking ones that recurred, into defect
classes, and for each class, in this order:

1. **A check.** If a test, a lint rule or a script can catch it, add that to the project's
   own checks, prove it fails on a planted fault, and write no row.
2. **A question.** If only a person reading a design note can catch it, write one row: the
   question a design reviewer answers, and where it was found.
3. **Nothing.** A rule that nothing checks and nobody is asked is not kept.

The list holds at most `REVIEW_CHECKLIST_MAX` rows (12): a new row replaces the one that
found least, and a row a check now covers is deleted. Over the limit no run is locked and no
unit starts (`CHECKLIST_FULL`). The classes every project starts from are the design
reviewers' lenses (`references/design-review-brief.md`) and the note template's traps; they
are not repeated in the checklist.

## Step 7: read the record, release, account

1. `plan-guard.py audit --run-id <id>` and `log --render`: the accounting is built from
   these, not from memory.
2. `plan-guard.py release --run-id <id>` on every terminal path. Release is the last
   controller call; never ship a unit after it (re-`lock` and re-`install-hook` first).
3. The accounting, the only long message of the run:
   - each unit with its commit, and everything `audit` flags (an `AUDIT_DRIFT` that is
     exactly your recorded exceptions is correct; report each);
   - the plan check (and the user's answer if it was a blocker); each area report;
   - the delegation mode, and whether reviews were clean-context;
   - every decision under ambiguity, one line each, so the user can veto it;
   - review rounds per unit, every `LOOP_STOP` and how it ended, each takeover with the
     provider, model and effort it ran on (or "same-provider: no second provider here"),
     whether the design was the cause, and its verify result; findings accepted without a fix and why;
   - acceptance results per unit and area: what was measured, on what data;
   - `plan-guard.py metrics --run-id <id> --record`: the three numbers per unit and their
     averages, and each process change on trial with its verdict and what you did about it;
   - failing tests or checks, reported as failing, with their output;
   - what could not be verified and why; whether the run was local-only.

Then output `<promise>DONE</promise>` exactly once, as the last thing, and only after the
release and the accounting.

## Operating notes

- **Cite, don't restate.** `ship-unit`, `ce-work` and `ce-plan` own their rules; read the
  owner at the step that needs it.
- **Delegation buys context isolation and cost.** Mechanical, spec-bound work goes to
  `builder` or a tool; judgment (the plan check, design notes, reading diffs, ambiguity,
  synthesis) stays with the `orchestrator` role: you for what spans units, the unit
  orchestrator for its unit.
- **Honesty.** A unit is done when it is reviewed, read by you, accepted on realistic data
  and committed. Report exactly that, and no more than was verified.
