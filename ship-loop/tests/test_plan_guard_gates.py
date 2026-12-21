"""The gates a new run is locked with (CI, design review) and the run's measurements.

Run: python3 -m unittest discover -s ship-loop/tests -v
"""
import json

import test_plan_guard_review as base
from test_plan_guard_review import RUN, UNIT, Harness, blocking, low
from test_plan_guard_worktree import PLAN3, U2, U3


def plan_of(*units):
    """The harness plan with these units: (id, file stem, extra field lines)."""
    head, tail = base.PLAN.split("### U1.")[0], base.PLAN.split("## Verification Contract")[1]
    body = "".join(
        "### %s. Unit %s\n\n**Goal:** %s does the thing\n%s**Dependencies:** none\n**Files:** `pkg/%s.go`\n"
        "**Approach:**\n1. change %s\n**Test scenarios:** %s does the thing\n\n" % (u, u, u, extra, f, f, u)
        for u, f, extra in units
    )
    return head + body + "## Verification Contract" + tail


SIZED = plan_of((UNIT, "foo", "**Size:** 300 lines\n"))


class GatesHarness(Harness):
    gates = None   # None: whatever a new run gets by default
    plan = None    # None: the harness plan

    def setUp(self):
        saved = base.PLAN
        base.PLAN = self.plan or saved
        try:
            super().setUp()
        finally:
            base.PLAN = saved

    def before_lock(self):
        self.env.pop("PLAN_GUARD_CI_CMD", None)
        if self.gates is None:
            self.env.pop("PLAN_GUARD_GATES", None)
        else:
            self.env["PLAN_GUARD_GATES"] = self.gates

    def lock(self, text, run="r2"):
        """Lock another plan as a new run."""
        self.write("docs/plan2.md", text)
        self.commit("another plan")
        return self.guard("lock", "--run-id", run, "--plan", "docs/plan2.md", "--repo", str(self.repo),
                          *self.plan_check_args())

    def unit_commit(self, unit, rel, text="package pkg\n// more\n"):
        """A commit that carries a unit, as the record sees it (no hook is installed here)."""
        self.write(rel, text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "%s\n\nPlan-Unit: %s\n" % (unit, unit))
        return self.git("rev-parse", "HEAD").strip()


class Lock(GatesHarness):
    base_conf = "QUALITY_HARD_GATE=off\nCANDIDATE_CHECK_COMMAND=true\n"
    plan = SIZED

    def test_a_new_run_gets_every_gate_and_says_so(self):
        every = ["ci", "design", "candidate", "size", "checklist", "freeze", "lint", "planning"]
        self.assertEqual(self.manifest()["gates"], every)
        self.assertEqual(self.guard("status", "--run-id", RUN)[1]["gates"], every)

    def test_an_unknown_gate_is_refused(self):
        self.env["PLAN_GUARD_GATES"] = "ci,desing"
        word, _, rc, err = self.guard("lock", "--run-id", "r2", "--plan", "docs/plan.md", "--repo", str(self.repo),
                                      *self.plan_check_args())
        self.assertEqual((word, rc), ("REFUSED", 1))
        self.assertIn("desing", err)


class CandidateGate(GatesHarness):
    gates = "candidate"
    plan = PLAN3
    base_conf = "QUALITY_HARD_GATE=off\nCANDIDATE_CHECK_COMMAND=true\n"

    def setUp(self):
        super().setUp()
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
    plan = PLAN3

    def setUp(self):
        super().setUp()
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


