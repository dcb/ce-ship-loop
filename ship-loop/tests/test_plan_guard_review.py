"""Tests for plan-guard's severity gate, round cap, loop signals and auto-allowed files.

Every test builds a throwaway git repo and a throwaway runs root, then drives
plan-guard.py as a subprocess and asserts on the printed word and exit code,
which is the contract the skills depend on. Git is isolated from the real
user's configuration and identity: the global and system configs are disabled
and the identity comes from environment variables that name nobody.

Run: python3 -m unittest discover -s ~/.claude/skills/ship-loop/tests -v
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "plan-guard.py"

PLAN_CHECK = """## Request

One unit that makes foo do the thing.

## Size

One unit, one file.

## Design risks

None beyond foo itself.

## Cuts proposed

None.
"""

READ_NOTE = (
    "Read the whole diff of the unit: every statement of foo.go, the data each one reads, the states it "
    "handles, and what I would refuse to merge; nothing is left unchecked."
)

PLAN = """---
artifact_readiness: implementation-ready
execution: code
---

# Feature - one-unit implementation plan

## Goal Capsule

Make foo do the thing.

## Implementation Units

### U1. Foo

**Goal:** foo does the thing
**Dependencies:** none
**Files:** `pkg/foo.go`
**Approach:**
1. change foo
**Test scenarios:** foo does the thing

## Verification Contract

`go test ./...`

## Definition of Done

foo does the thing.

## Scope Boundaries

Non-goals: everything else.

### Deferred to Follow-Up Work

