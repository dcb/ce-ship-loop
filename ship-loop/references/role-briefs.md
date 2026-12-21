# Builder, repair and scout briefs (skeletons)

Start each draft with `=== BRIEF ===`, then the run's `briefs/template.md` and the task below.
For every builder and repair, including resumed work, run
`brief-fill DRAFT --role builder --run-id R --unit U --out FILE` (use `--role repair` for repairs).
It inserts the applicable project checklist rows before the closing line.

Carry the **open-items list** in every brief and result until closed (write “none” if empty).
For each held patch, missing route, unallocated number or outside dependency give its owner,
approval or allocation needed, exact closing check and disposition. Close only with the result
on the combined change. Report contradictions and exhausted allocations to the driver.

**Closing line, on every brief template (builder, repair, review, takeover, verify, scout, unit orchestrator):**

> Return at most 15 lines; the detail goes in your result/findings file.

## Builder
Give the packet path and verbatim contents, design note and checklist paths, ship-unit's
Scope and Test discipline verbatim, and the claim rule. Build exactly the design note.
Stop and report if it cannot be built as written. Do not spawn sub-agents. Run impact-aware
tests, the changed real path and finish before reporting. Step 7 owns full acceptance.
Include ship-unit's early-run exceptions in builder and repair briefs.
Write `results/<UNIT>-<attempt>.json` using the implementation result schema. Its evidence
must include the list and a query inventory for every changed access (caller, columns used,
expected rows, calls per request, limiting index, measured work on realistic data). Include
the guard removed, failed assertion and observed wait for races.
Closing line.

## Repair
One repair per flow. Give the Test discipline section, file and line, traced cause, failure
class and failing case. Flag contrary evidence. In `results/<UNIT>-repair-<N>-return.json`
give the search used across adjacent paths, every match, the change or reason for leaving
each, and a test catching the next variant. Refresh the builder evidence. Closing line.

## Scout
One narrow question or mapping task, the paths it may read, the output file it writes, "read-only
on the repository". Closing line.
