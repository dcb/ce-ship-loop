"""Tests for the controller side of the ship-loop rework.

C1 reviewer keys (spawn mints, submit stores, findings and verdict come from the
reviewer), C2 the driver reads the final diff, C3 the acceptance leg's judge,
C4 mutation and CRAP block only critical code, C5 the plan check at lock and the
size of an area, C6 the checkpoint between areas. quality-run.py's own
`acceptance` mode is exercised in quality-run-selftest.sh.

Run: python3 -m unittest discover -s ship-loop/tests -v
"""
import json
import unittest

from test_plan_guard_quality import QualityHarness, acceptance, crap, dry, mutation, skipped
from test_plan_guard_review import PLAN, PLAN_CHECK, READ_NOTE, RUN, UNIT, Harness, blocking, low


class Reviewed(Harness):
    """A run with U1 briefed; helpers for what a spawned reviewer submits."""

    def spawn(self, role="review"):
        out = self.guard("spawn", "--run-id", RUN, "--unit", UNIT, "--role", role)
        self.assertEqual(out[0], "SPAWNED", out)
        return out[1]

    def file(self, name, doc):
        path = self.tmp / name
        path.write_text(json.dumps(doc), encoding="utf-8")
        return path

    def findings_doc(self, items):
        return {"unit": UNIT, "findings": items}

    def submit_as(self, key, kind, path):
        return self.guard("submit", "--run-id", RUN, "--unit", UNIT, "--key", key, "--kind", kind, "--file", str(path))

    def merged(self, items):
        """The driver's merged findings file, recorded with `findings`."""
        path = self.file("merged.json", self.findings_doc(items))
        return self.guard("findings", "--run-id", RUN, "--unit", UNIT, "--file", str(path))


class ReviewerKeys(Reviewed):
    def test_spawn_mints_a_key_for_review_and_verify_only_and_stores_its_hash(self):
        body = self.spawn("review")
        self.assertRegex(body["key"], r"^[0-9a-f]{32}$")
        self.assertIn("give this key to the reviewer in its brief", body["note"])
        entry = self.manifest()["unit_state"][UNIT]["spawns"][0]
        self.assertNotEqual(entry["key_sha"], body["key"])
        self.assertEqual(len(entry["key_sha"]), 64)
        self.assertEqual((entry["used_findings"], entry["used_verdict"]), (False, False))
        self.assertNotIn(body["key"], json.dumps(self.manifest()))
        self.assertNotIn("key", self.spawn("repair"))

    def test_submit_with_a_wrong_key_is_refused(self):
        self.spawn()
        path = self.file("f.json", self.findings_doc([]))
        word, _, rc, err = self.submit_as("0" * 32, "findings", path)
        self.assertEqual((word, rc), ("REFUSED", 1))
        self.assertIn("holds this key", err)

    def test_a_repair_spawn_has_no_key_to_submit_with(self):
        self.spawn("review")
        self.spawn("repair")
        path = self.file("f.json", self.findings_doc([]))
        self.assertEqual(self.submit_as("", "findings", path)[0], "REFUSED")

    def test_a_key_submits_each_kind_once(self):
        key = self.spawn()["key"]
        path = self.file("f.json", self.findings_doc([low("a nit")]))
        word, body, rc, _ = self.submit_as(key, "findings", path)
        self.assertEqual((word, rc, body), ("SUBMITTED", 0, {"unit": UNIT, "kind": "findings", "spawn": 0}))
        stored = self.runs / RUN / "submissions" / "U1-0-findings.json"
        self.assertEqual(stored.read_bytes(), path.read_bytes())
        self.assertTrue(self.manifest()["unit_state"][UNIT]["spawns"][0]["used_findings"])
        word, _, rc, err = self.submit_as(key, "findings", path)
        self.assertEqual((word, rc), ("REFUSED", 1))
        self.assertIn("already submitted its findings", err)
        verdict = self.verdict_file()
        self.assertEqual(self.submit_as(key, "verdict", verdict)[0], "SUBMITTED")
        self.assertEqual(self.submit_as(key, "verdict", verdict)[0], "REFUSED")

    def test_submit_validates_what_it_stores(self):
        key = self.spawn()["key"]
        bad = self.file("bad.json", {"unit": UNIT, "findings": [{"title": "x", "severity": "urgent"}]})
        word, body, _, _ = self.submit_as(key, "findings", bad)
        self.assertEqual(word, "REFUSED")
        self.assertTrue(body["errors"])
        wrong = self.file("wrong.json", {"unit": UNIT, "plan_digest": "0" * 64, "verdict": "conforms",
                                         "extra_work": [], "missing_work": []})
        self.assertEqual(self.submit_as(key, "verdict", wrong)[0], "REFUSED")
        self.assertFalse((self.runs / RUN / "submissions").exists())
        self.assertFalse(self.manifest()["unit_state"][UNIT]["spawns"][0]["used_findings"])

    def test_findings_round_is_refused_while_a_reviewer_has_not_submitted(self):
        self.spawn()
        word, body, rc, err = self.merged([])
        self.assertEqual((word, rc), ("REFUSED", 1))
        self.assertEqual((body["code"], body["spawns"]), ("missing_submissions", [0]))
        self.assertIn("plan-guard.py submit", err)
        self.assertEqual(self.manifest()["unit_state"][UNIT].get("review_rounds") or [], [])

    def test_a_dropped_finding_is_refused(self):
        key = self.spawn()["key"]
        self.submit_as(key, "findings", self.file("s.json", self.findings_doc(
            [blocking("real bug", file="pkg/foo.go"), low("a nit")])))
        word, body, rc, _ = self.merged([low("a nit")])
        self.assertEqual((word, rc, body["code"]), ("REFUSED", 1, "dropped"))
        self.assertEqual(body["dropped"], ["pkg/foo.go: real bug"])

    def test_a_downgraded_finding_is_refused(self):
        key = self.spawn()["key"]
        self.submit_as(key, "findings", self.file("s.json", self.findings_doc(
            [blocking("real bug", file="pkg/foo.go")])))
        word, body, rc, _ = self.merged([low("real bug", file="pkg/foo.go")])
        self.assertEqual((word, rc, body["code"]), ("REFUSED", 1, "downgraded"))

    def test_marking_a_finding_unreachable_is_a_softening_too(self):
        key = self.spawn()["key"]
        self.submit_as(key, "findings", self.file("s.json", self.findings_doc(
            [{"title": "odd", "severity": "medium"}])))
        word, body, _, _ = self.merged([{"title": "odd", "severity": "medium", "reachable": False}])
        self.assertEqual((word, body["code"]), ("REFUSED", "downgraded"))

    def test_the_merged_round_may_add_and_raise(self):
        key = self.spawn()["key"]
        self.submit_as(key, "findings", self.file("s.json", self.findings_doc(
            [{"title": "odd", "severity": "medium", "file": "pkg/foo.go"}])))
        word, body, rc, _ = self.merged([
            {"title": "odd", "severity": "high", "file": "pkg/foo.go"},
            blocking("one the driver saw", file="pkg/foo.go"),
        ])
        self.assertEqual((word, rc), ("FINDINGS_RECORDED", 0), body)
        self.assertEqual(body["count"], 2)

    def test_two_reviewers_of_one_round_must_both_be_in_the_merge(self):
        first, second = self.spawn()["key"], self.spawn()["key"]
        self.submit_as(first, "findings", self.file("a.json", self.findings_doc([low("from the first")])))
        self.assertEqual(self.merged([low("from the first")])[1]["spawns"], [1])
        self.submit_as(second, "findings", self.file("b.json", self.findings_doc([low("from the second")])))
        word, body, _, _ = self.merged([low("from the first")])
        self.assertEqual((word, body["code"], body["dropped"]), ("REFUSED", "dropped", ["(no file): from the second"]))
        self.assertEqual(self.merged([low("from the first"), low("from the second")])[0], "FINDINGS_NONBLOCKING")

    def test_the_next_round_needs_only_its_own_spawns(self):
        key = self.spawn()["key"]
        self.submit_as(key, "findings", self.file("a.json", self.findings_doc([low("old nit")])))
        self.assertEqual(self.merged([low("old nit")])[0], "FINDINGS_NONBLOCKING")
        self.assertEqual(self.merged([])[0], "FINDINGS_CLEAR")  # no spawn since: nothing to hold it to
        self.spawn()
        self.assertEqual(self.merged([])[1]["code"], "missing_submissions")


