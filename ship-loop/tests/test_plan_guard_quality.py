"""Tests for plan-guard's rigor and quality rounds on the single-checkout path.

The upstream selftest covers these commands only through the Pi Teams tier,
which does not run under Claude Code. These drive the same commands the way
ship-unit does here: lock, packet, rigor, quality, findings, verdict. Every
leg carries raw tool data; plan-guard assigns the severities itself
(high for a surviving mutant, a low kill rate or a CRAP breach; low for
duplication, undecided removals and N/A scores).

Run: python3 -m unittest discover -s ~/.claude/skills/ship-loop/tests -v
"""
import json
import subprocess
import sys
import unittest

from test_plan_guard_review import RUN, SCRIPT, UNIT, Harness
import importlib.util as _ilu
_spec = _ilu.spec_from_file_location("plan_guard_for_quality", SCRIPT)
PG = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(PG)

SHA = "0" * 40


def mutation(killed=0, survived=(), status="ran", uncovered=(), unreached=()):
    return {
        "kind": "mutation",
        "status": status,
        "reason": None,
        "findings": [],
        "data": {
            "killed": killed,
            "survived": [{"file": "pkg/foo.go", "line": ln, "description": d} for ln, d in survived],
            "uncovered": [{"file": "pkg/foo.go", "line": ln, "description": d} for ln, d in uncovered],
            "unreached": list(unreached),
            "overrun_seconds": 0,
        },
    }


def dry(*pairs):
    return {
        "kind": "dry",
        "status": "ran",
        "reason": None,
        "findings": [],
        "data": {
            "pairs": [
                {
                    "class": cls,
                    "score": score,
                    "a": {"file": "pkg/a.go", "start": 1, "end": 9},
                    "b": {"file": "pkg/b.go", "start": 1, "end": 9},
                }
                for cls, score in pairs
            ]
        },
    }


def crap(*functions):
    return {
        "kind": "crap",
        "status": "ran",
        "reason": None,
        "findings": [],
        "data": {
            "functions": [
                {"file": "pkg/foo.go", "name": name, "complexity": cc, "score": score}
                for name, cc, score in functions
            ]
        },
    }


def skipped(kind, reason="tool not installed"):
    return {"kind": kind, "status": "skipped", "reason": reason, "findings": []}


def acceptance(status="pass", exit_code=0, reason=None, tail="all budgets held"):
    return {
        "kind": "acceptance",
        "status": status,
        "reason": reason,
        "findings": [],
        "data": {"command": "./accept U1", "exit_code": exit_code, "seconds": 1.5, "output_tail": tail},
    }


class QualityHarness(Harness):
    base_conf = ""
    # `quality` records nothing before an equip-check (REQUIRE_EQUIP, on by
    # default); the harness passes one against a stand-in `quality-run.py commands`.
    equipped = True

    def setUp(self):
        super().setUp()
        self.fake_commands()
        if self.equipped:
            word, body, rc, err = self.equip()
            self.assertEqual((word, rc), ("EQUIP_OK", 0), err)

    def rigor(self, level, reason="the fixture says so"):
        args = ["rigor", "--run-id", RUN, "--unit", UNIT, "--level", level]
        if reason is not None:
            args += ["--reason", reason]
        return self.guard(*args)

    def quality(self, legs, equivalents=()):
        path = self.tmp / "quality.json"
        path.write_text(
            json.dumps({"sha": SHA, "equivalents": list(equivalents), "legs": legs}),
            encoding="utf-8",
        )
        return self.guard("quality", "--run-id", RUN, "--unit", UNIT, "--sha", SHA, "--file", str(path))


class RigorTests(QualityHarness):
    def test_quality_refuses_without_rigor(self):
        word, _, rc, err = self.quality([skipped("crap")])
        self.assertEqual((word, rc), ("NOT_FOUND", 1))
        self.assertIn("plan-guard.py rigor", err)

    def test_rigor_needs_a_reason_and_reports_what_it_replaces(self):
        self.assertEqual(self.rigor("critical", reason=None)[0], "REFUSED")
        self.assertEqual(self.rigor("critical", reason="   ")[0], "REFUSED")
        self.assertNotEqual(self.rigor("extreme")[2], 0)  # argparse rejects an unknown level
        self.assertEqual(self.rigor("normal", "first guess")[0], "RIGOR_RECORDED")
        word, body, _, _ = self.rigor("critical", "it guards authorization")
        self.assertEqual(word, "RIGOR_RECORDED")
        self.assertEqual(body["previous"], "normal")
        texts = [e.get("text") for e in self.log_entries()]
        self.assertIn("rigor of U1 is critical", texts)


