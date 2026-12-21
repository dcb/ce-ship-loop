# Takeover and verify brief templates (read by `tools/bin/brief-fill`)

Placeholders are `{{NAME}}`; `@@if` blocks as in `review-brief.md`. The takeover is
registered first: `plan-guard.py spawn --role takeover --step N --note "provider=<p> model=<m>
effort=high avoid=<providers of the builder and of the reviewers whose findings kept
recurring>"` (in T3 the controller refuses a takeover without these fields, on a provider in
`avoid`, or below high effort). Fill with
`brief-fill takeover-brief --out <run dir>/briefs/<UNIT>-takeover.md --set UNIT=... --set RUN_ID=... --set RUN_DIR=... --set REPO=... --set PACKET=... --set NOTE=... --set GUARD=... --set CHECKLIST=... --list HISTORY="<run dir>/{reviews,results,notes}/<UNIT>-*" [--file TABLE=<state table>]`
and pass `--flag table` when the driver wrote a state table. Fill the verify template the
same way with `--flag verify`, after the takeover has finished.

=== BRIEF ===
@@if !verify
# {{UNIT}} takeover: the review loop did not converge

You take this unit over. You were chosen on a different provider from the builder and from
the reviewers whose findings kept coming back, at high reasoning effort, so that you do not
repeat their blind spots. Repo {{REPO}}, shared checkout, {{UNIT}} uncommitted. Run {{RUN_ID}},
run dir {{RUN_DIR}}. Take the tool table and the output rules from {{RUN_DIR}}/briefs/template.md.

## Read, from disk, in this order
1. The spec: {{PACKET}} (the plan section, verbatim) and the design note {{NOTE}}.
2. Every review, repair and result of the unit, oldest first (findings, causes, fixes):
{{HISTORY}}
3. The decision log for the unit: `python3 {{GUARD}} log --run-id {{RUN_ID}} --render | grep -B1 -A3 {{UNIT}}`.
4. The code in the tree for every function the findings name, its callers and sibling paths.
5. The project review checklist: {{CHECKLIST}}.
@@end
@@if !verify,table
6. The driver's state table, written as input for you, not as a ruling:
{{TABLE}}
@@end
@@if !verify

## Your task
1. **Judge the cause.** Is the design the cause, or are the findings independent defects?
   A design cause shows as: the same state or flow failing in different ways round after
   round, a repair that broke its neighbour, a rule enforced in more than one place, a
   state nobody listed. Say which, with the evidence, in the first lines of your result.
2. **If the design is the cause:** redesign the weak part as ONE change. Write the state
   table you build against (every input class in every state: unread, failed, malformed,
   empty, concurrent, outage, retried, crash between steps; what is stored, refused,
   shown, said) to {{RUN_DIR}}/notes/{{UNIT}}-takeover-table.md before you change code.
   **If it is not:** fix each remaining finding at its cause, one change per cause.
3. **Prove each changed row red, then green** (R8): with the project's break-to-red helper
   (`breakred ... --copy`) or before the fix; a test with no source row is not written (R1).
   Run affected tests, the changed real path and finish. Step 7 owns full acceptance.
   Run it early too if required, implicated in the fix or essential for this proof.
4. Keep to the unit's files and claims (`plan-guard.py claim` before you write); a file
   outside them is reported as `scope_expansion`. Never invent a business rule: stop and
   ask. Do not spawn sub-agents. Never push or commit.
5. **Return a result like a builder**: write {{RUN_DIR}}/results/{{UNIT}}-takeover.json in the
   result schema (`plan-guard.py result` shape) with `cause` ("design" or "defects"),
   the table path, the files changed and the tests added or changed with their red/green proof.
@@end
@@if verify
# {{UNIT}} verify review of the takeover

Repo {{REPO}}, shared checkout, {{UNIT}} uncommitted, run {{RUN_ID}}. You run on a provider
different from the takeover's. You are read-only on the repository. This round checks ONLY
the takeover's change and its state table; do not sweep the unit again.

## Read, from disk
- The takeover's result {{RUN_DIR}}/results/{{UNIT}}-takeover.json and its table {{RUN_DIR}}/notes/{{UNIT}}-takeover-table.md.
- The spec {{PACKET}} and the note {{NOTE}}; the unit's earlier findings:
{{HISTORY}}
- The diff of the takeover: {{DIFF}}.

## Check
1. Does the code do what every row of the table says, in every state? Break each changed row
   in a scratch copy under /tmp/{{UNIT}}-verify (never in the tree) and see its test go red.
2. Is each earlier blocking finding fixed at its cause, and does anything the takeover
   touched now break a neighbour?
3. Findings use the review schema (severity, reachable, origin, scenario, fix); blocking is
   critical, high or reachable medium. Submit with your own key:
   `python3 {{GUARD}} submit --run-id {{RUN_ID}} --unit {{UNIT}} --key {{KEY}} --kind findings --file {{FINDINGS_FILE}}`
@@end

Return at most 15 lines; the detail goes in your result/findings file.
