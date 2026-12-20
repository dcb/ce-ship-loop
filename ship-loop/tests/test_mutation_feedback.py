import test_mutation_speed as speed
import os
import tempfile
import unittest
from pathlib import Path
from test_mutation_speed import capped, qr


class Feedback(unittest.TestCase):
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