class VerdictFromTheReviewer(Reviewed):
    def clean_round(self):
        key = self.spawn()["key"]
        self.submit_as(key, "findings", self.file("f.json", self.findings_doc([])))
        self.assertEqual(self.merged([])[0], "FINDINGS_CLEAR")
        return key

    def run_verdict(self, *extra):
        return self.guard("verdict", "--run-id", RUN, "--unit", UNIT, *extra)

    def test_verdict_without_a_submission_is_refused_with_the_recovery(self):
        self.clean_round()
        self.read()
        word, body, rc, err = self.run_verdict()
        self.assertEqual((word, rc, body["code"]), ("REFUSED", 1, "no_submitted_verdict"))
        self.assertIn("the reviewer submits its verdict: plan-guard.py submit --run-id r1 --unit U1 --key <its key> "
                      "--kind verdict --file <json>", err)
        word, body, _, _ = self.run_verdict("--file", str(self.verdict_file()))
        self.assertEqual((word, body["code"]), ("REFUSED", "no_submitted_verdict"))

    def test_verdict_uses_the_latest_submission_without_file(self):
        key = self.clean_round()
        self.submit_as(key, "verdict", self.verdict_file())
        self.read()
        word, body, rc, err = self.run_verdict()
        self.assertEqual((word, rc), ("VERDICT_CLEAN", 0), err)
        self.assertEqual(self.manifest()["unit_state"][UNIT]["verdict_source"], "submitted")

    def test_verdict_with_the_submitted_file_is_accepted(self):
        key = self.clean_round()
        path = self.verdict_file()
        self.submit_as(key, "verdict", path)
        self.read()
        self.assertEqual(self.run_verdict("--file", str(path))[0], "VERDICT_CLEAN")

    def test_a_file_the_reviewer_did_not_submit_is_refused(self):
        key = self.clean_round()
        self.submit_as(key, "verdict", self.verdict_file())
        self.read()
        other = self.verdict_file(extra=[], missing=[])
        other.write_text(other.read_text(encoding="utf-8") + "\n", encoding="utf-8")  # same meaning, other bytes
        word, body, rc, err = self.run_verdict("--file", str(other))
        self.assertEqual((word, rc, body["code"]), ("REFUSED", 1, "verdict_not_submitted"))
        self.assertIn("not a verdict a reviewer of U1 submitted", err)

    def test_override_stays_the_escape_hatch_and_audit_names_the_source(self):
        self.assertEqual(self.guard("override", "--run-id", RUN, "--unit", UNIT, "--reason", "reviewer is gone")[0],
                         "OVERRIDDEN")
        self.assertEqual(self.guard("audit", "--run-id", RUN)[1]["verdict_source"], {UNIT: "override"})

    def test_audit_lists_a_submitted_verdict(self):
        key = self.clean_round()
        self.submit_as(key, "verdict", self.verdict_file())
        self.read()
        self.assertEqual(self.run_verdict()[0], "VERDICT_CLEAN")
        self.assertEqual(self.guard("audit", "--run-id", RUN)[1]["verdict_source"], {UNIT: "submitted"})