nothing.
"""

RUN = "r1"
UNIT = "U1"


class Harness(unittest.TestCase):
    # The review tests are about the review gate; the quality gate (on by default)
    # is off unless a test turns it on. QualityHarness leaves the default alone.
    base_conf = "QUALITY_HARD_GATE=off\n"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="plan-guard-test-")).resolve()
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.repo = self.tmp / "repo"
        self.runs = self.tmp / "runs"
        self.repo.mkdir()
        self.env = dict(os.environ)
        self.env.update(
            {
                "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_AUTHOR_NAME": "Test",
                "GIT_AUTHOR_EMAIL": "test@example.invalid",
                "GIT_COMMITTER_NAME": "Test",
                "GIT_COMMITTER_EMAIL": "test@example.invalid",
                "SHIP_LOOP_RUNS_ROOT": str(self.runs),
                # status --order reads a CPU pool: our own, never a live build's.
                "CPU_POOL_DIR": str(self.tmp / "cpu-pool"),
                # the CI and design gates have their own module (test_plan_guard_gates)
                "PLAN_GUARD_GATES": "none",
            }
        )
        for name in ("GIT_DIR", "PLAN_GUARD_NOW", "PLAN_GUARD_CPU_CMD", "PLAN_GUARD_QUALITY_CMD", "CPU_AFFINITY"):
            self.env.pop(name, None)
        self.keys = {}
        self.git("init", "-q")
        self.write("pkg/foo.go", "package pkg\n")
        self.write("pkg/existing_test.go", "package pkg\n")
        self.write("docs/plan.md", PLAN)
        if self.base_conf:
            self.write(".plan-guard.conf", self.base_conf)
        self.commit("base")
        self.before_lock()
        proc = self.guard(
            "lock", "--run-id", RUN, "--plan", "docs/plan.md", "--repo", str(self.repo), *self.plan_check_args()
        )
        self.assertEqual(proc[0], "LOCKED", proc)
        proc = self.guard("packet", "--run-id", RUN, "--unit", UNIT)
        self.assertEqual(proc[0], "PREPARED", proc)

    # ------------------------------------------------------------ plumbing

    def before_lock(self):
        """For a subclass whose run is locked differently (its gates, its clock)."""

    def plan_check_args(self):
        """A plan check the user approved, outside the repo, as `lock` wants it."""
        path = self.tmp / "plan-check.md"
        path.write_text(PLAN_CHECK, encoding="utf-8")
        return ["--plan-check", str(path), "--approval", "yes, build it"]

    def git(self, *args):
        proc = subprocess.run(
            ["git", "-C", str(self.repo)] + list(args),
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def write(self, rel, text):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def conf(self, text):
        self.write(".plan-guard.conf", text)

    def guard(self, *args):
        """(word, json-or-None, returncode, stderr) of one plan-guard invocation."""
        proc = subprocess.run(
            [sys.executable, str(SCRIPT)] + list(args),
            env=self.env,
            cwd=str(self.repo),
            capture_output=True,
            text=True,
        )
        lines = proc.stdout.splitlines()
        word = lines[0] if lines else ""
        body = None
        if len(lines) > 1:
            try:
                body = json.loads(lines[1])
            except ValueError:
                body = None
        if word == "SPAWNED" and body and body.get("key"):
            unit = args[args.index("--unit") + 1]
            index = body["reviews"] + body["verifies"] + body["repairs"] + body["takeovers"] - 1
            self.keys[(unit, index)] = body["key"]
        return word, body, proc.returncode, proc.stderr

    def submit(self, kind, path, unit=UNIT, key=None, index=None):
        """Submit a file as the reviewer of a spawn; the key of the latest keyed spawn by default."""
        if key is None:
            index = max(i for (u, i) in self.keys if u == unit) if index is None else index
            key = self.keys[(unit, index)]
        return self.guard("submit", "--run-id", RUN, "--unit", unit, "--key", key, "--kind", kind, "--file", str(path))

    def submit_pending(self, path, unit=UNIT):
        """Every review or verify spawn of the open round that has not submitted its findings does so."""
        state = self.manifest()["unit_state"].get(unit) or {}
        rounds = state.get("review_rounds") or []
        mark = rounds[-1].get("spawn_mark", 0) if rounds else 0
        for index, spawn in enumerate(state.get("spawns") or []):
            if index >= mark and spawn.get("key_sha") and not spawn.get("used_findings") and (unit, index) in self.keys:
                self.assertEqual(self.submit("findings", path, unit, index=index)[0], "SUBMITTED")

    def read(self, unit=UNIT, note=READ_NOTE):
        return self.guard("read", "--run-id", RUN, "--unit", unit, "--note", note)

    def findings(self, items, unit=UNIT):
        path = self.tmp / "findings.json"
        path.write_text(json.dumps({"unit": unit, "findings": items}), encoding="utf-8")
        self.submit_pending(path, unit)
        return self.guard("findings", "--run-id", RUN, "--unit", unit, "--file", str(path))

    def verdict_file(self, kind="conforms", extra=(), missing=()):
        path = self.tmp / "verdict.json"
        path.write_text(
            json.dumps(
                {
                    "unit": UNIT,
                    "plan_digest": self.manifest()["plan_digest"],
                    "verdict": kind,
                    "extra_work": list(extra),
                    "missing_work": list(missing),
                }
            ),
            encoding="utf-8",
        )
        return path

    def verdict(self, kind="conforms", extra=(), missing=(), read=True):
        """What the controller wants before a verdict: a reviewer spawned and its verdict
        submitted, and the driver's read of the diff. A halted loop spawns no review, and
        its verdict is refused before either is looked at."""
        path = self.verdict_file(kind, extra, missing)
        if self.guard("spawn", "--run-id", RUN, "--unit", UNIT, "--role", "review")[0] == "SPAWNED":
            self.assertEqual(self.submit("verdict", path)[0], "SUBMITTED")
        if read:
            self.read()
        return self.guard("verdict", "--run-id", RUN, "--unit", UNIT, "--file", str(path))

    def result(self, requested):
        path = self.tmp / "result.json"
        path.write_text(
            json.dumps(
                {
                    "terminal_status": "scope_expansion",
                    "summary": "needs more paths",
                    "changed_files": [],
                    "evidence": [],
                    "scope_expansion": {"requested_paths": requested, "reason": "tests"},
                }
            ),
            encoding="utf-8",
        )
        out = self.guard("result", "--run-id", RUN, "--unit", UNIT, "--file", str(path))
        if out[0] == "BLOCKED":
            self.skipTest("Compound Engineering result schema is not installed here")
        return out

    def fake_commands(self, mutation="related", coverage="related", digest="a" * 64, rc=0):
        """Stand in for `quality-run.py commands` (PLAN_GUARD_QUALITY_CMD): print
        COMMANDS and the given legs; every call's arguments land in commands.args."""
        out = self.tmp / "commands.out"
        legs = [
            {"leg": "mutation", "template": "runner related {file}", "command": "runner related pkg/foo.go",
             "source": "conf", "selection": mutation, "why": "the fixture says so"},
            {"leg": "coverage", "template": "runner cover {files}", "command": "runner cover pkg/foo.go",
             "source": "conf", "selection": coverage, "why": "the fixture says so"},
        ]
        out.write_text("COMMANDS\n" + json.dumps({"legs": legs, "settings_digest": digest}) + "\n", encoding="utf-8")
        script = self.tmp / "fake-quality-run"
        script.write_text(
            '#!/bin/sh\nprintf "%%s\\n" "$*" >>"%s"\ncat "%s"\nexit %d\n' % (self.tmp / "commands.args", out, rc),
            encoding="utf-8",
        )
        script.chmod(0o755)
        self.env["PLAN_GUARD_QUALITY_CMD"] = str(script)

    def equip(self, *extra):
        return self.guard("equip-check", "--run-id", RUN, "--sample", "pkg/foo.go", *extra)

    def at(self, moment):
        """Fix the controller's clock (PLAN_GUARD_NOW) for the calls that follow."""
        self.env["PLAN_GUARD_NOW"] = moment

    def alerts(self, kind="waiting_on_driver"):
        out = self.guard("status", "--run-id", RUN, "--order")
        self.assertEqual(out[0], "STATUS", out)
        return [a for a in out[1]["alerts"] if a.get("kind") == kind]

    def manifest_file(self):
        return self.runs / RUN / "manifest.json"

    def manifest(self):
        return json.loads(self.manifest_file().read_text(encoding="utf-8"))

    def edit_manifest(self, fn):
        man = self.manifest()
        fn(man)
        self.manifest_file().write_text(json.dumps(man), encoding="utf-8")

    def log_entries(self):
        path = self.runs / RUN / "log.jsonl"
        if not path.exists():
            return []
        return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln]


def blocking(title, **kw):
    item = {"title": title, "severity": "high"}
    item.update(kw)
    return item


def low(title, **kw):
    item = {"title": title, "severity": "low"}
    item.update(kw)
    return item


