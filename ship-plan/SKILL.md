---
name: ship-plan
description: Prepare or repair an implementation plan before ship-loop. Use for slicing, requirement coverage, focused plan review or stopping repeated review rounds. Never starts a build.
---

# Prepare a plan

Take the plan path, original request, constraints and any existing review reports.
Read project instructions and respect its specification and authorization boundaries.
For a frozen plan work on a sibling proposal with build authorization still false,
unless the user authorizes editing the original. For read-only requests report edits only.
Keep the original plan directory so relative links resolve. Never lock, build, push,
change a spec or grant permission. Stop on a spec gap and propose the decision separately.

## Test design and cost

On a rerun use the latest proposal, including its existing check and reviews.
If closure already ran, always perform this test planning pass first, then report
the outstanding IDs and stop. Never reopen reviews, rewrite evidence, edit the
reviewed plan or change its digest for this pass. If asked only for test planning,
stop after this pass. For a new plan run this after slicing, before review.

For multi-unit work create or update `<plan-slug>-tests.json` beside the plan.
Run `python3 ../ship-loop/scripts/plan-guard.py preflight --plan <absolute-path> --test-template`
from this skill directory to print a starter JSON document.
Preserve estimates for unchanged units. Give each unit:

- `fast` naming a cheap deterministic test, the fault it catches and the logic
  separated from storage, clocks or remote calls. Include the failing case first.
- `integration` naming the real boundary, isolation and fixture reset. State why
  if inapplicable. Keep transaction, permission and race proofs on real infrastructure.
- `basis` citing measured comparable tests or an explicit assumption to calibrate.
  Never invent timings. Specify tooling and a representative ten-site mutation sample.
- Estimate seconds for fast checks, integration and mutation including setup.
  Mark critical units explicitly. Give a `mutation_gap` reason for zero mutation seconds.
  Target 300 seconds for normal mutation and 900 for critical. Keep expensive
  survivors visible. Split or flag excess cost without dropping required tests.

Assign each case to its cheapest faithful layer and first required gate. Put the
trigger and owner in the existing test row and Verification Contract.

- Edits run affected deterministic logic and component cases. Browser behaviour
  such as keyboard focus needs a targeted real browser case. Storage, permission
  and race claims need their real boundary. Map dynamic inputs, styles, fixtures,
  configuration and tools. Unknown impact expands selection.
- Unit acceptance proves the changed operation. Name the feature completion unit
  that runs the full browser and accessibility matrix before consumers proceed.
  Bind full regression to the release gate. Keep named combinations, negative
  cases, independent reviews and earlier required gates. Never rely on an
  unreachable sweep or assume evidence can transfer between trees.
- Require deliberate fault injection only for distinct critical safeguards and
  explicit obligations per ship-unit R8. Use pre-fix failure evidence when valid.
  Budget setup, both passing runs, failure and teardown for any remaining probe.
  Charge scratch copies to their originating unit. Report total work and elapsed
  time separately. Aim for seconds per edit, under a minute for ordinary unit
  verification and minutes per feature. Rework expensive placement before lock.

For existing locks, change only discretionary work immediately. Moving a required
case needs a reviewed amendment mapping old case to new gate, runner selection,
failure control and blocking checkpoint. Keep the original until adoption.

Read preflight’s `mutation_reach` before finalizing estimates. For each broad
line (at least 50 tests in a historical coverage map), identify the shared
function, name a focused test that detects a changed branch, and include a
high-reach site in the sample. Account for the clean baseline separately.
For unmeasured or new paths, check shared entry points and importers and mark
the estimate uncertain. Keep real boundary checks. Treat old counts as hints.

For polling, streaming and lock acquisition, name the progress assertion that
will fail if a branch stops making progress. Use deterministic fixtures where
possible, bound waits and release resources even on failure. A watchdog expiry
alone leaves a mutation unresolved.

List final checks once under `exit` with name, seconds and lane. Allowed lanes
are database, browser, static, deploy and exclusive. Count performance tests as
exclusive. Keep shared fixtures in one lane. Forecast the final wait as longest
parallel lane plus exclusive work. Aim below 1,800 seconds. Report contention
and deferred mutation separately. Include prerequisites in the check names.
Validate with the same command replacing `--test-template` with `--test-plan <absolute-json-path>`. Report overruns,
assumptions, the slowest units and suggested cuts. This is a forecast only.

## 1. Recover existing work

Use `<plan-slug>-check.md` and `<plan-slug>-reviews.json` alongside the plan, or
the paths supplied by the driver. Resume from them. If a closure pass already ran,
return its result or the outstanding IDs. Never restart a review to get a clean verdict.
Compare earlier reports with the draft. Preserve each applicable ID, evidence and
reviewer source. Use the original session ID or a unique report path for imported
work with a known reviewer. Reuse an existing focused pass for the same scope. Record outdated
findings with the exact change that resolved them. Never invent reviewer sessions.

