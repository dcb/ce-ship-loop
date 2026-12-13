---
name: ship-loop
description: |-
  Autonomous phase-by-phase implementation loop for a planned feature. The
  driver locks the plan, enumerates its work-units, and ships them one at a
  time through the ship-unit skill — implement, review in a fresh context,
  root-fix, certify, commit — without handing control back between units,
  until the plan is fully implemented or a hard blocking decision only the
  user can make appears. Finishes with ce-compound and a single final
  accounting. Use when starting the build-out of a multi-phase plan and you
  want every phase shipped fully and reviewed in one autonomous run, with the
  mechanical churn kept out of the driver's context. It measures each round of
  agents and turns repeated work into tools for the project. Replaces the manual
  chain: ce-work observing ship-full → ce-code-review + root-fix until clean
  → ce-compound.
---

## Codex and Antigravity execution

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
  `skills.ship-loop-tools`, or from `QUALITY_TOOLS_DIR` when configured.




# /ship-loop — autonomous phased build, driver-owned judgment

You are the **driver**. You own only what spans units: the plan lock, the unit order,
the decision log, escalation, the run's lifecycle, and the final accounting. **One unit
at a time is `ship-unit`'s job** — read it at Step 3 and hand the unit to it.

**Resolve every skill named here against the host's available-skills list and invoke
that exact entry.** Some hosts namespace it (`compound-engineering:ce-plan`), and a
short-form guess that is not in the list fails. The names this skill uses are
`ship-unit`, `root-fix`, `ship-models`, `ce-compound`, and `ce-plan`.

## Autonomy contract — read this first

Invoking `/ship-loop` is the instruction to run the whole plan to completion **in one
turn, without handing control back**. Ending the turn *is* stopping. There are exactly
two ways this loop ends — and **neither is available while a worker is still active**;
wait on it in-turn first:

1. **Every remaining work-unit is shipped** — green, review-clean, committed — and
   `ce-compound` has run (unless `--no-compound`). Then release the run and give the
   final accounting.
2. **A hard blocking decision** that only the user can make and that you cannot route
   around. Then finish everything the blocker does not gate, release the run, and only
   *then* end the turn with the blocker stated in the `ship-unit` blocker format: plan
   section, concrete blocker, what you tried, two or three options with tradeoffs.

**A hard blocker is one of these, and nothing else:**

- a dependency, credential, or service missing from the environment that you cannot
  obtain, install, or substitute yourself;
- a plan that genuinely contradicts itself or the code, such that different readings
  produce materially different work AND the plan, the codebase, the repo's conventions,
  its docs, and memory do not settle which reading is right;
- a decision that is the user's by nature: pushing to or creating a remote, publishing,
  creating external resources, spending money, a security posture or data-model choice
  the plan explicitly left open, or destroying/overwriting work you did not create;
- no plan exists and the work is non-trivial — this skill executes plans, it does not
  author them; say so and stop, `ce-plan` comes first;
- the working tree has uncommitted changes to files this plan will touch and it is not
  clear whose they are.

**None of these is a blocker — keep going, do not end the turn:**

- finishing a work-unit, or wanting to show progress. A per-unit status report is the
  same interruption as a checkpoint, dressed as courtesy; every hand-back costs a full
  round-trip on work the user already told you to just do;
- context saturation, a long session, or "a good checkpoint before the risky phases".
  Manage context by delegation and clean-context reviews, not by stopping. The harness
  summarizes long context; each unit's commit carries its `Plan-Unit:` trailer and each
  decision goes in the log as you make it, so a summarized or resumed session picks up
  from git and the log with `--from-unit`, not from what you can still recall;
- "this unit is security-sensitive" — that decides *who implements it*, not whether the
  loop continues;
- "needs live credentials to fully verify" — verify everything that can be verified,
  record precisely what could not be and why, and continue;
- ordinary ambiguity — resolve it the way a careful colleague would, then **log it
  durably before continuing**. See the decision log below;