class SeverityGate(Harness):
    def test_clean_round(self):
        word, body, rc, _ = self.findings([])
        self.assertEqual((word, rc), ("FINDINGS_CLEAR", 0))
        self.assertEqual(body["round"], 1)

    def test_low_only_is_nonblocking(self):
        word, body, rc, _ = self.findings([low("a nit"), low("another nit", file="pkg/foo.go")])
        self.assertEqual((word, rc), ("FINDINGS_NONBLOCKING", 0))
        self.assertEqual(sorted(body["nonblocking"]), ["a nit", "another nit"])
        self.assertIn("no re-review is required", body["next"])
        rnd = self.manifest()["unit_state"][UNIT]["review_rounds"][0]
        self.assertEqual(rnd["blocking"], [])
        self.assertEqual(len(rnd["nonblocking"]), 2)
        self.assertEqual(rnd["fix_origin_blocking"], 0)
        self.assertEqual(rnd["nonblocking"][0]["severity"], "low")

    def test_medium_unreachable_is_nonblocking(self):
        word, _, rc, _ = self.findings([{"title": "odd input", "severity": "medium", "reachable": False}])
        self.assertEqual((word, rc), ("FINDINGS_NONBLOCKING", 0))

    def test_medium_reachable_by_default_blocks(self):
        word, body, rc, _ = self.findings([{"title": "real bug", "severity": "medium"}])
        self.assertEqual((word, rc), ("FINDINGS_RECORDED", 0))
        self.assertEqual((body["count"], body["blocking_count"]), (1, 1))
        self.assertNotIn("hint", body)

    def test_missing_severity_blocks_with_hint(self):
        word, body, rc, _ = self.findings([{"title": "reviewer forgot severity"}])
        self.assertEqual((word, rc), ("FINDINGS_RECORDED", 0))
        self.assertEqual(body["blocking_count"], 1)
        self.assertIn("no severity", body["hint"])

    def test_invalid_fields_are_refused(self):
        for item in (
            {"title": "x", "severity": "urgent"},
            {"title": "x", "severity": "low", "reachable": "no"},
            {"title": "x", "severity": "low", "origin": "me"},
        ):
            word, body, rc, _ = self.findings([item])
            self.assertEqual((word, rc), ("REFUSED", 1), item)
            self.assertTrue(body["errors"])

    def test_mixed_round_records_both_sets(self):
        word, body, _, _ = self.findings([blocking("real"), low("nit")])
        self.assertEqual(word, "FINDINGS_RECORDED")
        self.assertEqual((body["count"], body["blocking_count"]), (2, 1))
        rnd = self.manifest()["unit_state"][UNIT]["review_rounds"][0]
        self.assertEqual(len(rnd["blocking"]), 1)
        self.assertEqual([n["title"] for n in rnd["nonblocking"]], ["nit"])


class Verdict(Harness):
    def test_refused_with_no_rounds(self):
        word, _, rc, err = self.verdict()
        self.assertEqual((word, rc), ("REFUSED", 1))
        self.assertIn("no review round recorded for U1", err)
        self.assertIn("plan-guard.py findings", err)

    def test_refused_when_last_round_blocking(self):
        self.findings([blocking("open defect")])
        word, body, rc, err = self.verdict()
        self.assertEqual((word, rc), ("REFUSED", 1))
        self.assertIn("record a new review round before the verdict", err)
        self.assertEqual(len(body["blocking"]), 1)

    def test_minted_after_clean_round(self):
        self.findings([blocking("open defect")])
        self.findings([])
        word, body, rc, _ = self.verdict()
        self.assertEqual((word, rc), ("VERDICT_CLEAN", 0))
        self.assertNotIn("nonblocking_at_verdict", body)

    def test_minted_after_nonblocking_round_with_note(self):
        self.findings([low("minor one"), low("minor two")])
        word, body, rc, _ = self.verdict()
        self.assertEqual((word, rc), ("VERDICT_CLEAN", 0))
        self.assertEqual(sorted(body["nonblocking_at_verdict"]), ["minor one", "minor two"])
        notes = [e for e in self.log_entries() if e["kind"] == "note" and "at verdict" in e["text"]]
        self.assertEqual(len(notes), 1)
        self.assertIn("minor one", notes[0]["text"])
        self.assertEqual(notes[0]["because"], "severity gate")

    def test_drift_verdict_does_not_need_rounds(self):
        word, _, rc, _ = self.verdict("drift", extra=["added x"])
        self.assertEqual((word, rc), ("VERDICT_DRIFT", 1))


