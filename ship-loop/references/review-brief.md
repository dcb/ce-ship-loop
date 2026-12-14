# Review brief template (read by `tools/bin/review-round`; do not hand-edit a written brief)

Placeholders are `{{NAME}}`. A block `@@if CONDITIONS` ... `@@end` is kept when every
condition (comma-separated) holds: `round1`, `later` (round 2 or more), `verdict` (this lens
submits the verdict), `noverdict`, `interdiff`, `note`, `lens=NAME`. The tool fills this in; nothing below the
line `=== BRIEF ===` is shown to a reviewer until it is.

=== BRIEF ===
# {{UNIT}} review, round {{ROUND}}: lens "{{LENS}}"
@@if later
This round verifies the fixes of the last one. Do not sweep the whole unit again.
@@end

Repo {{REPO}}, branch {{BRANCH}}, shared checkout, {{UNIT}} uncommitted. Run {{RUN_ID}}, run dir {{RUN_DIR}}.
@@if note

{{MODEL_NOTE}}
@@end

## Read, from disk
- The unit's spec: {{PACKET}} (the plan section, verbatim) and the design note {{NOTE}} (if it has a "Revised" section, that wins). The build was to the note.
- The builder's report, if any: {{RUN_DIR}}/results/{{UNIT}}-*.json. These are claims, not evidence.
- The driver's rulings and decisions for the unit: `python3 {{GUARD}} log --run-id {{RUN_ID}} --render | grep -B1 -A3 {{UNIT}}`. A ruling there is the owner's to veto, not yours to re-open.
- The diff: {{DIFF}}. Generated paths are left out ({{GENERATED}}); check generated code only through the project's codegen check.
@@if interdiff
- What changed since the last round, per file: {{INTERDIFF}}.
@@end
@@if later
- The previous round's findings and the driver's cause and fix for each:
{{PRIOR_FILES}}
@@end
- Read the code in the tree for the changed functions, their callers, callees and sibling paths.
- The project review checklist: {{CHECKLIST}}.

## Rules
- You are read-only on the repository: change no file in it. Scratch copies and break-to-red experiments go under /tmp/{{UNIT}}-r{{ROUND}}-{{LENS}} (use the project's break-to-red helper with `--copy`).
- Read the code, not the builder's claims. Run what you need (builds, tests, greps), through the project's own commands.
- Do not spawn sub-agents. Never push.
- Take every other rule (tools, host rules, what you may touch) from the run's brief template below.

{{BRIEF_TEMPLATE}}

## Test discipline (R1–R9), verbatim from ship-unit
{{TEST_DISCIPLINE}}

## Your job
@@if round1,lens=correctness
Correctness and conformance. Does the code do what the packet and the design note say, in every state?
- Every item the packet and the note ask for is built and wired to its real entry point: nothing missing (`missing_work`), nothing added (`extra_work`).
- Every state and event of the note's state table: what happens, what is refused, what the person is told.
- Errors are handled or returned, never swallowed; no placeholder, `TODO`, or constant standing in for a computation.
- Each test traces to a plan scenario, a state-table row or an acceptance example (R1), and would fail without the code it covers (R8).
@@end
@@if round1,lens=adversarial
Adversarial. Find the input or state that defeats it.
- Input classes in every state: unread, failed, malformed, empty, oversized, concurrent, retried, after an outage, after a crash between any two steps.
- Privilege and trust: who may reach this that should not; what a crafted identifier, a collision or a limit (name length, size) does.
- Secrets: can a credential reach a log, an error message, a metric or a test log?
- Prove each claim you can with a failing test in a scratch copy.
@@end
@@if round1,lens=data-access
Data access. For every changed statement or store access, run the store's own plan or explain tool on realistic volume and report: data read against data returned, fields read against fields used, any access inside a loop or in a function called per row, any work list that reads closed history, the index that serves the key. Each such defect is `high` whatever it costs on test data.
@@end
@@if round1,lens=security
Security. Authentication, trust boundaries, secrets, data isolation, external input: who may do what, what a caller can make the code do, what leaks (logs, errors, headers, timing), default grants and privileges, injection at every boundary.
@@end
@@if round1,lens=human-factors
Human factors. For a person in a hurry on a bad day: every message is true in every state; a refusal keeps what was typed and says what to do next; a destructive action can be undone or is confirmed; nothing relies on the person remembering or noticing; the failure is recoverable.
@@end
@@if round1,lens=ci
CI. Every CI step proves something and nothing passes vacuously: a check that reports green when its tool errored, a path filter that skips what it should run, a cache keyed on too little or too much, an action not pinned to a full commit SHA, permissions wider than the job needs, a secret exposed to a fork, a step that cannot fail. Show each claim by a planted fault where you can.
@@end
@@if later
1. For each previous finding: is it fixed at its cause? Does its proving test or gate row fail without the fix? Break it in a scratch copy, never in the tree. What other state reaches the changed lines?
2. Report any new defect the fixes caused (`origin` "fix") and any neighbour they broke (`neighbor` true). Do not raise new questions about code the fixes did not touch: they belong to round 1 or the checklist.
3. Judge the changes of this round through the lens "{{LENS}}":
   - correctness: conformance to the packet and note, the state table, the tests;
   - adversarial: the input or state that now defeats the fix;
   - data-access: the plan of each changed statement; security: trust and data isolation; human-factors: what the person is told; ci: the CI rules of round 1.
@@end

## Output: you submit your own results with your key
Your key: `{{KEY}}`. It is yours alone: use it only for the commands below. The driver never writes or submits your files.

1. Write {{FINDINGS_FILE}}:
   `{"unit":"{{UNIT}}","round":{{ROUND}},"lens":"{{LENS}}","findings":[...]}`; an empty list when clean. Each finding has `title`, `file`, `line`, `severity` (critical|high|medium|low), `reachable` (false when the scenario needs input or state no real install produces), `origin` ("fix" when caused by the previous round's fix, else "pre-existing"), `flow` (the user-visible flow, optional), `neighbor` (bool), `scenario` (a concrete input or state to a wrong result, writable as a failing test), `evidence`, `fix`.
   Blocking = critical, high, or reachable medium, with a scenario that can be written as a failing test. Redundant tests are one finding, severity high, title starting `near-duplicate:`.
2. Submit it: `python3 {{GUARD}} submit --run-id {{RUN_ID}} --unit {{UNIT}} --key {{KEY}} --kind findings --file {{FINDINGS_FILE}}`
@@if verdict
3. Write {{VERDICT_FILE}}, on the whole final tree against the packet:
   `{"unit":"{{UNIT}}","plan_digest":"{{PLAN_DIGEST}}","verdict":"conforms"|"drift","extra_work":[],"missing_work":[],"notes":"..."}`
   (both arrays always present; `conforms` needs both empty).
4. Submit it: `python3 {{GUARD}} submit --run-id {{RUN_ID}} --unit {{UNIT}} --key {{KEY}} --kind verdict --file {{VERDICT_FILE}}`
@@end
@@if noverdict
This lens submits findings only; the correctness lens submits the verdict.
@@end
A submit that answers REFUSED prints what is wrong: fix the file and submit again (each kind is accepted once per key after it passes).

Return at most 15 lines; the detail goes in your result/findings file. Say "submitted" for each file the controller accepted.
