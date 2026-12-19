"""The gates a new run is locked with (CI, design review) and the run's measurements.

Run: python3 -m unittest discover -s ship-loop/tests -v
"""
import json

import test_plan_guard_review as base
from test_plan_guard_review import RUN, UNIT, Harness, blocking, low
from test_plan_guard_worktree import PLAN3, U2, U3


class GatesHarness(Harness):
    gates = None   # None: whatever a new run gets by default

    def before_lock(self):
        self.env.pop("PLAN_GUARD_CI_CMD", None)
        if self.gates is None:
            self.env.pop("PLAN_GUARD_GATES", None)
        else:
            self.env["PLAN_GUARD_GATES"] = self.gates

    def unit_commit(self, unit, rel, text="package pkg\n// more\n"):
        """A commit that carries a unit, as the record sees it (no hook is installed here)."""
        self.write(rel, text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "%s\n\nPlan-Unit: %s\n" % (unit, unit))
        return self.git("rev-parse", "HEAD").strip()


class Lock(GatesHarness):
    base_conf = "QUALITY_HARD_GATE=off\nCANDIDATE_CHECK_COMMAND=true\n"

    def test_a_new_run_gets_every_gate_and_says_so(self):
        self.assertEqual(self.manifest()["gates"], ["ci", "design", "candidate"])
        self.assertEqual(self.guard("status", "--run-id", RUN)[1]["gates"], ["ci", "design", "candidate"])

    def test_an_unknown_gate_is_refused(self):
        self.env["PLAN_GUARD_GATES"] = "ci,desing"
        word, _, rc, err = self.guard("lock", "--run-id", "r2", "--plan", "docs/plan.md", "--repo", str(self.repo),
                                      *self.plan_check_args())
        self.assertEqual((word, rc), ("REFUSED", 1))
        self.assertIn("desing", err)


class CandidateGate(GatesHarness):
    gates = "candidate"
    base_conf = "QUALITY_HARD_GATE=off\nCANDIDATE_CHECK_COMMAND=true\n"

    def setUp(self):
        saved = base.PLAN
        base.PLAN = PLAN3
        try:
            super().setUp()
        finally:
            base.PLAN = saved
        self.assertEqual(self.guard("release-flight", "--run-id", RUN, "--unit", UNIT)[0], "RELEASED")

    def start(self):
        return self.guard("packet", "--run-id", RUN, "--unit", U2)

    def test_no_unit_starts_until_commits_are_checked_as_the_tree_they_will_be(self):
        self.conf("QUALITY_HARD_GATE=off\n")
        word, _, rc, err = self.start()
        self.assertEqual((word, rc), ("CANDIDATE_CHECK_MISSING", 1))
        self.assertIn("CANDIDATE_CHECK_COMMAND", err)
        self.assertIn("CANDIDATE_GAP_REASON", err)
        self.conf(self.base_conf)
        self.assertEqual(self.start()[0], "PREPARED")

    def test_a_project_without_such_a_command_says_why(self):
        self.conf("QUALITY_HARD_GATE=off\nCANDIDATE_GAP_REASON=documents only, nothing to run\n")
        self.assertEqual(self.start()[0], "PREPARED")

    def test_a_run_locked_before_the_gate_is_not_gated(self):
        self.conf("QUALITY_HARD_GATE=off\n")
        self.edit_manifest(lambda man: man.pop("gates"))
        self.assertEqual(self.start()[0], "PREPARED")


