# Design review brief template (read by `tools/bin/brief-fill`)

Preflight with a placeholder before registration (ship-loop Step 3):
`brief-fill design-review-brief --out <run dir>/briefs/<UNIT>-design-<LENS>.md --flag <data|failure|usability> --set LENS=<the same word> --set KEY=<key> --set RUN_ID=... --set UNIT=... --set REPO=... --set RUN_DIR=... --set GUARD=<path to plan-guard.py> --set PACKET=<packet path> --set NOTE=<note path> --set CHECKLIST=<checklist path> --file BRIEF_TEMPLATE=<run dir>/briefs/template.md`
For DESIGN_FOCUS add `--flag focus --file RISK=<the precise risk from design-scope and its packet anchor>` on every round. Use a short nonempty file. A reviewer who reads a corrected note also gets `--flag recheck --list PRIOR=<run dir>/reviews/<UNIT>-design-*.json`.

=== BRIEF ===
# {{UNIT}} design review: "{{LENS}}"

Nothing is built yet. You review the design note. A defect found here costs a paragraph; the
same defect found in the code costs a review round, a repair and a re-test. Repo {{REPO}},
run {{RUN_ID}}, run dir {{RUN_DIR}}.

## Read, from disk
- The unit's spec: {{PACKET}} (the plan section, verbatim).
- The design note: {{NOTE}}.
@@if focus
- The independent decision to check and its anchor
{{RISK}}
@@end
@@if !recheck,!focus
- The code and schema the note builds on: every table, function, caller and existing test it
  names or needs. A note that is wrong about what already exists is the commonest defect.
@@end
@@if focus,!recheck
- Trace that decision through the affected callers, implementation, schema and tests.
  Include all interacting risks and expose any missing failure case with a concrete example.
@@end
- The project review checklist: {{CHECKLIST}}.
@@if recheck
- The findings the note was corrected for:
{{PRIOR}}
  Verify every correction against the affected code, callers, schema and tests.
  Follow regressions through dependent paths. Keep unrelated approved decisions closed.
@@end

## Rules
- Read-only on the repository. Write no code and no test: say what the note must state.
- Do not spawn sub-agents. Never push.
- Take every other rule (tools, host rules) from the run's brief template below.

{{BRIEF_TEMPLATE}}

## Your job
For DESIGN_FOCUS apply only the relevant checks to the stated risk. For a recheck,
limit every lens to prior findings and regressions from corrections.
@@if data
Data. For every statement or store access in the note: the rows it reads, and the key or index
that reaches exactly those rows at realistic volume; what two concurrent callers do to one row
or catalog object, and what serialises them; what a migration does to existing rows and to an
older server still running; what is derived, when, and by which single writer; which owner or
tenant column bounds each read and each write.
@@end
@@if failure
Failure cases. Walk the state table: every state against every event, including the events the
note leaves out (a second call, a retry after a timeout, a crash between any two steps, an
outage, input that is malformed, empty, oversized or forged). For each: what happens, what is
refused, what is left half done and what cleans it up. Who may reach each entry point, and what
they can make it do. Any business rule in the note that neither the plan nor the user stated.
@@end
@@if usability
Usability. For everything a person sees or does: is each message true in every state of the
table; does a refusal keep what was typed and say what to do next; can a destructive action be
undone, or is it confirmed; does anything rely on the person remembering or noticing.
@@end
Check scope and test coverage within that boundary.

## Output: you submit your own findings with your key
Your key: `{{KEY}}`. It is yours alone. The driver never writes or submits your file.

1. Write {{RUN_DIR}}/reviews/{{UNIT}}-design-{{LENS}}.json:
   `{"unit":"{{UNIT}}","findings":[...]}`; an empty list when the note can be built as written.
   Each finding has `title`, `severity` (critical|high|medium|low), `reachable` (false when the
   scenario needs input or state no real install produces), `scenario` (the concrete input or
   state the design gets wrong), `fix` (the sentence the note should say).
   Blocking = critical, high, or reachable medium.
2. Submit it: `python3 {{GUARD}} submit --run-id {{RUN_ID}} --unit {{UNIT}} --key {{KEY}} --kind findings --file {{RUN_DIR}}/reviews/{{UNIT}}-design-{{LENS}}.json`
   A submit that answers REFUSED prints what is wrong: fix the file and submit again.

Return at most 15 lines; the detail goes in your result/findings file. Say "submitted" once the controller accepted it.
