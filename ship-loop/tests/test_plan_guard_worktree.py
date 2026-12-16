"""A driven (non-Teams) unit in its own git worktree: packet --worktree.

Run: python3 -m unittest discover -s ship-loop/tests -v
"""
import json
import subprocess
import unittest

import test_plan_guard_review as base
from test_plan_guard_review import RUN, Harness

U1, U2, U3 = "U1", "U2", "U3"

UNIT_TEMPLATE = """### {u}. Unit {u}

**Goal:** {u} does the thing
**Dependencies:** none
**Files:** `pkg/{f}.go`
**Approach:**
1. change {f}
**Test scenarios:** {u} does the thing

"""
PLAN3 = base.PLAN.split("### U1.")[0] + "".join(
    UNIT_TEMPLATE.format(u=u, f=f) for u, f in ((U1, "foo"), (U2, "bar"), (U3, "baz"))
) + "## Verification Contract" + base.PLAN.split("## Verification Contract")[1]


class Worktree(Harness):
    def setUp(self):
        saved = base.PLAN
        base.PLAN = PLAN3
        try:
            super().setUp()
        finally:
            base.PLAN = saved
        self.guard("install-hook", "--run-id", RUN)
        self.wt = self.tmp / "wt-u2"
        self.add_worktree(self.wt, "u2")

    def add_worktree(self, path, branch):
        self.git("worktree", "add", "-q", "-b", branch, str(path), "HEAD")

    def packet(self, unit, *extra):
        return self.guard("packet", "--run-id", RUN, "--unit", unit, *extra)

    def wgit(self, *args, check=True):
        proc = subprocess.run(["git", "-C", str(self.wt)] + list(args), env=self.env, capture_output=True, text=True)
        if check:
            self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc

    def verdict2(self):
        path = self.tmp / "verdict2.json"
        path.write_text(json.dumps({"unit": U2, "plan_digest": self.manifest()["plan_digest"],
                                    "verdict": "conforms", "extra_work": [], "missing_work": []}))
        self.assertEqual(self.guard("spawn", "--run-id", RUN, "--unit", U2, "--role", "review")[0], "SPAWNED")
        self.assertEqual(self.submit("verdict", path, U2)[0], "SUBMITTED")
        self.findings([], U2)
        self.assertEqual(self.read(U2)[0], "READ")
        return self.guard("verdict", "--run-id", RUN, "--unit", U2, "--file", str(path))

    def build_u2(self, text="package pkg\n"):
        self.assertEqual(self.packet(U2, "--worktree", str(self.wt))[0], "PREPARED")
        (self.wt / "pkg").mkdir(exist_ok=True)
        (self.wt / "pkg" / "bar.go").write_text(text)
        self.assertEqual(self.guard("claim", "--run-id", RUN, "--unit", U2, "--file", str(self.wt / "pkg/bar.go"))[0], "CLAIMED")

    def certify_u2(self):
        word, body, rc, err = self.verdict2()
        self.assertEqual(word, "VERDICT_CLEAN", err)
        return body["commit_token"]

    def commit_in(self, path, token, unit=U2, message="u2"):
        self.assertEqual(subprocess.run(["git", "-C", str(path), "add", "-A"], env=self.env).returncode, 0)
        return subprocess.run(
            ["git", "-C", str(path), "commit", "-q", "-m", "%s\n\nPlan-Unit: %s\nShip-Token: %s\n" % (message, unit, token)],
            env=self.env, capture_output=True, text=True)

    def test_second_unit_with_worktree_ignores_the_unit_in_the_main_checkout(self):
        self.assertEqual(self.packet(U2)[0], "IN_FLIGHT")
        word, body, rc, err = self.packet(U2, "--worktree", str(self.wt))
        self.assertEqual((word, rc), ("PREPARED", 0), err)
        self.assertEqual(self.manifest()["unit_state"][U2]["worktree"], str(self.wt))
        self.assertEqual(self.packet(U2, "--worktree", str(self.wt), "--attempt", "1")[0], "PREPARED")

    def test_a_unit_in_the_main_checkout_ignores_a_unit_in_a_worktree(self):
        self.assertEqual(self.guard("release-flight", "--run-id", RUN, "--unit", U1)[0], "RELEASED")
        self.assertEqual(self.packet(U2, "--worktree", str(self.wt))[0], "PREPARED")
        self.assertEqual(self.packet(U1)[0], "PREPARED")

    def test_worktree_is_refused_when_it_is_not_a_worktree_of_the_repository(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        other = self.tmp / "other"
        other.mkdir()
        for args in (("init", "-q"),):
            subprocess.run(["git", "-C", str(other)] + list(args), env=self.env, check=True)
        for bad in (plain, self.repo, other, self.tmp / "missing", self.repo / "pkg"):
            word, _, rc, err = self.packet(U2, "--worktree", str(bad))
            self.assertEqual((word, rc), ("REFUSED", 1), (bad, err))
            self.assertIn("git -C", err)
        self.assertIsNone(self.manifest()["unit_state"].get(U2, {}).get("worktree"))

    def test_worktree_on_the_main_branch_or_detached_is_refused(self):
        self.git("worktree", "add", "-q", "--detach", str(self.tmp / "det"), "HEAD")
        self.assertEqual(self.packet(U2, "--worktree", str(self.tmp / "det"))[0], "REFUSED")

    def test_a_different_worktree_for_the_same_unit_is_refused(self):
        self.assertEqual(self.packet(U2, "--worktree", str(self.wt))[0], "PREPARED")
        self.add_worktree(self.tmp / "wt-b", "u2b")
        word, _, _, err = self.packet(U2, "--worktree", str(self.tmp / "wt-b"))
        self.assertEqual(word, "REFUSED", err)
        self.assertIn("already has", err)

    def test_the_unit_is_worked_in_its_worktree_and_committed_there(self):
        self.build_u2()
        token = self.certify_u2()
        self.assertEqual(self.commit_in(self.wt, "0" * 64).returncode, 1)
        proc = self.commit_in(self.wt, token)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        order = self.guard("status", "--run-id", RUN, "--order")[1]["order"]
        self.assertEqual({r["unit"]: r["worktree"] for r in order}[U2], str(self.wt))

    def test_a_changed_declared_file_is_refused_in_the_worktree(self):
        self.build_u2()
        token = self.certify_u2()
        (self.wt / "pkg" / "bar.go").write_text("package pkg\n// changed after review\n")
        proc = self.commit_in(self.wt, token)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("pkg/bar.go", proc.stderr)

    def test_cherry_pick_onto_the_run_branch_is_accepted_and_audited_once(self):
        self.build_u2()
        token = self.certify_u2()
        self.assertEqual(self.commit_in(self.wt, token).returncode, 0)
        sha = self.wgit("rev-parse", "HEAD").stdout.strip()
        self.git("cherry-pick", "-n", sha)
        proc = subprocess.run(
            ["git", "-C", str(self.repo), "commit", "-q", "-m", "u2\n\nPlan-Unit: %s\nShip-Token: %s\n" % (U2, token)],
            env=self.env, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        body = self.guard("audit", "--run-id", RUN)[1]
        self.assertEqual(body["units_committed"], [U2])
        self.assertEqual((body["uncertified_content"], body["units_uncertified"]), ([], []))

    def test_a_later_unit_reuses_the_worktree_of_an_integrated_unit(self):
        self.build_u2()
        token = self.certify_u2()
        self.assertEqual(self.commit_in(self.wt, token).returncode, 0)
        sha = self.wgit("rev-parse", "HEAD").stdout.strip()
        self.git("cherry-pick", "-n", sha)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "u2\n\nPlan-Unit: %s\nShip-Token: %s\n" % (U2, token)],
                       env=self.env, check=True)
        self.assertEqual(self.packet(U3, "--worktree", str(self.wt))[0], "PREPARED")
        self.assertEqual(self.manifest()["unit_state"][U2]["stage"], "integrated")
        (self.wt / "pkg" / "baz.go").write_text("package pkg\n")
        self.assertEqual(self.guard("claim", "--run-id", RUN, "--unit", U3, "--file", str(self.wt / "pkg/baz.go"))[0], "CLAIMED")
        path = self.tmp / "verdict3.json"
        path.write_text(json.dumps({"unit": U3, "plan_digest": self.manifest()["plan_digest"],
                                    "verdict": "conforms", "extra_work": [], "missing_work": []}))
        self.assertEqual(self.guard("spawn", "--run-id", RUN, "--unit", U3, "--role", "review")[0], "SPAWNED")
        self.assertEqual(self.submit("verdict", path, U3)[0], "SUBMITTED")
        self.findings([], U3)
        self.assertEqual(self.read(U3)[0], "READ")
        word, body, _, err = self.guard("verdict", "--run-id", RUN, "--unit", U3, "--file", str(path))
        self.assertEqual(word, "VERDICT_CLEAN", err)
        proc = self.commit_in(self.wt, body["commit_token"], unit=U3, message="u3")
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_the_cap_still_counts_units_in_worktrees(self):
        self.build_u2()
        self.add_worktree(self.tmp / "wt-3", "u3")
        word, _, rc, err = self.packet(U3, "--worktree", str(self.tmp / "wt-3"))
        self.assertEqual((word, rc), ("REFUSED", 1), err)
        self.assertIn("MAX_PARALLEL_UNITS", err)


if __name__ == "__main__":
    unittest.main()