class CiGate(GatesHarness):
    gates = "ci"

    def setUp(self):
        saved = base.PLAN
        base.PLAN = PLAN3
        try:
            super().setUp()
        finally:
            base.PLAN = saved
        # U1 was started by the harness; the tests below start U2.
        self.assertEqual(self.guard("release-flight", "--run-id", RUN, "--unit", UNIT)[0], "RELEASED")

    def before_lock(self):
        super().before_lock()
        self.answer = self.tmp / "ci-answer"
        stub = self.tmp / "ci-stub"
        stub.write_text('#!/bin/sh\ncat "%s"\nexit "$(cat "%s.rc" 2>/dev/null || echo 0)"\n' % (self.answer, self.answer))
        stub.chmod(0o755)
        self.env["PLAN_GUARD_CI_CMD"] = str(stub)
        self.ci("none")

    def ci(self, state, sha="", failed=(), raw=None, rc=0):
        text = raw if raw is not None else json.dumps(
            {"state": state, "sha": sha, "failed": list(failed), "url": "https://ci.example.invalid/1"})
        self.answer.write_text(text + "\n")
        (self.tmp / "ci-answer.rc").write_text(str(rc))

    def start(self, unit=U2):
        return self.guard("packet", "--run-id", RUN, "--unit", unit)

    def head(self):
        return self.git("rev-parse", "HEAD").strip()

    def test_a_red_branch_starts_no_unit(self):
        self.ci("red", self.head(), ["gates", "test"])
        word, body, rc, err = self.start()
        self.assertEqual((word, rc), ("CI_RED", 1))
        self.assertIn("gates, test", err)
        self.assertIn("fix-commit", err)
        self.assertEqual(body["ci"]["state"], "red")
        self.ci("green", self.head())
        self.assertEqual(self.start()[0], "PREPARED")

    def test_a_unit_already_started_is_not_stopped(self):
        self.assertEqual(self.start()[0], "PREPARED")
        self.ci("red", self.head(), ["test"])
        self.assertEqual(self.start()[0], "PREPARED")

    def test_ci_that_never_ran_is_no_excuse_once_a_unit_is_committed(self):
        self.assertEqual(self.start()[0], "PREPARED")   # nothing committed: nothing to have run
        self.unit_commit(U2, "pkg/bar.go")
        word, _, rc, err = self.start(U3)
        self.assertEqual((word, rc), ("CI_NOT_RUN", 1))
        self.assertIn("Push the branch", err)

    def test_an_answer_that_is_not_a_state_is_not_green(self):
        for raw, rc in (("all good", 0), ('{"state": "passed"}', 0), ('{"state": "green"}', 2), ("", 0)):
            self.ci(None, raw=raw, rc=rc)
            word, _, code, err = self.start()
            self.assertEqual((word, code), ("CI_UNKNOWN", 1), raw)
            self.assertIn("CI_GAP_REASON", err)

    def test_a_pending_run_does_not_stop_a_unit(self):
        self.ci("pending")
        self.assertEqual(self.start()[0], "PREPARED")

    def test_units_pile_up_behind_ci_only_so_far(self):
        green = self.head()
        self.unit_commit(UNIT, "pkg/foo.go")
        self.unit_commit(U2, "pkg/bar.go")
        self.ci("green", green)
        self.conf(self.base_conf + "CI_MAX_UNITS_BEHIND=1\n")
        word, _, rc, err = self.start(U3)
        self.assertEqual((word, rc), ("CI_STALE", 1))
        self.assertIn("U1, U2", err)
        self.conf(self.base_conf)          # the default lets two wait
        self.assertEqual(self.start(U3)[0], "PREPARED")

    def test_a_project_without_ci_says_why(self):
        self.ci("red", self.head(), ["test"])
        self.conf(self.base_conf + "CI_GAP_REASON=no CI service; the candidate check runs the same checks\n")
        self.assertEqual(self.start()[0], "PREPARED")

    def test_a_run_locked_before_the_gate_is_not_gated(self):
        self.ci("red", self.head(), ["test"])
        self.edit_manifest(lambda man: man.pop("gates"))
        self.assertEqual(self.start()[0], "PREPARED")

    def test_an_area_closes_only_on_a_green_run_that_holds_its_units(self):
        first = self.unit_commit(UNIT, "pkg/foo.go")
        self.unit_commit(U2, "pkg/bar.go")
        last = self.unit_commit(U3, "pkg/baz.go")
        report = self.tmp / "report.md"
        report.write_text("ran everything end to end on realistic data and read the output " * 20)
        close = ("checkpoint", "--run-id", RUN, "--area", "all", "--report", str(report))
        self.ci("green", first)
        word, _, rc, err = self.guard(*close)
        self.assertEqual((word, rc), ("CI_NOT_GREEN", 1))
        self.assertIn("U2, U3", err)
        self.ci("pending")
        self.assertEqual(self.guard(*close)[0], "CI_NOT_GREEN")
        self.ci("red", last, ["test"])
        self.assertEqual(self.guard(*close)[0], "CI_RED")
        self.ci("green", last)
        self.assertFalse(self.guard(*close)[0].startswith("CI_"))


