---
name: ship-unit
description: |-
  One certified implementation iteration, end to end: anti-stub implement →
  clean-context review → root-fix → quality gauntlet (mutation, duplication,
  redundant-test removal, CRAP) → conformance verdict → certified commit.
  Enforces test discipline. Bans placeholder returns, "future pass" /
  "deferred to followup" comments, skipping providers because the happy path
  is harder, and silently dropping derived columns. Runs driven by /ship-loop (inheriting its run-id) or
  standalone on a single feature, where it synthesizes a one-unit plan,
  locks it, and releases the lock on every exit. Use when implementing one
  unit, phase, or feature and you want it shipped fully, reviewed in a fresh
  context, and provably matched to its spec rather than to a paraphrase.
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


# No stubs, no shortcuts, no future-pass deferrals

**Read this section in full before writing any code.** The packet is the contract.
**Ship it fully.** Stubs and shortcuts are forbidden.

Every item the unit's spec calls for must be implemented against the reference
implementation the spec names (when porting). If the spec says "ship feature X," ship
feature X — not a placeholder, not a happy-path-only version, not a demo-quality stub.

## Forbidden patterns (any of these = stop and re-read this section)

- Returning a placeholder value from a handler that is part of the agreed scope:
  - `{collected: 0}`, `[]`, empty struct
  - `501 Not Implemented`
  - `// TODO: implement`
  - `panic("not implemented")`
  - any hardcoded constant standing in for a real computation
- Comments that defer in-scope work:
  - "left to a future pass"
  - "deferred to a followup"
  - "simplified port"
  - "happy path only — full version later"
  - "covering the common case for now"
- Skipping providers because the happy path is harder. If the spec lists X, LinkedIn,
  TikTok, ship them all. Not just the easy two.
- Silently dropping derived columns (anomaly, velocity, percentile, …) because the
  derivation is complex. Port the derivation.
- Scope-cutting because:
  - "the UI works without this"
  - "Python is still running so the data is there"
  - "we can add this in a followup PR"
  - "the plan was overspecified"

The plan was not overspecified. The plan is the contract.

## What to do when you hit a real blocker

Genuine blockers exist:

- A required credential is missing from the environment.
- A library version incompatibility you cannot resolve in this PR.
- A schema column the spec assumes doesn't exist (and you can't add it in this scope).
- A behaviour that depends on a service not yet ported.

When you hit one, **stop and ask the invoking human**, in this format:

1. Which item in the spec you're blocked on (cite the plan section).
2. What the blocker is — concretely: error message, missing env var, library symbol.
3. What you've tried.
4. Two or three options for how to unblock, with tradeoffs.

Do **not** ship a stub and continue. Do **not** silently descope. Wait for a choice.

**In standalone mode, `release` the run before you print the blocker** — see Step 1. A
blocker is a terminal path like any other, and the hook you installed stays armed until
you do, which breaks the next unrelated commit in that checkout.

**Driven mode routes blockers to the driver, not to the user.** Under `/ship-loop` the
orchestrator owns the hard-blocker decision and ships everything the blocker does not
gate first; return the blocker in this same format and let it decide.

## The only exception

The human explicitly says, in this conversation, "skip X" / "stub out Y" / "defer Z to a
followup." That is a scope decision they are making, not one you are making. Even then,
leave a `// TODO(<reason>)` that names their decision — never a generic "future pass"
comment.

# Test discipline

**Read this section in full before writing or reviewing any test.** Tests are code you
maintain: each one must earn its place.

- **R1.** Every test a unit adds traces to a plan test scenario, an acceptance example,
  or a defect found in review. A test with no such source is not written.
- **R2.** One test per behavior. Input variations of the same behavior are one
  table-driven or parametrized test, not separate copies.
- **R3.** Setup repeated across a unit's tests is extracted into named builders or shared
  fixtures before the unit goes to review, and is held to the same duplication standard
  as production code.
- **R4.** Do not test framework or library behavior, constants, mock behavior, or the
  immutability of fixtures passed to pure code.
- **R5.** A fix round adds a new test only when no existing test or table is the right
  home for the defect; otherwise it extends one.
- **R6.** A reviewer may report redundant tests and duplicated test setup as findings
  whose fix is deletion or consolidation. A "missing test" finding is blocking (critical
  or high) only when it names an uncovered plan behavior or a surviving mutant; otherwise
  it is `low`.
- **R7.** Test support used by more than one unit or area — rigs, factories, seed rows,
  base data sets, database setup — lives in the project's shared fixtures, not in a copy
  per area. A unit starts from the shared fixtures. When it needs something they lack, it
  adds it there. A copy it touches moves there. The duplication leg runs on test code too.
  In one measured run, 78 test areas had each copied their own helpers: 1,386 clone
  pairs between tests.

**Precedence.** For this unit, R1–R6 replace CE's instruction to supplement every
scenario category (`ce-plan/references/structure.md`,
`ce-work/references/implementation-loop.md`,
`ce-work/references/execution-strategy.md`) and the testing reviewer's demand for a test
per new branch (`ce-code-review/references/personas/testing-reviewer.md`). Every builder
and reviewer brief quotes this section verbatim.

# Step 0 — Probe the tier, and say which one you are in

**This is the very first action of the unit, before reading anything else.** Do not
assume a capability from the harness's name; probe it, then state the tier in one line
and record it:

- **spawn** — can you create a subagent? In Claude Code the probe is concrete: the `Agent` tool in your tool list means spawn yes.
- **exec** — can you run shell commands, i.e. is `plan-guard.py` runnable at all?
- **hook** — can a `commit-msg` hook be installed and will it fire (a harness that
  commits through its own API may bypass it)?

| tier | spawn | exec | how the unit runs |
|---|---|---|---|
| **A** | yes | yes | in Claude Code, one non-fork `Agent` spawn per role (`subagent_type: "general-purpose"`), never the `fork` type |
| **B** | no | yes | both **inline**, verdict produced from a re-read of packet + diff **from disk** |
| **C** | no | no | prose discipline only; **not certified**, and say so |

