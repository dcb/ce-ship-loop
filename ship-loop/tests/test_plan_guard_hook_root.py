"""A commit-msg hook armed for one runs root is not removed or redirected from another.

Run A is locked under runs root R1 and arms the shared hook. A scratch run B under
another runs root R2, against a repository sharing the same git directory, cannot see
run A (it scans only R2), so it used to delete the hook run A depended on.

Run: python3 -m unittest discover -s ship-loop/tests -v
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_plan_guard_review import RUN, SCRIPT, Harness

RUN_B = "scratch-b"


class ForeignHook(Harness):
    def setUp(self):
        super().setUp()
        self.runs2 = self.tmp / "runs2"
        word = self.guard("install-hook", "--run-id", RUN)[0]
        self.assertEqual(word, "HOOK_INSTALLED")
        self.hook = self.repo / ".git" / "hooks" / "commit-msg"

    def guard2(self, *args, root=None):
        env = dict(self.env)
        env["SHIP_LOOP_RUNS_ROOT"] = str(root or self.runs2)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT)] + list(args), env=env, cwd=str(self.repo),
            capture_output=True, text=True,
        )
        lines = proc.stdout.splitlines()
        body = json.loads(lines[1]) if len(lines) > 1 else None
        return (lines[0] if lines else ""), body, proc.returncode, proc.stderr

    def lock_b(self):
        word = self.guard2("lock", "--run-id", RUN_B, "--plan", "docs/plan.md",
                           "--repo", str(self.repo), *self.plan_check_args())[0]
        self.assertEqual(word, "LOCKED")

    def test_release_under_another_runs_root_keeps_the_hook_of_the_first(self):
        before = self.hook.read_bytes()
        self.lock_b()
        word, body, rc, err = self.guard2("release", "--run-id", RUN_B)
        self.assertEqual((word, rc), ("RELEASED", 0), err)
        self.assertTrue(self.hook.exists(), "the hook run A depends on was removed")
        self.assertEqual(self.hook.read_bytes(), before)
        self.assertFalse(body["hook_removed"])
        self.assertIn(str(self.runs), body["still_active"][str(self.hook)][0])
        self.assertEqual(body["foreign_hooks"], {str(self.hook): str(self.runs)})
        self.assertIn("release --all --repo", body["note"])
        self.assertIn(str(self.runs), body["note"])

    def test_release_removes_a_hook_whose_runs_root_no_longer_exists(self):
        gone = self.tmp / "gone"
        gone.mkdir()
        self.guard("release", "--all", "--repo", str(self.repo))  # run A's own root: hook removed
        self.assertFalse(self.hook.exists())
        self.guard2("lock", "--run-id", "x", "--plan", "docs/plan.md", "--repo", str(self.repo),
                    *self.plan_check_args(), root=gone)
        self.assertEqual(self.guard2("install-hook", "--run-id", "x", root=gone)[0], "HOOK_INSTALLED")
        os.rename(str(gone), str(self.tmp / "moved"))
        self.lock_b()
        word, body, rc, err = self.guard2("release", "--run-id", RUN_B)
        self.assertEqual((word, rc), ("RELEASED", 0), err)
        self.assertFalse(self.hook.exists())
        self.assertTrue(body["hook_removed"])
        self.assertFalse(body.get("foreign_hooks"))

    def test_uninstall_hook_refuses_a_foreign_hook(self):
        self.lock_b()
        word, body, rc, err = self.guard2("uninstall-hook", "--run-id", RUN_B)
        self.assertEqual((word, rc), ("REFUSED", 1), err)
        self.assertTrue(self.hook.exists())
        self.assertIn(str(self.runs), err + json.dumps(body))
        self.assertIn("release --all --repo", err)

    def test_install_hook_refuses_to_redirect_a_foreign_hook_unless_forced(self):
        before = self.hook.read_bytes()
        self.lock_b()
        word, _, rc, err = self.guard2("install-hook", "--run-id", RUN_B)
        self.assertEqual((word, rc), ("REFUSED", 1), err)
        self.assertEqual(self.hook.read_bytes(), before)
        self.assertIn(str(self.runs), err)
        self.assertIn("release --all --repo", err)
        word, _, rc, err = self.guard2("install-hook", "--run-id", RUN_B, "--force")
        self.assertEqual((word, rc), ("HOOK_INSTALLED", 0), err)
        self.assertIn(str(self.runs2), self.hook.read_text())

    def test_install_hook_again_under_the_same_runs_root_is_allowed(self):
        self.assertEqual(self.guard("install-hook", "--run-id", RUN)[0], "HOOK_INSTALLED")

    def test_a_hook_without_an_embedded_root_is_removed_as_before(self):
        text = self.hook.read_text()
        old = re.sub(r"if \[ -z.*?\nfi\n", "", text, flags=re.S)
        old = old.replace("export SHIP_LOOP_RUNS_ROOT\n", "")
        self.assertNotIn("SHIP_LOOP_RUNS_ROOT=", old)
        self.hook.write_text(old)
        self.lock_b()
        word, body, rc, err = self.guard2("release", "--run-id", RUN_B)
        self.assertEqual((word, rc), ("RELEASED", 0), err)
        self.assertFalse(self.hook.exists())
        self.assertTrue(body["hook_removed"])


if __name__ == "__main__":
    unittest.main()