class DesignGate(GatesHarness):
    gates = "ci,design"

    def setUp(self):
        super().setUp()
        self.note = self.tmp / "design.md"
        self.note.write_text("# Design\n\nfoo keeps one row per tenant; a retry reuses the row.\n")

    def claim(self):
        return self.guard("claim", "--run-id", RUN, "--unit", UNIT, "--file", "pkg/foo.go")

    def reviewer(self, items=None):
        """Register one design reviewer; with `items`, it submits them."""
        word, body, _, err = self.guard("spawn", "--run-id", RUN, "--unit", UNIT, "--role", "design")
        self.assertEqual(word, "SPAWNED", err)
        if items is not None:
            self.assertEqual(self.send(body["key"], items)[0], "SUBMITTED")
        return body["key"]

    def send(self, key, items, kind="findings"):
        path = self.tmp / "design-findings.json"
        path.write_text(json.dumps({"unit": UNIT, "findings": items}))
        return self.guard("submit", "--run-id", RUN, "--unit", UNIT, "--key", key, "--kind", kind, "--file", str(path))

    def check(self):
        return self.guard("design-check", "--run-id", RUN, "--unit", UNIT, "--note", str(self.note))

    def test_nothing_is_built_from_a_note_nobody_reviewed(self):
        word, _, rc, err = self.claim()
        self.assertEqual((word, rc), ("DESIGN_NOT_REVIEWED", 1))
        self.assertIn("--role design", err)
        self.assertIn("design-check", err)
        word, _, _, err = self.guard("spawn", "--run-id", RUN, "--unit", UNIT, "--role", "review")
        self.assertEqual(word, "DESIGN_NOT_REVIEWED", err)

    def test_the_first_read_takes_two_reviewers_who_both_submit(self):
        self.assertIn("needs 2 reviewer", self.check()[3])
        self.reviewer([])
        word, body, _, _ = self.check()
        self.assertEqual((word, body["registered"]), ("REFUSED", 1))
        key = self.reviewer()
        word, body, _, err = self.check()
        self.assertEqual((word, body["design_reviewers"]), ("REFUSED", [1]))
        self.assertIn("have not submitted", err)
        self.assertEqual(self.send(key, [low("the note could name the index")])[0], "SUBMITTED")
        word, body, rc, _ = self.check()
        self.assertEqual((word, rc), ("DESIGN_CLEAR", 0))
        self.assertEqual((body["round"], body["findings"], body["blocking"]), (1, 1, []))
        self.assertEqual(self.claim()[0], "CLAIMED")
        decisions = [e["text"] for e in self.log_entries() if e["kind"] == "decision"]
        self.assertIn("design check 1 of U1: 0 blocking of 1 finding(s) from 2 reviewer(s)", decisions)

    def test_a_blocking_finding_is_corrected_in_the_note_and_read_again_by_one(self):
        self.reviewer([blocking("two tenants can share the row"), {"title": "odd input", "severity": "medium", "reachable": False}])
        self.reviewer([{"title": "the retry is not idempotent"}])   # no severity: blocking
        word, body, rc, _ = self.check()
        self.assertEqual((word, rc), ("DESIGN_FINDINGS", 0))
        self.assertEqual(body["blocking"], ["high: two tenants can share the row", "unrated: the retry is not idempotent"])
        word, _, _, err = self.claim()
        self.assertEqual(word, "DESIGN_NOT_REVIEWED")
        self.assertIn("still has 2 blocking finding(s) from design check 1", err)
        self.assertIn("needs 1 reviewer", self.check()[3])
        self.note.write_text(self.note.read_text() + "\nThe row key includes the tenant; the retry carries its key.\n")
        self.reviewer([])
        word, body, _, _ = self.check()
        self.assertEqual((word, body["round"]), ("DESIGN_CLEAR", 2))
        self.assertEqual(self.claim()[0], "CLAIMED")
        checks = self.manifest()["unit_state"][UNIT]["design_checks"]
        self.assertNotEqual(checks[0]["digest"], checks[1]["digest"])

    def test_a_design_reviewer_submits_findings_once_and_nothing_else(self):
        key = self.reviewer()
        word, _, _, err = self.send(key, [], kind="verdict")
        self.assertEqual(word, "REFUSED")
        self.assertIn("findings only", err)
        self.assertEqual(self.send(key, [{"title": "x", "severity": "urgent"}])[0], "REFUSED")
        self.assertEqual(self.send(key, [])[0], "SUBMITTED")
        self.assertIn("already submitted", self.send(key, [])[3])

    def test_design_reviewers_are_not_code_reviewers(self):
        self.reviewer([])
        self.reviewer([])
        self.assertEqual(self.check()[0], "DESIGN_CLEAR")
        state = self.manifest()["unit_state"][UNIT]
        self.assertEqual(len(state.get("spawns") or []), 0)
        word, body, _, err = self.guard("spawn", "--run-id", RUN, "--unit", UNIT, "--role", "review")
        self.assertEqual((word, body["reviews"]), ("SPAWNED", 1), err)

    def test_an_empty_or_missing_note_is_no_design(self):
        self.reviewer([])
        self.reviewer([])
        self.note.write_text("\n")
        self.assertEqual(self.check()[0], "REFUSED")
        self.note.unlink()
        self.assertEqual(self.check()[0], "NOT_FOUND")

    def test_a_trivial_unit_is_exempt(self):
        self.assertEqual(self.guard("rigor", "--run-id", RUN, "--unit", UNIT, "--level", "trivial",
                                    "--reason", "one constant renamed")[0][:5], "RIGOR")
        self.assertEqual(self.claim()[0], "CLAIMED")

    def test_a_project_can_turn_the_design_review_off(self):
        self.conf(self.base_conf + "DESIGN_REVIEW=off\n")
        self.assertEqual(self.claim()[0], "CLAIMED")
        self.conf(self.base_conf + "DESIGN_REVIEW=maybe\n")
        self.assertEqual(self.claim()[0], "REFUSED")

    def test_a_run_locked_before_the_gate_is_not_gated(self):
        self.edit_manifest(lambda man: man.pop("gates"))
        self.assertEqual(self.claim()[0], "CLAIMED")