class SizeGate(GatesHarness):
    gates = "size"
    plan = plan_of((UNIT, "foo", "**Size:** 300 lines\n**Kind:** contract\n"),
                   (U2, "bar", "**Size:** ~1,200 lines\n"), (U3, "baz", "**Size:** 80\n"))

    def test_a_plan_sizes_every_unit(self):
        self.assertEqual([self.manifest()["units"][u]["size"] for u in (UNIT, U2, U3)], [300, 1200, 80])
        word, body, rc, err = self.lock(plan_of((UNIT, "foo", "**Size:** 300 lines\n"), (U2, "bar", "")))
        self.assertEqual((word, rc, body["unsized"]), ("REFUSED", 1, [U2]))
        self.assertIn("**Size:**", err)

    def test_a_unit_planned_beyond_the_limit_is_split_in_the_plan(self):
        word, body, rc, err = self.lock(plan_of((UNIT, "foo", "**Size:** 1,501 lines\n")))
        self.assertEqual((word, rc, body["oversized"]), ("REFUSED", 1, {UNIT: 1501}))
        self.assertIn("one operation end to end", err)
        self.conf(self.base_conf + "UNIT_MAX_LINES=2000\n")
        self.assertEqual(self.lock(plan_of((UNIT, "foo", "**Size:** 1,501 lines\n")), "r3")[0], "LOCKED")

    def review(self):
        return self.guard("spawn", "--run-id", RUN, "--unit", UNIT, "--role", "review")

    def test_a_unit_that_outgrew_its_plan_is_not_reviewed_whole(self):
        self.conf(self.base_conf + "UNIT_MAX_LINES=100\nGENERATED_PATHS=pkg/gen/\n")
        self.write("pkg/foo.go", "package pkg\n" + "// line\n" * 100)        # a declared file, changed
        self.write("pkg/gen/api.go", "// generated\n" * 900)
        self.write("pkg/extra.go", "// line\n" * 49)                          # a new file, claimed
        for rel in ("pkg/gen/api.go", "pkg/extra.go"):
            self.assertEqual(self.guard("claim", "--run-id", RUN, "--unit", UNIT, "--file", rel)[0], "CLAIMED")
        self.assertEqual(self.review()[0], "SPAWNED")                           # 149 written lines of 150
        self.write("pkg/extra.go", "// line\n" * 60)
        word, body, rc, err = self.review()
        self.assertEqual((word, rc, body["lines"], body["limit"]), ("UNIT_TOO_LARGE", 1, 160, 150))
        self.assertIn("relock", err)
        self.assertEqual(self.guard("size-accept", "--run-id", RUN, "--unit", UNIT, "--reason", "no")[0], "REFUSED")
        word, body, _, _ = self.guard("size-accept", "--run-id", RUN, "--unit", UNIT, "--reason",
                                      "one migration that must land with its backfill in one commit")
        self.assertEqual((word, body["lines"]), ("SIZE_ACCEPTED", 160))
        self.assertEqual(self.review()[0], "SPAWNED")

    def test_later_rounds_are_not_measured_again(self):
        self.findings([blocking("a defect")])
        self.conf(self.base_conf + "UNIT_MAX_LINES=10\n")
        self.write("pkg/foo.go", "// line\n" * 500)
        self.assertEqual(self.review()[0], "SPAWNED")

    def beside(self, unit, name):
        path = self.tmp / name
        self.git("worktree", "add", "-q", "-b", name, str(path), "HEAD")
        return self.guard("packet", "--run-id", RUN, "--unit", unit, "--worktree", str(path))

    def test_units_are_built_side_by_side_only_on_a_committed_contract(self):
        word, body, rc, err = self.beside(U2, "wt-u2")       # U1, the contract, is still being built
        self.assertEqual((word, rc, body["contracts"]), ("CONTRACT_FIRST", 1, [UNIT]))
        self.assertIn("is not committed", err)
        self.unit_commit(UNIT, "pkg/foo.go")
        self.assertEqual(self.beside(U2, "wt-u2b")[0], "PREPARED")

    def test_an_area_without_a_contract_is_built_one_unit_at_a_time(self):
        self.assertEqual(self.lock(plan_of((UNIT, "foo", "**Size:** 30\n"), (U2, "bar", "**Size:** 30\n")))[0], "LOCKED")
        self.assertEqual(self.guard("packet", "--run-id", "r2", "--unit", UNIT)[0], "PREPARED")
        path = self.tmp / "wt-r2"
        self.git("worktree", "add", "-q", "-b", "wt-r2", str(path), "HEAD")
        word, _, _, err = self.guard("packet", "--run-id", "r2", "--unit", U2, "--worktree", str(path))
        self.assertEqual(word, "CONTRACT_FIRST", err)
        self.assertIn("has no contract unit", err)