class RoundCap(Harness):
    def spawn(self, role, *extra):
        return self.guard("spawn", "--run-id", RUN, "--unit", UNIT, "--role", role, *extra)

    def test_cap_at_round_three_escalates_and_blocks_review_and_repair(self):
        for title in ("a", "b"):
            self.assertEqual(self.findings([blocking(title)])[0], "FINDINGS_RECORDED")
        word, body, rc, err = self.findings([blocking("c")])
        self.assertEqual((word, rc), ("LOOP_STOP", 1))
        self.assertEqual((body["route"], body["signals"], body["round_cap"]), ("escalate", ["cap"], 3))
        self.assertEqual(body["blocking"], ["c"])
        self.assertIn("takeover", err)
        self.assertEqual(self.manifest()["unit_state"][UNIT]["loop_state"], "escalation-required")
        # No review and no repair until a takeover is registered.
        for role in ("review", "repair"):
            word, _, rc, err = self.spawn(role)
            self.assertEqual((word, rc), ("LOOP_STOPPED", 1), role)
            self.assertIn("--role takeover", err)
        # Still blocked: the same route, not a skip ahead.
        word, body, _, _ = self.findings([blocking("d")])
        self.assertEqual((word, body["route"]), ("LOOP_STOP", "escalate"))
        self.assertIn("ship-models.py resolve --harness claude --role exceptional --step 1", self.findings([blocking("e")])[3])
        self.assertEqual(self.spawn("verify")[0], "REFUSED")  # nothing to verify yet
        self.assertEqual(self.spawn("takeover")[0], "REFUSED")  # no resolved step
        word, body, _, _ = self.spawn("takeover", "--step", "1")
        self.assertEqual((word, body["takeovers"]), ("SPAWNED", 1))
        # Plain Claude Code has one provider: the fallback is logged for the accounting.
        self.assertTrue([e for e in self.log_entries() if "same-provider" in e["text"]])
        self.assertEqual(self.spawn("review")[0], "LOOP_STOPPED")  # still halted until verified
        self.assertEqual(self.spawn("verify")[0], "SPAWNED")
        word, body, _, _ = self.findings([blocking("f")])
        self.assertEqual((word, body["route"]), ("LOOP_STOP", "stop"))

    def test_clean_verify_after_takeover_reopens_the_loop(self):
        for title in ("a", "b", "c"):
            self.findings([blocking(title)])
        self.spawn("takeover", "--step", "1")
        self.spawn("verify")
        self.assertEqual(self.findings([])[0], "FINDINGS_CLEAR")
        self.assertEqual(self.manifest()["unit_state"][UNIT]["loop_state"], "open")
        self.assertEqual(self.spawn("review")[0], "SPAWNED")

    def test_state_table_is_optional_input_and_does_not_reopen(self):
        table = self.tmp / "table.md"
        table.write_text("| input | state | must happen |\n", encoding="utf-8")
        args = ("design-review", "--run-id", RUN, "--unit", UNIT, "--file", str(table), "--reason", "x")
        self.assertEqual(self.guard(*args)[0], "REFUSED")  # nothing has stopped yet
        for title in ("a", "b", "c"):
            self.findings([blocking(title)])
        self.assertEqual(self.guard(*args)[0], "DESIGN_REVIEW_RECORDED")
        self.assertEqual(self.manifest()["unit_state"][UNIT]["loop_state"], "escalation-required")
        self.assertEqual(self.spawn("review")[0], "LOOP_STOPPED")

    def test_a_re_recorded_round_is_struck_and_the_loop_opens_again(self):
        self.conf("MAX_REVIEW_ROUNDS=2\n")
        strike = ("strike-round", "--run-id", RUN, "--unit", UNIT, "--reason", "the same review recorded again after a key fix")
        self.assertEqual(self.guard(*strike)[0], "REFUSED")  # one round: nothing to strike
        self.assertEqual(self.spawn("review")[0], "SPAWNED")
        self.assertEqual(self.findings([blocking("a"), blocking("b")])[0], "FINDINGS_RECORDED")
        word, body, _, _ = self.findings([blocking("a"), blocking("b"), blocking("c")])  # no agent between: a re-record
        self.assertEqual((word, body["route"]), ("LOOP_STOP", "escalate"))
        self.assertIn("strike-round", body["rerecord_hint"])
        self.assertEqual(self.guard("strike-round", "--run-id", RUN, "--unit", UNIT, "--reason", "short")[0], "REFUSED")
        word, body, rc, _ = self.guard(*strike)
        self.assertEqual((word, rc, body["round"], body["loop_state"]), ("STRUCK", 0, 2, "open"))
        state = self.manifest()["unit_state"][UNIT]
        self.assertEqual([r["round"] for r in state["review_rounds"]], [1])
        self.assertEqual([r["round"] for r in state["struck_rounds"]], [2])
        self.assertTrue([e for e in self.log_entries() if e["kind"] == "decision" and "struck" in e["text"]])
        # The loop runs on: a repair, then a registered review is round 2 and meets the cap as usual.
        self.assertEqual(self.spawn("repair")[0], "SPAWNED")
        self.assertEqual(self.spawn("review")[0], "SPAWNED")
        word, body, _, _ = self.findings([blocking("d")])
        self.assertEqual((word, body["round"], body["route"]), ("LOOP_STOP", 2, "escalate"))

    def test_a_round_a_registered_agent_reviewed_cannot_be_struck(self):
        strike = ("strike-round", "--run-id", RUN, "--unit", UNIT, "--reason", "the same review recorded again after a key fix")
        self.spawn("review")
        self.findings([blocking("a")])
        self.spawn("repair")
        self.spawn("review")
        self.findings([blocking("a")])
        self.assertEqual(self.guard(*strike)[0], "REFUSED")

    def test_a_round_that_drops_a_finding_is_not_a_re_record(self):
        strike = ("strike-round", "--run-id", RUN, "--unit", UNIT, "--reason", "the same review recorded again after a key fix")
        self.findings([blocking("a"), blocking("b")])
        self.findings([blocking("a")])
        self.assertEqual(self.guard(*strike)[0], "REFUSED")

    def test_nonblocking_round_never_hits_cap(self):
        for _ in range(5):
            self.assertEqual(self.findings([low("nit")])[0], "FINDINGS_NONBLOCKING")

    def test_cap_configurable(self):
        self.conf("MAX_REVIEW_ROUNDS=5\n")
        for n in range(4):
            self.assertEqual(self.findings([blocking("f%d" % n)])[0], "FINDINGS_RECORDED")
        word, body, _, _ = self.findings([blocking("f4")])
        self.assertEqual((word, body["route"]), ("LOOP_STOP", "escalate"))
        self.assertEqual(body["round_cap"], 5)

    def test_cap_typo_is_refused_and_records_nothing(self):
        self.conf("MAX_REVIEW_ROUNDS=abc\n")
        word, _, rc, err = self.findings([blocking("a")])
        self.assertEqual((word, rc), ("REFUSED", 1))
        self.assertIn("MAX_REVIEW_ROUNDS", err)
        self.assertFalse(self.manifest()["unit_state"][UNIT].get("review_rounds"))
        # A round with no blocking findings never consults the cap.
        self.assertEqual(self.findings([])[0], "FINDINGS_CLEAR")

    def test_cap_zero_is_refused(self):
        self.conf("MAX_REVIEW_ROUNDS=0\n")
        self.assertEqual(self.findings([blocking("a")])[0], "REFUSED")

    def test_cap_beats_repeating_and_mentions_it(self):
        self.conf("MAX_REVIEW_ROUNDS=2\n")
        self.findings([blocking("same")])
        word, body, _, _ = self.findings([blocking("same")])
        self.assertEqual(word, "LOOP_STOP")
        self.assertEqual(body["signals"], ["cap"])
        self.assertEqual(body["repeated"], ["same"])


