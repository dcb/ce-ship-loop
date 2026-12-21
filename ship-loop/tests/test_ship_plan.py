"""Exercise preflight, lock and relock in disposable repositories."""
import json

from test_plan_guard_gates import GatesHarness, SIZED, plan_of


PLAN = plan_of(
    ("U1", "foo", "**Size:** 210\n**Kind:** contract\n**Requirements:** R1\n"),
    ("U2", "bar", "**Size:** 950\n**Requirements:** R2–R4\n"),
).replace("## Implementation Units", "### Requirements\n" + "".join(
    "- **R%d. Behavior**\n" % n for n in range(1, 5)) + "\n## Implementation Units"
).replace("**Dependencies:** none\n**Files:** `pkg/bar", "**Dependencies:** U1\n**Files:** `pkg/bar")


class Planning(GatesHarness):
    gates = "planning"
    plan = SIZED

    def preflight(self, text, *args):
        self.write("docs/new.md", text)
        return self.guard("preflight", "--plan", "docs/new.md", *args)

    def evidence(self):
        word, report, _, err = self.preflight(PLAN)
        self.assertEqual(word, "READY", err)
        return {"plan_digest": report["plan_digest"], "reviews": {
            lens: {"session": lens, "summary": "checked " + lens, "findings": {}}
            for lens in ("data", "failure", "security", "consistency")
        }}

    def reviews(self, record):
        path = self.tmp / "reviews.json"
        path.write_text(json.dumps(record))
        return ["--reviews", str(path)]

    def test_preflight_checks_checkpoint_order_against_unit_dependencies(self):
        plan = plan_of(
            ("U1", "one", "**Size:** 210\n**Area:** host\n"),
            ("U2", "two", "**Size:** 210\n**Area:** services\n"),
            ("U3", "three", "**Size:** 210\n**Area:** host\n"),
        ).replace("none\n**Files:** `pkg/three", "U2\n**Files:** `pkg/three")
        # Under order, even a unit without prerequisites needs the earlier checkpoint.
        word, report, _, _ = self.preflight(plan)
        self.assertEqual(word, "REFUSED")
        for marker in ("checkpoint(host)", "U2", "U3"):
            self.assertIn(marker, str(report["problems"]))
        self.write(".plan-guard.conf", "AREA_GATE=dependencies\n")
        self.assertEqual(self.preflight(plan)[0], "READY")
        cycle = plan.replace("none\n**Files:** `pkg/two", "U1\n**Files:** `pkg/two")
        self.assertEqual(self.preflight(cycle)[0], "REFUSED")
        split = cycle.replace("**Area:** host\n**Dependencies:** U2", "**Area:** backup\n**Dependencies:** U2")
        self.assertEqual(self.preflight(split)[0], "READY")
        self.write(".plan-guard.conf", "CHECKPOINT=user\nAREA_GATE=dependencies\nEARLY_BUILD=on\n")
        self.assertEqual(self.preflight(cycle)[0], "REFUSED")
        self.write(".plan-guard.conf", "CHECKPOINT=none\n")
        self.assertEqual(self.preflight(cycle)[0], "READY")

    def test_slices_coverage_and_serial_areas(self):
        _, report, rc, _ = self.preflight(PLAN.replace("950", "3100").replace("**Kind:** contract", ""))
        self.assertEqual(rc, 1)
        self.assertEqual(report["slices"]["U2"]["minimum_parts"], 3)
        self.assertEqual(report["coverage"]["R3"], ["U2"])
        self.assertEqual(len(report["serial_areas"]), 1)
        broken = PLAN.replace("R2–R4", "R2, R7").replace("Dependencies:** U1", "Dependencies:** none")
        errors = self.preflight(broken)[1]["problems"]
        for expected in ("R3 has no unit", "undeclared R7", "leading contract"):
            self.assertIn(expected, str(errors))

    def test_preflight_reports_sections_the_packet_will_omit(self):
        self.assertEqual(self.preflight(PLAN)[1]["missing_sections"], [])
        moved = PLAN.replace("## Definition of Done", "## Exit and handoff")
        word, report, _, _ = self.preflight(moved)
        self.assertEqual(word, "READY")
        self.assertEqual(report["missing_sections"], ["Definition of Done"])

    def test_preflight_separates_advice_from_limits_and_does_not_run_tools(self):
        self.write(".plan-guard.conf", "UNIT_MAX_LINES=1200\nACCEPTANCE_COMMAND=tools/absent {unit}\n"
                   "CANDIDATE_CHECK_COMMAND=touch unexpected\nREACCEPT_LIST_COMMAND=tools/installed\n")
        self.write("tools/installed", "#!/bin/sh\ntouch unexpected\n")
        (self.repo / "tools/installed").chmod(0o755)
        word, report, _, err = self.preflight(PLAN)
        self.assertEqual(word, "READY", err)
        self.assertEqual(report["sizing"], {"target_lines": 800, "review_limit": 1800,
                                            "split_candidates": {"U2": 950}})
        self.assertEqual(report["tools"]["ACCEPTANCE_COMMAND"], "check_launcher")
        self.assertEqual(report["tools"]["REACCEPT_LIST_COMMAND"], "present")
        self.assertEqual(report["tools"]["CANDIDATE_CHECK_COMMAND"], "configured")
        self.assertNotIn("unexpected", str(report["tools"]))
        self.assertFalse((self.repo / "unexpected").exists())

    def test_workload_before_equipment_counts_claims_without_changing_the_lock(self):
        self.write(".plan-guard.conf", "REACCEPT_BUDGET_COMMAND=tools/missing budget\n")
        self.write("pkg/foo.go", "package pkg\n" + "// change\n" * 290)
        self.guard("claim", "--run-id", "r1", "--unit", "U1", "--file", "pkg/fixture.go")
        self.write("pkg/fixture.go", "// fixture\n" * 20)
        before = self.manifest()
        word, report, _, err = self.guard("status", "--run-id", "r1", "--workload")
        self.assertEqual(word, "WORKLOAD", err)
        self.assertEqual(before, self.manifest())
        active = report["active"]["U1"]
        self.assertEqual((active["written_lines"], active["planned_lines"]), (310, 300))
        self.assertTrue(active["over_estimate"])
        self.assertFalse(active["over_review_limit"])
        self.assertEqual(report["tools"]["REACCEPT_BUDGET_COMMAND"], "check_launcher")

    def test_links_and_cross_branch_reservation(self):
        self.git("checkout", "-qb", "parallel")
        self.write("docs/decisions/0073-another.md", "# Decision")
        self.commit("parallel decision")
        self.git("checkout", "-q", "-")
        self.write("docs/spec.md", "## A section\n")
        self.assertEqual(self.preflight(PLAN + "\n[ok](spec.md#a-section)")[0], "READY")
        errors = self.preflight(PLAN + "\nNew decision: 0073\n[bad](spec.md#gone)")[1]["problems"]
        self.assertIn("already allocated", str(errors))
        self.assertIn("missing section", str(errors))

    def test_frozen_plan_can_be_prepared_but_never_locked(self):
        frozen = PLAN.replace("execution: code", "execution: code\nbuild_authorized: false")
        self.assertIn("build_blocker", self.preflight(frozen)[1])
        self.assertIn("authorization", self.lock(frozen)[3])

    def test_one_closure_pass_only(self):
        record = self.evidence()
        record["reviews"]["data"]["findings"]["D1"] = "missing index"
        for invalid in (None, [], {"session": "r", "closed": {"other": "ignored"}}):
            record["recheck"] = invalid
            self.assertEqual(self.preflight(PLAN, *self.reviews(record))[0], "REFUSED")
        record["recheck"] = {"session": "r", "closed": {"D1": "index in U1"}}
        self.assertEqual(self.preflight(PLAN, *self.reviews(record))[0], "REVIEWED")
        del record["reviews"]["failure"]
        self.assertEqual(self.preflight(PLAN, *self.reviews(record))[0], "REFUSED")

    def test_existing_reports_need_distinct_sources_and_no_extra_round(self):
        record = self.evidence()
        record["reviews"]["security"]["session"] = "data"
        self.assertIn("fresh session", self.preflight(PLAN, *self.reviews(record))[3])
        record["reviews"]["security"]["session"] = "security"
        record["recheck"] = {"session": "r", "closed": {}}
        self.assertIn("no findings", self.preflight(PLAN, *self.reviews(record))[3])

    def test_ranges_do_not_silently_drop_dependencies(self):
        bad = PLAN.replace("Dependencies:** U1", "Dependencies:** U1–U7")
        self.assertIn("list dependencies", str(self.preflight(bad)[1]["problems"]))

    def test_test_plan_preserves_parallel_and_exclusive_work(self):
        record = {"units": {uid: dict(fast="rule", integration="db", basis="fixture",
                                      critical=False, fast_s=2, integration_s=20, mutation_s=310)
                            for uid in ("U1", "U2")},
                  "exit": [dict(name=lane, lane=lane, seconds=n) for lane, n in
                           (("database", 900), ("browser", 200), ("exclusive", 60))]}
        def check():
            return self.preflight(PLAN, "--test-plan", self.reviews(record)[1])
        report = check()[1]["test_forecast"]
        self.assertEqual((report["parallel_exit_seconds"], report["serial_exit_seconds"]), (960, 1160))
        self.assertEqual(len(report["warnings"]), 2)
        record["units"]["U1"]["mutation_s"] = 0
        self.assertIn("mutation_gap", check()[3])
        del record["units"]["U1"]
        self.assertIn("missing or obsolete", check()[3])

    def test_lock_resume_and_changed_relock(self):
        record = self.evidence()
        lock = ["lock", "--plan", "docs/new.md", "--run-id", "second", *self.plan_check_args()]
        self.assertEqual(self.guard(*lock)[0], "REFUSED")
        self.assertIn("test cost", self.guard(*lock, *self.reviews(record))[3])
        self.write("docs/new-tests.json", json.dumps({
            "units": {uid: dict(fast="rule", integration="db", basis="fixture",
                                critical=False, fast_s=2, integration_s=20, mutation_s=120)
                      for uid in ("U1", "U2")},
            "exit": [dict(name="suite", lane="exclusive", seconds=90)]}))
        self.assertEqual(self.guard(*lock, *self.reviews(record))[0], "LOCKED")
        self.assertEqual(self.guard(*lock)[0], "RESUMED")
        relock = ["relock", "--run-id", "second", "--acknowledge", "changed"]
        record["plan_digest"] = self.preflight(PLAN + "\nchanged")[1]["plan_digest"]
        self.assertEqual(self.guard(*relock, "--reviews", str(self.tmp / "reviews.json"))[0], "REFUSED")
        self.assertEqual(self.guard(*relock, *self.reviews(record))[2], 0)