class PlanLint(GatesHarness):
    gates = "lint"

    @staticmethod
    def depends(text, unit, on):
        """The plan with `unit` depending on `on` (the words of its Dependencies field)."""
        head, rest = text.split("### %s. " % unit)
        return head + "### %s. " % unit + rest.replace("**Dependencies:** none", "**Dependencies:** " + on, 1)

    def test_a_heading_that_looks_like_a_unit_and_is_not_one_is_refused(self):
        text = plan_of((UNIT, "foo", ""), (U2, "bar", "")).replace("### U2. ", "### U2a. ")
        word, body, rc, err = self.lock(text)
        self.assertEqual((word, rc, body["unread_headings"]), ("REFUSED", 1, ["### U2a. Unit U2"]))
        self.assertIn("would never be built", err)
        deeper = plan_of((UNIT, "foo", ""), (U2, "bar", "")).replace("### U2. ", "#### U2. ")
        self.assertEqual(self.lock(deeper, "r3")[1]["unread_headings"], ["#### U2. Unit U2"])

    def test_a_dependency_on_a_unit_the_plan_does_not_have_is_refused(self):
        text = self.depends(plan_of((UNIT, "foo", ""), (U2, "bar", "")), U2, "U1; Step 2 U7, U9 (grants)")
        word, body, rc, err = self.lock(text)
        self.assertEqual((word, rc, body["unknown_dependencies"]), ("REFUSED", 1, {U2: ["U7", "U9"]}))
        self.assertIn("S2U4", err)

    def test_dependencies_that_go_round_are_refused(self):
        three = plan_of((UNIT, "foo", ""), (U2, "bar", ""), (U3, "baz", ""))
        loop = self.depends(self.depends(self.depends(three, UNIT, "Step 2 U3"), U2, "U1"), U3, "U2")
        word, body, rc, err = self.lock(loop)
        self.assertEqual((word, rc, body["cycle"]), ("REFUSED", 1, [UNIT, U3, U2, UNIT]))
        self.assertIn("none of them could ever start", err)
        itself = self.depends(three, U3, "U2, and Step 2 U3")
        self.assertEqual(self.lock(itself, "r3")[1]["cycle"], [U3, U3])

    def test_a_plan_in_order_is_locked(self):
        three = plan_of((UNIT, "foo", ""), (U2, "bar", ""), (U3, "baz", ""))
        chain = self.depends(self.depends(three, U2, "U1"), U3, "U1, U2")
        self.assertEqual(self.lock(chain)[0], "LOCKED")


class ChecklistGate(GatesHarness):
    gates = "checklist"
    plan = PLAN3

    def setUp(self):
        super().setUp()
        self.assertEqual(self.guard("release-flight", "--run-id", RUN, "--unit", UNIT)[0], "RELEASED")

    def checklist(self, rows, rel="docs/review-checklist.md"):
        self.write(rel, "# Review checklist\n\nUse these with the plan.\n\n"
                   + "".join("- question %d\n  - an example under it\n" % i for i in range(rows)))

    def start(self):
        return self.guard("packet", "--run-id", RUN, "--unit", U2)

    def test_a_full_checklist_starts_no_unit_until_a_row_leaves(self):
        self.checklist(13)
        word, body, rc, err = self.start()
        self.assertEqual((word, rc, body["rows"], body["limit"]), ("CHECKLIST_FULL", 1, 13, 12))
        self.assertIn("A new row replaces an old one", err)
        self.checklist(12)
        self.assertEqual(self.start()[0], "PREPARED")

    def test_the_limit_and_the_file_are_the_projects(self):
        self.checklist(13, "docs/checks.md")
        self.conf(self.base_conf + "REVIEW_CHECKLIST=docs/checks.md\n")
        word, body, _, _ = self.start()
        self.assertEqual(word, "CHECKLIST_FULL")
        self.assertTrue(body["file"].endswith("docs/checks.md"))
        self.conf(self.base_conf + "REVIEW_CHECKLIST=docs/checks.md\nREVIEW_CHECKLIST_MAX=13\n")
        self.assertEqual(self.start()[0], "PREPARED")

    def test_a_new_run_is_not_locked_on_a_full_checklist(self):
        self.checklist(13)
        self.commit("a long checklist")
        word, _, rc, _ = self.guard("lock", "--run-id", "r2", "--plan", "docs/plan.md", "--repo", str(self.repo),
                                    *self.plan_check_args())
        self.assertEqual((word, rc), ("CHECKLIST_FULL", 1))


