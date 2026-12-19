"""tools/bin/ci-status against a stand-in `gh`: what counts as green, red, pending and none.

Run: python3 -m unittest discover -s ship-loop/tests -v
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "tools" / "bin" / "ci-status"

GH = """#!/bin/sh
[ -z "$GH_FAIL" ] || exit 1
case "$1 $2" in
  "run list") cat "$GH_RUNS" ;;
  "run view") cat "$GH_DIR/jobs-$3" 2>/dev/null ;;
esac
"""


def run(number, sha, conclusion="success", status="completed"):
    return {"databaseId": number, "status": status, "conclusion": conclusion, "headSha": sha,
            "url": "https://ci.example.invalid/%d" % number, "createdAt": "2026-03-01T10:%02d:00Z" % number}


class CiStatus(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ci-status-test-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        gh = self.tmp / "bin" / "gh"
        gh.parent.mkdir()
        gh.write_text(GH)
        gh.chmod(0o755)
        self.env = dict(os.environ, PATH="%s:%s" % (gh.parent, os.environ["PATH"]),
                        GH_RUNS=str(self.tmp / "runs.json"), GH_DIR=str(self.tmp))
        self.env.pop("GH_FAIL", None)

    def status(self, runs, jobs=None):
        (self.tmp / "runs.json").write_text(json.dumps(runs))
        for number, names in (jobs or {}).items():
            (self.tmp / ("jobs-%d" % number)).write_text("\n".join(names) + "\n")
        proc = subprocess.run([str(TOOL), "some-branch"], env=self.env, cwd=str(self.tmp), capture_output=True, text=True)
        return proc.returncode, (json.loads(proc.stdout) if proc.returncode == 0 else proc.stderr)

    def test_every_run_of_the_newest_commit_passed(self):
        rc, out = self.status([run(1, "aaa", "failure"), run(2, "bbb"), run(3, "bbb", "skipped")])
        self.assertEqual((rc, out["state"], out["sha"], out["failed"]), (0, "green", "bbb", []))

    def test_one_failed_run_makes_the_commit_red_and_names_its_jobs(self):
        rc, out = self.status([run(1, "aaa"), run(2, "bbb"), run(3, "bbb", "failure"), run(4, "bbb", "timed_out")],
                              {3: ["test", "gates"], 4: ["lint"]})
        self.assertEqual((rc, out["state"], out["sha"]), (0, "red", "bbb"))
        self.assertEqual(out["failed"], ["gates", "lint", "test"])
        self.assertEqual(out["url"], "https://ci.example.invalid/4")   # the newest failed run

    def test_a_commit_still_running_does_not_hide_the_red_one_before_it(self):
        rc, out = self.status([run(1, "aaa", "failure"), run(2, "bbb", None, "in_progress"), run(3, "bbb")], {1: ["test"]})
        self.assertEqual((out["state"], out["sha"], out["failed"]), ("red", "aaa", ["test"]))

    def test_a_cancelled_run_is_not_a_result(self):
        rc, out = self.status([run(1, "aaa"), run(2, "bbb", "cancelled")])
        self.assertEqual((out["state"], out["sha"]), ("green", "aaa"))
        self.assertEqual(self.status([run(1, "aaa", "cancelled")])[1]["state"], "none")

    def test_nothing_finished_and_nothing_run(self):
        self.assertEqual(self.status([run(1, "aaa", None, "queued")])[1]["state"], "pending")
        self.assertEqual(self.status([])[1], {"state": "none", "sha": "", "url": "", "failed": []})

    def test_a_gh_that_fails_is_not_an_answer(self):
        self.env["GH_FAIL"] = "1"
        rc, err = self.status([run(1, "aaa")])
        self.assertEqual(rc, 2)
        self.assertIn("gh run list failed", err)


if __name__ == "__main__":
    unittest.main()
