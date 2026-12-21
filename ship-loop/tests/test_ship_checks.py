"""Use real command exits and receipt lines in an isolated project."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


BIN = Path(__file__).resolve().parents[1] / "tools/bin"


class SharedChecks(unittest.TestCase):
    def setUp(self):
        project = tempfile.TemporaryDirectory()
        self.addCleanup(project.cleanup)
        self.root = Path(project.name)
        self.rows = [
            {"units": [unit], "inputs": [name + "/*", "common/*"],
             "argv": [sys.executable, "-c", f"print('{name} passed')"], "expect": name + " passed"}
            for name, unit in (("app", "U1"), ("kit", "U2"))]

    def check(self, *args, status=0):
        (self.root / "checks.json").write_text(json.dumps(self.rows))
        p = subprocess.run([BIN / "ship-checks", "checks.json", *args], cwd=self.root,
                           text=True, capture_output=True)
        self.assertEqual(p.returncode, status, p.stderr)
        return p.stdout.splitlines()

    def test_selects_union_once_and_unknowns_expand(self):
        both = ["app passed", "kit passed"]
        self.assertEqual(self.check("unit", "U1"), both[:1])
        self.assertEqual(self.check("related", "kit/a b.ts", "kit/b.ts"), both[1:])
        for paths in (["common/config"], ["kit/a", "app/b"], ["kit/a", "new/path"], ["checks.json"]):
            self.assertEqual(self.check("related", *paths), both)
        self.rows[1]["units"].append("U1")
        self.assertEqual(self.check("unit", "U1"), both)
        self.assertEqual(self.check("all"), both)

    def test_refuses_bad_requests_and_validates_whole_map_before_running(self):
        for args in (["unit", "U3"], ["related"], ["related", "../kit/a"], ["all", "U1"]):
            self.assertFalse(self.check(*args, status=2))
        self.rows[1]["argv"] = []
        self.assertFalse(self.check("unit", "U1", status=2))
        self.rows = []
        self.assertFalse(self.check("all", status=2))

    def test_success_requires_both_receipt_and_exit(self):
        self.rows[0]["argv"][-1] = "print('app passed? skipped')"
        self.assertEqual(self.check("all", status=2), ["app passed? skipped"])
        self.rows[0]["argv"][-1] = "print('app passed'); raise SystemExit(7)"
        self.assertEqual(self.check("all", status=7), ["app passed"])
        self.rows[0]["argv"] = ["./missing"]
        self.assertEqual(len(self.check("--explain", "all")), 2)
        self.assertFalse(self.check("all", status=2))

    def test_default_orchestrator_keeps_all_steps_and_resume_works(self):
        for flag, text in [([], "Steps 3 to 9"), (["--flag", "finish"], "Steps 7 to 9")]:
            out = self.root / "brief"
            subprocess.run([BIN / "brief-fill", "unit-orchestrator-brief", "--out", out,
                            "--set", "UNIT=U1", "--set", "RUN_ID=one", "--set", "REPO=repo",
                            "--set", "SHIP_LOOP=loop", "--set", "SHIP_UNIT=unit", "--set", "RUN_DIR=run",
                            *flag], cwd=self.root, capture_output=True, check=True)
            self.assertIn(text, out.read_text())
            self.assertEqual("Steps 3 to 9" in out.read_text(), not flag)
