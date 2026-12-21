---
name: ship-unit
description: |-
  One certified unit, end to end: design note → build (no stubs, no invented
  rules) → clean-context review whose reviewers submit their own findings and
  verdict → root-fix → acceptance on realistic data through the unit's real entry
  points → quality legs (mutation and CRAP block only critical code) → the driver
  reads the final diff → certified commit. Runs driven by /ship-loop (inheriting its
  run-id) or standalone on one feature, where it writes a one-unit plan, locks it,
  and releases the lock on every exit. Use when implementing one unit, phase or
  feature that must be shipped fully, reviewed in a fresh context and proven to work.
---

## T3 Code execution

When the driver selected T3 Code or the standalone thread exposes its
orchestration tools, read [T3 delegation](../ship-loop/references/t3-delegation.md)
from the sibling `ship-loop` installation. In driven mode inherit the recorded
tier and capabilities. In standalone mode discover them from the current T3
thread. Use the T3 route for the alternate review lens and any required
cross-provider re-check. Keep the controller commands and output schemas below.
A T3-delegated reviewer gets its key in its brief and runs
`plan-guard.py submit --key` itself, for its findings and its verdict; you never
write or submit a reviewer's file.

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
- A reviewer in any harness is keyed and submits its own findings and verdict
  through its own shell with `plan-guard.py submit --key`.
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

# Scope: fully inside it, nothing outside it

The scope was settled when the plan was checked against the user's request (`ship-loop` Step 1).
Inside it, **ship it fully**; outside it, **add nothing**. A builder never cuts scope and
never widens it.

**Forbidden inside the scope** (any of these = stop and re-read this section):

- a placeholder where the scope asks for behaviour: `{collected: 0}`, `[]`, an empty
  struct, `501 Not Implemented`, `// TODO: implement`, `panic("not implemented")`, a
  constant standing in for a computation;