**If you realize the `Agent` tool was available after running units in tier B,** those units never had a
clean-context review, and logging the correction does not supply one. Switch to tier A
for the rest of the run. Before the final accounting, spawn a clean-context
`reviewer` on each affected unit's commit, root-fix its findings in a new commit, and
report those units as reviewed after the fact, not certified by a fresh reviewer.

Then, in **one line** in the transcript: the tier, and which of spawn/exec/hook you
have. In tier A or B, record it durably too — the transcript is the first thing the
harness compacts:

```
plan-guard.py log --run-id <id> --kind decision --unit <U-ID> \
  --text "tier B: exec yes, spawn no, hook yes" \
  --because "harness exposes no Agent tool"
```

**Tier B does not skip the conformance verdict.** Lacking a subagent changes *where* the
review happens, never *whether* it happens. Produce the verdict from a re-read of the
packet and the diff **off disk** — `cat` the packet, `git diff` the change — and not from
what you remember writing, which is the drift the verdict exists to catch. Say plainly in
the accounting that the reviewer was not a fresh context.

**Tier C must not call its result certified.** With no `exec` there is no packet, no
token and no hook, so there is nothing to certify with. State that the unit ran
unguarded, name `--no-guard` as the switch that describes this mode, and hand back a
diff plus an honest note that no mechanical gate was applied.

# Delegation — roles, critical work, missing tier, and spawn model

This section is the owner. `ship-loop` cites it. `/ship-models` owns only role → model.

**Roles, never vendor names.**

- **`orchestrator`** — the driver: plan decomposition, architecture, ambiguity, final
  synthesis. Not a reviewer and not an implementer.
- **`builder`** — spec-bound implementation, mechanical refactors, iterating to a green
  build or test run, writing tests, applying fixes the orchestrator has already decided.
- **`reviewer`** — clean-context review, same family as the implementer.
- **`alternate-reviewer`** — cross-provider review. A different family from `reviewer`,
  not a second copy of it.
- **`scout`** — bulk search, file mapping, log scanning. A small model (haiku class)
  is allowed here, as for `builder`; the small-class ban applies to the judgment roles
  and `/ship-models` enforces it at write time.
- **`exceptional`** — a named escalation list, resolved on purpose. It does not redirect
  other roles.

Each role is an ordered list. Step 1 is the everyday model. `--step 2` is the next
model in that same list. Past the last step, stop.

**Do not delegate correctness- or security-critical code** — data isolation, auth, SSRF,
migrations, money. Those stay with the orchestrator so the judgment chain stays short.

**A missing or exhausted role fails closed.** Do not substitute another role, and do not
fall back **up** or down. Say so in the accounting. Recovery is `/ship-models`.

**Independent review in Claude Code.** When a genuinely independent opinion is the point, spawn `alternate-reviewer`, not a second `reviewer`. Claude Code runs only Claude models, so the alternate is a different Claude model, not a different provider — say so in the accounting.

**Resolve, then spawn.** The harness is always `claude`.

