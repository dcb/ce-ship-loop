---
name: root-fix
description: |-
  Diagnose the root cause of a bug before proposing a fix, and reject
  band-aids: silent error swallowing, !important, nil-guards without cause
  analysis, hardcoded fallbacks, broadened queries. Interactively it traces,
  explains what/why/where, proposes, and waits for approval before editing.
  With mode:pipeline it runs unattended inside a ship-unit iteration: it
  applies convergent fixes, defers divergent ones with a decision context,
  and never commits. Invoke when reporting or investigating a bug, or from a
  review-finding loop that needs the cause rather than a patch.
---

# Root-cause discipline

A bug has been reported — in this turn's args or in the preceding message. Apply the
protocol below to that bug. Do not skip steps.

**Mode.** Bare invocation is **interactive**: analysis is the deliverable and step 5's
approval gate holds. `mode:pipeline`, set by an orchestrator such as `ship-unit`, is
**unattended**: read [Pipeline mode](#pipeline-mode) below — it replaces the approval
gate with the convergent/divergent boundary and forbids committing. Strip the mode token
from the bug description before using it.

## 1. Reproduce and trace before proposing anything

- Read the actual code path end-to-end. Open every file involved.
- Identify the exact lines where observed behaviour diverges from intent.
- Cite `file:line` for every claim. No "I think" or "probably" — point at code.

**The investigation procedure is `ce-debug`'s, not ours.** Read
`ce-debug/references/investigate.md` and follow it for triage, reproduction, environment
sanity, backward tracing, tracker/PR-history search, and hypothesis grounding. When the
bug does not reproduce reliably, or involves timing, concurrency, a performance
regression, or framework-specific tracing, read
`ce-debug/references/investigation-techniques.md` as well. Read the owner rather than a
paraphrase here — when CE tightens that procedure, this skill inherits the change.

What this skill adds on top is the discipline in steps 3 and 5: CE's own anti-pattern
reference does not ban band-aids, and its Phase 2 gate is not an edit-blocking approval
gate.

## 2. Explain the root cause in plain language

State, in this order:

- **What** is happening — the observable symptom, mechanically.
- **Why** it is happening — which assumption was violated, which contract broken.
- **Where** the cause lives (`file:line`), and how it propagates to the symptom.

Do not propose a fix yet. If you cannot explain the cause, keep tracing. `ce-debug`'s
causal-chain gate applies here as written — `ce-debug/SKILL.md:58` owns the findings
block the gate demands, and `ce-debug/SKILL.md:11` the escalation rule for a cause that
will not confirm. This section names *what to say*, not how to find it.

## 3. Forbidden band-aids

A fix that does any of these is almost certainly wrong:

- Silent error swallowing (`_ = err`, ignored returns, empty `catch`).
- `!important`, z-index escalation, or other CSS shouting.
- `if x == nil { return }` without knowing **why** `x` is nil.
- Type assertions added to silence the compiler.
- Hardcoded fallbacks that skip the broken logic.
- Try/except over a call you don't understand.
- Broadening a query or lowering a threshold to "make it work".
- Handling the one input or state the finding names when the cause is that nobody
  decided what the whole class should do (every failed read, every malformed entry,
  every outage). The next review finds the sibling case. See the design gap below.

If the proposed fix matches any of these, restart from step 1. **This list holds in
pipeline mode too** — an unattended run is exactly where a band-aid gets committed
unread.

## 4. Propose the fix that addresses the cause

- Minimal, surgical change. Touch only what the root cause requires.
- Cite the lines to change and explain why each line is the right place.
- If the cause is in code better left alone — third-party, generated, legacy — say so
  explicitly and ask before working around it.

## 5. Wait for approval before editing files

**Interactive mode only.** Do not edit files until the human says "go" / "fix it" /
"implement". Analysis is the deliverable for this skill, not a diff.

<a id="pipeline-mode"></a>

## Pipeline mode (`mode:pipeline`)

Run fully non-interactively. **Never call a blocking-question tool**: there is no human
in this turn, and a question is a stall, not caution. Steps 1-4 apply unchanged. Step 5
does not: it is replaced by the boundary below.

### The fix-authority boundary: convergent vs divergent

The boundary is `ce-debug`'s — read
`ce-debug/references/pipeline-mode.md#the-fix-authority-boundary-convergent-vs-divergent`
and apply it as written, including its emergent-trade-off rule when the caller passes a
trajectory. In short, and only as a pointer to that file:

- **Convergent** — the fix repairs a real defect so the code meets its planned and tested
  intent. **Apply it.**
- **Divergent** — the fix would change a deliberate contract, API shape, default, or
  product decision rather than repair a bug; or the "failure" is a test asserting
  intended behaviour that the fix would reverse. **Defer it.** When genuinely unsure,
  prefer deferring with a crisp decision context over guessing.

### A third class: design gap

Some findings are neither a bug against a decided intent nor a request to change one:
the intent was never decided. Classify a finding as a **design gap** when any of these
holds:

- the fix needs a new state, flag, mode or fallback that the plan does not name
  ("mark the list unread", "fail closed on a read error", "normalise at boot");
- the finding's origin is the previous round's fix, and the fix you would write now
  is another case of the same behaviour;
- the honest answer to "what should happen here" is a choice among several reasonable
  behaviours, and the plan, the code and the conventions do not pick one.

Do not patch the reported case. Return `design-gap` to the caller with:

- the behaviour in question, in one line;
- the input classes and states you can see it arriving in (unread, failed, malformed,
  empty, concurrent, outage, absent);
- for each, what the code does now, and your lean on what it should do;
- which leans are convergent (they follow from the plan or an existing invariant) and
  which are divergent (a product decision).

`ship-unit`'s design pass turns that into a state table and fixes against it once. A
design gap whose leans are all convergent is applied by the caller in that pass; a
divergent row is deferred like any divergent fix. Patching case by case is how one unit
spent six review rounds on the same behaviour, each fix creating the next finding.

### The inherited envelope, narrowed

Being invoked by an orchestrator is **not** itself authorization. You mutate under the
envelope the caller holds, and inside a `ship-unit` iteration that envelope is narrower
than `ce-debug`'s own:

- **Allowed:** edit the files the unit's packet declares, and run its verification.
- **Never:** commit. **A fix returns to the caller uncommitted.** The unit's commit is
  minted from a conformance verdict over the *whole* unit, and a fix that commits itself
  lands work no verdict has seen — the audit then reports the unit's content as changed
  after review, which is exactly what happened. Committing is `ship-unit`'s Step 6, not
  yours.
- **Never:** push, create a remote, merge, rebase, force-push, or touch the plan file.
- **Never:** widen the unit's declared file set. Work the fix genuinely needs outside
  those paths is a `scope_expansion` for the caller to decide, not a quiet edit.

You may always **narrow** this envelope — defer a fix, return a residual — and never
broaden it. A fix can be convergent in content and still out of envelope in mechanism;
that is a deferral, not a licence.

### Record the classification where it will be read

**Every finding gets a recorded classification and rationale** — convergent, divergent,
or design gap — before you return. In a guarded run the record is the decision log — append-only,
hash-chained, and rendered into the run's final accounting beside the audit, so the
classification is read rather than discovered:

```
plan-guard.py log --run-id <id> --kind decision --unit <U-ID> \
  --text "convergent: nil deref at parser.py:88, guard removed and the caller fixed" \
  --because "repairs a real defect against the unit's existing test intent"
```

For a deferral, the `--because` carries the **decision context**: the invariant the fix
would have to satisfy, why no bounded convergent change satisfies it, the options, and
your lean. That text is what a human needs to decide, so write it for them, not for the
log.

Unguarded (`--no-guard`, or no run id) there is no log to write to: return the same
classification and rationale in your result, and say plainly that nothing else recorded
it.

### Return to the caller

Return, without committing:

- each finding, its classification, and the `file:line` cause;
- what you changed, by path, for the convergent ones;
- the deferred items with their decision context;
- the design gaps, each with its input classes, states and leans;
- the verification you ran and its actual output — a failing check is reported as
  failing, never dressed as done.

**A deferral is not a failure of this skill.** A divergent fix applied unattended is one
of the few ways an autonomous run can do real damage; deferring it with a context a human
can act on is the skill working.