- comments that defer in-scope work ("left to a future pass", "simplified port", "happy
  path only", "covering the common case for now");
- doing the easy providers or cases and skipping the hard ones the scope lists;
- silently dropping a derived value because deriving it is hard.

**Forbidden outside the scope:**

- **an invented business rule**: a limit, an amount, a permission, a state change, a
  required step that neither the plan, the design note nor the user stated. Where the
  brief is silent on a business rule, stop and report it as a question; do not choose;
- infrastructure, abstractions or "while I'm here" changes the design note does not ask
  for.

Where the brief is silent on a technical detail (a name, a file layout), follow the
project's conventions and record the choice in the result.

**A real blocker** (missing credential, a library you cannot resolve, a schema object the
note assumes that does not exist, a service not yet built) is reported in this format:
the plan section; the blocker, concretely (error, missing variable, symbol); what you
tried; two or three options with their trade-offs. Never ship a stub and continue. In
standalone mode `release` the run before you print it (Step 1). Driven mode returns it to
the driver, not to the user.

The only exception: the user says in this conversation "skip X", "stub Y" or "defer Z".
Then leave `// TODO(<their decision>)` naming it.

# Test discipline

Every builder and reviewer brief quotes this section verbatim.

- **R1.** Every test traces to a plan scenario, a row of the design note's state table, an
  acceptance example, or a defect found in review. A test with no such source is not
  written.
- **R2.** One test per behaviour; variations of one behaviour are one table-driven test.
- **R3.** Setup repeated across tests is extracted into named builders or shared fixtures
  before review, and held to the same duplication standard as production code.
- **R4.** Do not test framework or library behaviour, constants, mocks, or the immutability
  of fixtures.
- **R5.** A fix adds a new test only when no existing test or table is the right home.
- **R6.** Redundant tests and duplicated setup may be reported as findings whose fix is
  deletion. A "missing test" is blocking only when it names an untested plan behaviour, a
  state-table row, or a surviving mutant in critical code.
- **R7.** Test support used by more than one area (rigs, factories, seed rows, database
  setup) lives in the project's shared fixtures, not in a copy per area.
- **R8.** On edits run affected logic/component tests and focused real checks for changed
  boundaries (browser focus, layout, accessibility, storage, concurrency). Expand on uncertain
  impact. Run the full browser/accessibility matrix at feature completion and regression
  before release. Earlier explicit requirements always stand.
  Test ordinary behaviours directly, including negative cases. Require failure proof per
  distinct critical safeguard (authority, privacy, integrity, recovery, safety, test gates)
  and wherever explicitly required. Prefer the actual pre-fix assertion failure then pass.
  Otherwise break only that safeguard at its enforcing layer. Never multiply one proof by
  variant or reviewer. Keep required independent checks and mutation.
  For polls, streams and locks, assert observable progress (such as an advancing
  cursor), bound waits and guarantee cleanup on failure. Compilation errors and
  watchdog timeouts leave a mutation unresolved and cannot prove an assertion.
- **R9.** Tests on tiny data do not prove data access. Volume, data read and time are
  proven by the acceptance check on realistic data (Step 7), never by a unit test.

These replace CE's instruction to supplement every scenario category and the testing
reviewer's demand for a test per new branch.

# Step 0: probe the tier, and say which one you are in

First action of the unit. Probe, then state the tier in one line and log it as a decision:

| tier | spawn | exec | how the unit runs |
|---|---|---|---|
| **A** | yes | yes | in Claude Code, one non-fork `Agent` spawn per role, never `fork`: `subagent_type` `"ship-builder"`, `"ship-reviewer"` or `"ship-scout"` (the skill's own agents, with only the tools the role needs) where the session lists them, else `"general-purpose"` |
| **B** | no | yes | build and review **inline**; the review is a re-read of packet + diff **from disk** |
| **C** | no | no | prose discipline only; **not certified**, and say so |

Tier B does not skip the review or the verdict; it changes where they happen, and the
accounting says the reviewer was not a fresh context. Tier C has no packet, token or hook:
hand back a diff and an honest note that no gate applied. If you find the `Agent` tool
was available after units ran in tier B, switch to tier A and have those units reviewed
by a clean-context reviewer before the accounting, reported as reviewed after the fact.

# Delegation: roles, critical work, missing tier, model

This section is the owner; `ship-loop` cites it. `/ship-models` owns only role → model.

- **`orchestrator`**: judgment only. The top-level driver (plan check, order, area checks,
  accounting) and, per unit, a fresh **unit orchestrator** (design notes, repair causes,
  reading the diff, the verdict, ambiguity). Clerical steps are not its work: they go to the
  tools (`review-round`, `quality-legs`, `ship-commit`, `standalone-check`, `brief-fill`) or to a
  `scout`- or `builder`-tier helper (recording a result, merging findings files, filling a
  brief, running the stand-alone check).
- **`builder`**: builds to the packet and the design note; writes tests; applies fixes the
  driver decided. Never designs.
- **`reviewer`**: clean-context review.
- **`alternate-reviewer`**: a different model family from `reviewer` where the harness has
  one; in Claude Code, a different Claude model, and the accounting says so.
- **`scout`**: bulk search, mapping, log scanning; a small model is allowed.
- **`exceptional`**: a named escalation list, resolved on purpose, never a redirect. In T3 it
  is also a provider: the takeover runs on a provider other than the builder's and the
  recurring reviewers', at high reasoning effort (`ship-models.py resolve --role exceptional --t3`,
  then `t3-review-target.py`); in a harness with one provider it falls back to this list on the
  same provider and the accounting says so.

**Critical code** (money, authentication, data isolation, schema migrations, anything that
deletes) has rigor `critical`: the unit orchestrator writes its design note, the
`alternate-reviewer` lens is mandatory, and the unit orchestrator reads every line of its
diff before `read`. A builder
may type it, from that note.

**A missing or exhausted role fails closed**: no substitute role, no silent fallback; say
so in the accounting; recovery is `/ship-models`.

**Resolve, then spawn.** In native Claude Code the harness is `claude`. In T3 follow the T3
delegation reference. Resolve each dispatch against the current catalog with
`ship-models.py resolve --harness t3 --role <role> --roster <file>` and pass the
returned `target` to `delegate_task`. The cross-provider rule stays: for `alternate-reviewer`,
takeover and verify, if that target is the author's provider use `t3-review-target.py`. In native
Codex or Antigravity use the host tool instructions above.
Outside T3, run `python3` on `../ship-models/scripts/ship-models.py resolve --harness claude --role <role>`
(path relative to this skill's folder; `--step N` only to walk that role's own list, and
log it) and pass the returned alias as the `Agent` call's `model`. Do not cache the
mapping, do not set `SHIP_MODELS_PATH`. A resolve refusal is fail-closed.

# Step 1: driven or standalone

**Driven**: `/ship-loop` started you as the unit's orchestrator with a `--run-id` and the
unit (`ship-loop/references/unit-orchestrator-brief.md`). Inherit the run id. Do not `lock`,
`install-hook` or `release`. Own Steps 3–9 in one context. On handoff check `status` and
the log. Resume outstanding work only. Respect bounded briefs (`design` Step 3, `build`
Steps 4–6, `finish` Steps 7–9). Report in at most 15 lines.

**Standalone**: a person invoked you on one feature.

- If `$ARGUMENTS` names a plan with `### U<N>.` units, lock it as it is and pick the unit.
  A plan of more than one unit that the user has not approved gets `ship-loop`'s plan
  check first.
- Otherwise write a one-unit plan (Step 2), and lock it with
  `--no-plan-check "one-unit plan written from the request"`, then `install-hook`.
- **`release` on every terminal path** (success, blocker, abandonment):
  `plan-guard.py release --run-id <id>`. An armed hook breaks the next unrelated commit.

# Step 2: standalone plan (skip in driven mode)

Write `<root>/plans/<YYYY-MM-DD-HHMM>-<slug>-plan.md` with this shape (the controller
parses it; both frontmatter keys are required):

```markdown
---
artifact_readiness: implementation-ready
execution: code
---

# <Feature> — one-unit implementation plan

## Goal Capsule

<What exists now, what will exist after, and why, in the user's words where possible.>

## Implementation Units

### U1. <Title>

**Goal:** <one sentence: the observable outcome>
**Size:** <n> lines
**Dependencies:** none
**Files:** `<path/one>`, `<path/two>`
**Approach:**
1. <step>
**Test scenarios:** <what proves it works, in observable terms>

## Verification Contract

<The exact commands that must pass, including the acceptance command for this unit.>

## Definition of Done

<What "done" means, in terms a reviewer can check.>

## Scope Boundaries

Non-goals: <what this deliberately does not touch>

### Deferred to Follow-Up Work

<Adjacent work that came up and is NOT in this unit.>
```

`Size` is the hand-written lines the unit adds, tests included: over `UNIT_MAX_LINES`
(1,500) it is more than one unit, and `ship-loop` builds it. An empty `Files:` list gets one concrete question to the user (name the two or three
candidate paths). A non-empty `missing_sections` from `packet` is a hard blocker: fix the
plan, never invent the missing section.

# Step 3: packet and design note

```
plan-guard.py packet --run-id <id> --unit <U-ID>
```

The controller re-checks the plan digest, the dependency order, the area checkpoint, and
writes the unit's brief by copying the plan verbatim. **Read the packet from disk now**,
even if you think you know the unit: a remembered spec is the drift. Refusals print their
recovery: `BLOCKED` (unmet dependency; `allow-dependency` only for a deliberate order,
audited), `CHECKPOINT_NEEDED` (the previous area has not been tested end to end yet, `ship-loop` Step 5),
`ESCALATE` (drift budget spent: take the unit over, or it is a blocker), `CI_RED`, `CI_NOT_RUN`,
`CI_STALE` and `CANDIDATE_CHECK_MISSING` (`ship-loop` Step 2 item 5: the branch's CI is repaired or
caught up, and the commit check is set, before a new unit starts; report them to the driver).

Follow ship-loop Step 3. Record rigor and compare the packet with the implementation.
For approved, reviewed plans use `design-scope`. DESIGN_COVERED uses the packet itself
as the note. DESIGN_FOCUS reviews only the outstanding decision or risk. Without eligible
evidence use full review. Critical units always require independent review. Carry forward
existing findings. A correction gets one focused recheck, then driver resolution and a
final check. Report DESIGN_STOPPED to the owner. Never waive a code review.

# Step 4: build

**Tier A**: spawn a `builder` (resolved as above) with the `Agent` tool
(`subagent_type` as in Step 0), never `fork`. Fill every builder brief through
`brief-fill` as in `ship-loop/references/role-briefs.md`. Include the run template and:

- the packet path and its contents, verbatim; the design note path; never the spec in
  your own words;
- the planned line count. After the first tested operation check
  `status --run-id R --workload`. Explain overruns before expanding scope. Reuse
  existing setup. Keep shared tool changes visible to review. Count outstanding
  fixtures, adapters and failure tests against the remaining review allowance.
  Compare measured setup plus the remaining cases with the locked budget before
  expanding a test matrix. When either cannot fit, report the measured gap and
  preserve all required cases. Use `ship-checks --forecast` for serial batches
  when the runner lacks a projection. See run-tooling §2.
- the Scope and Test discipline sections above, verbatim;
- the project checklist path and matching rows as requirements. Carry the open-items list
  from brief to brief and in each result until closed. For every held patch, missing route,
  unallocated number or outside dependency give owner, required approval or allocation,
  exact closing check and disposition. Write “none” if empty;
- "Follow the packet and cleared note. Stop on contradictions or missing business
  rules with evidence. Implement directly without subagents.";
- **claim before you write**: `plan-guard.py claim --run-id <id> --unit <U> --file <path>`
  before creating or changing a file. Claims of parked units and of later areas give way by
  themselves (`taken` in the answer). A `CLAIM_CONFLICT` that remains means a working unit owns
  it: write that change as a patch in the run dir, report it, and go on with what is not blocked;
- **where to work**: a separate worktree for parallel units;
- **self-check before review**: the mutation leg scoped to the files it changed (300 s at
  every rigor; the final quality leg runs the full box and reuses what the cache measured); kill each survivor with a test or list it as an equivalent in
  the controller's `file:line` format with why. For R8 deliberate probes use
  `breakred FILE --old X --new Y --copy --ran LINE --assert TEXT -- CMD`.
  Check existing output for the exact target and absence of the failure message first.
  Record safeguard, failing assertion and restored pass. For races record competing operation, observed wait
  at the intended lock and committed results in both orders;
- **before reporting**: run affected tests through the impact-aware runner, exercise the
  changed real boundary and run the project's finish tool. Step 7 owns full acceptance.
  Run it early too when required by the plan or project, when changing or diagnosing
  acceptance itself, or when the necessary proof cannot run separately. Count checks
  inside finish once. Return commands, scope, timings, failures and the measured query
  inventory (design note §1) in the result's evidence;
- the closing line: "Return at most 15 lines; the detail goes in your result/findings file."
  (every brief you write ends with it: builder, repair, review, takeover, verify, scout);
- the return shape: `ce-work/references/implementation-result-schema.json`, enforced by
  `plan-guard.py result`. Files outside the declared ones are reported as
  `scope_expansion`, never committed quietly.

**Slices.** After each slice, get one advisory correctness check of its diff from
the alternate reviewer (review-brief, no key or verdict). Resolve findings before
continuing. Step 5 still covers the full unit.

**Park while you wait.** When the unit cannot go on until another unit commits, run
`plan-guard.py park --run-id <id> --unit <U> --reason "<what it waits on>"` before ending your turn,
so its claims give way to the units still working. Its next claim or result resumes it; it merges
onto whatever took its files.

Record the result with `plan-guard.py result --run-id R --unit U --file FILE`.
Check actual paths, reuse, prior defects, access inventory and open items on the combined diff.
Resolve gaps before review. Run `plan-guard.py builder-check --run-id R --unit U` for IDs
and row formats. Submit one combined JSON via the same command with `--file FILE`.
Use `checks` rows for each requirement, decision and case including unnamed variants.
Group IDs only for identical evidence. Give `reuse` and `regressions` as specific
observations or reasons inapplicable. Use `equipment` rows for approved inseparable
runner changes, otherwise []. Include `--lens ci` when required. Recheck affected rows in
repair results. The controller checks references, reviewers check behaviour.
A new test or fixture beside a declared file, and files matching
`AUTO_ALLOW_GENERATED`, are accepted and listed by the audit; an edit to an existing test
never is. **`SCOPE_EXPANSION` halts the unit**: authorize it with a logged decision, or
re-brief without it.

Worker discipline is `ce-work`'s: read `ce-work/references/execution-strategy.md` at this
step (the bounded packet, a fresh worker per unit, the orchestrator inspects the tree).
`packet` returns `IN_FLIGHT` when the run's limit of units in flight is reached.

**Tier B**: you build, under the same rules, and write the result JSON yourself.

# Step 5: review in clean contexts; reviewers submit their own results

**Register each reviewer first**: `plan-guard.py spawn --run-id <id> --unit <U> --role review`
returns a **key**, or `UNIT_TOO_LARGE` when the unit grew past one and a half times
`UNIT_MAX_LINES` (`ship-loop` Step 4: split it and `relock`, or `size-accept`). Put the key in that reviewer's brief and nowhere else. One call does the
whole round's set-up: `tools/bin/review-round --run-id <id> --unit <U> --round <N> --lens <L> [--lens <L>...] [--model-note TEXT]`
writes `reviews/<U>-r<N>.diff` (the unit's diff against `HEAD`, untracked files included,
`GENERATED_PATHS` left out) and, from round 2, the interdiff against the last round; it
registers each lens with `spawn --role review` and writes one brief per lens
(`references/review-brief.md` in `ship-loop`) holding that lens's key and nothing of the
others. Lenses: `correctness`, `adversarial`, `data-access`, `security`, `human-factors`, `ci`.
Use `spawn` by hand for repair, takeover and verify. The reviewer itself submits:

```
plan-guard.py submit --run-id <id> --unit <U> --key <key> --kind findings --file <its findings json>
plan-guard.py submit --run-id <id> --unit <U> --key <key> --kind verdict  --file <its verdict json>
```

You never write or edit a reviewer's findings or verdict. You merge the round's
submissions into one findings file for `plan-guard.py findings`; the controller refuses a
merge that drops or downgrades a submitted finding (you may add findings). A reviewer
that returns with zero tool calls did not read the code: spawn a new one.

Each reviewer gets the packet, the design note, the diff, the Test discipline section and
the review checklist. **Round 1 runs every lens that applies, in parallel**, each a fresh
context:

- `reviewer`, **correctness and conformance**; it submits the verdict:
  `{"unit":"U1","plan_digest":"<from the packet>","verdict":"conforms|drift","extra_work":[…],"missing_work":[…],"notes":"…"}`
  (both arrays always present: extra and missing are different drifts);
- `alternate-reviewer`, **adversarial**: the input or state that defeats it; mandatory for
  critical code;
- **data access**, when the unit adds or changes any access to a database or other store:
  the reviewer runs the store's own plan or explain tool for every changed statement on
  realistic volume and reports data read against data returned, fields read against fields
  used, any access inside a loop or a function called per row, and any work list that
  reads closed history. Each is `high` whatever its cost on test data;
- **security**, when the unit touches authentication, trust boundaries, secrets, data
  isolation or external input;
- **human factors**, when the unit has a person-facing surface: every message true in every
  state, a refusal keeps what was typed and says what to do next, a destructive action can
  be undone or is confirmed;
- **CI**, when the unit changes CI configuration (workflows, pipeline or check scripts):
  every step proves something and nothing passes vacuously, caches and path filters,
  actions pinned to full SHAs, least permissions.

Every finding carries `severity` (critical|high|medium|low), `reachable` (false when the
scenario needs input or state no real install produces), `origin` (`fix` when caused by
the previous round's fix, else `pre-existing`), and where useful `flow` (the user-visible
flow it is in) and `neighbor` (a repair broke the code next to it). Redundant tests are
one finding, severity `high`, title starting `near-duplicate:`.

**Blocking** = critical, high, or reachable medium, with a concrete scenario that can be
written as a failing test. The rest goes to the later list (the decision log, kind
`note`) with its reason; a pre-existing defect outside this unit's flows becomes its own
repair item with a next step, first in the queue if it harms people, money or data now.

Record each round: `plan-guard.py findings --run-id <id> --unit <U> --file <merged json>`.
`FINDINGS_CLEAR`: go to Step 7. `FINDINGS_NONBLOCKING`: fix or log each, verify, Step 7,
no re-review. `FINDINGS_RECORDED`: root-fix (Step 6), then a round-2 review.
`REPEATING`/`LOOP_STOP`: Step 6.

**Rounds 2 and later verify the fixes**, they do not re-sweep. A new clean-context
`reviewer` (spawned and keyed the same way) gets the previous findings with the cause and
fix of each, the fix diff, the flows it touches with "what other state reaches this
line?", the changed functions with their callers, callees and sibling paths, and what
earlier rounds already read. Do not add new questions to a re-review: they belong in round
1 or the checklist.

**Tier B**: review inline from the packet and the diff on disk, write the findings and
verdict files yourself, submit them with a key from `spawn`, and say in the accounting
that the reviewer was not a fresh context.

# Step 6: root-fix, and the loop that ends by rule

**Root-fix every blocking finding** with `root-fix`: the real cause at `file:line`,
WHAT/WHY/WHERE, no band-aids (silent swallow, guard without a cause, hardcoded fallback).
Group findings by flow. Fill each repair brief through `brief-fill --role repair` as in
`role-briefs.md`, with the open items, location, traced cause and failing case. The builder
flags contradictory evidence. Fix rounds resume the unit's builder (`SendMessage`), except: a
`drift` verdict, `REPEATING` with route `new-builder`, a builder whose context was
compacted, or a fix in another unit's files; those get a new builder. Record every repair
with `spawn --role repair` first. The reviewer is never resumed.

**Fix the class, not the instance, and compound the round.** A reviewer samples: the
finding it names is one instance of a class, and the next round finds its siblings (U12: unused
columns in round 1, more in round 2; the plan seed wrong in rounds 1, 2 and 3). For every
blocking finding, the repair brief names its class and the sweep that finds every instance in
the unit's diff and adjacent paths. Return the search used, every match, the change or
reason for leaving each, and a test catching the next variant. After each round, before the next
review starts, the orchestrator compares the round's classes with the earlier rounds' and the
earlier units' (`<run dir>/reviews/`): a class seen before gets a guard that fails on its own
(a test, a lint rule, a shared helper, proven both ways) or a review-checklist line, through
the driver, and a row in the design note's failure or lifetimes table. A class that returns
after its guard exists means the guard is wrong: fix the guard.

**Repairs.** Build, run affected tests and apply R8 to changed safeguards. Report evidence
as in Step 4. Before verdict ensure the full affected suite, lint and types cover final
changes against the run's base. Step 7 runs acceptance.

**The loop ends by rule, and there is no fourth review.** Review is sampling: a fresh
reviewer always finds another edge, and each repair widens the surface. A unit that keeps
producing blocking findings has a design gap, not a bug list, and another review of it is
the loop, not a fix.

- **Cap**: one full review and two reviews of changes (`MAX_REVIEW_ROUNDS`, default 3).
- **Signals** that stop earlier: fix-caused medium-or-worse findings not falling from
  round 3; a fixed finding returning; medium-or-worse in the same `flow` two rounds in a
  row; a repair breaking its neighbour; the same blocking finding three rounds in a row
  (the first repeat routes to a new builder). A `root-fix` that classifies a finding as a
  design gap is the same signal, earlier.

**On `LOOP_STOP` (route `escalate`) the takeover is next, and nothing else.** The controller
refuses another review or repair spawn until a takeover is recorded.

1. **Resolve the takeover's target.** It runs on a **different provider** from the unit's
   builder and from the reviewers whose findings kept recurring, at high reasoning effort.
   In T3: the T3 delegation reference and `t3-review-target.py` (a provider different from the
   author's; `ship-models.py resolve --role exceptional --t3`), and the next unused step of the
   exceptional list. In plain Claude Code or another harness with one provider: the
   `exceptional` role (`ship-models.py resolve --harness claude --role exceptional --step <n>`
   as the controller prints it); the takeover is same-provider and the accounting says so.
2. **Register it**: `plan-guard.py spawn --role takeover --step <n> --note "provider=<p> model=<m> effort=high avoid=<providers of the builder and the recurring reviewers>"`.
   A T3 run (`lock --delegation t3`) refuses a takeover with no such note, on a provider in
   `avoid`, or below high effort; any other run logs the same-provider fallback.
3. **Brief it** from `ship-loop/references/takeover-brief.md` with `brief-fill`: the packet, the
   note, every review and repair in order, and optionally your own state table (record it with
   `plan-guard.py design-review`; it is input for the takeover, never instead of it). Its task:
   judge whether the design is the cause (yes: redesign the weak part as ONE change, with the
   state table it writes; no: fix the remaining findings at their cause), prove each changed
   row per R8, and return a result like a builder. Do not review the unit yourself
   before it, and do not write the fix yourself.
4. **Verify**: one `spawn --role verify` review scoped to the takeover's change and table, by a
   provider different from the takeover's (the same T3 check on its `--note`). It uses the verify
   template of the same brief.
5. **`stop`**: if the verify review still has blocking findings the unit stops; two lines for
   the top-level driver to carry to the user (what breaks, what is proposed). Its exits are the
   user's decision, as the reason: `reopen` (more repair: the loop opens and the round cap counts
   again from there) or `override` (commit as it is).

Never resume a builder, start a new one or spawn another review to get around a `LOOP_STOP`;
the controller refuses it.

One exception is bookkeeping, not a way around the loop: recording the same review again (a
fixed key, a late lens) with no agent registered in between makes a second round that repeats
every finding, and that can raise a false `LOOP_STOP`. `findings` then prints `rerecord_hint`.
The driver strikes it with `plan-guard.py strike-round --run-id <id> --unit <U> --reason "<why>"`.
That works only when no review, verify, repair or takeover agent was registered between the
two rounds and the struck round keeps every blocking finding of the one before. The struck
round is kept under `struck_rounds`, any loop move it made is undone, and the reason is logged.

# Step 7: acceptance and quality legs

Once review has no blocking findings, run formal acceptance on the reviewed candidate
before verdict. Earlier diagnostics earn no credit. Keep all required clean-checkout,
replay, checkpoint and exit checks.

1. **Rigor**: `plan-guard.py rigor --run-id <id> --unit <U> --level critical|normal|trivial --reason "<why>"`.
   `critical` for the code the Delegation section names; `trivial` for documentation or
   configuration only; `normal` otherwise. If the diff crossed into critical code, raise it
   first.
2. **Run the legs** on the working tree. One call does all four and assembles the file:
   `tools/bin/quality-legs --run-id <id> --unit <U> --rigor <level> [--equivalents <file>] [--width <W>]`
   runs acceptance, mutation (through `cpu run --heavy`), dry and crap in this order, saves each
   leg's `.out` and `.json` under `<run-dir>/quality/<U>/`, writes `quality.json` there and
   prints one summary line per leg (status, kill rate and survivors, pairs, max CRAP). It
   does not record. Files matching `GENERATED_PATHS` are left out of every leg. `--legs crap`
   repeats one leg. By hand, with `Q="python3 <skills-root>/ship-loop/scripts/quality-run.py"`
   and `C="--repo <repo> --unit <U> --plan <plan> --run-id <id>"` (each prints a status word,
   then one JSON leg line):
   1. **Acceptance** (`$Q acceptance $C`): the project's `ACCEPTANCE_COMMAND` for this unit:
      its real entry points on realistic data, within the project's budgets. On a database or service
      the units share, ask the driver to rebuild it first and run the acceptance in full, set-up
      included; a wrapper that skips a set-up step makes the run count for nothing. A failure is
      blocking at every rigor but `trivial`; a project without the command gets a blocking
      finding unless it states `ACCEPTANCE_GAP_REASON` in `.plan-guard.conf`.
   2. **Mutation** (`cpu run --width <W> --heavy -- $Q mutation $C --rigor <level>`), **deferred**
      (`QUALITY_DEFERRED_LEGS`, default `mutation`): it does not hold the verdict or the commit; run
      it after the commit, off the critical path, and land its killing tests as follow-up commits.
      What it still owes holds the area checkpoint and shows in `audit`; with
      `DEFERRED_HOLDS_CHECKPOINT=off` the checkpoint records it as owed instead and the next area goes ahead. Under
      `critical`, every surviving mutant is blocking (kill it with a test or list it under
      `equivalents` with why no test can kill it); under `normal`, the kill rate is reported,
      not blocking. Allow 300 seconds per normal unit, 900 per critical unit, including setup
      and retries on that tree. Use one job per run. After an expensive partial result,
      improve the runner and use `--probe` for a bounded sample. Never override cost.
      Preserve survivors and gaps. Time fast isolated tests first, then run remaining
      integration tests on survivors. Stop if the baseline or coverage fails.
   3. **Dry** (`$Q dry $C`): duplication pairs, never blocking; reuse the helper or record why
      not. **Removal** (pytest only): for `near-duplicate:` findings, as the runner documents.
   4. **CRAP**, last (`$Q crap $C`): a breach blocks under `critical`, is reported otherwise.
3. **Record**: `{"sha":"<HEAD>","equivalents":[…],"legs":[<each leg file, as is>]}` (the
   `quality.json` of `quality-legs`) → `plan-guard.py quality --run-id <id> --unit <U> --sha <same> --file <json>`.
   Record once per real round: every `quality` call is a round, so never submit the same
   quality data twice.
   `QUALITY_FINDINGS`: back to the builder like review findings. `REPEATING`: a new builder
   or a takeover. `ESCALATE`: past `MAX_QUALITY_ROUNDS`, take the unit over.
4. **Route by the tree**: if the legs changed any file, the change goes through a round-2
   review and the legs run again on the final tree.

Reused leg results are reported as reused. A skipped leg is reported with its reason,
never as clean. Tools: `references/run-tooling.md` in `ship-loop` (the tools venv,
adapters per language; a language without a mutation adapter gets one written by the
driver).

# Step 8: read, verdict, commit

1. **Read the final diff yourself** (the unit orchestrator; standalone: you) and record it:
   `plan-guard.py read --run-id <id> --unit <U> --note "<what you checked>"` (at least 120
   characters, a few sentences: the data each statement reads, the states handled, what you would refuse).
   Reconcile the open-items list against the final tree. Check each owner and disposition,
   rerun the exact closing check after a merge or patch and carry unresolved items into
   the next brief. Required items block the verdict. Later file changes need a new read.
2. **Verdict**: `plan-guard.py verdict --run-id <id> --unit <U>` takes the reviewer's
   submitted verdict. It refuses a stale plan digest, a `conforms` that contradicts its own
   findings, an open blocking round, an unclean or missing acceptance leg, and a missing
   read; on success it mints the commit token. `VERDICT_DRIFT` goes back to Step 6 like a
   critical finding; never to a commit.
3. **Commit** by path: exactly the unit's declared files plus its claims
   (`plan-guard.py claims --run-id <id> --unit <U>`), never `git add -A`. One call does it:
   `tools/bin/ship-commit --run-id <id> --unit <U> --message-file <file> [--coauthor "Name <email>"]`
   takes the token, refuses (and lists) any changed path the unit does not cover, commits exactly
   those paths through a temporary index and resets the real index for them. With
   `CANDIDATE_CHECK_COMMAND` set it checks that tree before commit. The hook requires a
   matching pass. Fix failures and rerun `ship-commit`. It adds the co-author you give and
   these trailers, also required by hand:

   ```
   Plan-Unit: U1
   Ship-Token: <token from plan-guard.py verdict>
   ```

   A missing token goes back to Step 6, never `--no-verify`. A deliberate exception to
   verdict and candidate checks uses `plan-guard.py override --run-id <id> --unit <U> --reason "<why>"`,
   which the audit reports. **Never push or create a remote** unless the user says so; when
   they did, push after the commit, because the CI gate counts the units CI has not seen.
   Never touch the plan file; a scope change is `relock --acknowledge`.

# Step 9: close out

**Driven**: return to the top-level driver **at most 15 lines**: the unit and its commit sha
(or the blocker in the format above), the verdict, the acceptance result (what was measured, on
what data), the decisions you logged, and anything for the user. The detail stays in the run dir
and the log; do not paste files. Do not audit or release.

**Standalone**: `plan-guard.py audit --run-id <id>`, then `release`, then state: what
shipped with its commit; what `audit` flagged and why (recorded exceptions are expected
drift; anything else is reconciled first); every decision under ambiguity, one line each;
the acceptance result and what it measured; the quality legs with skipped ones and their
reasons; what could not be verified; failing tests or checks, as failing, with output. A
unit is done when it is reviewed, read, accepted on realistic data and committed. Never
claim more than was verified.

# Operating notes

- **Cite, don't restate.** `ce-work` and `ce-plan` own worker briefing, tree inspection,
  the result schema and plan immutability; read them at the step that needs them.
- **The controller ships with `ship-loop`**: `<skills-root>/ship-loop/scripts/plan-guard.py`
  and `quality-run.py`. Every refusal prints its recovery.
- **Log decisions as you make them**: `plan-guard.py log --run-id <id> --kind decision --unit <U> --text "<what>" --because "<why>"`.
  A decision that sets a business rule is a question for the user, not a log line.
- **Role → model is `/ship-models`**; workers never `set` or `reset` it.
- **Never `git stash` in a worktree.** The stash is one list shared by every worktree of the
  repository, so a bare `pop` takes whichever unit's entry is on top: in one run, four units
  stashed within seconds and one popped another's files. Save work as a ref
  (`git update-ref refs/wip/<unit>-<what> "$(git stash create)"`) and restore it with
  `git stash apply <that sha>`. Put this line in every builder, repair and takeover brief.