class DriverRead(Reviewed):
    def ready(self):
        key = self.spawn()["key"]
        self.submit_as(key, "findings", self.file("f.json", self.findings_doc([])))
        self.merged([])
        self.submit_as(key, "verdict", self.verdict_file())

    def run_verdict(self):
        return self.guard("verdict", "--run-id", RUN, "--unit", UNIT)

    def test_verdict_is_refused_without_a_read(self):
        self.ready()
        word, body, rc, err = self.run_verdict()
        self.assertEqual((word, rc, body["code"]), ("REFUSED", 1, "read_missing"))
        self.assertIn('plan-guard.py read --run-id r1 --unit U1 --note "..."', err.replace("<what you checked>", "..."))

    def test_a_short_note_is_refused(self):
        word, body, rc, err = self.read(note="looked at it, fine")
        self.assertEqual((word, rc, body["minimum"]), ("REFUSED", 1, 120))
        self.assertIn("what you checked in the diff", err)
        self.assertEqual(self.read(note="x" * 119)[0], "REFUSED")
        self.assertEqual(self.read(note="x" * 120)[0], "READ")

    def test_a_read_is_recorded_and_logged_as_a_note(self):
        word, body, rc, _ = self.read()
        self.assertEqual((word, rc), ("READ", 0))
        entry = self.manifest()["unit_state"][UNIT]["driver_reads"][0]
        self.assertEqual(entry["note"], READ_NOTE)
        self.assertEqual(entry["fingerprint"], body["fingerprint"])
        self.assertTrue([e for e in self.log_entries() if e["kind"] == "note" and "driver read the diff of U1" in e["text"]])

    def test_verdict_is_refused_after_the_files_changed_since_the_read(self):
        self.ready()
        self.read()
        self.write("pkg/foo.go", "package pkg\n// changed after the read\n")
        word, body, rc, _ = self.run_verdict()
        self.assertEqual((word, rc, body["code"]), ("REFUSED", 1, "read_missing"))

    def test_verdict_is_accepted_after_a_fresh_read(self):
        self.ready()
        self.read()
        self.write("pkg/foo.go", "package pkg\n// changed after the read\n")
        self.assertEqual(self.read()[0], "READ")
        self.assertEqual(self.run_verdict()[0], "VERDICT_CLEAN")

    def test_a_claimed_file_counts_in_the_fingerprint(self):
        self.write("pkg/extra.go", "package pkg\n")
        before = self.read()[1]["fingerprint"]
        self.assertEqual(self.guard("claim", "--run-id", RUN, "--unit", UNIT, "--file", "pkg/extra.go")[0], "CLAIMED")
        self.assertNotEqual(self.read()[1]["fingerprint"], before)

    def test_trivial_rigor_needs_no_read(self):
        self.ready()
        self.assertEqual(self.guard("rigor", "--run-id", RUN, "--unit", UNIT, "--level", "trivial",
                                    "--reason", "a comment")[0], "RIGOR_RECORDED")
        self.assertEqual(self.run_verdict()[0], "VERDICT_CLEAN")