Then run `python3` on `../ship-models/scripts/ship-models.py` — resolve that path
against the same skills root that holds this SKILL.md — `resolve --harness claude --role <orchestrator|builder|reviewer|alternate-reviewer|scout|exceptional>`
(add `--step 2` or higher only to walk that role's own list, and log it). A shallow
come-back or a second escalation resolves `exceptional` at `--step 1`, then `--step 2`,
and logs that choice. **set the spawn model argument to that return.**
Do not cache a mapping for the run. Do not set `SHIP_MODELS_PATH`. Pass the returned `model` alias as the `Agent` tool's `model` parameter. A resolve refusal is fail-closed: no silent inherit of the orchestrator's model, no silent
fallback to another role.

# Step 1 — Mode: driven or standalone

**Driven** — `/ship-loop` invoked you, and passed a `--run-id`. You **inherit** it.

- Do **not** `lock`. Do **not** `install-hook`. Do **not** `release`. The driver owns the
  run's lifecycle; a second lock would fork the run's state, and a `release` would pull
  the commit-msg gate out from under the driver's remaining units.
- Start at Step 3 with `packet`.

**Standalone** — a human invoked you directly on one feature or phase.

- If `$ARGUMENTS` names an existing plan file with `### U<N>.` unit headings, lock that
  file as-is and pick the unit. Do not synthesize over a plan that exists.
- Otherwise synthesize a one-unit plan (Step 2), `lock` it, `install-hook`, and ship it.
- **`release` on every terminal path** — success, blocker, or abandonment. The hook you
  installed rejects uncertified commits in the checkout the run was locked from for as
  long as the run is active, so leaving it armed breaks the next unrelated commit there. Put the
  `release` on the way out of *each* exit, not only after the happy path:
  `plan-guard.py release --run-id <id>`.

# Step 2 — Standalone synthesis (skip in driven mode)

Write the plan to `docs/plans/<YYYY-MM-DD-HHMM>-<slug>-plan.md`. Use this template
**literally** — the shape is what the controller parses, and the frontmatter is what
lets it lock:

```markdown
---
artifact_readiness: implementation-ready
execution: code
---

# <Feature> — one-unit implementation plan

## Goal Capsule

<Two or three sentences: what exists now, what will exist after, and why.>

## Implementation Units

### U1. <Title>

**Goal:** <one sentence — the observable outcome>
**Dependencies:** none
**Files:** `<path/one>`, `<path/two>`
**Approach:**
1. <step>
2. <step>
**Test scenarios:** <what proves it works, in observable terms>

## Verification Contract

<The exact commands that must pass, e.g. `make test`, `npm run lint`.>

## Definition of Done

<What "done" means for this unit, in terms a reviewer can check.>

## Scope Boundaries

Non-goals: <what this deliberately does not touch>

### Deferred to Follow-Up Work

<Adjacent work that came up and is NOT in this unit.>
```

Both frontmatter keys are required together: `lock` refuses
`artifact_readiness`/`execution` that are present but wrong, so a synthesized plan faces
the same readiness gate as a hand-written one rather than slipping under it.

**An empty `Files:` list gets one bounded clarification.** A unit that declares no files
cannot audit clean: the content check has nothing to fingerprint, so the audit reports
`missing_content_baseline` for it and the run drifts no matter how good the code is. The
failure is silence rather than noise — with no declared set, the audit's
`unexpected_files` check does not run at all, so files the unit was never meant to touch
are not flagged either. So if you cannot name the files from the request and the code,
ask the human **once**, concretely: name the two or three candidate paths you think it
is, and ask which. Then proceed on the answer. Only a request that stays unanswerable
after that one exchange is a blocker; a vague answer you can resolve by reading the
codebase is not.

**A non-empty `missing_sections` from `packet` is a hard blocker.** The packet reports
which of `Goal Capsule`, `Verification Contract`, `Definition of Done` and
`Scope Boundaries` the plan lacks. Do not proceed with a partial spec and do not invent
the missing section: a Verification Contract you wrote yourself certifies against your
own guess. Fix the plan (or ask), then re-`packet`.

# Step 3 — Re-anchor on the packet

```
plan-guard.py packet --run-id <id> --unit <U-ID>
```

The controller re-verifies the plan digest, enforces the dependency order, and writes the
unit's brief by copying the plan **verbatim**.

**Read that packet now, from disk, even if you believe you already know this unit.** A
paraphrased spec *is* the drift. This is the discipline CE applies to its own reference
files — *"an owner named for re-reading is read again at its step even when already in
context"* — and the failure `ce-work` names outright: *"context may have been compacted
to a summary that dropped detail."*

Refusals you may hit here, and the recovery each prints:

- `BLOCKED` on unmet dependencies — ship them first, or, when the order is deliberately
  wrong, `allow-dependency --run-id <id> --unit <U-ID> --reason "<why>"`. That unblocks
  this unit only, for the dependencies unmet right now, and is reported in the audit as
  deliberate drift. It is not a token: the conformance verdict still has to happen.
- `REFUSED` naming a higher `--attempt` — drift verdicts are counted by the controller,
  not by you, and the counter does not reset by asking for a lower number.
- `ESCALATE` — this unit has spent its drift budget. Stop looping: take the
  implementation over yourself if you have not, and if it still will not converge, this
  is a blocker for the human — which in standalone mode means `release` first, per the
  blocker rule above. The two recorded exits are `override` with a reason, or raising
  `MAX_DRIFT_ATTEMPTS` in the repo's `.plan-guard.conf` — a tracked file, so the change
  is one reviewable diff.

Then restate, in the transcript, what this unit ships, the plan section and the files it
touches, and any ambiguity you are resolving. In driven mode, write it and continue —
do not wait for a reply.

# Step 4 — Implement

**Tier A** — spawn an implementer at the **`builder`** role. Resolve harness then
model per the Delegation section above; **set the spawn model argument to that return.**
Spawn it with the `Agent` tool: `subagent_type: "general-purpose"`, `model` set to the resolved alias, the brief as the prompt. Never the `fork` type — a fork inherits your whole conversation, the context the implementer must not have.

**The packet is the brief — pass its path and quote its contents. Never retype the spec
in your own words.** Around it add only what the packet cannot carry:

- the anti-stub section above, verbatim;
- project conventions, and the instruction to get the build green;
- that it must **not stop to ask questions**: where the brief leaves something open it
  makes the conservative choice, records it in its return, and continues. Only a blocker
  it truly cannot resolve comes back — to you, not to the human;
- the required return shape: point it at its owner,
  `ce-work/references/implementation-result-schema.json`, rather than transcribing the
  fields, and tell it `plan-guard.py result` enforces that schema. Spell out only the
  part it will otherwise get wrong: work outside the packet's declared files is
  *reported* as `scope_expansion`, never committed quietly. Report every such path,
  including new test files and regenerated files: the controller itself accepts a new
  test or fixture beside declared code, and a file matching `AUTO_ALLOW_GENERATED`, and
  halts only on the rest. An edit to an **existing** test is never auto-accepted;
- the project review checklist's path (Step 5), as requirements the code must meet;
- the Test discipline section above, verbatim;
- **"YOU are the implementer — use Edit/Write directly; do NOT spawn sub-agents."**

Under `/ship-loop`, the brief is a file that starts from the run's brief template
(`ship-loop/references/run-tooling.md` section 7): the tool table and the output rules
come first. Spawn the agent with one line naming the file. The brief also says:

- **Claim before you write.** Before creating or changing any file, run
  `plan-guard.py claim --run-id <id> --unit <U-ID> --file <path>`. A `CLAIM_CONFLICT`
  means another open unit owns the file. Stop work on that file and report it in the
  return; do not edit it anyway.
- **Where to work.** Work in the worktree you were given. Break code to see a test go red
  only through the project's break-to-red helper or in a copy, never by hand.
- **A lifecycle needs a state table before code.** If the unit adds or changes anything
  with a lifecycle (an order, a document, a job, a session), write its state and event
  table first: every state, every event, what each event does in each state, including
  the refusals and what the user is told. Put it next to the code or in the result. Code
  and tests follow the table. Most late review findings in measured runs were state and
  event pairs that nobody had thought through.
- **Run the cheap quality checks before reporting.** On the changed files, run the quality
  legs (CRAP, dry, and mutation of the changed lines, through `cpu run`, as in the
  gauntlet below). Kill or justify the survivors and split the functions over the CRAP
  threshold before asking for review. Put the leg files' paths in the return. A unit
  should not reach certification with a complexity breach or a surviving mutant that a
  builder could have found in minutes.
- **Finish.** End with the project's finish tool, and put its output in the return.

**In Claude Code the mechanics are:** the `Agent` call above; its final report — in-band, or in the completion notification when it ran in the background — is the worker's self-report. **Write it to the result JSON file yourself and validate with `plan-guard.py result`** rather than trusting a chat-level summary, then inspect the actual tree (`git status` / `git diff` against the reported paths — CE's orchestrator-inspects-the-tree rule). Fix rounds may resume it (Step 5 owns when). Do not hand it another unit. Do not spawn this unit's
reviewer, or any other unit's worker, while a different unit's implementer is still
writing this checkout — `packet` returns `IN_FLIGHT` if you try to brief the next one.
A spawn refusal after one
correction (bad identifier, capacity) means the dispatch was rejected, not the work
abandoned: run that unit inline under the same packet, per CE's rejected-dispatch
classification, and say so in the result and the accounting.