class MutationTests(QualityHarness):
    def test_critical_survivor_is_one_blocking_high(self):
        self.rigor("critical")
        word, body, rc, _ = self.quality([mutation(killed=5, survived=[(4, "> -> >=")])])
        self.assertEqual((word, rc), ("QUALITY_FINDINGS", 0), body)
        self.assertEqual(len(body["blocking"]), 1)
        self.assertEqual(body["blocking"][0]["severity"], "high")
        self.assertIn("Surviving mutant", body["blocking"][0]["title"])

    def test_partial_run_with_every_reached_site_killed_is_a_low_recorded_finding(self):
        self.rigor("critical")
        word, body, _, _ = self.quality([mutation(killed=5, status="partial", unreached=["pkg/foo.go:9 + -> -", "pkg/foo.go:12 > -> >="])])
        self.assertEqual(word, "QUALITY_CLEAR", body)
        self.assertEqual(body["blocking"], [])
        low = [r for r in body["residual"] if "not measured in the time box" in r["title"]]
        self.assertEqual(len(low), 1, body["residual"])
        self.assertEqual(low[0]["severity"], "low")
        self.assertIn("2 sites not measured", low[0]["title"])
        self.assertEqual(body["rounds"][0]["summary"]["unreached"], ["pkg/foo.go:9 + -> -", "pkg/foo.go:12 > -> >="])

    def test_partial_run_with_a_reached_survivor_still_blocks(self):
        self.rigor("critical")
        word, body, _, _ = self.quality([mutation(killed=5, survived=[(4, "> -> >=")], status="partial", unreached=["pkg/foo.go:9 + -> -"])])
        self.assertEqual(word, "QUALITY_FINDINGS", body)
        self.assertTrue(any("Surviving mutant" in f["title"] for f in body["blocking"]), body["blocking"])

    def test_partial_run_with_nothing_listed_as_unreached_still_blocks(self):
        self.rigor("critical")
        word, body, _, _ = self.quality([mutation(killed=5, status="partial")])
        self.assertEqual(word, "QUALITY_FINDINGS", body)

    def test_declared_equivalent_clears_the_survivor(self):
        self.rigor("critical")
        word, body, _, _ = self.quality(
            [mutation(killed=5, survived=[(4, "> -> >=")])],
            equivalents=[{"site": "pkg/foo.go:4 > -> >=", "reason": "the boundary value is unreachable"}],
        )
        self.assertEqual(word, "QUALITY_CLEAR", body)

    def test_an_equivalent_cannot_excuse_a_name_two_survivors_share(self):
        self.rigor("critical")
        word, body, _, _ = self.quality(
            [mutation(killed=5, survived=[(4, "> -> >="), (4, "> -> >=")])],
            equivalents=[{"site": "pkg/foo.go:4 > -> >=", "reason": "the boundary value is unreachable"}],
        )
        self.assertEqual(word, "QUALITY_FINDINGS", body)
        titles = [f["title"] for f in body["blocking"]]
        self.assertTrue(any("2 surviving mutants share" in t for t in titles), titles)
        self.assertEqual(sum("Surviving mutant" in t for t in titles), 2, titles)

    def test_normal_rigor_reports_the_kill_rate_without_blocking(self):
        self.rigor("normal")
        word, body, _, _ = self.quality([mutation(killed=19, survived=[(4, "> -> >=")])])
        self.assertEqual(word, "QUALITY_CLEAR", body)  # 95% >= 90%
        word, body, _, _ = self.quality([mutation(killed=3, survived=[(4, "a"), (5, "b")])])
        # 60% < 90%: reported as low, it blocks only critical code
        self.assertEqual(word, "QUALITY_CLEAR", body)
        self.assertEqual(body["blocking"], [])
        self.assertEqual([(r["severity"], "kill rate" in r["title"]) for r in body["residual"]], [("low", True)])

    def test_trivial_rigor_skips_mutation(self):
        self.rigor("trivial")
        word, body, _, _ = self.quality([mutation(killed=0, survived=[(4, "a")])])
        self.assertEqual(word, "QUALITY_SKIPPED", body)

    def test_repeat_then_cap(self):
        self.conf("MAX_QUALITY_ROUNDS=2\n")
        self.rigor("critical")
        legs = [mutation(killed=5, survived=[(4, "> -> >=")])]
        self.assertEqual(self.quality(legs)[0], "QUALITY_FINDINGS")
        word, body, rc, _ = self.quality(legs)
        self.assertEqual((word, rc), ("REPEATING", 1), body)
        word, body, rc, _ = self.quality([mutation(killed=5, survived=[(9, "+ -> -")])])
        self.assertEqual((word, rc), ("ESCALATE", 1), body)