- a worker still running in the background — see the blocking wait below;
- a unit that keeps failing review — escalate, do not hand back;
- permission to commit — invoking this loop is that permission;
- **no git remote.** Run `git remote` once, before anything else. No remote means this
  run is **local-only**: make every commit the plan calls for and **skip every push, PR
  create/edit, and CI-watch action**. That is terminal, not an error, and it is not a
  question to put to the user.

When a hard blocker appears mid-plan: name it in one or two lines in the transcript,
then **continue with every unit it does not gate** and route around it where the plan
allows — build against an interface, keep the unit's tests, leave a `// TODO(<blocker>)`
naming the open decision, per `ship-unit`'s exception rule. End the turn only when
nothing unblocked remains.

## The in-turn blocking wait

**While any worker is active, never produce a final answer.** In Claude Code you spawn with the `Agent` tool. A foreground call returns the subagent's final report in-band. A background call — the default in an interactive session — delivers it as a completion notification in a later turn. Do not poll for it, and do not use `TaskOutput` (deprecated). Until every running agent has reported, end each message with a one-line status of what is running, never a closing summary. When a report arrives, integrate it and go straight into the next step or unit; a completed agent is not a stopping point.

**Record idle time in the decision log** so the run's efficiency is measurable rather
than asserted. One entry per wait is enough:

```
plan-guard.py log --run-id <id> --kind note --unit <U-ID> \
  --text "waited 4m12s on the U3 implementer" --because "Agent completion notification"
```

A run whose logged idle time reaches 15% of its wall clock is a run that is polling
rather than waiting; fix the wait, do not pad the log.

**If a run does strand, a one-shot nudge is the recovery — never a heartbeat.** A
single scheduled nudge can restart a stranded run, but a *recurring* schedule is actively
harmful here: occurrences pile up against a busy task and later fire as duplicate
continuation turns. Fix the stall with the wait above; don't paper over it with a timer.

## Inputs

- `$ARGUMENTS` is a plan file path (prefer `<root>/plans/…`) or a feature description. If
  it is a description and a matching plan file exists, read the plan.
- `--from-unit U7` — start at that unit's **stable U-ID**. U-IDs are never renumbered, so
  they survive plan edits; ordinal positions do not. Never address a unit by position.
- `--no-compound` — skip the final `ce-compound` step.
- `--no-guard` — run without the mechanical gates. Prose discipline only; use it when the
  plan has no U-IDs and you accept the drift risk. Say in the accounting that nothing was
  certified.

If no plan exists and the work is non-trivial, that is a hard blocker. Do not invent a
plan inline; this skill *executes* a plan, it does not author one.

<!-- ce-docs-root:start -->
**Resolve the CE artifact root `<root>` before composing any artifact path.**

- **Read** `docs_root` from `<repo-root>/.compound-engineering/config.yaml` only (`<repo-root>` = `git rev-parse --show-toplevel`). Do not read it from `config.local.yaml`. Unset -> `<root>` is `docs`, exactly as before.
- **Validate** a set value: a repo-relative directory whose real, symlink-resolved path stays inside the repo and is neither the repo root nor under `.git/`. Otherwise stop with an error naming `docs_root` and the value -- never fall back to `docs`.
- **Use** `<root>` as the sole artifact location: create it if absent, compose each path as `<root>/<subdir>` with this skill's own subdirectory, and never also read `docs`.
<!-- ce-docs-root:end -->

**Compound Engineering references** are under the active plugin’s `skills/` directory, for example `ce-work/references/<file>`. The controller discovers the plugin in Codex’s cache, Claude Code’s installed-plugin manifest or Antigravity’s global plugins. Use `SKILL_ROOT` to point the controller at a separate synced CE tree.