class FixNotFalling(Harness):
    def setUp(self):
        super().setUp()
        self.conf("MAX_REVIEW_ROUNDS=9\n")

    def test_not_before_round_three(self):
        self.assertEqual(self.findings([blocking("a", origin="fix")])[0], "FINDINGS_RECORDED")
        self.assertEqual(self.findings([blocking("b", origin="fix")])[0], "FINDINGS_RECORDED")
        word, body, rc, err = self.findings([blocking("c", origin="fix")])
        self.assertEqual((word, rc), ("LOOP_STOP", 1))
        self.assertEqual((body["route"], body["signals"]), ("escalate", ["fix-not-falling"]))
        self.assertIn("takeover", err)

    def test_falling_count_does_not_fire(self):
        self.findings([blocking("a", origin="fix"), blocking("b", origin="fix")])
        self.findings([blocking("c", origin="fix"), blocking("d", origin="fix")])
        word, _, _, _ = self.findings([blocking("e", origin="fix")])
        self.assertEqual(word, "FINDINGS_RECORDED")

    def test_medium_unreachable_fix_counts(self):
        # Medium-or-worse is a loop signal, not the blocking rule.
        medium = {"title": "m", "severity": "medium", "reachable": False, "origin": "fix"}
        self.findings([blocking("a"), dict(medium, title="m1")])
        self.findings([blocking("b"), dict(medium, title="m2")])
        word, body, _, _ = self.findings([blocking("c"), dict(medium, title="m3")])
        self.assertEqual((word, body["signals"]), ("LOOP_STOP", ["fix-not-falling"]))

    def test_low_fix_origin_does_not_count(self):
        self.findings([blocking("a"), low("l1", origin="fix")])
        self.findings([blocking("b"), low("l2", origin="fix")])
        word, _, _, _ = self.findings([blocking("c"), low("l3", origin="fix")])
        self.assertEqual(word, "FINDINGS_RECORDED")

    def test_nonblocking_round_while_escalation_required_proceeds(self):
        for title in ("a", "b", "c"):
            self.findings([blocking(title, origin="fix")])
        self.assertEqual(self.findings([low("c")])[0], "FINDINGS_NONBLOCKING")
        self.assertEqual(self.manifest()["unit_state"][UNIT]["loop_state"], "escalation-required")
        word, _, _, _ = self.verdict()
        self.assertEqual(word, "LOOP_STOPPED")

    def test_every_signal_that_fired_is_named(self):
        self.conf("MAX_REVIEW_ROUNDS=3\n")
        self.findings([blocking("a", origin="fix")])
        self.findings([blocking("b", origin="fix")])
        word, body, _, _ = self.findings([blocking("c", origin="fix")])
        self.assertEqual((word, body["signals"]), ("LOOP_STOP", ["cap", "fix-not-falling"]))


class Repeating(Harness):
    def setUp(self):
        super().setUp()
        self.conf("MAX_REVIEW_ROUNDS=9\n")

    def test_repeated_low_is_ignored(self):
        self.findings([blocking("real one"), low("same nit")])
        word, _, rc, _ = self.findings([blocking("real two"), low("same nit")])
        self.assertEqual((word, rc), ("FINDINGS_RECORDED", 0))

    def test_repeated_high_fires(self):
        self.findings([blocking("same defect")])
        word, body, rc, _ = self.findings([blocking("same defect")])
        self.assertEqual((word, rc), ("REPEATING", 1))
        self.assertEqual(body["route"], "new-builder")
        word, body, _, _ = self.findings([blocking("same defect")])
        self.assertEqual((word, body["route"], body["signals"]), ("LOOP_STOP", "escalate", ["repeating"]))

    def test_low_then_blocking_same_title_is_not_a_repeat(self):
        self.findings([low("shape")])
        word, _, _, _ = self.findings([blocking("shape")])
        self.assertEqual(word, "FINDINGS_RECORDED")


