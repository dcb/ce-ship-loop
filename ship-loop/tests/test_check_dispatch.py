"""Integration tests with real processes, private fixtures and disposable Git history."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


COMMAND = Path(__file__).resolve().parents[1] / "tools/bin/ship-checks"
PYTHON = [sys.executable, "-c"]


class Dispatch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.rows = [
            dict(units=[unit], inputs=[name+"/*"], argv=PYTHON+[f"print('{name}')"], expect=name)
            for name, unit in (("app", "U1"), ("kit", "U2"))]
        self.path = self.root / "checks.json"

    def save(self):
        self.path.write_text(json.dumps(self.rows))

    def check(self, *args, status=0):
        proc = subprocess.run([COMMAND, self.path.name, *args], cwd=self.root, text=True,
                              capture_output=True, env=dict(os.environ, TMPDIR=str(self.root)))
        self.assertEqual(proc.returncode, status, proc.stderr)
        return proc

    def fixture(self):
        (self.root / "version").write_text("one")
        setup = dict(files=["version"], expect="built", argv=PYTHON+[
            "from pathlib import Path; import os; "
            "p=Path(os.environ['SHIP_FIXTURE']); (p/'data').write_text(Path('version').read_text()); "
            "print('built')"])
        for row in self.rows:
            row["setup"] = setup
            row["argv"] = PYTHON+[
                "from pathlib import Path; import os; "
                "p=Path(os.environ['SHIP_FIXTURE']); f=p/'data'; "
                "assert f.read_text()==Path('version').read_text(); "
                "f.write_text('mutated'); print(p); "+row["argv"][-1]]
        self.save()
        return setup

    def test_setup_once_fresh_copies_and_cleanup(self):
        self.fixture()
        for version in ("one", "two"):
            (self.root / "version").write_text(version)
            lines = self.check("related", "version").stdout.splitlines()
            self.assertEqual(lines[::2], ["built", "app", "kit"])
            self.assertNotEqual(lines[1], lines[3])
            for name in lines[1::2]:
                self.assertFalse(Path(name).exists())
        self.assertEqual(len(self.check("--explain", "all").stdout.splitlines()), 2)
        self.assertNotIn("kit", self.check("unit", "U1").stdout)

    def test_failed_or_invalid_setup_never_feeds_checks(self):
        setup = self.fixture()
        original = setup["argv"][-1]
        for body, status in [(original+"; raise SystemExit(4)", 4),
                             (original.replace("print('built')", "print('wrong')"), 2),
                             ("print('built')", 2),
                             (original+"; (p/'link').symlink_to('data')", 2),
                             (original+"; Path('version').write_text('drift')", 2)]:
            setup["argv"][-1] = body
            self.save()
            self.assertNotIn("app", self.check("all", status=status).stdout)
            self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["checks.json","version"])

    def test_input_or_sealed_artifact_drift_stops_consumption(self):
        self.fixture()
        first = self.rows[0]["argv"][-1]
        for change in ["Path('version').write_text('changed')",
                       "(p.parent/'seed'/'data').write_text('changed')"]:
            (self.root / "version").write_text("one")
            self.rows[0]["argv"][-1] = first+"; "+change
            self.save()
            self.assertNotIn("kit", self.check("all", status=2).stdout)

    def test_distinct_setup_recipes_and_test_failures(self):
        setup = self.fixture()
        self.rows[1]["setup"] = dict(setup, argv=setup["argv"][:-1]+[setup["argv"][-1]+"; print('other')"])
        self.save()
        self.assertEqual(self.check("all").stdout.count("built"), 2)
        self.rows[0]["argv"][-1] += "; raise SystemExit(5)"
        self.save()
        failed = self.check("all", status=5)
        self.assertNotIn("other", failed.stdout)
        self.assertFalse(Path(failed.stdout.splitlines()[1]).exists())

    def test_projection_stops_before_second_case(self):
        # A controlled clock distinguishes projected excess from an actual timeout.
        execute = runpy.run_path(str(COMMAND))["execute"]
        calls = []
        for row in self.rows:
            row["timing_group"] = "browser"
        with patch.dict(execute.__globals__, run=lambda row: calls.append(row["expect"])), \
                patch("time.monotonic", lambda: len(calls) * 4):
            with self.assertRaises(SystemExit) as stopped:
                execute(self.rows, 7)
            self.assertEqual(stopped.exception.code, 3)
            self.assertEqual(calls, ["app"])

    def test_budget_counts_setup_once_and_refuses_actual_overrun(self):
        self.fixture()
        for row in self.rows:
            row["timing_group"] = "browser"
        self.save()
        p = self.check("all", "--budget-seconds", "60")
        self.assertEqual(p.stdout.count("built"), 1)
        self.assertIn("kit", p.stdout)
        self.assertIn("setup_s=", p.stderr)
        self.assertIn("remaining=1", p.stderr)
        p = self.check("all", "--budget-seconds", "0.000001", status=3)
        self.assertIn("built", p.stdout)
        self.assertNotIn("app", p.stdout)
        self.assertIn("incomplete", p.stderr)
        for seconds in ("nan","inf","0","-1"):
            self.assertFalse(self.check("all", "--budget-seconds", seconds, status=2).stdout)

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True).strip()

    def baseline(self):
        self.save()
        self.git("init", "-q")
        (self.root / "app").mkdir()
        (self.root / "app/a").write_text("a")
        self.git("add", ".")
        self.git("-c", "user.name=Tester", "-c", "user.email=t@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "base")
        return self.git("rev-parse","HEAD")

    def test_edit_targets_behaviour_and_keeps_completion_and_release_intact(self):
        for tier, name in (("edit", "focus"), ("feature", "matrix"), ("release", "regression")):
            self.rows.append(dict(units=["U3"], tier=tier, inputs=["app/*"],
                                  argv=PYTHON+[f"print('{name}')"], expect=name))
        self.rows[-1]["inputs"].append("styles")
        base = self.baseline()
        (self.root / "app/a").write_text("changed")
        p = self.check("edit", base)
        self.assertIn("diagnostic only", p.stderr)
        self.assertEqual(p.stdout.splitlines(), ["app", "focus"])
        self.assertEqual(self.check("since", base).stdout.splitlines(), ["app", "focus", "matrix", "regression"])
        self.assertEqual(self.check("unit", "U3").stdout.splitlines(), ["focus", "matrix", "regression"])
        self.assertEqual(len(self.check("all").stdout.splitlines()), 5)
        (self.root / "styles").touch()
        self.assertEqual(self.check("edit", base).stdout.splitlines(), ["app", "focus", "regression"])
        (self.root / "unknown").touch()
        self.assertEqual(len(self.check("edit", base).stdout.splitlines()), 5)
        (self.root / "unknown").unlink()
        self.path.write_text(self.path.read_text()+" ")
        self.assertEqual(len(self.check("edit", base).stdout.splitlines()), 5)
        self.rows[0]["tier"] = "skip"
        self.save()
        self.assertIn("invalid tier", self.check("edit", base, status=2).stderr)

    def test_since_includes_both_sides_of_rename_and_untracked_paths(self):
        base = self.baseline()
        (self.root/"kit").mkdir()
        (self.root/"kit/line\nbreak").write_text("x")
        self.assertEqual(self.check("since", base).stdout, "kit\n")
        self.git("mv", "app/a", "kit/a")
        self.assertEqual(self.check("since", base).stdout, "app\nkit\n")
        self.git("reset", "--hard", "-q", base)
        (self.root/"common").write_text("x")
        self.assertEqual(self.check("since", base).stdout, "app\nkit\n")

    def test_since_prioritises_map_and_uncertainty(self):
        base = self.baseline()
        self.assertEqual(self.check("since", base).stdout, "app\nkit\n")
        self.path.write_text(self.path.read_text()+" ")
        self.rows[0]["inputs"].append("checks.json")
        self.save()
        self.assertEqual(self.check("since", base).stdout,"app\nkit\n")
        for bad in ("HEAD","0"*40,"--stat"):
            self.assertFalse(self.check("since", bad, status=2).stdout)

    def test_changes_staged_then_undone_locally(self):
        base = self.baseline()
        path = self.root / "app/a"
        path.write_text("changed")
        self.git("add", "app/a")
        path.write_text("a")
        self.assertEqual(self.check("since", base).stdout, "app\n")

    def test_forecast_native_runner_no_acceptance(self):
        def estimate(*args, status=0):
            p = subprocess.run([COMMAND, "--forecast", *args], cwd=self.root, text=True, capture_output=True)
            self.assertEqual(p.returncode, status, p.stderr)
            return p.stdout

        samples = ["--elapsed-seconds", "42", "--sample", "4", "8", "6", "--sample", "2", "10", "4"]
        self.assertIn("74.000", estimate(*samples, "--budget-seconds", "74"))
        self.assertIn("74.000", estimate(*samples, "--budget-seconds", "73", status=3))
        for bad in ("0", "nan", "-1", "3.5"):
            estimate(*samples, "--budget-seconds", "80", "--sample", bad, "1", "1", status=2)
        estimate("--budget-seconds", "90", "--elapsed-seconds", "1", "--sample", "1", "5", "2", status=2)