class AdvisoryLegTests(QualityHarness):
    def setUp(self):
        super().setUp()
        self.rigor("normal")

    def test_dry_pairs_never_block(self):
        word, body, _, _ = self.quality([dry(("test-test", 0.95), ("production", 0.9), ("production", 0.5))])
        self.assertEqual(word, "QUALITY_CLEAR", body)
        self.assertEqual(body["blocking"], [])

    def test_a_dry_leg_carrying_a_blocking_finding_is_refused(self):
        leg = dry()
        leg["findings"] = [{"severity": "high", "title": "smuggled", "file": None}]
        word, body, rc, _ = self.quality([leg])
        self.assertEqual((word, rc), ("REFUSED", 1))
        self.assertIn("never gates", " ".join(body["errors"]))

    def test_old_p_scale_is_refused(self):
        leg = skipped("crap")
        leg["findings"] = [{"severity": "P1", "title": "old scale", "file": None}]
        self.assertEqual(self.quality([leg])[0], "REFUSED")

    def test_crap_breach_is_low_under_normal_high_under_critical_and_na_is_low(self):
        word, body, _, _ = self.quality([crap(("Simple", 3, None), ("Fine", 4, 6.0))])
        self.assertEqual(word, "QUALITY_CLEAR", body)
        word, body, _, _ = self.quality([crap(("Tangled", 12, 156.0))])
        self.assertEqual(word, "QUALITY_CLEAR", body)  # normal rigor: reported, not blocking
        self.assertEqual([(r["severity"], r["kind"]) for r in body["residual"]], [("low", "crap")])
        self.rigor("critical")
        word, body, _, _ = self.quality([crap(("Tangled", 12, 156.0))])
        self.assertEqual(word, "QUALITY_FINDINGS", body)
        self.assertEqual(body["blocking"][0]["severity"], "high")
        self.assertIn("tests alone cannot bring it down", body["blocking"][0]["title"])

    def test_all_skipped_is_not_clean(self):
        word, body, rc, _ = self.quality([skipped("mutation"), skipped("dry"), skipped("crap")])
        self.assertEqual((word, rc), ("QUALITY_SKIPPED", 0), body)


class HardGateTests(QualityHarness):
    def setUp(self):
        super().setUp()
        self.conf("QUALITY_HARD_GATE=on\n")
        self.rigor("normal")

    def test_verdict_refused_until_every_leg_has_a_round(self):
        self.assertEqual(self.findings([])[0], "FINDINGS_CLEAR")
        word, _, rc, err = self.verdict()
        self.assertEqual((word, rc), ("REFUSED", 1))
        self.assertIn("no dry quality round", err)
        self.assertNotIn("no mutation quality round", err)  # mutation is deferred: it holds the checkpoint, not the commit

    def test_low_only_review_does_not_block_the_hard_gate(self):
        # The review loop records every finding's fingerprint; only blocking ones may gate.
        word = self.findings([{"title": "rename var", "severity": "low", "file": "pkg/foo.go"}])[0]
        self.assertEqual(word, "FINDINGS_NONBLOCKING")
        self.assertEqual(
            self.quality([mutation(killed=10), dry(), crap(("Fine", 2, 2.0)), acceptance()])[0], "QUALITY_CLEAR"
        )
        word, body, rc, err = self.verdict()
        self.assertEqual((word, rc), ("VERDICT_CLEAN", 0), err)

    def test_a_blocking_mutation_round_does_not_hold_the_verdict_but_is_owed(self):
        self.findings([])
        self.rigor("critical")
        self.quality([mutation(killed=1, survived=[(4, "a"), (5, "b")]), dry(), crap(("Fine", 2, 2.0)), acceptance()])
        word, _, rc, err = self.verdict()
        self.assertEqual((word, rc), ("VERDICT_CLEAN", 0), err)
        man = json.loads(self.manifest_file().read_text())
        self.assertEqual(man["unit_state"][UNIT]["deferred_quality"], ["mutation"])
        self.assertEqual(len(PG.deferred_owed(man, [UNIT])), 1)
        self.quality([mutation(killed=3), dry(), crap(("Fine", 2, 2.0)), acceptance()])  # the kills land after the commit
        man = json.loads(self.manifest_file().read_text())
        self.assertEqual(PG.deferred_owed(man, [UNIT]), [])

    def test_blocking_quality_round_blocks_the_verdict(self):
        self.conf("QUALITY_HARD_GATE=on\nQUALITY_DEFERRED_LEGS=\n")  # nothing deferred: the old gate
        self.findings([])
        self.rigor("critical")
        self.quality([mutation(killed=1, survived=[(4, "a"), (5, "b")]), dry(), crap(("Fine", 2, 2.0)), acceptance()])
        word, _, rc, err = self.verdict()
        self.assertEqual((word, rc), ("REFUSED", 1))
        self.assertIn("mutation quality round still has blocking findings", err)


