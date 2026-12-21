"""Exercise the design gate with genuine multi-unit planning evidence."""
import hashlib
import json

from test_plan_guard_gates import GatesHarness
from test_plan_guard_review import RUN, UNIT, blocking
from test_ship_plan import PLAN


class DesignScope(GatesHarness):
    gates = "planning,design"
    plan = PLAN

    def before_lock(self):
        super().before_lock()
        self.note = self.tmp / "note.md"
        self.note.write_text("Order the writes by tenant.")
        self.record = self.tmp / "reviews.json"
        self.record.write_text(json.dumps({
            "plan_digest": hashlib.sha256(self.plan.encode()).hexdigest(),
            "reviews": {k: dict(session=k, summary="checked", findings={})
                        for k in ("data", "failure", "security", "consistency")},
        }))
        self.write("docs/plan-tests.json", json.dumps({
            "units": {uid: dict(fast="rule", integration="db", basis="fixture",
                                critical=False, fast_s=2, integration_s=20, mutation_s=120)
                      for uid in ("U1", "U2")},
            "exit": [dict(name="suite", lane="exclusive", seconds=90)],
        }))
        self.commit("tests")

    def plan_check_args(self):
        return super().plan_check_args() + ["--reviews", str(self.record)]

    def action(self, command, *args):
        return self.guard(command, "--run-id", RUN, "--unit", UNIT, *args)

    def rigor(self, level):
        self.assertEqual(self.action("rigor", "--level", level, "--reason", "unit scope")[0], "RIGOR_RECORDED")

    def scope(self, mode="covered", anchor="U1 does the thing"):
        return self.action("design-scope", "--mode", mode, "--anchor", anchor,
                           "--reason", "R1 matches the existing fixture")[0]

    def claim(self):
        return self.action("claim", "--file", "pkg/foo.go")[0]

    def spawn(self, *args):
        return self.action("spawn", "--role", "design", "--design-note", str(self.note), *args)

    def submit(self, key, issues):
        f = self.tmp / "findings.json"
        f.write_text(json.dumps(dict(unit=UNIT, findings=issues)))
        return self.action("submit", "--key", key, "--kind", "findings", "--file", str(f))[0]

    def check(self):
        return self.action("design-check", "--note", str(self.note))[0]

    def test_covered_is_explicit_and_never_credits_code_review(self):
        self.assertEqual(self.scope(), "REFUSED")
        self.rigor("normal")
        self.assertEqual(self.scope(anchor="not in the unit"), "REFUSED")
        self.assertEqual(self.scope(), "DESIGN_COVERED")
        self.assertEqual(self.claim(), "CLAIMED")
        self.assertEqual(self.action("spawn", "--role", "review")[1]["reviews"], 1)
        self.assertFalse(self.manifest()["unit_state"][UNIT].get("design_checks"))
        self.rigor("critical")
        self.assertEqual(self.claim(), "DESIGN_NOT_REVIEWED")

    def test_no_stale_approval(self):
        self.rigor("normal")
        self.edit_manifest(lambda m: m["plan_check"].pop("approval"))
        self.assertEqual(self.scope(), "REFUSED")

    def test_explicit_security_review_cannot_be_classified_as_covered(self):
        self.rigor("normal")
        def mark_security(man):
            man["units"][UNIT]["body"] += "\n**Review:** security\n"
        self.edit_manifest(mark_security)
        self.assertEqual(self.scope(), "REFUSED")
        self.assertEqual(self.scope("focus"), "DESIGN_FOCUS")
        self.assertEqual(self.scope(), "REFUSED")
        self.assertEqual(self.claim(), "DESIGN_NOT_REVIEWED")

    def test_editing_the_plan_after_coverage_stops_claim(self):
        self.rigor("normal")
        self.assertEqual(self.scope(), "DESIGN_COVERED")
        self.write("docs/plan.md", PLAN + "\nnew requirement")
        self.assertEqual(self.claim(), "BLOCKED")

    def test_prerequisites_are_bound_to_plan_and_packet(self):
        self.rigor("normal")
        self.assertEqual(self.scope(), "DESIGN_COVERED")
        self.edit_manifest(lambda m: m["unit_state"][UNIT].update(packet_digest="new packet"))
        self.assertEqual(self.claim(), "DESIGN_NOT_REVIEWED")
        self.edit_manifest(lambda m: m["plan_reviews"].update(plan_digest="wrong"))
        self.assertEqual(self.scope(), "REFUSED")

    def test_focus_requires_actual_review_on_frozen_note(self):
        self.rigor("critical")
        self.assertEqual(self.scope(), "REFUSED")
        self.assertEqual(self.scope("focus"), "DESIGN_FOCUS")
        self.assertEqual(self.action("spawn", "--role", "design")[0], "REFUSED")
        key = self.spawn()[1]["key"]
        self.assertEqual(self.submit(key, []), "SUBMITTED")
        original = self.note.read_text()
        self.note.write_text("different")
        self.assertEqual(self.check(), "REFUSED")
        self.note.write_text(original)
        self.assertEqual(self.check(), "DESIGN_CLEAR")
        self.assertEqual(self.claim(), "CLAIMED")
        self.note.write_text("changed after review")
        self.assertEqual(self.claim(), "DESIGN_NOT_REVIEWED")

    def test_only_identical_independently_reviewed_inputs_survive_restart(self):
        self.rigor("critical")
        self.assertEqual(self.scope("focus"), "DESIGN_FOCUS")
        self.assertEqual(self.submit(self.spawn()[1]["key"], []), "SUBMITTED")
        self.assertEqual(self.check(), "DESIGN_CLEAR")
        self.assertEqual(self.guard("lock", "--plan", "docs/plan.md", "--run-id", "next",
                                    *self.plan_check_args())[0], "LOCKED")
        def again(cmd, *args):
            return self.guard(cmd, "--run-id", "next", "--unit", UNIT, *args)[0]
        self.assertEqual(again("packet"), "PREPARED")
        self.assertEqual(again("rigor", "--level", "critical", "--reason", "same risk"), "RIGOR_RECORDED")
        args = ("design-scope", "--mode", "focus", "--anchor", "U1 does the thing",
                "--reason", "R1 matches the existing fixture", "--from-run", RUN, "--design-note", str(self.note))
        original = self.note.read_text()
        self.note.write_text("different")
        self.assertEqual(again(*args), "REFUSED")
        self.note.write_text(original)
        self.write("pkg/new", "changed")
        self.assertEqual(again(*args), "REFUSED")
        (self.repo / "pkg/new").unlink()
        self.assertEqual(again(*args), "DESIGN_CLEAR")
        self.assertEqual(again("claim", "--file", "pkg/foo.go"), "CLAIMED")

    def test_retirement_needs_replacement_and_cannot_erase_a_submission(self):
        self.rigor("normal")
        self.assertEqual(self.scope("focus"), "DESIGN_FOCUS")
        key = self.spawn()[1]["key"]
        retire = ("retire-spawn", "--design", "--reason", "lost before dispatch", "--spawn")
        self.assertEqual(self.action(*retire, "0")[0], "RETIRED")
        self.assertEqual(self.submit(key, []), "REFUSED")
        self.assertEqual(self.check(), "REFUSED")
        self.assertEqual(self.scope(), "REFUSED")
        self.assertEqual(self.submit(self.spawn()[1]["key"], []), "SUBMITTED")
        self.assertEqual(self.action(*retire, "1")[0], "REFUSED")
        self.assertEqual(self.check(), "DESIGN_CLEAR")

    def test_bounded_corrections_never_clear_blockers(self):
        self.rigor("normal")
        self.assertEqual(self.scope("focus"), "DESIGN_FOCUS")
        for i, expected in enumerate(("DESIGN_FINDINGS", "DESIGN_ESCALATE", "DESIGN_STOPPED")):
            self.note.write_text("revision %d" % i)
            extra = ()
            if i == 2:
                self.assertEqual(self.spawn()[0], "DESIGN_ESCALATE")
                extra = ("--resolution", "serialize the two writers")
            self.assertEqual(self.submit(self.spawn(*extra)[1]["key"], [blocking("race")]), "SUBMITTED")
            self.assertEqual(self.check(), expected)
            self.assertEqual(self.claim(), "DESIGN_NOT_REVIEWED")
            self.assertEqual(self.scope(), "REFUSED")
        self.assertEqual(self.spawn("--resolution", "again")[0], "DESIGN_STOPPED")

    def decision(self, approval="approve the correction and one check"):
        return self.action("design-decision", "--note", str(self.note), "--approval", approval,
                           "--resolution", "serialize the two writers")[0]

    def stopped(self):
        self.assertEqual(self.decision(), "REFUSED")
        self.test_bounded_corrections_never_clear_blockers()
        self.assertEqual(self.decision(), "REFUSED")
        old = self.note
        self.note = self.tmp / "corrected.md"
        self.note.write_text("both writers take the same lock")
        self.assertEqual(self.decision(" "), "REFUSED")
        old.write_text("changed")
        self.assertEqual(self.decision(), "REFUSED")
        old.write_text("revision 2")
        self.assertEqual(self.decision(), "DESIGN_DECISION_RECORDED")
        self.assertEqual(self.decision(), "REFUSED")
        self.assertEqual(self.claim(), "DESIGN_NOT_REVIEWED")

    def test_owner_decision_permits_only_one_bound_independent_verification(self):
        self.stopped()
        original = self.note.read_text()
        self.note.write_text("unapproved replacement")
        self.assertEqual(self.spawn()[0], "DESIGN_STOPPED")
        self.note.write_text(original)
        key = self.spawn()[1]["key"]
        self.assertEqual(self.spawn()[0], "REFUSED")
        self.assertEqual(self.check(), "REFUSED")
        self.assertEqual(self.submit(key, []), "SUBMITTED")
        self.assertEqual(self.spawn()[0], "REFUSED")
        self.note.write_text("mutated")
        self.assertEqual(self.check(), "DESIGN_STOPPED")
        self.note.write_text(original)
        self.assertEqual(self.check(), "DESIGN_CLEAR")
        self.assertEqual(self.claim(), "CLAIMED")
        state = self.manifest()["unit_state"][UNIT]
        self.assertEqual([len(x["blocking"]) for x in state["design_checks"]], [1, 1, 1, 0])
        self.assertEqual(state["design_decision"]["digest"], state["design_checks"][3]["digest"])
        self.assertEqual(self.spawn()[0], "DESIGN_STOPPED")

    def test_owner_decision_does_not_override_remaining_blockers(self):
        self.stopped()
        self.assertEqual(self.submit(self.spawn()[1]["key"], [blocking("unresolved")]), "SUBMITTED")
        self.assertEqual(self.check(), "DESIGN_STOPPED")
        self.assertEqual(self.claim(), "DESIGN_NOT_REVIEWED")
        self.assertEqual(self.decision(), "REFUSED")
        self.assertEqual(self.spawn()[0], "DESIGN_STOPPED")