class Metrics(GatesHarness):
    gates = "none"

    def before_lock(self):
        super().before_lock()
        self.at("2026-03-01T10:00:00Z")

    def metrics(self, *extra):
        word, body, _, err = self.guard("metrics", "--run-id", RUN, *extra)
        self.assertEqual(word, "METRICS", err)
        return body

    def ship(self, hours, found):
        """U1 goes through a first review that finds `found` blocking defects in 200 new lines
        and is certified `hours` after it started."""
        self.write("pkg/foo.go", "package pkg\n" + "// line\n" * 200)
        self.assertEqual(self.guard("claim", "--run-id", RUN, "--unit", UNIT, "--file", "pkg/foo.go")[0], "CLAIMED")
        self.findings([blocking("defect %d" % i) for i in range(found)])
        if found:
            self.findings([])
        self.at("2026-03-01T%02d:00:00Z" % (10 + hours))
        self.assertEqual(self.verdict()[0], "VERDICT_CLEAN")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "U1\n\nPlan-Unit: U1\n")

    def trials_dir(self):
        return self.runs / "_metrics" / self.repo.name

    def earlier_run(self, name, rows):
        folder = self.trials_dir()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / (name + ".json")).write_text(json.dumps({"run_id": name, "units": rows}))

    @staticmethod
    def row(started, certified, per_kloc):
        return {"started_at": started, "certified_at": certified, "first_review_per_kloc": per_kloc,
                "hours_to_clean": 2.0, "test_minutes": None}

    def test_a_unit_is_measured_from_the_record(self):
        self.ship(hours=3, found=4)
        body = self.metrics("--record")
        row = body["units"][UNIT]
        self.assertEqual((row["first_review_blocking"], row["review_rounds"], row["lines"]), (4, 2, 200))
        self.assertEqual((row["first_review_per_kloc"], row["hours_to_clean"]), (20.0, 3.0))
        self.assertEqual((row["started_at"], row["certified_at"]), ("2026-03-01T10:00:00Z", "2026-03-01T13:00:00Z"))
        self.assertEqual(body["averages"]["first_review_per_kloc"], 20.0)
        saved = json.loads((self.trials_dir() / (RUN + ".json")).read_text())
        self.assertEqual(saved["units"][UNIT]["hours_to_clean"], 3.0)

    def test_generated_files_are_not_lines_anyone_wrote(self):
        self.conf(self.base_conf + "GENERATED_PATHS=gen/,pkg/*.pb.go\n")
        self.write("gen/deep/api.go", "// generated\n" * 500)
        self.write("pkg/foo.pb.go", "// generated\n" * 300)
        self.ship(hours=1, found=1)
        row = self.metrics()["units"][UNIT]
        self.assertEqual((row["lines"], row["first_review_per_kloc"]), (201, 5.0))   # the conf line too

    def test_a_unit_not_started_has_no_row_and_one_in_flight_has_no_result(self):
        row = self.metrics()["units"][UNIT]
        self.assertEqual((row["first_review_blocking"], row["hours_to_clean"], row["lines"]), (None, None, None))

    def trial(self, name="design review", metric="first_review_per_kloc", units="1"):
        return self.guard("trial", "--run-id", RUN, "--name", name, "--change", "reviewers read the design note",
                          "--metric", metric, "--units", units)

    def test_a_change_that_measures_better_is_kept(self):
        self.earlier_run("r0", {"U9": self.row("2026-02-01T10:00:00Z", "2026-02-01T12:00:00Z", 30.0)})
        self.at("2026-03-01T09:00:00Z")
        word, body, _, err = self.trial()
        self.assertEqual((word, body["verdict"], body["baseline"]), ("TRIAL_STARTED", "RUNNING", 30.0), err)
        self.at("2026-03-01T10:00:00Z")
        self.ship(hours=3, found=4)        # 20 per 1,000 lines against 30 before
        trial = self.metrics()["trials"][0]
        self.assertEqual((trial["verdict"], trial["baseline"], trial["result"]), ("KEEP", 30.0, 20.0))

    def test_a_change_that_measures_no_better_is_reverted(self):
        self.earlier_run("r0", {"U9": self.row("2026-02-01T10:00:00Z", "2026-02-01T12:00:00Z", 20.0)})
        self.at("2026-03-01T09:00:00Z")
        self.trial()
        self.at("2026-03-01T10:00:00Z")
        self.ship(hours=3, found=4)
        self.assertEqual(self.metrics()["trials"][0]["verdict"], "REVERT")

    def test_a_unit_in_flight_when_the_change_was_made_counts_on_neither_side(self):
        self.earlier_run("r0", {"U9": self.row("2026-02-01T10:00:00Z", "2026-02-01T12:00:00Z", 30.0)})
        self.at("2026-03-01T11:00:00Z")     # U1 started at 10:00
        self.trial()
        self.ship(hours=3, found=4)
        trial = self.metrics()["trials"][0]
        self.assertEqual((trial["verdict"], trial["measured_units"]), ("RUNNING", 0))

    def test_with_nothing_before_it_a_change_has_no_baseline(self):
        self.at("2026-03-01T09:00:00Z")
        self.trial()
        self.at("2026-03-01T10:00:00Z")
        self.ship(hours=3, found=4)
        self.assertEqual(self.metrics()["trials"][0]["verdict"], "NO_BASELINE")

    def test_three_changes_at_once_is_the_limit_and_names_are_not_reused(self):
        for name in ("a", "b", "c"):
            self.assertEqual(self.trial(name)[0], "TRIAL_STARTED")
        self.assertIn("already on record", self.trial("a")[3])
        word, body, rc, err = self.trial("d")
        self.assertEqual((word, rc, body["running"]), ("TRIAL_LIMIT", 1, ["a", "b", "c"]))
        self.assertIn("metrics", err)


if __name__ == "__main__":
    import unittest
    unittest.main()
