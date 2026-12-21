"""A broken worker must fail before any mutation gets credit."""
import importlib.util
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest


WRAPPER = Path(__file__).resolve().parents[1] / "scripts/mutator_capped.py"


@unittest.skipUnless(importlib.util.find_spec("mutator"), "requires pinned mutator venv")
class PythonWorker(unittest.TestCase):
    def probe(self, test, expected):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "limit.py"
            original = "def allowed(x, y):\n    return x < y\n"
            source.write_text(original)
            (root / "cases.py").write_text(
                "from pathlib import Path\nfrom limit import allowed\n" + test + "\n")
            proc = subprocess.run(
                [sys.executable, WRAPPER, "--root", root, "--max-workers", "1",
                 "--mutate-all", "--no-coverage", "--test-command",
                 shlex.join([sys.executable, "-B", "-m", "cases"]), "--lines", "2", "limit.py"],
                cwd=root, env=dict(os.environ, QUALITY_RUN_MAX_PER_LINE="1"),
                text=True, capture_output=True, timeout=15)
            output = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, expected, output)
            self.assertEqual(source.read_text(), original)
            self.assertFalse(list((root / "target/mutation-workers").glob("run-*")))
            return output

    def test_root_pass_worker_refusal_is_not_a_kill(self):
        output = self.probe("assert Path(__file__).resolve().parent == Path.cwd()\n"
                            "assert allowed(2, 3)", 2)
        self.assertIn("unmutated Python worker", output)
        self.assertNotIn("KILLED", output)

    def test_valid_worker_still_distinguishes_detection_from_survival(self):
        self.assertIn("KILLED", self.probe("assert not allowed(3, 3)", 0))
        self.assertIn("SURVIVED", self.probe("assert allowed(2, 3)", 3))

    def test_probe_does_not_leave_state_in_the_real_worker(self):
        self.assertIn("SURVIVED", self.probe("if Path.cwd().name.startswith('worker-'): Path('once').touch(exist_ok=False)\n"
                                              "assert allowed(2, 3)", 3))