class EquipCheckTests(QualityHarness):
    equipped = False

    def test_ok_records_the_legs_and_prints_each_real_command(self):
        word, body, rc, err = self.equip()
        self.assertEqual((word, rc), ("EQUIP_OK", 0), err)
        self.assertEqual([leg["command"] for leg in body["legs"]], ["runner related pkg/foo.go", "runner cover pkg/foo.go"])
        record = self.manifest()["equip"]
        self.assertEqual(record["settings_digest"], "a" * 64)
        self.assertEqual(record["samples"], ["pkg/foo.go"])
        args = (self.tmp / "commands.args").read_text(encoding="utf-8")
        self.assertIn("commands --repo %s --plan %s --sample pkg/foo.go" % (self.repo, self.repo / "docs/plan.md"), args)
        out = subprocess.run(
            [sys.executable, str(SCRIPT), "equip-check", "--run-id", RUN, "--sample", "pkg/foo.go"],
            env=self.env, cwd=str(self.repo), capture_output=True, text=True,
        ).stdout.splitlines()
        self.assertIn("mutation: runner related pkg/foo.go", out[2])
        self.assertEqual(self.manifest()["equip_outcome"]["word"], "EQUIP_OK")

    def test_whole_suite_leg_is_refused_with_its_fix(self):
        self.fake_commands(mutation="whole-suite")
        word, body, rc, err = self.equip()
        self.assertEqual((word, rc), ("EQUIP_REFUSED", 1), err)
        self.assertIn("the mutation leg runs runner related pkg/foo.go", err)
        self.assertIn("MUTATION_TEST_COMMAND", err)
        self.assertNotIn("equip", self.manifest())

    def test_unknown_selection_is_refused_and_names_the_coverage_key(self):
        self.fake_commands(coverage="unknown")
        word, _, rc, err = self.equip()
        self.assertEqual((word, rc), ("EQUIP_REFUSED", 1))
        self.assertIn("COVERAGE_COMMAND", err)

    def test_whole_suite_reason_accepts_the_leg_and_logs_it(self):
        self.fake_commands(mutation="whole-suite")
        self.conf("WHOLE_SUITE_REASON=the runner has no per-file selection\n")
        word, body, rc, err = self.equip()
        self.assertEqual((word, rc), ("EQUIP_OK", 0), err)
        self.assertEqual(body["whole_suite_accepted"], ["mutation"])
        decisions = [e for e in self.log_entries() if e.get("kind") == "decision"]
        self.assertTrue(any("whole-suite mutation leg accepted" in e["text"]
                            and "the runner has no per-file selection" in e["because"] for e in decisions), decisions)

    def test_a_failing_commands_tool_is_refused(self):
        self.fake_commands(rc=2)
        word, _, rc, err = self.equip()
        self.assertEqual((word, rc), ("EQUIP_REFUSED", 1))
        self.assertIn("exited 2", err)

    def test_a_sample_outside_the_repo_is_refused(self):
        word, _, rc, _ = self.guard("equip-check", "--run-id", RUN, "--sample", "pkg/nope.go")
        self.assertEqual((word, rc), ("REFUSED", 1))