class AcceptanceJudge(QualityHarness):
    def run_quality(self, legs):
        return self.quality(legs + [dry(), crap(("Fine", 2, 2.0)), mutation(killed=10)])

    def test_pass_has_no_finding(self):
        self.rigor("normal")
        word, body, _, _ = self.run_quality([acceptance()])
        self.assertEqual((word, body["blocking"]), ("QUALITY_CLEAR", []))

    def test_fail_is_one_high_finding_with_the_exit_code_and_the_last_five_lines(self):
        self.rigor("normal")
        tail = "\n".join("line %d" % n for n in range(1, 9))
        word, body, _, _ = self.run_quality([acceptance("fail", 3, "exit 3", tail)])
        self.assertEqual(word, "QUALITY_FINDINGS", body)
        self.assertEqual(len(body["blocking"]), 1)
        found = body["blocking"][0]
        self.assertEqual((found["kind"], found["severity"]), ("acceptance", "high"))
        self.assertIn("acceptance failed (exit 3): line 4 / line 5 / line 6 / line 7 / line 8", found["title"])

    def test_a_timeout_fails_with_its_reason(self):
        self.rigor("normal")
        leg = acceptance("fail", None, "timed out after 30 s", "still going")
        word, body, _, _ = self.run_quality([leg])
        self.assertEqual(word, "QUALITY_FINDINGS", body)
        self.assertIn("timed out after 30 s", body["blocking"][0]["title"])

    def test_not_configured_is_a_high_finding_that_says_what_to_set(self):
        self.rigor("normal")
        word, body, _, _ = self.run_quality([skipped("acceptance", "ACCEPTANCE_COMMAND is not set")])
        self.assertEqual(word, "QUALITY_FINDINGS", body)
        self.assertEqual(body["blocking"][0]["severity"], "high")
        self.assertIn("set ACCEPTANCE_COMMAND", body["blocking"][0]["title"])
        self.assertIn("realistic data", body["blocking"][0]["title"])

    def test_a_stated_gap_makes_it_low(self):
        self.rigor("normal")
        self.conf("ACCEPTANCE_GAP_REASON=no realistic data exists for this project yet\n")
        word, body, _, _ = self.run_quality([skipped("acceptance", "ACCEPTANCE_COMMAND is not set")])
        self.assertEqual((word, body["blocking"]), ("QUALITY_CLEAR", []))
        self.assertEqual([r["severity"] for r in body["residual"] if r["kind"] == "acceptance"], ["low"])

    def test_trivial_makes_it_low(self):
        self.rigor("trivial")
        word, body, _, _ = self.run_quality([skipped("acceptance", "ACCEPTANCE_COMMAND is not set")])
        self.assertEqual((word, body["blocking"]), ("QUALITY_CLEAR", []))
        self.assertEqual([r["severity"] for r in body["residual"] if r["kind"] == "acceptance"], ["low"])

    def test_pass_and_fail_belong_to_the_acceptance_leg_only(self):
        self.rigor("normal")
        leg = mutation(killed=3)
        leg["status"] = "pass"
        word, body, _, _ = self.quality([leg])
        self.assertEqual(word, "REFUSED", body)

    def test_hard_gate_is_on_by_default_and_wants_an_acceptance_round(self):
        self.rigor("normal")
        self.assertEqual(self.findings([])[0], "FINDINGS_CLEAR")
        self.quality([mutation(killed=10), dry(), crap(("Fine", 2, 2.0))])
        self.read()
        word, _, rc, err = self.verdict()
        self.assertEqual((word, rc), ("REFUSED", 1))
        self.assertIn("no acceptance quality round", err)

    def test_trivial_units_need_no_acceptance_round(self):
        self.rigor("trivial")
        self.assertEqual(self.findings([])[0], "FINDINGS_CLEAR")
        self.quality([dry(), crap(("Fine", 2, 2.0))])
        self.assertEqual(self.verdict()[0], "VERDICT_CLEAN")

    def test_equip_check_prints_the_acceptance_command_or_that_it_is_missing(self):
        out = self.guard("equip-check", "--run-id", RUN, "--sample", "pkg/foo.go")
        self.assertEqual(out[0], "EQUIP_OK")
        self.assertIsNone(out[1]["acceptance"])
        self.conf("ACCEPTANCE_COMMAND=./accept {unit}\n")
        out = self.guard("equip-check", "--run-id", RUN, "--sample", "pkg/foo.go")
        self.assertEqual(out[1]["acceptance"], "./accept {unit}")


class BlockOnlyCriticalCode(QualityHarness):
    def test_normal_kill_rate_under_the_threshold_is_low(self):
        self.rigor("normal")
        word, body, _, _ = self.quality([mutation(killed=3, survived=[(4, "a"), (5, "b")])])
        self.assertEqual((word, body["blocking"]), ("QUALITY_CLEAR", []))
        self.assertEqual([r["severity"] for r in body["residual"]], ["low"])

    def test_critical_survivors_are_high(self):
        self.rigor("critical")
        word, body, _, _ = self.quality([mutation(killed=3, survived=[(4, "a")])])
        self.assertEqual(word, "QUALITY_FINDINGS")
        self.assertEqual([b["severity"] for b in body["blocking"]], ["high"])

    def test_a_shared_equivalent_stays_high_under_normal(self):
        self.rigor("normal")
        word, body, _, _ = self.quality(
            [mutation(killed=5, survived=[(4, "a"), (4, "a")])],
            equivalents=[{"site": "pkg/foo.go:4 a", "reason": "unreachable"}],
        )
        self.assertEqual(word, "QUALITY_FINDINGS", body)
        self.assertIn("Equivalent declared", body["blocking"][0]["title"])

    def test_crap_breach_is_low_under_normal_and_high_under_critical(self):
        self.rigor("normal")
        word, body, _, _ = self.quality([crap(("Tangled", 12, 156.0))])
        self.assertEqual((word, [r["severity"] for r in body["residual"]]), ("QUALITY_CLEAR", ["low"]))
        self.rigor("critical")
        word, body, _, _ = self.quality([crap(("Tangled", 12, 156.0))])
        self.assertEqual((word, body["blocking"][0]["severity"]), ("QUALITY_FINDINGS", "high"))

    def test_the_mutation_gap_is_low_under_normal_and_high_under_critical(self):
        gap = skipped("mutation", "unsupported language: .php; a mutation adapter for it can be added")
        self.rigor("normal")
        word, body, _, _ = self.quality([gap])
        self.assertEqual((word, body["blocking"], [r["severity"] for r in body["residual"]]),
                         ("QUALITY_SKIPPED", [], ["low"]))
        self.rigor("critical")
        word, body, _, _ = self.quality([gap])
        self.assertEqual((word, [b["severity"] for b in body["blocking"]]), ("QUALITY_FINDINGS", ["high"]))