**Compound Engineering references** are under the active plugin’s `skills/` directory, for example `ce-work/references/<file>`. The controller discovers the plugin in Codex’s cache, Claude Code’s installed-plugin manifest or Antigravity’s global plugins. Use `SKILL_ROOT` to point the controller at a separate synced CE tree.

**Worker discipline is `ce-work`'s, not ours.** Read
`ce-work/references/execution-strategy.md` at this step and apply it as written: the
bounded-packet rule (`:38`, including *"Do not send 'read the whole plan' as the worker
prompt"*), the fresh-worker-per-unit invariant and handle binding (`:35`), and
orchestrator-inspects-the-actual-tree (`:61-65`). Read the owner rather than a paraphrase
here — when CE tightens those rules, this skill inherits the change. Its parallel-wave
default does not override `packet`: a shared checkout stays serial unless `packet --wave`
accepts the pair.

**Tier B** — you are the implementer. Same anti-stub bar, same declared-files boundary,
same conservative-choice-and-record rule when the packet leaves something open.

Then validate the return:

```
plan-guard.py result --run-id <id> --unit <U-ID> --file <json>
```

**Auto-allowed paths do not halt.** `result` accepts, without a relock, a new test file
or fixture in the directory of a declared file, and any file matching the repo's
`AUTO_ALLOW_GENERATED` globs (comma-separated, in `.plan-guard.conf`; for generated docs
and similar derived output). It records them, and `audit` lists them under
`auto_allowed_files` to be read. Edits to existing tests are excluded on purpose:
weakening a test to get green is the shortcut this gate exists to stop.

**`SCOPE_EXPANSION` halts the unit.** It is a stop-and-decide, not a pass: either
authorize it — log the decision, and if it belongs in the plan at all it goes to
`## Scope Boundaries → Deferred to Follow-Up Work` — or re-brief the unit without it.
Record the request either way; scope creep is the one drift a worker will report on
itself if you give it a channel, and this is that channel. In tier B write the same JSON
yourself and feed it to `result`: the schema check is not a courtesy to subagents.

# Step 5 — Review, then root-fix until clean

**Tier A** — review in a **clean-context subagent pinned at `reviewer`**. A fresh context
reads the diff and the surrounding code in *its* discarded context and returns only
prioritized findings; in-context spot-checks by a saturating implementer have repeatedly
missed real Criticals. A reviewer that comes back with zero tool calls did not read the
code — re-run it. In Claude Code: a non-fork `general-purpose` `Agent` spawn — that is the clean context; the `fork` type would hand the reviewer your whole conversation — at `reviewer`,
resolved as in the Delegation section (**set the spawn model argument to that return**).
A shallow come-back or an escalated unit resolves `exceptional`, not a higher step of
`reviewer`. For a genuinely adversarial review, spawn `alternate-reviewer` — a different model from the implementer's; in Claude Code that is a different Claude model, not a different provider.
The `Agent` report arrives in-band or as a completion notification; take the verdict JSON from it, and where the text and the tree disagree, the tree wins.

**Tier B** — review inline, but not from memory: re-read the packet and the diff from
disk first. State that the reviewer was not a fresh context.

**Give the reviewer the packet as well as the diff, and require a conformance verdict.**
Bug review and drift review are different questions: a unit can be correct, tested and
clean while implementing something the plan never asked for.

```json
{"unit":"U1","plan_digest":"<from the packet header>","verdict":"conforms|drift",
 "extra_work":["…in the diff but not in the plan section…"],
 "missing_work":["…in the plan section but not in the diff…"],"notes":"…"}
```

Both arrays must be present even when empty: "extra" and "missing" are different drifts,
and a reviewer asked only for one reports only that one.

**Review is a sampling process, not a proof.** A fresh reviewer always finds another
edge case, and each fix widens the surface, so "review until zero findings" does not
converge — one run spent 32 rounds on 8 units that way. The loop below ends by rule:
round 1 is the broad sweep, later rounds verify fixes, and only blocking findings
gate the commit.

**Round 1 runs every lens at once.** Spawn these in parallel, in one message, each a
fresh context, each given the packet, the diff, the Test discipline section, and the
project review checklist (below):

- `reviewer` — correctness and conformance (it also returns the verdict JSON);
- `alternate-reviewer` — adversarial: break it, find the input or state that defeats it;
- a security lens (`reviewer` with a security brief) when the unit touches auth, trust
  roots, secrets, data isolation, or external input;
- a human-factors lens (`reviewer` with a UX brief) when the unit has a human-facing
  surface: panel, chat, voice, messages, confirmations. It checks that every message is
  true in every state the code can be in, that a refusal keeps what the person typed,
  and that a destructive action can be undone or is confirmed.

Tell every lens: redundant or near-duplicate tests are reported as one finding, severity
`high`, title starting `near-duplicate:`, naming the test ids or files — never deleted by
the reviewer. That makes it blocking, so it goes back to the builder, and the fix brief
carries the removal check (quality gauntlet, step 3) for exactly those tests.

A lens run late finds what an earlier lens never looked for. In the measured run every
pre-existing Medium-or-higher found after round 1 came from a lens that had not yet run
on that unit — never from re-running the same one. Merge the lenses' findings into one
findings file for the round.

**Every finding carries a severity, a reachability, and an origin.** Require this from
every reviewer:

```json
{"severity":"critical|high|medium|low","reachable":true,"origin":"fix|pre-existing",
 "file":"…","line":0,"title":"…","detail":"…"}
```

`reachable` is false when the reviewer's own scenario needs input or state no real
install produces ("only at absurd sizes", "needs malformed config the loader already
refuses"). `origin` is `fix` when the defect is in, or caused by, the previous round's
fix.

Two optional fields help the controller see a loop:
- `"flow"`: the user-visible flow or state machine the finding is in, such as "refund
  after cancellation" or "password reset";
- `"neighbor": true`: the defect is in code next to the previous repair, and that repair
  broke it.

Ask every re-review for both.

**Blocking findings gate the commit; the rest do not.** Blocking = Critical, High, or a
reachable Medium. Non-blocking = Low, or an unreachable Medium. A blocking finding must
come with a concrete scenario that can be written as a failing test. A finding without
one goes to the later list (below) with the reason, whatever its stated severity.

**The later list.** Non-blocking findings the unit does not fix go to the run's later
list (the decision log, kind `note`), not into another round. A defect that was already
there (`origin: "pre-existing"`) and lies outside the flows this unit touches becomes
its own repair item, with a next step. It does not reopen this unit's loop. If it harms
users, money or data now, it goes first in the queue.

- Blocking: root-fix, then review again.
- Non-blocking only: fix them in one batch, verify with build and the affected tests,
  and go to the quality gauntlet (below), then the verdict. No re-review. A non-blocking
  finding you decline to fix is logged with its reason; `verdict` lists them in the log,
  so the accounting shows them.

`plan-guard.py findings` applies this rule (`FINDINGS_NONBLOCKING` means no re-review),
and `verdict` refuses while the last recorded round still has blocking findings.

**Rounds 2 and later verify the fixes; they do not re-sweep the unit.** Each is a new
clean-context `reviewer`, briefed with:

- the previous round's findings and, for each, the cause you traced and the fix;
- the fix diff (`git diff` against a snapshot taken before the fixes);
- the states and flows the fix touches, with one question per flow: "what other state
  can reach this line?";
- the list of files earlier rounds already read, with the instruction to re-read only
  what changed;
- the instruction to mark each finding `origin: "fix"` or `"pre-existing"`, and
  `neighbor` and `flow` as above;
- the scope: the changed functions, **their callers and callees, and sibling paths that
  do the same job** (the interactive and the autonomous path, the save and the reset
  route, the boot read and the live read). Not just the changed lines — a fix that moves
  a check or changes a contract breaks code outside its own diff, and two of this run's
  later findings were exactly that;
- the instruction: confirm each fix is correct and complete, and find defects in that
  scope.

Scope limits what the reviewer hunts, not what gets fixed: a blocking finding a re-review
reports anywhere is fixed. **Do not add new questions to a re-review brief.** "Also
consider ids with spaces" turns verification into a fresh sweep and restarts the
sampling. A question worth asking belongs in round 1, or in the checklist.

**Stop the loop by rule: the cap, the signals, the ladder.** In a measured run, 47 of 88
units went past four review rounds, and the worst had 35 reviews and 38 repairs. From
round 2 on, 79-90% of the findings were caused by the previous repair, and the rounds
after the fourth cost a third of all agent tokens. A unit that keeps producing blocking
findings has a design gap, not a bug list. More repairs make it worse.

- **Count every agent.** Before spawning any review, repair, takeover or verify agent,
  record it: `plan-guard.py spawn --run-id <id> --unit <U-ID> --role
  review|repair|takeover|verify`. Register each lens of round 1 as a `review`. Reviews
  spawned together, with no repair and no recorded round between them, count as one
  round. The controller counts rounds from these records, however the findings files
  are named. It refuses a review the ladder does not allow, and the refusal prints the
  step to take instead.
- **The cap.** One full review, then at most three reviews of the changes:
  `MAX_REVIEW_ROUNDS` in `.plan-guard.conf`, default 4.
- **The signals.** Any one of these stops the loop before the cap:
  - `fix-not-falling`: from round 3, the count of fix-caused findings of medium or worse
    is not falling;
  - `returned`: a finding comes back after an earlier round had it fixed;
  - `same-flow`: medium-or-worse findings in the same `flow` two rounds in a row;
  - `neighbor`: a repair broke the code next to it;
  - `repeating`: the same blocking finding in three rounds in a row. The first repeat is
    `REPEATING`, route `new-builder`; a new builder that repeats it again is a loop.

  A `root-fix` that classifies a finding as `design-gap` is the same signal, earlier:
  take the design review then.

When the cap or a signal is hit, `findings` returns `LOOP_STOP` with its `signals` and a
route. Climb the ladder, one step at a time:

1. **Route `design-review` — you, not a builder.**
   1. Take the unit over (no builder resume). Read every review and repair of the unit in
      order.
   2. Write the state table for the flows under fire: every input class and every state
      it can arrive in (unread, failed, malformed, empty, concurrent, outage, retried).
      For each, what must happen: what is stored, enforced, shown, and said.
   3. Fix against the table once, covering every row, with a test per row that changes,
      shown red before the fix and green after.
   4. Record it: `plan-guard.py design-review --run-id <id> --unit <U-ID> --file <table>
      --reason "<the design cause, in two sentences>"`.
   5. Spawn one review, which checks the code against the table.
2. **Route `escalate` — a takeover one step up the `ship-models` ladder.** Run the
   command the controller prints in the detail's `resolve` field. It is `ship-models.py
   resolve --harness claude --role exceptional --step <n>`, with `<n>` in `step`. A unit
   that escalates a second time gets the next step. Then record the spawn with `spawn
   --role takeover --step <n>`. Spawn it with the resolved model and high effort, as a
   takeover, not as another repair. Its brief holds:
   - the unit's packet;
   - every review and repair of the unit, in order;
   - your state table;
   - the flows and tables the findings touch;
   - the task: find the design cause behind the pattern of findings, and either rewrite
     the weak part as one coherent change, or propose a split of the unit.

   Every flow it changes gets a test, shown red before and green after. Then record one
   `spawn --role verify` and run that review, by a fresh `reviewer`, scoped to the
   takeover's change and the flows it names.
3. **Route `stop`.** The verify review still has blocking findings, or the takeover
   proposes a split or a plan change. The unit stops. Write two lines for the driver to
   carry to the user: what breaks, and what is proposed. Ship every unit it does not
   gate. The only exit from a stopped unit is `override` with the user's decision as its
   reason.

Do not resume a builder, start a new one, or spawn another review to get around a
`LOOP_STOP`. The controller refuses another review and the verdict until the ladder's
step is recorded. It refuses every spawn once the unit has stopped. Grinding past the
ladder is exactly the loop it exists to stop.

**Root-fix every blocking finding.** Apply `root-fix`: trace the real cause (cite
`file:line`), name WHAT/WHY/WHERE, reject band-aids — silent swallow, nil-guards without
cause, `!important`, hardcoded fallbacks. Trivial, surgical or correctness-sensitive
fixes you apply yourself; non-trivial mechanical ones go to a `builder`.

**Verify each round in proportion; verify fully once.** Within a round: build, the
affected packages' tests, and the negative control (mutation) for every test that was
added in that round **or whose target code the round changed** — a fix under an
existing test can make that test vacuous without anyone touching the test. Before the
verdict, once: the full suite, race, lint against the run's base, and every negative
control the unit claims. The verdict's fingerprint is taken after that, so nothing
uncertified lands.

**The project review checklist.** If `.plan-guard.conf` sets `REVIEW_CHECKLIST`, or
`docs/review-checklist.md` exists, pass its path to the builder (as requirements) and to
every round-1 lens (as checks). It holds the defect classes this project's reviews keep
finding. A unit that ships one of them gets the same finding in every unit until it is
written down; `ship-loop`'s compound step keeps the file current.

**Fix rounds resume this unit's builder by default.** It already holds the file map and
its own reasoning, and the findings are external feedback, not self-review. In Claude Code, send the fix brief to the same agent with `SendMessage` (its agent ID from the first spawn) instead of spawning.
Record each fix round with `spawn --role repair` first, resumed or new.
The brief is yours: the finding, and the cause you traced — the builder applies the fix,
it does not re-diagnose. A repair brief starts where the problem is. For each finding it
gives:
- the file and line;
- the cause you traced;
- the test that shows the problem (or the failing scenario to write as that test).

Findings in the same flow go into one repair, not one each. The repair re-runs the tests
of every flow it touched: the project's impact-aware runner on its changed files. It also
checks the unit's state table if there is one. In a measured run, the median repair made
15 calls before its first edit, re-finding what the review had already found. Spawn a
**new** `builder`, resolved as in the Delegation section, when any of these hold:

- the verdict was `drift` — the approach is wrong, and its author will defend or patch it;
- `findings` returned `REPEATING` with route `new-builder`;
- the builder's context is large or has been compacted, so its memory of the unit is a
  summary;
- the fix lands in files another unit owns.

The reviewer is never resumed: every re-review is a new clean-context agent. Keep the
builder open until this unit has a clean verdict; close it at commit.

**Record every review round before you fix it.** Write the round's merged findings as
`{"unit":"<U-ID>","findings":[{"file":"…","title":"…","severity":"…","reachable":true,"origin":"…"}]}`
(an empty list when the review is clean) and run
`plan-guard.py findings --run-id <id> --unit <U-ID> --file <json>`. A finding with no
severity counts as blocking. The controller compares this round's blocking findings with
the last round's, ignoring line numbers and wording noise.

- `FINDINGS_CLEAR` — go to the quality gauntlet, then the verdict.
- `FINDINGS_NONBLOCKING` — batch-fix or log each, verify, go to the quality gauntlet. No
  re-review.
- `FINDINGS_RECORDED` — blocking findings: root-fix, then a round-2+ re-review.
- `REPEATING` — a blocking fix did not take. Route `new-builder` spawns a new builder
  instead of resuming.
- `LOOP_STOP` — the cap or a loop signal was hit. Follow its route (`design-review`,
  `escalate`, or `stop`) as described above. The cap is `MAX_REVIEW_ROUNDS` in
  `.plan-guard.conf` (default 4).

A `VERDICT_DRIFT` with `repeating: true` is the same signal as `REPEATING`, for plan
drift. Log the route you took.

**Quality gauntlet — after review is clean, before the verdict.** Review is judgement;
the gauntlet measures the changed code mechanically. It runs once the last review round
has no blocking findings, and it is not optional: a unit whose legs did not run is
reported as such.

1. **Rigor.** Before the first quality round record it — `quality` refuses without one:
   `plan-guard.py rigor --run-id <id> --unit <U-ID> --level critical|normal|trivial --reason "<why>"`.
   Use the plan's explicit rigor if it sets one; else `critical` for code the Delegation
   section keeps with the orchestrator, `trivial` for documentation or configuration only,
   `normal` otherwise. Judge it against the actual diff: if the change crossed into
   critical code that the recorded rigor did not account for, record the new level first.
   `critical` makes every surviving mutant (and a `partial` mutation run) a `high`
   finding; `normal` raises one `high` finding when the kill rate is under
   `MUTATION_KILL_THRESHOLD` (default 90); `trivial` skips mutation. The other legs run at
   every rigor.
2. **Run the legs** on the working tree, in this order. Resume the unit's builder with
   `SendMessage` to run them and act on them (tier B: you do). With
   `Q="python3 <skills-root>/ship-loop/scripts/quality-run.py"` and
   `C="--repo <repo> --unit <U-ID> --plan <plan> --run-id <id>"`, each runner prints a status word and
   then one JSON leg; `| tail -n 1 > <dir>/<leg>.json` keeps the leg. `<dir>` is outside
   the work tree (e.g. `<run-dir>/quality/<U-ID>/`), so the measured tree stays clean.
   With `--run-id`, mutation, dry and CRAP keep each file's complete result in the run's
   state folder: a rerun after a fix measures only the files whose key changed (the file,
   the tests that run for it, the settings, the tool's version) and reuses the others. The
   leg reports each file under `cache.files` as `cached: true` (reused) or `false`
   (measured now); its totals combine both. Report reused results as reused, never as
   freshly measured. `--no-cache` measures everything again; use it only when a reused
   result is in doubt, and say why.
   1. Mutation — `<skills-root>/ship-loop/tools/bin/cpu run --width <W> --heavy -- $Q
      mutation $C --rigor <level>`. The mutation workers are the `W` tokens the job
      holds, and the project's test command runs with one worker inside each one
      (`SHIP_INNER_WORKERS=1`), so the total stays within the run's CPU budget. If the
      builder already ran this leg at build time and the tree has not changed since, its
      leg file is reused rather than run again. Kill each survivor with a
      test, per Test discipline, or list it under `equivalents` as
      `{"site":"file:line original -> mutant","reason":"<why no test can kill it>"}`.
      The mutation budget is `MUTATION_TIME_BUDGET_SECONDS` (default 600); past it the
      leg reports `partial`.
   2. Dry — `$Q dry $C` (pairs scoring at least `DRY_THRESHOLD`, default 0.82). A
      production pair: reuse the helper, or record why not. A test-test pair goes to step 3.
   3. Removal (pytest only) — for each test-test pair and each `near-duplicate:` review
      finding, map the line ranges to pytest node ids, exempt a test that alone checks a
      plan-stated behaviour, and run `$Q removal $C --baseline <dir>/mutation.json
      --candidate <node id> --exempt <node id>=<reason>` (repeat both flags). Delete only
      the tests it lists as `removable`, then run mutation again. `flagged` and
      `unreached` candidates stay.
   4. CRAP, last, on the final tree — `$Q crap $C`. A changed function scoring above
      `CRAP_THRESHOLD` (default 30) is simplified or split; one whose complexity is at or
      under `CRAP_TEST_FIX_MAX_COMPLEXITY` (default 6) may be brought under by tests
      instead. Any code change reruns the legs from step 1; the rerun runs only what
      changed.

   An `ERROR` word or an empty leg file means the runner failed: read its message, and if
   the leg cannot run, record it as `skipped` with that reason. A missing tool comes back
   as a `skipped` leg on its own.
3. **Record.** The builder returns the leg file paths and its `equivalents`; you write the
   quality file and record it, as with `result` — the controller judges the legs, not a
   chat summary:
   `{"sha":"<git rev-parse HEAD>","equivalents":[…],"legs":[<each leg file's contents, as is>]}`,
   then `plan-guard.py quality --run-id <id> --unit <U-ID> --sha <same sha> --file <json>`.
   Severities it assigns: `high` for a surviving mutant under `critical`, a kill rate
   under the threshold (`normal`), a `partial` run under `critical`, and a CRAP breach; `low` for
   dryer pairs, removal candidates it could not decide, and a CRAP score of N/A. A `dry`
   or `removal` leg never blocks.
   - `QUALITY_CLEAR` — nothing blocking.
   - `QUALITY_SKIPPED` — no leg evaluated the code. Skipped with a reason is not clean:
     report each reason.
   - `QUALITY_FINDINGS` — blocking findings go back to the builder exactly like blocking
     review findings: your fix brief via `SendMessage`, root-fixed, tests per Test
     discipline.
   - `REPEATING` — a blocking finding repeats the previous round of its kind. Do not
     resume the builder with the same instruction: spawn a new builder or take the unit
     over.
   - `ESCALATE` — blocking findings past `MAX_QUALITY_ROUNDS` (default 3, per leg kind,
     separate from `MAX_REVIEW_ROUNDS`). Stop looping: take the unit over, or log a
     decision for the finding and raise the cap in `.plan-guard.conf`.
4. **Route by the tree, not the word.** If the gauntlet changed any file (tests added to
   kill survivors, tests deleted by the removal check, duplicates refactored) or returned
   `QUALITY_FINDINGS`, the changed tree goes back through review (a round-2+ scoped
   re-review of those changes), and the legs run again on the final reviewed tree before
   `verdict`. Only a pass that changed nothing and returned `QUALITY_CLEAR` or
   `QUALITY_SKIPPED` goes straight to the verdict.

`QUALITY_HARD_GATE` (default off) in `.plan-guard.conf` makes `verdict` itself refuse
until the last review round and the last round of each quality kind have no blocking
findings, and every applicable leg — mutation unless `trivial`, dry, crap — has a
recorded round (ran, partial, or skipped with a reason). With it off, this skill is the
gate.

The legs need `mutator`, `dryer` and `crapper` in the tools venv, which
`quality-run.py` finds in `skills.ship-loop-tools` beside the skills root (`QUALITY_TOOLS_DIR` points elsewhere, for a checkout of the
skill outside the skills folder); that venv needs Python 3.11+. The scripts themselves run
under plain `python3`. PHP, JavaScript and CoffeeScript get the dry leg from `jscpd`, which
`ship-loop/tools/scripts/jscpd-sync.py` installs beside that venv; only JavaScript of
those has a CRAP leg. A language the `mutator` tool does not read gets its mutation leg
from an adapter module in `ship-loop/scripts/mutation_adapters/`, one per mutation tool,
with the contract in `quality-run.py`. When a project's language has none, the driver
writes one (`ship-loop/references/run-tooling.md` section 2). A leg skipped as
"unsupported language" is a gap to close, not a result. `quality` records it as a blocking finding, and so is a leg skipped because its adapter cannot run, its tool is missing, or its coverage tooling is missing. A trivial unit is exempt, and so is a project that states `MUTATION_GAP_REASON` in `.plan-guard.conf`. CoffeeScript is compared by exact token
sequence only. Further duplication tools are modules in `ship-loop/scripts/dry_adapters/`.

**Every code-changing pass happens before Step 6.** `verdict` fingerprints the declared
files at the moment it runs, and the audit compares what landed against that fingerprint.
A fix applied *after* the verdict is a change nobody certified, and the audit reports it
as exactly that.

# Step 6 — Verdict, then commit

```
plan-guard.py verdict --run-id <id> --unit <U-ID> --file <json>
```

It refuses a stale `plan_digest` — proof the reviewer read the *locked* plan, not a
remembered one — refuses a `conforms` verdict that contradicts its own findings, refuses
a unit with no recorded review round or whose last round still has blocking findings
(with `QUALITY_HARD_GATE` on, also an unclean gauntlet), and on success mints the
**commit token**. Non-blocking findings open at that point are
written to the log, so the accounting lists them.

`VERDICT_DRIFT` routes back to Step 5, exactly like a Critical finding: drift is a
defect, not a preference. **Never route a drift verdict to a commit.** Re-read the plan
section, re-derive the approach from the code, and fix it — then re-review and re-submit.
The controller counts each drift and will `ESCALATE` rather than let the loop spin.

Then commit. Stage **by path** — only this unit's files, never `git add -A`, so unrelated
uncommitted work stays untouched. The unit's files are exactly its declared files plus
its claims (`plan-guard.py claims --run-id <id> --unit <U-ID>`), never a result list
taken whole. The `commit-msg` hook refuses a staged file that another open unit claims,
and a file this unit neither declares nor claims. The recovery it prints is `claim`, or
leaving the file to its owner. Follow the repo's existing commit convention (mirror
`git log --oneline`); add no model or `Co-Authored-By` trailer unless the repo already
uses one. **Two trailers are required and are the exception to that rule** — they are
machine-readable run state, not attribution:

```
Plan-Unit: U1
Ship-Token: <token from plan-guard.py verdict>
```

The `commit-msg` hook rejects the commit if they are missing or the token does not match.
If the token is refused, this unit has no clean verdict — go back to Step 5 rather than
reaching for `--no-verify`. When a commit genuinely must land without a verdict,
`plan-guard.py override --run-id <id> --unit <U-ID> --reason "<why>"` mints one and writes
the reason into the decision log **and into the audit**, so the exception is read rather
than discovered.

**Never push, and never create a remote,** unless explicitly told to: those are the
human's decisions.

**Do not touch the plan file.** Progress is the commit trailer; `audit` derives coverage
from git. The only sanctioned mid-run plan edit is a deliberate scope change through
`relock --acknowledge "<reason>"`, which expires the certification of every unit whose
spec moved.

# Step 7 — Close out

**Driven mode** — return to the driver: the unit, its commit sha, the verdict, and
anything you logged. Do **not** audit, do **not** release; the driver owns both.

**Standalone mode** — audit, then release, then account:

```
plan-guard.py audit --run-id <id>
plan-guard.py release --run-id <id>
```

`AUDIT_CLEAN` is the goal, but it is **not** the only correct terminal state. An audit
whose findings are exactly the exceptions you deliberately took and recorded — an
`override`, an `allow-dependency` — is `AUDIT_DRIFT` **by design**: those count as drift
so that they get read. Do not loop trying to make such a run come back clean, and do not
reach for a second exception to silence the first. Report the findings and why each one
is there. Every *other* finding — a unit with no commit, a commit with no unit, files
touched that the plan never named, content that changed after the verdict — is a real
divergence to reconcile before you finish.

Then state: what shipped with its sha; what `audit` flagged and why; every decision you
made under ambiguity (from `log --render`, one line each, so it can be vetoed); what
could not be verified and why; and any failing test or build **reported as failing, with
its output**; and, per unit, the quality gauntlet: the rigor and its reason, the kill
rate with survivors and recorded equivalents, tests deleted by the removal check, `dryer`
findings and their disposition, CRAP breaches, and every skipped leg with its reason
(from `plan-guard.py status --run-id <id> --unit <U-ID>` and the log). A leg skipped with
a reason is reported as skipped, never as clean. A unit is not done until it is green,
review-clean, and has no blocking quality finding open. Never claim more than was
verified.

# Operating notes

- **Cite, don't restate.** Where `ce-work` or `ce-plan` owns a rule — worker briefing,
  worker discipline, tree inspection, the result schema, plan immutability — read the
  owner at the step that needs it. A second copy of a rule drifts independently from the
  original (`ce-plan/references/plan-sections.md:365`), which is the failure this skill
  exists to prevent in code.
- **The controller ships with `ship-loop`, not with this skill.** Resolve it, and
  `quality-run.py` beside it, as a sibling: `<skills-root>/ship-loop/scripts/`, where
  `<skills-root>` is the directory that holds this skill's folder. Every refusal it prints
  carries its own recovery command; a refusal is a gate to satisfy, never a reason to
  stop.
- **Log decisions durably as you make them**, not at the end:
  `log --run-id <id> --kind decision --unit <U-ID> --text "<what>" --because "<why>"`.
  The transcript is not a record — it is the first thing the harness compacts. The log is
  append-only and hash-chained. Never reverse a logged decision without logging the
  reversal and its reason.
- **Role → model is `/ship-models`.** Resolve via `ship-models.py` as in the Delegation
  section; do not keep a mapping table in this file. Workers never `set` or `reset`.
