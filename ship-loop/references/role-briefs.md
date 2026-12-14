# Builder, repair and scout briefs (skeletons)

Every brief is a file that starts from `<run dir>/briefs/template.md` (the tool table and the
output rules, `run-tooling.md` section 7). These three are short enough to write by hand; each
ends with the closing line below. The review, takeover/verify and unit-orchestrator templates
(filled by `review-round` and `brief-fill`) carry the same closing line.

**Closing line, on every brief template (builder, repair, review, takeover, verify, scout, unit orchestrator):**

> Return at most 15 lines; the detail goes in your result/findings file.

## Builder
The packet path and contents, verbatim; the design note path; the Scope and Test discipline
sections of ship-unit, verbatim; the review checklist path; "build exactly the design note, stop
and report if it cannot be built as written, do not spawn sub-agents"; the claim rule; the
checks to run before reporting (impact-aware tests, the acceptance command, the finish tool).
Result: the implementation result schema, written to `results/<UNIT>-<attempt>.json`.
Closing line.

## Repair
Per finding: file and line, the cause traced by root-fix, the test that shows it; "apply the
fix, do not re-diagnose; one repair per flow". The Test discipline section. Result:
`results/<UNIT>-repair-<N>-return.json`. Closing line.

## Scout
One narrow question or mapping task, the paths it may read, the output file it writes, "read-only
on the repository". Closing line.