class OldFormat(Harness):
    OLD = {"round": 1, "fingerprints": ["::old defect"], "repeated": [], "repeat_streak": 0}

    def inject(self, **extra):
        def fn(man):
            man["unit_state"][UNIT]["review_rounds"] = [dict(self.OLD)]
            man["unit_state"][UNIT].update(extra)

        self.edit_manifest(fn)

    def test_old_round_loads_and_blocks_verdict(self):
        self.inject()
        word, body, rc, _ = self.verdict()
        self.assertEqual((word, rc), ("REFUSED", 1))
        self.assertEqual(body["blocking"], ["::old defect"])
        self.assertEqual(self.guard("status", "--run-id", RUN)[0], "STATUS")

    def test_old_round_fingerprints_count_for_repeating(self):
        self.conf("MAX_REVIEW_ROUNDS=9\n")
        self.inject()
        word, body, _, _ = self.findings([blocking("old defect")])
        self.assertEqual(word, "REPEATING")
        self.assertEqual(body["round"], 2)

    def test_old_round_has_no_fix_count(self):
        self.conf("MAX_REVIEW_ROUNDS=9\n")
        self.inject()
        word, _, _, _ = self.findings([blocking("new", origin="fix")])
        self.assertEqual(word, "FINDINGS_RECORDED")

    def test_old_design_review_state_is_an_escalation(self):
        self.inject(loop_state="design-review-required")
        word, body, _, _ = self.findings([blocking("new")])
        self.assertEqual((word, body["route"]), ("LOOP_STOP", "escalate"))
        self.assertEqual(self.guard("spawn", "--run-id", RUN, "--unit", UNIT, "--role", "review")[0], "LOOP_STOPPED")


class Status(Harness):
    def test_status_reports_rounds_and_loop_state(self):
        out = self.guard("status", "--run-id", RUN)
        unit = out[1]["units"][UNIT]
        self.assertEqual(
            (unit["review_rounds"], unit["loop_state"], unit["design_review_done_at_round"]),
            (0, "open", None),
        )
        for n in range(3):
            self.findings([blocking("f%d" % n)])
        unit = self.guard("status", "--run-id", RUN)[1]["units"][UNIT]
        self.assertEqual(unit["review_rounds"], 3)
        self.assertEqual(unit["rounds_counted"], 3)
        self.assertEqual(unit["loop_state"], "escalation-required")


class TakeoverProvider(Harness):
    """In a T3 run the takeover and its verify review prove they ran on another provider."""

    OK = "provider=codex model=gpt-x effort=high avoid=claude"

    def setUp(self):
        super().setUp()
        self.edit_manifest(lambda man: man.update(delegation="t3"))
        for title in ("a", "b", "c"):
            self.findings([blocking(title)])

    def takeover(self, note):
        args = ["spawn", "--run-id", RUN, "--unit", UNIT, "--role", "takeover", "--step", "1"]
        return self.guard(*args, *(["--note", note] if note is not None else []))

    def test_takeover_without_a_provider_note_is_refused(self):
        for note in (None, "model=gpt-x effort=high avoid=claude", "provider=codex model=gpt-x effort=high"):
            word, _, rc, err = self.takeover(note)
            self.assertEqual((word, rc), ("REFUSED", 1), note)
            self.assertIn("provider=", err)
        self.assertEqual(self.manifest()["unit_state"][UNIT].get("takeovers", 0), 0)

    def test_takeover_on_the_authors_provider_or_at_low_effort_is_refused(self):
        self.assertIn("different provider", self.takeover("provider=claude model=m effort=high avoid=claude,codex")[3])
        self.assertIn("high reasoning effort", self.takeover("provider=codex model=m effort=low avoid=claude")[3])

    def test_takeover_and_verify_on_distinct_providers(self):
        self.assertEqual(self.takeover(self.OK)[0], "SPAWNED")
        verify = ["spawn", "--run-id", RUN, "--unit", UNIT, "--role", "verify"]
        self.assertEqual(self.guard(*verify)[0], "REFUSED")
        self.assertIn("different one", self.guard(*verify, "--note", "provider=codex model=m")[3])
        self.assertEqual(self.guard(*verify, "--note", "provider=claude model=m")[0], "SPAWNED")
        self.assertFalse([e for e in self.log_entries() if "same-provider" in e["text"]])