class Freeze(GatesHarness):
    gates = "freeze"
    plan = PLAN3

    def before_lock(self):
        super().before_lock()
        self.skill = self.tmp / "skills"
        for rel in ("ship-loop/SKILL.md", "ship-loop/scripts/plan-guard.py", "ship-unit/SKILL.md", "ship-loop/tests/t.py"):
            (self.skill / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.skill / rel).write_text("as locked\n")
        self.env["PLAN_GUARD_SKILL_ROOT"] = str(self.skill)
        self.at("2026-03-01T10:00:00Z")

    def setUp(self):
        super().setUp()
        self.assertEqual(self.guard("release-flight", "--run-id", RUN, "--unit", UNIT)[0], "RELEASED")

    def start(self, run=RUN, unit=U2):
        return self.guard("packet", "--run-id", run, "--unit", unit)

    def trial(self, run=RUN, name="shorter brief"):
        return self.guard("trial", "--run-id", run, "--name", name, "--change", "the builder brief lost its tool table",
                          "--metric", "hours_to_clean")

    def test_a_skill_changed_under_a_run_starts_no_unit_until_it_is_on_trial(self):
        (self.skill / "ship-loop/tests/t.py").write_text("a test changed\n")      # not behaviour
        (self.skill / "ship-loop/.pytest_cache").mkdir()
        (self.skill / "ship-loop/.pytest_cache/README.md").write_text("a cache\n")
        self.assertEqual(self.guard("status", "--run-id", RUN)[1]["skill_changed"], [])
        (self.skill / "ship-loop/SKILL.md").write_text("one more rule\n")
        (self.skill / "ship-unit/new.md").write_text("a new file\n")
        word, body, rc, err = self.start()
        self.assertEqual((word, rc), ("SKILL_CHANGED", 1))
        self.assertEqual(body["changed"], ["ship-loop/SKILL.md", "ship-unit/new.md"])
        self.assertIn("this run was locked with", err)
        self.assertEqual(self.guard("status", "--run-id", RUN)[1]["skill_changed"], body["changed"])
        word, body, _, err = self.trial()
        self.assertEqual((word, body["skill_files"]), ("TRIAL_STARTED", ["ship-loop/SKILL.md", "ship-unit/new.md"]), err)
        self.assertEqual(self.start()[0], "PREPARED")

    def test_frozen_runs_share_one_trial_only_for_the_exact_update(self):
        self.assertEqual(self.lock(PLAN3)[0], "LOCKED")
        path = self.skill / "ship-loop/SKILL.md"
        path.write_text("changed")
        self.assertEqual(self.trial()[0], "TRIAL_STARTED")
        args = ("trial", "--join", "--run-id", "r2", "--name", "shorter brief",
                "--change", "the builder brief lost its tool table", "--metric", "hours_to_clean")
        path.write_text("different change")
        self.assertEqual(self.guard(*args)[0], "REFUSED")
        path.write_text("changed")
        self.assertEqual(self.guard(*args)[0], "TRIAL_JOINED")
        self.assertEqual(self.guard("status", "--run-id", "r2")[1]["skill_changed"], [])
        self.assertEqual(len(self.guard("metrics", "--run-id", "r2")[1]["trials"]), 1)

    def test_undoing_the_change_is_the_other_way_on(self):
        (self.skill / "ship-loop/SKILL.md").write_text("one more rule\n")
        self.assertEqual(self.start()[0], "SKILL_CHANGED")
        (self.skill / "ship-loop/SKILL.md").write_text("as locked\n")
        self.assertEqual(self.start()[0], "PREPARED")

    def test_a_fourth_change_waits_for_a_verdict(self):
        for name in ("a", "b", "c"):
            self.assertEqual(self.trial(name=name)[0], "TRIAL_STARTED")
        (self.skill / "ship-loop/SKILL.md").write_text("one more rule\n")
        self.assertEqual(self.trial(name="d")[0], "TRIAL_LIMIT")
        self.assertEqual(self.start()[0], "SKILL_CHANGED")

    def test_owner_fourth_slot_is_bounded_and_shared(self):
        self.assertEqual(self.lock(PLAN3)[0], "LOCKED")
        for name in ("a", "b", "c"):
            self.assertEqual(self.trial(name=name)[0], "TRIAL_STARTED")
        args = ("--name", "faster", "--change", "shared fixtures", "--metric", "test_minutes")
        reason = ("--fourth-reason", "owner requested this rollout")
        start = ("trial", "--run-id", RUN)
        path = self.skill / "ship-loop/SKILL.md"
        path.write_text("changed")
        self.assertEqual(self.guard(*start, *args, "--fourth-reason", " ")[0], "REFUSED")
        self.assertEqual(self.guard(*start, *args, *reason, "--units", "1")[0], "TRIAL_LIMIT")
        self.assertEqual(self.guard(*start, *args[:-1], "hours_to_clean", *reason)[0], "TRIAL_LIMIT")
        word, body, _, err = self.guard(*start, *args, *reason)
        self.assertEqual(word, "TRIAL_STARTED", err)
        self.assertEqual(body["fourth_reason"], reason[1])
        self.assertEqual(self.guard(*start, "--name", "fifth", *args[2:-1],
                                    "first_review_per_kloc", *reason)[0], "TRIAL_LIMIT")
        join = ("trial", "--run-id", "r2", "--join", *args)
        self.assertEqual(self.guard(*join)[0], "REFUSED")
        self.assertEqual(self.guard(*join, *reason)[0], "TRIAL_JOINED")
        self.assertEqual(len(self.guard("metrics", "--run-id", "r2")[1]["trials"]), 4)

    def test_fifth_requires_fresh_authority_independent_metric_and_exact_join(self):
        self.assertEqual(self.lock(PLAN3)[0], "LOCKED")
        start = ("trial", "--run-id", RUN)
        why = ("--fifth-reason", "approve one builder trial")
        args = ("--name", "builder", "--change", "evidence", "--metric", "first_review_per_kloc")
        self.assertEqual(self.guard(*start, *args, *why)[0], "REFUSED")
        for name in ("a", "b", "c"):
            self.assertEqual(self.trial(name=name)[0], "TRIAL_STARTED")
        fourth = ("--fourth-reason", "one timing trial")
        self.assertEqual(self.guard(*start, "--name", "d", "--change", "dispatch",
                                    "--metric", "test_minutes", *fourth)[0], "TRIAL_STARTED")
        (self.skill / "ship-loop/SKILL.md").write_text("builder checks")
        for extra in ((), (*why, "--units", "2"), (*why, "--metric", "hours_to_clean")):
            self.assertEqual(self.guard(*start, *args, *extra)[0], "TRIAL_LIMIT")
        for extra in (("--fifth-reason", " "), (*fourth, *why)):
            self.assertEqual(self.guard(*start, *args, *extra)[0], "REFUSED")
        word, trial, _, err = self.guard(*start, *args, *why)
        self.assertEqual(word, "TRIAL_STARTED", err)
        self.assertEqual(trial["fifth_reason"], why[1])
        self.assertEqual(self.guard(*start, *args, "--name", "sixth", *why)[0], "TRIAL_LIMIT")
        join = ("trial", "--run-id", "r2", "--join", *args)
        self.assertEqual(self.guard(*join)[0], "REFUSED")
        self.assertEqual(self.guard(*join, *why)[0], "TRIAL_JOINED")
        self.assertEqual(len(self.guard("metrics", "--run-id", "r2")[1]["trials"]), 5)

    def test_testing_amendment_preserves_trial_and_binds_joins(self):
        self.assertEqual(self.lock(PLAN3)[0], "LOCKED")
        for name in "abc":
            self.assertEqual(self.trial(name=name)[0], "TRIAL_STARTED")
        start = ("trial", "--run-id", RUN)
        join = ("trial", "--run-id", "r2", "--join")
        args = ("--name", "dispatch", "--metric", "test_minutes")
        initial = (*args, "--change", "shared setup", "--fourth-reason", "approved fourth")
        path = self.skill / "ship-unit/SKILL.md"
        path.write_text("shared setup")
        self.assertEqual(self.guard(*start, *initial)[0], "TRIAL_STARTED")
        self.assertEqual(self.guard(*join, *initial)[0], "TRIAL_JOINED")
        before = self.guard("metrics", "--run-id", RUN)[1]["trials"]
        amend = (*args, "--change", "tiered checks", "--amend-test-reason", "apply tiered tests to both runs now")
        self.assertEqual(self.guard(*start, *amend)[0], "REFUSED")
        path.write_text("tiered tests")
        stray = self.skill / "ship-loop/scripts/unrelated.py"
        stray.write_text("other")
        self.assertEqual(self.guard(*start, *amend)[0], "REFUSED")
        stray.unlink()
        for extra in [("--units", "4"), ("--metric", "hours_to_clean"), ("--amend-test-reason", " ")]:
            self.assertEqual(self.guard(*start, *amend, *extra)[0], "REFUSED")
        self.assertEqual(self.guard(*start, *amend)[0], "TRIAL_AMENDED")
        self.assertEqual(self.guard(*join, *initial)[0], "REFUSED")
        self.assertEqual(self.guard(*join, *amend, "--change", "different")[0], "REFUSED")
        path.write_text("drift")
        self.assertEqual(self.guard(*join, *amend)[0], "REFUSED")
        self.assertEqual(self.guard(*start, *amend)[0], "REFUSED")
        path.write_text("tiered tests")
        self.assertEqual(self.guard(*join, *amend)[0], "TRIAL_JOINED")
        after = self.guard("metrics", "--run-id", RUN)[1]["trials"]
        self.assertEqual(after[-1].pop("amendment")["change"], "tiered checks")
        self.assertEqual(after, before)

    def test_testing_amendment_refuses_existing_results(self):
        path = self.skill / "ship-unit/SKILL.md"
        path.write_text("shared setup")
        args = ("trial", "--run-id", RUN, "--name", "testing", "--metric", "test_minutes", "--change", "setup")
        self.assertEqual(self.guard(*args)[0], "TRIAL_STARTED")
        path.write_text("tiered tests")
        unit = dict(started_at="2026-03-01T11:00:00Z", certified_at="2026-03-01T12:00:00Z", test_minutes=2)
        other = self.runs / "_metrics" / self.repo.name / "earlier.json"
        other.write_text(json.dumps({"units": {"U5": unit}}))
        self.assertEqual(self.guard(*args, "--amend-test-reason", "apply tiered tests to both runs now")[0], "REFUSED")
        self.assertEqual(self.start()[0], "SKILL_CHANGED")

    def test_a_change_between_runs_is_a_trial_in_the_next_run(self):
        self.assertEqual(self.start()[0], "PREPARED")          # records what r1 ran with
        (self.skill / "ship-unit/SKILL.md").write_text("changed between the runs\n")
        self.at("2026-03-02T10:00:00Z")
        word, body, _, err = self.guard("lock", "--run-id", "r2", "--plan", "docs/plan.md", "--repo", str(self.repo),
                                        *self.plan_check_args())
        self.assertEqual((word, body["skill_changed"]), ("LOCKED", ["ship-unit/SKILL.md"]), err)
        word, _, _, err = self.start("r2", U3)
        self.assertEqual(word, "SKILL_CHANGED")
        self.assertIn("the project's last run (r1) ended with", err)
        self.assertEqual(self.trial("r2")[0], "TRIAL_STARTED")
        self.assertEqual(self.start("r2", U3)[0], "PREPARED")