**The guard is a bundled controller, not advice.** `scripts/plan-guard.py` — resolve
`SKILL_DIR` to this file's directory — hashes the plan, extracts each unit's brief
*itself* so no one retypes a spec, refuses to mint a commit token until a conformance
verdict is clean, and installs a `commit-msg` hook so an uncertified commit is rejected
by git rather than by good intentions. Every refusal prints its own recovery command; a
refusal is a gate to satisfy, never a reason to end the turn.

## Step 1 — Resolve the delegation mode, once

Probe the harness once for the whole run and **name the mode in one line**: can you spawn
a subagent, and can you run shell commands? In Claude Code the spawn probe is concrete:
the `Agent` tool in your tool list means spawn yes, tier A. This decides whether reviews
are clean-context or inline, and the user has to be told which they got — a run whose
reviews were all inline is a weaker artifact than one whose reviews were fresh contexts,
and burying that is the dishonesty this skill exists to prevent.

Log it, then **carry the mode into every unit** so `ship-unit` does not re-probe per unit:

```
plan-guard.py log --run-id <id> --kind decision \
  --text "tier A: spawn yes, exec yes, hook yes" --because "run-wide delegation mode"
```

> **Pin the role per spawn, matched to the work.** `orchestrator` (you the driver),
> `builder` (spec-bound implementers), `reviewer` (clean-context review),
> `alternate-reviewer` (cross-provider review), `scout` (bulk grep/scan), `exceptional`
> (a named escalation list, not a redirect). Delegation buys **both** context isolation
> AND a right-sized model.
>
> **Role meanings, do not delegate critical code, missing-tier fail-closed, and
> cross-family review live in `ship-unit`.** Read that section at this step. Role →
> model is `/ship-models`: run `python3` on `../ship-models/scripts/ship-models.py` — resolve that path against the same skills root that holds this SKILL.md — `resolve --harness claude`, and **set the spawn model argument to that return.** Do not keep a mapping table here.

## Step 2 — Lock the plan and enumerate the units

1. Pick a run id (`<plan-slug>-<YYYYMMDD-HHMM>`) and run
   `plan-guard.py lock --plan <path> --run-id <id>`. It records the plan's sha256, the
   base `HEAD`, and the unit index — U-IDs, dependencies, declared files — so a plan that
   changes underneath the run is caught instead of silently followed. `RESUMED` means
   this run already existed with byte-identical content; `REFUSED` means the plan changed
   since the lock, and `relock --acknowledge "<reason>"` is the way through. Then
   `install-hook --run-id <id>` unless `--no-guard`.
2. Enumerate the units **by U-ID** from the lock output and write the list into the
   transcript as a short checklist — it is the loop's shape, for the user to read
   whenever they look — **and continue in the same turn.**
3. **Derive what is already shipped from git, never from the plan body.** Shipped units
   are those with a `Plan-Unit: <U-ID>` trailer in `git log <base>..HEAD`;
   `plan-guard.py audit --run-id <id>` reports coverage directly. **Skip any unit already
   done.** `--from-unit U7` starts there regardless — an explicit redo. If **every** unit
   is shipped, report "nothing to ship — plan complete", release, and stop. If the only
   remaining work belongs to another session (check the plan's coordination notes and
   memory), say so and stop rather than colliding.
4. Check git state. If on the default branch, branch first. Uncommitted changes to files
   **outside** this plan's scope are left alone — `ship-unit` stages by path. Uncommitted
   changes to files **inside** the plan's scope whose owner is unclear are a hard blocker.
5. Honor project guardrails: `make lint` boundaries, migration rules, the anti-stub
   discipline `ship-unit` opens with.

## Step 2b — Equip the run, before the first builder

Read `references/run-tooling.md` at this step. It is the owner of the rules below; this
is the list of what to do, not a second copy.

1. **The CPU budget.** Run `tools/bin/cpu cores` (under this skill's directory) and log
   it. Set `CPU_BUDGET` in `.plan-guard.conf` if the run must leave cores to something
   else on the host. If production shares the host, also set `HOST_HEALTH_CMD` there. From
   now on every multi-process job, yours or an agent's, goes through `cpu run --width N`,
   with the width counted over every level of parallelism. To keep cores free for
   production, set `CPU_AFFINITY` to the cores the run may use; every job is then pinned
   to them. The pool's size and pinning are fixed when it is first created (`cpu reset`
   changes them).