class AutoAllowResult(Harness):
    def test_new_test_beside_declared_file_is_allowed(self):
        word, body, rc, _ = self.result(["pkg/foo_test.go"])
        self.assertEqual((word, rc), ("RESULT_RECORDED", 0))
        self.assertEqual(body["auto_allowed"], {"pkg/foo_test.go": "new-test"})
        self.assertEqual(
            self.manifest()["unit_state"][UNIT]["auto_allowed"], {"pkg/foo_test.go": "new-test"}
        )
        self.assertTrue([e for e in self.log_entries() if "auto-allowed" in e["text"]])

    def test_existing_test_still_expands_scope(self):
        word, body, rc, _ = self.result(["pkg/existing_test.go"])
        self.assertEqual((word, rc), ("SCOPE_EXPANSION", 1))
        self.assertEqual(body["requested_paths"], ["pkg/existing_test.go"])

    def test_mixed_request_keeps_only_the_remainder(self):
        word, body, rc, _ = self.result(["pkg/foo_test.go", "other/thing.go"])
        self.assertEqual((word, rc), ("SCOPE_EXPANSION", 1))
        self.assertEqual(body["requested_paths"], ["other/thing.go"])
        self.assertEqual(body["auto_allowed"], {"pkg/foo_test.go": "new-test"})

    def test_new_test_elsewhere_is_not_beside_declared_code(self):
        word, _, _, _ = self.result(["unrelated/bar_test.go"])
        self.assertEqual(word, "SCOPE_EXPANSION")

    def test_testdata_beside_declared_code(self):
        word, body, _, _ = self.result(["pkg/testdata/case.json"])
        self.assertEqual(word, "RESULT_RECORDED")
        self.assertEqual(body["auto_allowed"], {"pkg/testdata/case.json": "new-test"})

    def test_non_test_new_file_still_expands_scope(self):
        word, _, _, _ = self.result(["pkg/bar.go"])
        self.assertEqual(word, "SCOPE_EXPANSION")

    def test_generated_glob_is_allowed_even_when_existing(self):
        self.write("gen/api.pb.go", "package gen\n")
        self.commit("generated file at base")
        # The glob lives in the config file, which is read fresh on each call.
        self.conf("AUTO_ALLOW_GENERATED=gen/*.pb.go, **/*.snap\n")
        word, body, rc, _ = self.result(["gen/api.pb.go"])
        self.assertEqual((word, rc), ("RESULT_RECORDED", 0))
        self.assertEqual(body["auto_allowed"], {"gen/api.pb.go": "generated"})

    def test_generated_glob_unset_means_expansion(self):
        word, _, _, _ = self.result(["gen/api.pb.go"])
        self.assertEqual(word, "SCOPE_EXPANSION")


class AutoAllowAudit(Harness):
    def land(self, files):
        for rel, text in files.items():
            self.write(rel, text)
        self.commit("land unit\n\nPlan-Unit: U1\nShip-Token: %s" % ("a" * 32))

    def test_new_test_is_reported_not_unexpected(self):
        self.land({"pkg/foo.go": "package pkg\n// changed\n", "pkg/foo_test.go": "package pkg\n"})
        word, body, _, _ = self.guard("audit", "--run-id", RUN)
        self.assertIn(word, ("AUDIT_CLEAN", "AUDIT_DRIFT"))
        self.assertEqual(body["auto_allowed_files"], {UNIT: {"pkg/foo_test.go": "new-test"}})
        self.assertNotIn(UNIT, body["unexpected_files"])
        self.assertTrue([a for a in body["advisory"] if "auto_allowed_files" in a])

    def test_edited_existing_test_is_unexpected(self):
        self.land({"pkg/foo.go": "package pkg\n// changed\n", "pkg/existing_test.go": "package pkg\n// weakened\n"})
        _, body, _, _ = self.guard("audit", "--run-id", RUN)
        self.assertEqual(body["unexpected_files"], {UNIT: ["pkg/existing_test.go"]})
        self.assertEqual(body["auto_allowed_files"], {})

    def test_generated_glob_is_reported(self):
        self.conf("AUTO_ALLOW_GENERATED=gen/*\n")
        self.commit("config")
        self.land({"pkg/foo.go": "package pkg\n// changed\n", "gen/out.txt": "x\n"})
        _, body, _, _ = self.guard("audit", "--run-id", RUN)
        self.assertEqual(body["auto_allowed_files"], {UNIT: {"gen/out.txt": "generated"}})
        self.assertNotIn(UNIT, body["unexpected_files"])

    def test_no_auto_allowed_means_no_advisory(self):
        self.land({"pkg/foo.go": "package pkg\n// changed\n"})
        _, body, _, _ = self.guard("audit", "--run-id", RUN)
        self.assertEqual(body["auto_allowed_files"], {})
        self.assertFalse([a for a in body["advisory"] if "auto_allowed_files" in a])


class WaitingOnDriver(Harness):
    """status --order names a unit whose last outcome needs the driver and has
    had no later event for DRIVER_ALERT_MINUTES (default 10). The fixed times
    lie after the real time of setUp's lock and packet, which are events too."""

    T0 = "2030-01-31T12:00:00Z"

    def test_blocking_round_alerts_after_ten_quiet_minutes(self):
        self.at(self.T0)
        self.assertEqual(self.findings([blocking("bug")])[0], "FINDINGS_RECORDED")
        outcome = self.manifest()["unit_state"][UNIT]["last_outcome"]
        self.assertEqual(outcome, {"command": "findings", "word": "FINDINGS_RECORDED", "ts": self.T0})
        self.at("2030-01-31T12:10:00Z")
        self.assertEqual(self.alerts(), [])  # exactly ten minutes is not past them
        self.at("2030-01-31T12:11:00Z")
        alerts = self.alerts()
        self.assertEqual(len(alerts), 1, alerts)
        self.assertEqual(
            {k: alerts[0][k] for k in ("unit", "command", "word", "since", "waiting_minutes")},
            {"unit": UNIT, "command": "findings", "word": "FINDINGS_RECORDED", "since": self.T0, "waiting_minutes": 11},
        )

    def test_a_later_event_clears_the_alert(self):
        self.at(self.T0)
        self.findings([blocking("bug")])
        self.at("2030-01-31T12:05:00Z")
        self.assertEqual(self.guard("spawn", "--run-id", RUN, "--unit", UNIT, "--role", "review")[0], "SPAWNED")
        self.at("2030-01-31T13:00:00Z")
        self.assertEqual(self.alerts(), [])

    def test_a_clean_outcome_never_alerts(self):
        self.at(self.T0)
        self.assertEqual(self.findings([])[0], "FINDINGS_CLEAR")
        self.at("2030-01-31T15:00:00Z")
        self.assertEqual(self.alerts(), [])

    def test_a_refusal_is_recorded_with_its_word(self):
        self.at(self.T0)
        word, _, rc, _ = self.verdict()  # no review round yet: refused
        self.assertEqual((word, rc), ("REFUSED", 1))
        self.assertEqual(self.manifest()["unit_state"][UNIT]["last_outcome"]["word"], "REFUSED")
        self.at("2030-01-31T12:11:00Z")
        self.assertEqual([(a["command"], a["word"]) for a in self.alerts()], [("verdict", "REFUSED")])
        status = self.guard("status", "--run-id", RUN)[1]
        self.assertEqual(status["units"][UNIT]["last_outcome"]["word"], "REFUSED")

    def test_minutes_come_from_the_config(self):
        self.conf("DRIVER_ALERT_MINUTES=30\n")
        self.at(self.T0)
        self.findings([blocking("bug")])
        self.at("2030-01-31T12:11:00Z")
        self.assertEqual(self.alerts(), [])
        self.at("2030-01-31T12:31:00Z")
        self.assertEqual(len(self.alerts()), 1)
        self.assertEqual(self.guard("status", "--run-id", RUN, "--order")[1]["driver_alert_minutes"], 30)