Run `python3 ../ship-loop/scripts/plan-guard.py preflight --plan <absolute-path>`
from this skill directory. Read the JSON even on REFUSED. Build blockers stay separate.
Check `missing_sections` before review. Use the actual packet headings Goal Capsule,
Scope Boundaries, Verification Contract and Definition of Done. Put a link to the
companion test map in Verification Contract and tell the builder to use its exact
unit row. Identify the owner, the first failure, successful outcome and stop condition.
Keep a single source for the cases. Check the source requirements against the coverage map. The script recognizes
`- **R1. Title**` before Implementation Units and `**Requirements:** R1, R2` in units.
Give unnumbered requirements stable IDs. Use local Markdown links for cited sections
like `[Limits](../spec/core.md#limits)`. Resolve prose citations manually.
Declare a reserved number as `New decision: 0073` on its own line. Check that local
and remote-tracking refs are current before relying on the result.

## 2. Slice once

Apply settled corrections at the owning decisions. Preserve acceptance criteria,
scope and traceability. Keep a mapping of old IDs to new ones in the check.
Use preflight's `tools` inventory. Inspect existing commands before budgeting new
ones. A missing launcher is a planning input. Prefer a binding to the existing
runner or ship-loop's shared `ship-checks` over a new dispatcher. Give genuinely
shared setup one owner, one review and an independently tested prerequisite unit
before its consumers. Include a failing control and a real successful run.

Plan one observable operation per unit. Estimate production, migrations, tests,
fixtures, examples and check tooling separately. Sum hand-written lines in
`**Size:** 900`. Cite comparable code. Aim for preflight's `sizing.target_lines`
(1,000 by default, leaving room for growth). For every `split_candidates` entry,
split at a testable boundary or record why the operation must stay atomic in the
plan check. The configured cap still applies. Never divide estimates mechanically.
For a tight runtime limit or a new test harness, cite a comparable measured
slice including setup, or name the smallest calibration case at first use.
Account for the number of contexts, engines and resets. Include shared tools
and negative controls in the owner unit's estimate once. If a standalone
tooling operation is needed, give it its own acceptance and failure case.
Specify the exact base for affected checks, all shared inputs, fixture lifetime
and reset proof. Measure one representative path per timing group inside the
admitted run. Reserve teardown separately and stop on projected excess.
Preserve approved plans. Flag overruns for the next authorised amendment.

Use `### U18. Title`, the next free integer. Update every reference. List each
dependency explicitly, including other steps as `S2U4`. For parallel work put one
`**Kind:** contract` first in each area with just shared signatures, schema and
errors. Make every consumer depend on it. Keep serial areas serial.
Put cheap fixtures and budget checks before their first consumer. Move detailed host
procedures, rollback and commands to linked unit design notes. Keep prerequisites,
ownership and observable acceptance in the plan. Complete Test design and cost.
Re-run preflight until structural
errors are resolved. Escalate unresolved decisions together.

## 3. Bound the review

Make the reviewed decisions reusable. In each unit cite requirements, the chosen behaviour
and the checks that prove it. Identify unresolved implementation questions and high-risk
details with `**Design review:** required` and name the specific issue. Preserve explicit
security reviews. Resolve business decisions with the owner before locking. Do not
rewrite already approved plans merely to add markers. Ship-loop can use the existing
digest-bound review record. A changed design within scope requires focused review at
the unit. A change to the agreed scope requires an amended plan.

Write the four sections in [ship-loop Step 1](../ship-loop/SKILL.md#step-1-check-the-plan-against-the-request).
For one unit stop after checking scope and risks. For multiple units use one fresh
read-only reviewer per missing lens under the host's delegation rules. Under T3 follow
[the delegation guide](../ship-loop/references/t3-delegation.md). Record each session
and result immediately. If unavailable, report the missing lens and stop.

- **data** checks query bounds at realistic volumes, indexes, writers and locking.
- **failure** traces retries, cancellation, crashes, recovery and partial effects.
- **security** checks authority, isolation, revocation and sensitive data handling.
- **consistency** compares scope, requirements, dependencies, cited decisions and tests.

Ask for concrete defects with location, consequence and smallest correction.
Batch fixes once. For each issue record its resolution or evidence for dismissal.
If findings exist, one reviewer checks only the original IDs against the final diff.
Any open ID, new blocker or unresolved scope decision stops the process. Report it
to the owner. Never schedule another sweep. Save incomplete work with open IDs
outside `closed` so validation fails until settled.

Use this JSON shape, replacing all examples with actual evidence. Omit `recheck`
when every findings object is empty.

```json
{
  "plan_digest": "<final preflight plan_digest>",
  "reviews": {
    "data": {"session":"<id>", "summary":"<scope>", "findings":{"D1":"<location and problem>"}},
    "failure": {"session":"<id>", "summary":"<scope>", "findings":{}},
    "security": {"session":"<id>", "summary":"<scope>", "findings":{}},
    "consistency": {"session":"<id>", "summary":"<scope>", "findings":{}}
  },
  "recheck": {"session":"<id>", "closed":{"D1":"<corrected section and evidence>"}}
}
```

Run preflight again with `--reviews <file>`. Report the plan, check, review record,
remaining build prerequisites and stop. A changed digest requires comparing the diff
before reusing evidence. For authorization-only edits verify the exact diff and
refresh the digest. For substantive changes surface affected IDs and request a
decision on scope before any further review.