class EquipGateTests(QualityHarness):
    equipped = False

    def test_quality_is_refused_without_an_equip_check(self):
        self.rigor("normal")
        word, body, rc, err = self.quality([skipped("crap")])
        self.assertEqual((word, rc), ("EQUIP_REQUIRED", 1))
        self.assertIn("plan-guard.py equip-check --run-id %s --sample pkg/foo.go" % RUN, err)
        self.assertEqual(self.manifest()["unit_state"][UNIT].get("quality_rounds") or [], [])
        self.assertEqual(self.equip()[0], "EQUIP_OK")
        self.assertEqual(self.quality([skipped("crap")])[0], "QUALITY_SKIPPED")

    def test_changed_settings_need_a_new_equip_check(self):
        self.rigor("normal")
        self.equip()
        self.fake_commands(digest="b" * 64)
        word, body, rc, err = self.quality([skipped("crap")])
        self.assertEqual((word, rc), ("EQUIP_REQUIRED", 1))
        self.assertIn("changed since", err)
        self.assertEqual(body["current_digest"], "b" * 64)
        self.assertEqual(self.equip()[0], "EQUIP_OK")
        self.assertEqual(self.quality([skipped("crap")])[0], "QUALITY_SKIPPED")

    def test_a_mutation_leg_skipped_for_missing_tooling_blocks(self):
        # Units measured before an adapter existed recorded "unsupported language"
        # and were accepted as skipped: unmutated code would have committed.
        self.rigor("critical")
        self.equip()
        gap = skipped("mutation", "unsupported language: .php; a mutation adapter for it can be added")
        word, body, rc, err = self.quality([gap, skipped("crap")])
        self.assertEqual(word, "QUALITY_FINDINGS", (body, err))
        self.assertIn("mutation did not run", json.dumps(body))
        self.conf("MUTATION_GAP_REASON=this project's PHP cannot be mutated yet\n")
        self.assertEqual(self.quality([gap, skipped("crap")])[0], "QUALITY_SKIPPED")

    def test_a_trivial_unit_may_skip_mutation_for_missing_tooling(self):
        self.rigor("trivial")
        self.equip()
        gap = skipped("mutation", "mutator is not installed at /x; run the tools sync")
        self.assertEqual(self.quality([gap, skipped("crap")])[0], "QUALITY_SKIPPED")

    def test_the_units_own_files_are_judged_too(self):
        # Same settings digest as at the equip-check, but for this unit's files the
        # legs would run the whole suite (another language, another package).
        self.rigor("normal")
        self.equip()
        self.fake_commands(mutation="whole-suite")
        word, body, rc, err = self.quality([skipped("crap")])
        self.assertEqual((word, rc), ("EQUIP_REQUIRED", 1))
        self.assertIn("own files", err)
        self.assertIn("WHOLE_SUITE_REASON", err)
        self.assertEqual(self.manifest()["unit_state"][UNIT].get("quality_rounds") or [], [])
        self.fake_commands()
        self.assertEqual(self.quality([skipped("crap")])[0], "QUALITY_SKIPPED")

    def test_gate_off_records_and_status_and_audit_say_so(self):
        self.conf("REQUIRE_EQUIP=0\n")
        self.rigor("normal")
        self.assertEqual(self.quality([skipped("crap")])[0], "QUALITY_SKIPPED")
        self.assertEqual(self.guard("status", "--run-id", RUN)[1]["equip"]["gate"], "off")
        self.assertEqual(self.guard("status", "--run-id", RUN, "--order")[1]["equip"]["gate"], "off")
        audit = self.guard("audit", "--run-id", RUN)[1]
        self.assertTrue(any("equip gate is off" in a for a in audit["advisory"]), audit["advisory"])

    def test_gate_on_by_default_in_status(self):
        self.assertEqual(self.guard("status", "--run-id", RUN)[1]["equip"]["gate"], "on")

    def test_equip_required_waits_on_the_driver(self):
        self.rigor("normal")
        self.at("2030-01-31T12:00:00Z")
        self.assertEqual(self.quality([skipped("crap")])[0], "EQUIP_REQUIRED")
        self.at("2030-01-31T12:11:00Z")
        self.assertEqual([(a["unit"], a["word"]) for a in self.alerts()], [(UNIT, "EQUIP_REQUIRED")])

    def test_a_refused_equip_check_waits_on_the_driver(self):
        self.fake_commands(mutation="whole-suite")
        self.at("2030-01-31T12:00:00Z")
        self.assertEqual(self.equip()[0], "EQUIP_REFUSED")
        self.at("2030-01-31T12:11:00Z")
        self.assertEqual([(a["unit"], a["command"], a["word"]) for a in self.alerts()],
                         [(None, "equip-check", "EQUIP_REFUSED")])
        self.fake_commands()
        self.assertEqual(self.equip()[0], "EQUIP_OK")
        self.assertEqual(self.alerts(), [])


if __name__ == "__main__":
    unittest.main()