class Cli(unittest.TestCase):
    def test_help_works(self):
        for args in (["--help"], ["findings", "--help"]):
            proc = subprocess.run(
                [sys.executable, str(SCRIPT)] + args, capture_output=True, text=True
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("FINDINGS_NONBLOCKING", proc.stdout)
            self.assertIn("LOOP_STOP", proc.stdout)


if __name__ == "__main__":
    unittest.main()


class OutsideFindings(Harness):
    """A finding in a file the unit neither declared nor claimed is the driver's repair item:
    it does not block the unit and sets no loop signal (U8 escalated on the driver's CI defect)."""

    def test_neighbor_outside_the_unit_neither_blocks_nor_stops(self):
        ci = blocking("ci job lacks buf", file=".github/workflows/ci.yml:117", neighbor=True, origin="fix")
        word, body, rc, _ = self.findings([ci])
        self.assertEqual((word, rc), ("FINDINGS_CLEAR", 0), body)
        self.assertEqual(body["outside"], ["ci job lacks buf"])
        self.assertTrue([e for e in self.log_entries() if "driver repair item" in e["text"]])
        self.assertEqual(self.manifest()["unit_state"][UNIT].get("loop_state", "open"), "open")

    def test_neighbor_in_the_units_file_still_stops(self):
        word, body, _, _ = self.findings([blocking("broke next door", file="pkg/foo.go:12", neighbor=True)])
        self.assertEqual((word, body.get("signals")), ("LOOP_STOP", ["neighbor"]), body)
        self.assertNotIn("outside", body)

    def test_outside_finding_beside_an_inside_one_blocks_only_on_the_inside_one(self):
        word, body, _, _ = self.findings([blocking("ci", file=".github/x.yml"), blocking("bug", file=str(self.repo / "pkg/foo.go"))])
        self.assertEqual(word, "FINDINGS_RECORDED", body)
        self.assertEqual((body["blocking_count"], body["outside"]), (1, ["ci"]))


class Reopen(Harness):
    def spawn(self, role, *extra):
        return self.guard("spawn", "--run-id", RUN, "--unit", UNIT, "--role", role, *extra)

    def reopen(self, reason):
        return self.guard("reopen", "--run-id", RUN, "--unit", UNIT, "--reason", reason)

    def stop_the_unit(self):
        for title in ("a", "b", "c"):
            self.findings([blocking(title)])
        self.spawn("takeover", "--step", "1")
        self.spawn("verify")
        word, body, _, _ = self.findings([blocking("d")])
        self.assertEqual((word, body["route"]), ("LOOP_STOP", "stop"))

    def test_only_a_stopped_unit_reopens(self):
        self.assertEqual(self.reopen("the owner wants more repair on this")[0], "REFUSED")
        for title in ("a", "b", "c"):
            self.findings([blocking(title)])
        self.assertEqual(self.reopen("the owner wants more repair on this")[0], "REFUSED")  # escalation

    def test_reopen_needs_the_owners_words_then_opens_the_loop_with_a_fresh_cap(self):
        self.stop_the_unit()
        self.assertEqual(self.spawn("repair")[0], "LOOP_STOPPED")
        self.assertEqual(self.reopen("yes")[0], "REFUSED")
        word, body, rc, _ = self.reopen("owner: go ahead and fix the two medium findings")
        self.assertEqual((word, rc, body["after_round"]), ("REOPENED", 0, 4), body)
        self.assertEqual(self.spawn("repair")[0], "SPAWNED")
        self.assertEqual(self.spawn("review")[0], "SPAWNED")
        # The cap counts from the reopen: two more blocking rounds pass, the third escalates.
        self.assertEqual(self.findings([blocking("e")])[0], "FINDINGS_RECORDED")
        self.assertEqual(self.findings([blocking("f")])[0], "FINDINGS_RECORDED")
        word, body, _, _ = self.findings([blocking("g")])
        self.assertEqual((word, body["signals"]), ("LOOP_STOP", ["cap"]))
        self.assertTrue([e for e in self.log_entries() if e.get("kind") == "decision" and "reopened" in e["text"]])
