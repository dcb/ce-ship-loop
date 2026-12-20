import test_mutation_speed as speed
import importlib.util
import os
from unittest.mock import patch
import tempfile
import unittest
from pathlib import Path
from test_mutation_speed import capped, qr


class Feedback(unittest.TestCase):
    @patch.dict(os.environ, SHIP_CPU_WIDTH="8", SHIP_TEST_LANES="2")
    def test_outer_deadline_accounts_for_lanes(self):
        self.assertEqual(capped.outer_timeout(2), 270)
        self.assertEqual(capped.outer_timeout(350), 350)
        os.environ["SHIP_CPU_WIDTH"] = "3"
        self.assertEqual(capped.outer_timeout(1), 150)

    @unittest.skipUnless(importlib.util.find_spec("mutator"), "requires pinned mutator venv")
    def test_go_additions(self):
        from mutator.functions import sites_in_file
        source = """package sample
const prefix = "é"
func join(x string) string {
    return prefix + x
}
func suffix(x string) string {
    return x + (`!`)
}
func add(prefix int) int {
    return prefix + 2
}
"""
        path = Path("sample.go")
        sites = [s for s in sites_in_file(source, path, Path.cwd(), str(path)) if s.original == "+"]
        fixed = capped.go_additions(source, sites)
        self.assertEqual([s.mutant for s in fixed], ['+ "!" +', '+ "!" +', '-'])
        self.assertEqual(fixed[-1], sites[-1])
        for before, after in zip(sites[:2], fixed[:2]):
            self.assertNotEqual(before.mutation_id, after.mutation_id)
            self.assertEqual(source.encode()[after.start:after.end], b"+")

    def test_baseline_credit_only_on_green(self):
        for green in (True, False):
            def baseline(results, key, *_):
                Path(os.environ["SHIP_BASELINE_CREDIT"]).write_text("60\n5\n")
                results[key] = green, 2, "tail"
            values = {}
            capped.time_baseline(baseline, values, "a", None, None, None)
            self.assertEqual(values["a"], (green, 67 if green else 2, "tail"))
            self.assertNotIn("SHIP_BASELINE_CREDIT", os.environ)

    def test_coverage_counts_unique_tests_and_reports_unknown(self):
        import json
        pg = qr.load_plan_guard()
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / ".plan-guard.conf").write_text("MUTATION_PERTEST_MAP={file}.json\n")
            tests = {str(n): {"lines": [118, 118]} for n in range(50)}
            (repo / "gate.go.json").write_text(json.dumps({"tests": tests}))
            units = {"U1": {"files": ["gate.go", "bad.go", "new.go", "gate_test.go"]}}
            (repo / "bad.go.json").write_text("null")
            result = pg.mutation_reach(repo, units)["U1"]
            self.assertEqual(result["broad"], [dict(file="gate.go", line=118, historical_tests=50)])
            self.assertEqual(result["unmeasured"], ["bad.go", "new.go"])




class PackageBaseline(speed.Repo):
    def test_refresh_then_reuse_and_no_cache(self):
        self.conf(MUTATION_PACKAGE_BASELINES="on", MUTATION_BATCH_LINES="on",
                  MUTATION_MAX_PER_LINE="1", MUTATION_PERTEST_MAP=".pertest/{file}.json")
        self.map(add_tests=3)
        os.environ["STUB_HOOK"] = 'echo "mode=$SHIP_PACKAGE_BASELINES" >> "$STUB_LOG"'
        word, leg = self.run_leg("--test-command", "tools/example {file}")
        self.assertEqual(word, "RAN", leg)
        modes = lambda: [s for s in self.log.read_text().splitlines() if s.startswith("mode=")]
        self.assertEqual(modes(), ["mode=refresh", "mode=reuse"])
        self.log.write_text("")
        word, leg = self.run_leg("--no-cache", "--test-command", "tools/example {file}")
        self.assertEqual(word, "RAN", leg)
        self.assertEqual(modes(), ["mode=", "mode="])


class Inconclusive(unittest.TestCase):
    def test_infrastructure_failure_is_never_a_kill(self):
        from dataclasses import dataclass
        import contextlib
        import io
        from types import SimpleNamespace
        @dataclass
        class Verdict:
            timed_out: bool
            code: int
            output: str

        def execute(*args):
            return args[5].run(None, None, 1)
        for timed, message, code in [(True, "", 0), (False, "MUTATION_INCONCLUSIVE timeout TestX", 0),
                                     (False, "--- FAIL: TestX", 1)]:
            runner = SimpleNamespace(run=lambda *_: Verdict(timed, 1, message))
            site = SimpleNamespace(line=3, description="> -> >=")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                result = capped.checked_execute(execute, None, site, None, None, None, runner, None, None, 1, "x.go")
            self.assertEqual(result.code, code)
            self.assertFalse(result.timed_out)
            self.assertEqual("SHIP_UNRESOLVED" in out.getvalue(), code == 0)