REPORT_MARK = object()
REPORT = (
    "Ran the setup end to end on the realistic data set: every entry point of the area was called with "
    "real input, each answer was checked against the expected rows, and the budgets held on the full "
    "size data; nothing failed and nothing was skipped."
)

AREA_PLAN_HEAD = """# Areas

## Goal Capsule

Two screens and a setup.

"""

AREA_PLAN_UNITS_TAIL = """
## Verification Contract

`true`

## Definition of Done

done.

## Scope Boundaries

none.
"""


def unit_block(uid, path, extra=""):
    return "### %s. Unit %s\n\n**Goal:** do %s\n**Dependencies:** none\n**Files:** `%s`\n%s**Approach:** x\n\n" % (
        uid, uid, uid, path, extra)


def plan_with_headings():
    return (AREA_PLAN_HEAD + "## Implementation Units\n\n## Setup\n\n" + unit_block("U1", "a.txt")
            + unit_block("U2", "b.txt") + "## Screens\n\n" + unit_block("U3", "c.txt") + AREA_PLAN_UNITS_TAIL)


def plan_with_fields():
    return (AREA_PLAN_HEAD + "## Implementation Units\n\n" + unit_block("U1", "a.txt", "**Area:** Setup\n")
            + unit_block("U2", "b.txt", "**Area:** `Setup`\n") + unit_block("U3", "c.txt", "**Area:** Screens\n")
            + unit_block("U4", "d.txt") + AREA_PLAN_UNITS_TAIL)