class Metrics(GatesHarness):
    gates = "none"

    def before_lock(self):
        super().before_lock()
        self.at("2026-03-01T10:00:00Z")

    def metrics(self, *extra):
        word, body, _, err = self.guard("metrics", "--run-id", RUN, *extra)
        self.assertEqual(word, "METRICS", err)
        return body

    def test_attempts_are_visible_even_when_a_unit_is_not_finished(self):
        log = self.runs / RUN / "mutation-attempts.jsonl"
        rows = [dict(key="a", status="error", seconds=20),
                dict(key="a", status="ran", seconds=40, packages={"pkg": dict(mutants=12, seconds=30)})]
        log.write_text("".join(json.dumps(r) + "\n" for r in rows))
        p = self.metrics()["test_performance"]
        self.assertEqual((p["mutation_minutes"], p["retry_percent"], p["error_percent"]), (1, 50, 50))
        self.assertEqual(p["packages"]["pkg"]["mutants_per_minute"], 24)
        self.assertEqual(p["failure_stages"], {"unknown": 1})

    def test_metrics_distinguish_cached_runs_from_repeated_mutants(self):
        log = self.runs / RUN / "mutation-attempts.jsonl"
        rows = [dict(key="a", status="ran", seconds=sec, executed_sites=sites,
                     packages={"pkg": dict(mutants=10, seconds=sec)} if sites else {})
                for sec, sites in [(10, ["x", "y"]), (1, []), (20, ["x", "z"])]]
        log.write_text("".join(json.dumps(r) + "\n" for r in rows))
        p = self.metrics()["test_performance"]
        self.assertEqual((p["retry_percent"], p["repeated_site_percent"]), (33.33, 25))
        self.assertEqual(p["slower_packages"], ["pkg"])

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