1b. **Check the heavy legs before any of them runs.** Run `plan-guard.py equip-check
   --run-id <id> --sample <a source file the plan changes> --measure`. It does three
   things:
   - It prints the real command of the mutation and coverage legs.
   - It refuses any leg that would run the whole test suite, or a selection it cannot
     classify. The fix is the project's related-tests commands (`MUTATION_TEST_COMMAND`
     with `{file}`, `COVERAGE_COMMAND` with `{files}`), or a stated `WHOLE_SUITE_REASON`.
   - It checks the pinning, and measures the cores a leg really uses against its tokens.

   `quality` refuses to record anything until this has passed, and again after those
   settings change. Read the printed commands yourself: a rule that is only written down
   is not kept.
2. **The project's tools.** Build the ones `run-tooling.md` section 2 lists that this
   project lacks: lookup, the impact-aware test runner, finish, the break-to-red helper,
   and a mutation adapter for any language without one. Also build the throwaway database
   pool if the project has a database (section 3). They are project code: they live in the
   project's tools folder, follow its conventions, and get a test each. Delegate the
   building to a `builder`, and review it as you would a unit.
3. **The brief template.** Write the brief header of `run-tooling.md` section 7, with
   the tool table, as a file. Every builder, reviewer and repair brief of the run starts
   from it.
4. **The order.** Run `plan-guard.py status --run-id <id> --order`. Units are worked in
   that order: the most dependents first.

A project that already has these from an earlier run reuses them. Check that they still
work, and go on.