class PlanCheck(Harness):
    def lock(self, run, *extra, plan="docs/plan.md"):
        return self.guard("lock", "--run-id", run, "--plan", plan, "--repo", str(self.repo), *extra)

    def check_file(self, text, name="check.md"):
        path = self.tmp / name
        path.write_text(text, encoding="utf-8")
        return str(path)

    def test_lock_is_refused_without_a_plan_check(self):
        word, _, rc, err = self.lock("r2")
        self.assertEqual((word, rc), ("REFUSED", 1))
        self.assertIn("--plan-check FILE", err)
        self.assertIn("--no-plan-check REASON", err)
        self.assertEqual(self.lock("r2", "--approval", "yes")[0], "REFUSED")

    def test_a_file_missing_a_heading_or_with_an_empty_one_is_refused_naming_it(self):
        text = PLAN_CHECK.replace("## Size\n\nOne unit, one file.\n\n", "").replace(
            "None beyond foo itself.", "")
        word, body, rc, err = self.lock("r2", "--plan-check", self.check_file(text), "--approval", "yes")
        self.assertEqual((word, rc, body["missing"]), ("REFUSED", 1, ["Size", "Design risks"]))
        self.assertIn("## Size", err)
        self.assertIn("## Design risks", err)
        self.assertFalse((self.runs / "r2" / "manifest.json").exists())

    def test_the_approval_is_optional_and_recorded_as_null_without_it(self):
        word, body, _, err = self.lock("r2", "--plan-check", self.check_file(PLAN_CHECK))
        self.assertEqual((word, body["plan_check"]["approval"]), ("LOCKED", None), err)
        texts = [e["text"] for e in self.entries_of("r2") if e["kind"] == "decision"]
        self.assertEqual([t for t in texts if t.startswith("plan ")], ["plan checked: " + body["plan_check"]["sha256"][:8]])

    def test_a_good_plan_check_is_kept_hashed_and_logged(self):
        word, body, rc, err = self.lock("r2", "--plan-check", self.check_file(PLAN_CHECK), "--approval", "yes, go ahead")
        self.assertEqual((word, rc), ("LOCKED", 0), err)
        self.assertEqual((self.runs / "r2" / "plan-check.md").read_text(encoding="utf-8"), PLAN_CHECK)
        record = self.manifest_of("r2")["plan_check"]
        self.assertEqual(record["approval"], "yes, go ahead")
        self.assertRegex(record["sha256"], r"^[0-9a-f]{64}$")
        texts = [e["text"] for e in self.entries_of("r2") if e["kind"] == "decision"]
        self.assertIn("plan checked: " + record["sha256"][:8], texts)
        self.assertIn("plan approved by the user: yes, go ahead", texts)
        self.assertEqual(body["plan_check"], record)

    def test_resuming_an_identical_plan_needs_no_plan_check_again(self):
        self.assertEqual(self.lock(RUN)[0], "RESUMED")

    def test_no_plan_check_is_logged_and_audit_reports_drift(self):
        word, _, rc, err = self.lock("r2", "--no-plan-check", "the plan is two lines")
        self.assertEqual((word, rc), ("LOCKED", 0), err)
        self.assertEqual(self.manifest_of("r2")["plan_check"], {"skipped": "the plan is two lines"})
        texts = [e["text"] for e in self.entries_of("r2") if e["kind"] == "decision"]
        self.assertIn("plan check skipped: the plan is two lines", texts)
        word, body, _, _ = self.guard("audit", "--run-id", "r2")
        self.assertEqual(word, "AUDIT_DRIFT")
        self.assertEqual(body["plan_check_skipped"], "the plan is two lines")
        self.assertEqual(self.lock("r3", "--no-plan-check", "  ")[0], "REFUSED")
        self.assertEqual(self.lock("r3", "--no-plan-check", "x", "--approval", "yes")[0], "REFUSED")

    def test_audit_of_a_checked_plan_is_not_drift_for_that_reason(self):
        self.assertIsNone(self.guard("audit", "--run-id", RUN)[1]["plan_check_skipped"])

    # ----------------------------------------------------------------- areas

    def locked_areas(self, text, run="ar", *extra):
        self.write("docs/areas.md", text)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "areas plan")
        return self.lock(run, "--no-plan-check", "selftest", *extra, plan="docs/areas.md")

    def test_areas_come_from_headings_under_implementation_units(self):
        word, body, _, err = self.locked_areas(plan_with_headings())
        self.assertEqual(word, "LOCKED", err)
        self.assertEqual([(u["unit"], u["area"]) for u in body["units"]], [("U1", "Setup"), ("U2", "Setup"), ("U3", "Screens")])
        status = self.guard("status", "--run-id", "ar")[1]
        self.assertEqual({u: v["area"] for u, v in status["units"].items()}, {"U1": "Setup", "U2": "Setup", "U3": "Screens"})
        areas = self.guard("status", "--run-id", "ar", "--order")[1]["areas"]
        self.assertEqual(areas, [{"area": "Setup", "units": 2, "committed": 0, "checkpoint": None},
                                 {"area": "Screens", "units": 1, "committed": 0, "checkpoint": None}])

    def test_areas_come_from_the_area_field_first_then_all(self):
        word, body, _, err = self.locked_areas(plan_with_fields())
        self.assertEqual(word, "LOCKED", err)
        self.assertEqual([u["area"] for u in body["units"]], ["Setup", "Setup", "Screens", "all"])

    def test_a_plan_without_areas_is_one_area_called_all(self):
        self.assertEqual({u["area"] for u in self.guard("lock", "--run-id", RUN, "--plan", "docs/plan.md")[1]["units"]}, {"all"})

    def test_an_area_over_the_limit_is_refused_at_lock_and_relock(self):
        self.conf("AREA_MAX_UNITS=1\n")
        self.commit("limit")
        word, body, rc, err = self.locked_areas(plan_with_headings())
        self.assertEqual((word, rc, body["area"], body["units"]), ("REFUSED", 1, "Setup", 2))
        self.assertIn("area Setup has 2 units; split it so each area is small enough to finish and test end "
                      "to end before the next builds on it", err)
        self.assertIn("an `**Area:**` field per unit", err)
        self.conf("AREA_MAX_UNITS=2\n")
        self.commit("limit 2")
        self.assertEqual(self.locked_areas(plan_with_headings(), "ar2")[0], "LOCKED")
        self.conf("AREA_MAX_UNITS=1\n")
        word, body, _, _ = self.guard("relock", "--run-id", "ar2", "--acknowledge", "retest")
        self.assertEqual((word, body["area"]), ("REFUSED", "Setup"))

    # ------------------------------------------------------------ checkpoints

    def commit_unit(self, uid, path):
        self.write(path, "x\n")
        self.commit("land %s\n\nPlan-Unit: %s" % (uid, uid))

    def checkpoint(self, area, report=REPORT_MARK, approval=None, run="ar"):
        args = ["checkpoint", "--run-id", run, "--area", area]
        path = self.tmp / "report.md"
        path.write_text(REPORT if report is REPORT_MARK else (report or ""), encoding="utf-8")
        args += ["--report", str(path if report is not None else self.tmp / "no-such-report.md")]
        if approval:
            args += ["--approval", approval]
        return self.guard(*args)

    def packet(self, uid, run="ar"):
        return self.guard("packet", "--run-id", run, "--unit", uid)

    def test_packet_is_refused_across_an_area_without_a_checkpoint(self):
        self.assertEqual(self.locked_areas(plan_with_headings())[0], "LOCKED")
        self.assertEqual(self.packet("U1")[0], "PREPARED")
        self.assertEqual(self.packet("U2")[0], "IN_FLIGHT")  # the same area is not gated by itself
        word, body, rc, err = self.packet("U3")
        self.assertEqual((word, rc, body["area"]), ("CHECKPOINT_NEEDED", 1, "Setup"))
        self.assertIn("area Setup is finished: test it end to end yourself, write the report, then record it: "
                      "plan-guard.py checkpoint --run-id ar --area Setup --report <file>", err)

    def test_checkpoint_is_refused_while_a_unit_of_the_area_is_uncommitted(self):
        self.assertEqual(self.locked_areas(plan_with_headings())[0], "LOCKED")
        self.commit_unit("U1", "a.txt")
        word, body, rc, _ = self.checkpoint("Setup")
        self.assertEqual((word, rc, body["uncommitted"]), ("REFUSED", 1, ["U2"]))
        self.assertEqual(self.checkpoint("Nope")[0], "NOT_FOUND")

    def test_checkpoint_is_accepted_when_the_area_is_committed_and_unlocks_the_next(self):
        self.assertEqual(self.locked_areas(plan_with_headings())[0], "LOCKED")
        self.commit_unit("U1", "a.txt")
        self.commit_unit("U2", "b.txt")
        self.assertEqual(self.packet("U3")[0], "CHECKPOINT_NEEDED")
        word, body, rc, err = self.checkpoint("Setup")
        self.assertEqual((word, rc), ("CHECKPOINT", 0), err)
        record = self.manifest_of("ar")["checkpoints"][0]
        self.assertEqual((record["area"], record["approval"], record["report_sha"]), ("Setup", None, body["report_sha"]))
        self.assertEqual((self.runs / "ar" / "areas" / "Setup.md").read_text(encoding="utf-8"), REPORT)
        texts = [e["text"] for e in self.entries_of("ar") if e["kind"] == "decision"]
        self.assertIn("area Setup tested end to end: " + body["report_sha"][:8], texts)
        self.assertFalse([t for t in texts if "accepted by the user" in t])
        self.assertEqual(self.packet("U3")[0], "PREPARED")
        areas = self.guard("status", "--run-id", "ar", "--order")[1]["areas"]
        self.assertEqual(areas[0], {"area": "Setup", "units": 2, "committed": 2,
                                    "checkpoint": {"report": body["report_sha"][:8], "approval": None}})

    def owe_mutation(self, uid, run="ar"):
        path = self.runs / run / "manifest.json"
        man = json.loads(path.read_text(encoding="utf-8"))
        man.setdefault("unit_state", {}).setdefault(uid, {})["deferred_quality"] = ["mutation"]
        path.write_text(json.dumps(man), encoding="utf-8")

    def test_an_owed_deferred_leg_holds_the_checkpoint_unless_the_project_says_off(self):
        self.assertEqual(self.locked_areas(plan_with_headings())[0], "LOCKED")
        self.commit_unit("U1", "a.txt")
        self.commit_unit("U2", "b.txt")
        self.owe_mutation("U1")
        word, body, rc, _ = self.checkpoint("Setup")
        self.assertEqual((word, rc, body["deferred_owed"]), ("REFUSED", 1, ["U1: no mutation round is recorded"]))
        self.conf("DEFERRED_HOLDS_CHECKPOINT=maybe\n")
        self.assertEqual(self.checkpoint("Setup")[0], "REFUSED")
        self.conf("DEFERRED_HOLDS_CHECKPOINT=off\n")
        word, body, rc, err = self.checkpoint("Setup")
        self.assertEqual((word, rc, body["deferred_owed"]), ("CHECKPOINT", 0, ["U1: no mutation round is recorded"]), err)
        self.assertEqual(self.manifest_of("ar")["checkpoints"][0]["deferred_owed"], ["U1: no mutation round is recorded"])
        texts = [e["text"] for e in self.entries_of("ar") if e["kind"] == "decision"]
        self.assertTrue([t for t in texts if "deferred legs still owed" in t and "U1" in t])
        self.assertEqual(self.packet("U3")[0], "PREPARED")

    def test_area_gate_dependencies_waits_only_for_the_areas_a_unit_depends_on(self):
        # Setup (U1, U2), Screens (U3, depends on U1), Later (U4, depends on nothing; U5 depends on U3).
        plan = (AREA_PLAN_HEAD + "## Implementation Units\n\n"
                + unit_block("U1", "a.txt", "**Area:** Setup\n") + unit_block("U2", "b.txt", "**Area:** Setup\n")
                + unit_block("U3", "c.txt", "**Area:** Screens\n").replace("**Dependencies:** none", "**Dependencies:** U1")
                + unit_block("U4", "d.txt", "**Area:** Later\n")
                + unit_block("U5", "e.txt", "**Area:** Later\n").replace("**Dependencies:** none", "**Dependencies:** U3")
                + AREA_PLAN_UNITS_TAIL)
        self.conf("AREA_GATE=dependencies\n")
        self.commit("gate")
        self.assertEqual(self.locked_areas(plan)[0], "LOCKED")
        self.assertEqual(self.packet("U4")[0], "PREPARED")  # no dependency: no earlier area to wait for
        self.guard("release-flight", "--run-id", "ar", "--unit", "U4")
        self.commit_unit("U1", "a.txt")
        self.commit_unit("U2", "b.txt")
        word, body, _, err = self.packet("U3")
        self.assertEqual((word, body.get("area")), ("CHECKPOINT_NEEDED", "Setup"), (body, err))
        self.commit_unit("U3", "c.txt")
        word, body, _, err = self.packet("U5")  # through U3 it depends on U1, so Setup gates it first
        self.assertEqual((word, body.get("area")), ("CHECKPOINT_NEEDED", "Setup"), (body, err))
        self.assertEqual(self.checkpoint("Setup")[0], "CHECKPOINT")
        word, body, _, err = self.packet("U5")
        self.assertEqual((word, body.get("area")), ("CHECKPOINT_NEEDED", "Screens"), (body, err))
        self.conf("AREA_GATE=sometimes\n")
        self.assertEqual(self.packet("U4")[0], "REFUSED")

    def test_a_short_report_is_refused(self):
        self.assertEqual(self.locked_areas(plan_with_headings())[0], "LOCKED")
        self.commit_unit("U1", "a.txt")
        self.commit_unit("U2", "b.txt")
        word, body, rc, _ = self.checkpoint("Setup", report="it works")
        self.assertEqual((word, rc, body["minimum"]), ("REFUSED", 1, 200))
        self.assertEqual(self.checkpoint("Setup", report=None)[0], "NOT_FOUND")

    def test_checkpoint_user_needs_the_users_words_and_records_them(self):
        self.conf("CHECKPOINT=user\n")
        self.commit("conf")
        self.assertEqual(self.locked_areas(plan_with_headings())[0], "LOCKED")
        self.commit_unit("U1", "a.txt")
        self.commit_unit("U2", "b.txt")
        word, body, rc, err = self.packet("U3")
        self.assertEqual(word, "CHECKPOINT_NEEDED")
        self.assertIn('--report <file> --approval "<the user\'s words>"', err)
        self.assertEqual(self.checkpoint("Setup")[0], "REFUSED")
        self.assertEqual(self.packet("U3")[0], "CHECKPOINT_NEEDED")
        word, body, rc, err = self.checkpoint("Setup", approval="looks good")
        self.assertEqual((word, rc, body["approval"]), ("CHECKPOINT", 0, "looks good"), err)
        texts = [e["text"] for e in self.entries_of("ar") if e["kind"] == "decision"]
        self.assertIn("area Setup accepted by the user: looks good", texts)
        self.assertEqual(self.packet("U3")[0], "PREPARED")

    def test_a_unit_removed_by_a_relock_no_longer_holds_the_area_back(self):
        self.assertEqual(self.locked_areas(plan_with_headings())[0], "LOCKED")
        self.commit_unit("U1", "a.txt")
        self.write("docs/areas.md", plan_with_headings().replace(unit_block("U2", "b.txt"), ""))
        self.assertEqual(self.guard("relock", "--run-id", "ar", "--acknowledge", "U2 is cut")[0], "RELOCKED")
        self.assertEqual(self.checkpoint("Setup")[0], "CHECKPOINT")

    def test_checkpoint_none_does_not_gate(self):
        self.conf("CHECKPOINT=none\n")
        self.commit("conf")
        self.assertEqual(self.locked_areas(plan_with_headings())[0], "LOCKED")
        self.assertEqual(self.packet("U3")[0], "PREPARED")

    def test_early_build_starts_a_later_unit_but_holds_its_review_verdict_and_override(self):
        self.conf("EARLY_BUILD=on\n")
        self.commit("conf")
        self.assertEqual(self.locked_areas(plan_with_headings())[0], "LOCKED")
        self.assertEqual(self.packet("U3")[0], "PREPARED")
        held = (["spawn", "--role", "review"], ["spawn", "--role", "repair"],
                ["verdict"], ["override", "--reason", "just land it"])
        for extra in held:
            word, body, rc, _ = self.guard(extra[0], "--run-id", "ar", "--unit", "U3", *extra[1:])
            self.assertEqual((word, rc, (body or {}).get("area")), ("CHECKPOINT_NEEDED", 1, "Setup"), extra)
        self.assertFalse(self.manifest_of("ar")["unit_state"]["U3"].get("commit_token"))
        self.commit_unit("U1", "a.txt")
        self.commit_unit("U2", "b.txt")
        self.assertEqual(self.checkpoint("Setup")[0], "CHECKPOINT")
        word, _, rc, err = self.guard("spawn", "--run-id", "ar", "--unit", "U3", "--role", "review")
        self.assertEqual(rc, 0, (word, err))

    def test_early_build_off_or_unset_keeps_the_gate_and_a_bad_value_is_refused(self):
        for text, want in (("EARLY_BUILD=off\n", "CHECKPOINT_NEEDED"), ("EARLY_BUILD=maybe\n", "REFUSED")):
            self.conf(text)
            self.commit("conf " + want)
            run = "r" + want[:3].lower()
            self.assertEqual(self.locked_areas(plan_with_headings(), run)[0], "LOCKED")
            self.assertEqual(self.packet("U3", run)[0], want)

    def test_a_bad_checkpoint_setting_is_refused_not_ignored(self):
        self.conf("CHECKPOINT=sometimes\n")
        self.commit("conf")
        self.assertEqual(self.locked_areas(plan_with_headings())[0], "LOCKED")
        self.assertEqual(self.packet("U1")[0], "REFUSED")

    # --------------------------------------------------------------- plumbing

    def manifest_of(self, run):
        return json.loads((self.runs / run / "manifest.json").read_text(encoding="utf-8"))

    def entries_of(self, run):
        path = self.runs / run / "log.jsonl"
        return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln]


if __name__ == "__main__":
    unittest.main()
