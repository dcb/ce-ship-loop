"""Tests for plan-guard's rigor and quality rounds.

These drive the commands the way ship-unit does: lock, packet, rigor,
quality, findings, verdict. Every leg carries raw tool data; plan-guard
assigns the severities itself (high for a surviving mutant, a low kill rate
or a CRAP breach; low for duplication, undecided removals and N/A scores).

Run: python3 -m unittest discover -s ~/.claude/skills/ship-loop/tests -v
"""
import json
import unittest

from test_plan_guard_review import RUN, UNIT, Harness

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


class QualityHarness(Harness):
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

    def test_declared_equivalent_clears_the_survivor(self):
        self.rigor("critical")
        word, body, _, _ = self.quality(
            [mutation(killed=5, survived=[(4, "> -> >=")])],
            equivalents=[{"site": "pkg/foo.go:4 > -> >=", "reason": "the boundary value is unreachable"}],
        )
        self.assertEqual(word, "QUALITY_CLEAR", body)

    def test_normal_rigor_gates_on_the_kill_rate(self):
        self.rigor("normal")
        word, body, _, _ = self.quality([mutation(killed=19, survived=[(4, "> -> >=")])])
        self.assertEqual(word, "QUALITY_CLEAR", body)  # 95% >= 90%
        word, body, _, _ = self.quality([mutation(killed=3, survived=[(4, "a"), (5, "b")])])
        self.assertEqual(word, "QUALITY_FINDINGS", body)  # 60% < 90%
        self.assertIn("kill rate", body["blocking"][0]["title"])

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

    def test_crap_breach_is_high_and_na_is_low(self):
        word, body, _, _ = self.quality([crap(("Simple", 3, None), ("Fine", 4, 6.0))])
        self.assertEqual(word, "QUALITY_CLEAR", body)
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
        self.assertIn("no mutation quality round", err)

    def test_low_only_review_does_not_block_the_hard_gate(self):
        # The review loop records every finding's fingerprint; only blocking ones may gate.
        word = self.findings([{"title": "rename var", "severity": "low", "file": "pkg/foo.go"}])[0]
        self.assertEqual(word, "FINDINGS_NONBLOCKING")
        self.assertEqual(
            self.quality([mutation(killed=10), dry(), crap(("Fine", 2, 2.0))])[0], "QUALITY_CLEAR"
        )
        word, body, rc, err = self.verdict()
        self.assertEqual((word, rc), ("VERDICT_CLEAN", 0), err)

    def test_blocking_quality_round_blocks_the_verdict(self):
        self.findings([])
        self.quality([mutation(killed=1, survived=[(4, "a"), (5, "b")]), dry(), crap(("Fine", 2, 2.0))])
        word, _, rc, err = self.verdict()
        self.assertEqual((word, rc), ("REFUSED", 1))
        self.assertIn("mutation quality round still has blocking findings", err)


if __name__ == "__main__":
    unittest.main()