**The plan file is read-only for the duration of the run.** Do not write status markers,
checkboxes, or "committed `<sha>`" notes into it: progress lives in git commits, the plan
is a decision artifact, and editing it invalidates the locked digest — the same rule
`ce-work` enforces (*"Do not edit the plan body during execution — progress lives in git
commits and the task tracker"*). The only sanctioned mid-run plan edit is a deliberate
scope change, through `relock`.

## Step 3 — Ship each unit through `ship-unit`

Then loop over the **remaining** units, from `--from-unit` if given, **without returning
to the user between units.**

**Invoke `ship-unit` per unit, in driven mode, passing the run id.** Read that skill at
this step — it owns the whole per-unit cycle: the anti-stub doctrine, the packet
re-anchor, implementation and its briefing, the clean-context review, the root-fix loop,
the conformance verdict, and the certified commit. **Do not restate any of it here and do
not work from a paraphrase of it.** A second copy of a rule drifts independently from the
original (`ce-plan/references/plan-sections.md:365`), which is the failure this loop
exists to prevent in code.

What stays yours, between units:

- **The order.** `packet` is the gate. It refuses a second unit while one is in flight
  (`IN_FLIGHT`), and it refuses a `--wave` whose declared files overlap or touch a
  package manifest, lockfile, or build config. Do not spawn a reviewer while another
  unit's implementer is still writing this checkout. A new unit gets a new worker; when a
  fix round reuses a builder is `ship-unit`'s Step 5.
- **Critical path first.** Among the units that are ready, take them in
  `status --order` order. The same order decides which review, repair or certification
  gets the next agent or the next CPU tokens. Never measure or certify a unit ahead of
  time while a unit higher in the order is waiting for a slot.
- **Every agent is recorded.** Before each review, repair, takeover or verify spawn,
  run `plan-guard.py spawn --run-id <id> --unit <U> --role <role>`. The review cap
  counts these records, not your file names, so a loop cannot hide under new names.
- **Files belong to one unit.** Builders `claim` each file before they create or change
  it, as `ship-unit` Step 4 says. A `CLAIM_CONFLICT` is settled when it is reported:
  - let the other unit commit first;
  - move the shared change into the unit that owns the file;
  - or release the claim with a logged reason.

  It is never settled at commit time. Builders running in parallel each get their own
  worktree (`run-tooling.md` section 6).
- **After each commit batch, the committed branch must stand alone.** In a clean
  worktree of `HEAD`, build from scratch: dependencies, a fresh database from the
  committed migrations if there is one, and the code loads. If it fails because a commit
  depends on something not committed, that is a defect of that commit. Fix it before the
  next unit starts.
- **Idle agents.** An agent that has reported nothing for 30 minutes and is not inside a
  `waitfor` or a recorded long job is stopped, and restarted with its brief and its diff
  so far. `status --order` raises an alert when one of the three units with the most
  dependents is ready (nothing it waits on) but has had no recorded event for
  `IDLE_ALERT_MINUTES` (default 20).

  It also raises an alert in three other cases:
  - a unit whose last result needs you (a loop stop, quality findings, a refusal) and that
    has had nothing done since (`DRIVER_ALERT_MINUTES`, default 10);
  - a job running longer than `LONG_LEG_MINUTES` (default 30);
  - a job using more cores than its tokens.

  Read the alerts after each report. Run long legs in the background and `waitfor` their
  result, so that a stopped certification wakes you instead of waiting unseen.
- **Fill the free slots.** After every agent report, count the agents still running. If
  work is ready and the CPU budget allows, start the next one in order.
- **Ambiguity that spans units.** Resolve it the way a careful colleague would — from the
  plan, the code, and the conventions — then log it durably *before* continuing (see
  below). A unit-local question belongs to `ship-unit`.
- **Escalation, not hand-back.** The review loop ends by rule, not by exhaustion. At most
  one full review and three reviews of the changes, and fewer when a loop signal fires.
  `ship-unit` Step 5 owns the severity gate, the round-1 lenses, the scoped re-reviews,
  the loop signals and the escalation ladder. When `findings` returns `LOOP_STOP`, follow
  its route:
  - `design-review`: you write the state table and fix against it yourself;
  - `escalate`: a takeover by the next step of the `exceptional` role in `/ship-models`;
  - `stop`: the unit stops, and its two lines go into the accounting.

  Do not grind the same brief, and do not return to the user. The same holds for
  `REPEATING` and for `quality` returning `ESCALATE`.

  The controller counts drift verdicts per unit too, and returns `ESCALATE` rather than
  letting the loop spin. Past that point the recorded exits are `override` with a reason,
  or raising `MAX_DRIFT_ATTEMPTS` in the repo's `.plan-guard.conf`.

  A stopped unit, or a plan that re-deriving shows to be wrong in a way that meets the
  hard-blocker definition, becomes a blocker. You still ship the other units first.
- **Which units are not delegated at all.** `ship-unit`'s Delegation section owns the
  criterion (correctness- and security-critical code stays with the orchestrator).
  Applying it is yours, per unit, before handing the unit over: a unit that meets it you
  implement yourself.
- **A one-line status entry per unit in the transcript is fine; a hand-back is not.**
  Move directly to the next unit in the same turn.

## Between rounds — measure, then improve the run

After each round of agent reports, run `run-tooling.md` section 1. In Codex and Antigravity, follow
its worker-report procedure. In Claude Code, run these steps in order:

1. Run `tools/bin/mine` on the round's transcripts, with `--compare` pointing at the
   previous round.
2. Act on every proposal: make the tool, fix the brief, make the hook rewrite the call,
   or move the wait to the background.
3. Log each action as a decision.
4. Check that last round's tools were adopted.

The miner is a script, so this costs one call and a short report, not your context.
Something that is merely slow counts as a defect too: the longest test files, the
slowest tool calls and idle agents are in the report next to the failures.

Also read `status --order` once per round. It tells you whether the units with the most
dependents are moving, and which ones wait, on what, and since when.

## The decision log

Every decision made under ambiguity goes in the log **as it is made**, not at the end:

```
plan-guard.py log --run-id <id> --kind decision --unit <U-ID> \
  --text "<what you decided>" --because "<why>"
```

The transcript is not a record — it is the first thing the harness compacts, which is why
decisions made in unit 3 get quietly re-litigated in unit 9. The log is append-only and
hash-chained, so it can be replayed and cannot be silently rewritten. **Never reverse a
logged decision without logging the reversal and its reason** — CE's rule for
user-settled decisions is *"not yours to improve"*; for your own prior decisions the bar
is lower but the record is mandatory.

## Step 4 — Compound (unless `--no-compound`)

Run **`ce-compound`** in the same turn to capture what was learned. The mechanical legwork
— context scan, related-doc search, classification — can go to a `scout`/`builder`
subagent (a real `Agent` spawn at `scout`, resolved via the sibling
`../ship-models/scripts/ship-models.py` as in Step 1 — **set the spawn model argument to that return**); the **synthesis and the written
solution file are yours**. Never let the durable artifact be drafted by a subagent
unreviewed.

**Then update the project review checklist** (`REVIEW_CHECKLIST` in `.plan-guard.conf`,
else `docs/review-checklist.md`; create it if absent). This step runs even under
`--no-compound`, because it is what makes the next run's round 1 catch what this run
found late:

1. Read every `findings` file of the run (`<run-dir>/U*-findings-*.json` and
   `<run-dir>/results/*findings*`) — a `scout` can list them and group titles; the
   classification is yours.
2. Group the blocking findings, and the non-blocking ones that recurred, into defect
   *classes* — "a refusal path writes no audit row", not "U4's reset route is unaudited".
   A class that appeared in two or more units, or in a late round of one unit, is a
   checklist candidate.
3. For each candidate: if a test or lint can catch it mechanically, write that guard
   instead (or log it as follow-up work) and do not add a checklist line. Otherwise add
   one line: the class, the check a reviewer runs, and the unit where it was found.
4. Keep the file under about 25 items. Merge overlapping items. Remove an item whose
   class has a mechanical guard now or that has not been hit in the last three runs. A
   checklist that grows without limit bloats every round-1 brief and stops being read.
5. An item guards the class, not one phrasing of it: write it so a reviewer can apply it
   to code that looks different from the original.

The checklist is a repo file, so its change is reviewable and shows in the accounting.

**A project with no checklist yet** starts from the classes that measured runs found most
often. Put them in the file at Step 2b, so the first round already checks them:
- states and events nobody thought through (what happens to X when Y arrives in state Z);
- an amount or a quantity counted twice, or not at all, on a retry or a partial failure;
- a test that cannot fail;
- trust in client input, and checks of who may do what;
- a wrong assumption about data that already exists;
- a refusal or error with no next step for the person who meets it.

## Step 5 — Read the record, release, then account

In that order, and the order matters.

**First read the record, because the accounting is built by reading, not by
remembering:** `plan-guard.py audit --run-id <id>` for coverage and file-level drift, and
`log --render` for the decision history. A final accounting reconstructed from a
compacted context is a plausible-sounding fiction; those two commands are the record.

**Then `release`, on every terminal path** — completion, hard blocker, or abandonment:

```
plan-guard.py release --run-id <id>
```

The `commit-msg` hook you installed rejects uncertified commits in the checkout the run
was locked from for as long as the run is active; commits in other worktrees of the
repository are not gated. Leaving it armed breaks the next commit someone makes in that
checkout, so the release belongs on the way out of *each* exit, not only the happy one.
`release` decides per hook file whether another run still needs it, so it is safe with
concurrent runs and worktrees.

**Release is the last controller call of the run. Never ship a unit after it.** The run's
state stays readable afterwards, so `packet`, `verdict` and `override` all still answer —
but the hook is gone, so nothing enforces the token they mint, and the audit cannot tell
a commit made under the gate from one made after it was removed. If work turns out to
remain, re-`lock` the run first (`RESUMED` on byte-identical content) and re-`install-hook`
before touching anything; that is the recovery, and a released run's commands are not.

`AUDIT_CLEAN` is the goal but **not** the only correct terminal state. An audit whose
findings are exactly the exceptions you deliberately took and recorded — an `override`,
an `allow-dependency` — is `AUDIT_DRIFT` **by design**: they count as drift so that they
get read. Do not loop trying to make such a run come back clean, and never take a second
exception to silence the first. Report each one and why it is there. Every *other*
finding is a real divergence to reconcile before you finish.

The accounting is the **only user-facing message of the run**. It contains:

- each unit shipped with its commit sha, plus everything `audit` flags — units with no
  commit, commits with no unit, uncertified units, files touched that the plan never
  named, files the plan named that were never touched, content that changed after its
  verdict;
- **the delegation mode from Step 1** — whether reviews were clean-context or inline, and
  any tier that fell back;
- every decision made under ambiguity, from the log, one line each, so the user can veto
  — including every `override`, `allow-dependency` and `relock` with its stated reason;
- review rounds and repairs per unit, from the spawn records. List every `LOOP_STOP`,
  with its signals, its route (design review, escalation and the model step used, stop)
  and how it ended. List the non-blocking findings accepted without a fix, and the
  findings moved to the later list, with the reason for each;
- what the run measured and changed about itself: the tools made from `mine` proposals
  and their adoption, brief lines added, and the totals of the last round's report
  (calls, tokens, test minutes, refusals, waits);
- what changed in the project review checklist;
- whether this run was local-only for want of a remote, and therefore what was not pushed;
- what could not be verified and why;
- failing tests or builds **reported as failing, with the output** — never dressed as
  done;
- per unit, the quality gauntlet results `ship-unit` Step 7 lists — rigor, kill rate,
  removals, dryer findings, CRAP breaches, skipped legs with reasons — read from
  `plan-guard.py status` and the log;
- the hard blocker, if any, in `ship-unit`'s format, with what remains gated by it.

Then output the completion token, **exactly once, as the last thing in the turn**:

```
<promise>DONE</promise>
```

It is the machine-checkable signal that this run finished rather than stalled. Emit it
only after the release and the accounting, never as a prediction, and never a second time
in the same run. A blocked run that has shipped everything unblocked and released still
emits it — the token marks the end of the turn's work, not the absence of blockers.

## Operating notes

- **Cite, don't restate.** Where `ship-unit`, `ce-work` or `ce-plan` owns a rule — the
  per-unit cycle, worker briefing and discipline, tree inspection, the result schema,
  plan immutability — read the owner at the step that needs it rather than working from a
  paraphrase here.
- **Delegation = context isolation AND cost.** Spend it on keystroke-heavy mechanical
  units where build/test churn would bloat your context, on a right-sized role. Ambiguity
  resolution and the final synthesis stay with you: the *judgment* is the deliverable, and
  your context is where the plan and the review history live. Spawn every agent with an
  explicit model, resolved per role, and with a reasoning effort matched to its work. In Claude Code both halves are live: one `Agent` spawn per unit, its final report as the return, never re-tasked for another unit — model from the sibling `../ship-models/scripts/ship-models.py resolve` as in Step 1; **set the spawn model argument to that return.**
- **Role meanings, critical-code, missing-tier, and cross-family review are `ship-unit`'s.**
  Role → model is `/ship-models`. Read those owners; this skill does not carry a second copy.
- **The turn is the whole plan.** Outside a wrapper there is no iteration boundary:
  unit → unit → unit until done or hard-blocked. Inside a relauncher wrapper (a
  ralph-style loop) the wrapper defines the iteration: ship one unit or a small batch and
  let it relaunch — the wrapper's boundary is the only place a turn ends between units.
- Honesty: a unit is not "done" until it is green AND review-clean. Autonomy never means
  claiming more than was verified.
