"""Exercise the temporary index, controller and installed hook in a real checkout."""
import subprocess

from test_plan_guard_review import Harness, RUN, SCRIPT, UNIT


class CandidateFixture(Harness):
    base_conf = Harness.base_conf + (
        "CANDIDATE_SETUP=touch prepared\n"
        "CANDIDATE_CHECK_COMMAND=sh \"$PROBE\"\n"
    )

    def setUp(self):
        super().setUp()
        self.marker = self.tmp / "calls"
        self.scratch = self.tmp / "scratch"
        self.env.update(PROBE=str(self.tmp / "probe"), CALLS=str(self.marker),
                        SCRATCH_DIR=str(self.scratch))
        (self.tmp / "probe").write_text("""
set -eu
echo "$PWD" >> "$CALLS"
test -f prepared && test ! -f ignored || exit 3
test -z "${GIT_INDEX_FILE-}"
test "$(git rev-parse HEAD)" = "$CANDIDATE_COMMIT"
test "$(git rev-parse HEAD^)" = "$CANDIDATE_BASE"
test "$(git write-tree)" = "$CANDIDATE_TREE"
test "$(git rev-parse HEAD:pkg/foo.go)" = "$(git hash-object pkg/foo.go)"
if git symbolic-ref -q HEAD; then exit 4; fi
if grep -q broken pkg/foo.go; then echo 'candidate failed here'; exit 7; fi
""")
        self.write(".git/info/exclude", "ignored\n")
        self.write("ignored", "original only")
        self.write("pkg/foo.go", "candidate\n")
        self.parent = self.git("rev-parse", "HEAD")
        self.assertEqual(self.guard("install-hook", "--run-id", RUN)[0], "HOOK_INSTALLED")
        self.findings([])
        word, body, _, err = self.verdict()
        self.assertEqual(word, "VERDICT_CLEAN", err)
        self.message = self.tmp / "message"
        self.message.write_text("test\n\nPlan-Unit: U1\nShip-Token: %s\n" % body["commit_token"])

    def ship(self, *args):
        command = args or (str(SCRIPT.parent.parent / "tools/bin/ship-commit"),
                           "--run-id", RUN, "--unit", UNIT, "--message-file", str(self.message))
        return subprocess.run(command, cwd=self.repo, env=self.env, capture_output=True, text=True)

    def manual(self):
        self.git("add", "pkg/foo.go")
        return self.ship("git", "commit", "-q", "-F", str(self.message))

    def pending(self):
        # Stop just after a successful check so we can retry or change the index.
        hook = self.repo / ".git/hooks/pre-commit"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        attempt = self.ship()
        self.assertNotEqual(attempt.returncode, 0)
        self.assertIn("candidate_pass", self.manifest()["unit_state"][UNIT], attempt.stderr)
        hook.unlink()


class ReplayDiagnostic(CandidateFixture):
    base_conf = CandidateFixture.base_conf + (
        "REACCEPT_LIST_COMMAND=echo 'budget notice' >&2 && echo slow\n"
        "REACCEPT_COMMAND=true\nREACCEPT_AREA_ENTRIES=slow\n"
    )

    def test_replay_diagnostic_does_not_displace_controller_reply(self):
        result = self.ship()
        self.assertIn("budget notice", result.stderr)
        self.assertEqual(result.returncode, 0)
        self.assertRegex(result.stdout, r"^[0-9a-f]{12} 1 files\n$")
        self.assertEqual(len(self.marker.read_text().splitlines()), 1)
        self.assertEqual(self.git("rev-parse", "HEAD^"), self.parent)


class Candidate(CandidateFixture):
    def test_missing_pass(self):
        result = self.manual()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("candidate", result.stderr)

    def test_stale_tree(self):
        self.pending()
        self.write("pkg/foo.go", "different\n")
        self.assertNotEqual(self.manual().returncode, 0)

    def test_stale_command(self):
        self.pending()
        self.conf(self.base_conf.replace('sh "$PROBE"', 'false'))
        self.assertNotEqual(self.manual().returncode, 0)

    def test_stale_config(self):
        self.pending()
        self.conf(self.base_conf + "OTHER_SETTING=changed\n")
        self.assertNotEqual(self.manual().returncode, 0)

    def test_unstaged_removal_cannot_disable_indexed_command(self):
        self.conf(Harness.base_conf)
        self.assertNotEqual(self.manual().returncode, 0)

    def test_stale_parent(self):
        self.pending()
        other = self.git("commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "other").strip()
        self.git("update-ref", "HEAD", other)
        self.assertNotEqual(self.manual().returncode, 0)

    def test_exact_retry_reuses_pass(self):
        self.pending()
        result = self.ship()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.marker.read_text().splitlines()), 1)
        self.assertEqual(self.git("rev-parse", "HEAD^"), self.parent)
        self.assertEqual(self.git("show", "HEAD:pkg/foo.go"), "candidate\n")

    def test_failed_check_cleans_up_and_preserves_index(self):
        self.git("add", "pkg/foo.go")
        self.write("pkg/foo.go", "broken\n")
        result = self.ship()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("candidate failed here", result.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.parent)
        self.assertEqual(self.git("show", ":pkg/foo.go"), "candidate\n")
        self.assertTrue(self.marker.read_text().startswith(str(self.scratch) + "/"))
        self.assertFalse(list(self.scratch.iterdir()))
        self.assertEqual(len(self.git("worktree", "list").splitlines()), 1)
        self.assertNotEqual(self.manual().returncode, 0)

    def test_override_skips_check(self):
        self.write("pkg/foo.go", "broken\n")
        self.guard("override", "--run-id", RUN, "--unit", UNIT, "--reason", "emergency")
        self.message.write_text("emergency\n")
        self.assertEqual(self.ship().returncode, 0)
        self.assertFalse(self.marker.exists())

    def fix(self, *args):
        paths = self.tmp / "paths"
        paths.write_text("pkg/foo.go\n")
        word, fix, _, err = self.guard("fix-commit", "--run-id", RUN, "--paths-from", str(paths),
                                      "--reason", "fix shared paths", *args)
        self.assertEqual(word, "FIX_TOKEN", err)
        self.message.write_text("driver\n\n" + "\n".join(fix["trailers"]) + "\n")
        return fix

    def ship_fix(self):
        return self.ship(str(SCRIPT.parent.parent / "tools/bin/ship-commit"), "--run-id", RUN,
                         "--unit", "FIX-1", "--message-file", str(self.message))

    def test_fix_hook_before_use(self):
        self.fix()
        attempt = self.manual()
        self.assertNotEqual(attempt.returncode, 0, "unchecked fix committed")
        self.assertIn("candidate", attempt.stderr)
        self.assertIsNone(self.manifest()["fixes"][0]["committed_at"])
        self.write("pkg/foo.go", "broken")
        self.assertIn("candidate failed here", self.ship_fix().stderr)
        self.assertIsNone(self.manifest()["fixes"][0]["committed_at"])

    def test_fix_paths(self):
        self.fix()
        self.write("other", "staged")
        self.git("add", "other")
        self.write("other", "unstaged")
        result = self.ship_fix()
        self.assertEqual(result.returncode, 0, "fix ignored recorded paths: " + result.stderr)
        self.assertEqual(self.git("diff", "--name-only", "HEAD^", "HEAD"), "pkg/foo.go\n")
        self.assertEqual(self.git("show", ":other"), "staged")
        self.assertEqual((self.repo / "other").read_text(), "unstaged")
        self.assertEqual(len(self.marker.read_text().splitlines()), 1)
        self.assertTrue(self.manifest()["fixes"][0]["committed_at"])

    def test_fix_missing_recorded_change(self):
        paths = self.tmp / "paths"
        paths.write_text("pkg/foo.go\npkg/existing_test.go\n")
        fix = self.guard("fix-commit", "--run-id", RUN, "--paths-from", str(paths), "--reason", "both")[1]
        self.message.write_text("driver\n\n" + "\n".join(fix["trailers"]) + "\n")
        result = self.ship_fix()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.marker.exists(), "inexact fix reached candidate")
        self.assertIsNone(self.manifest()["fixes"][0]["committed_at"])

    def test_fix_stale_pass(self):
        self.fix()
        hook = self.repo / ".git/hooks/pre-commit"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        self.assertNotEqual(self.ship_fix().returncode, 0)
        hook.unlink()
        self.assertIn("candidate_pass", self.manifest()["fixes"][0])
        self.write("pkg/foo.go", "changed")
        self.assertIn("candidate", self.manual().stderr)
        self.write("pkg/foo.go", "candidate\n")
        self.conf(self.base_conf + "SETTING=new\n")
        self.assertIn("candidate", self.manual().stderr)
        self.conf(self.base_conf)
        other = self.git("commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "other").strip()
        self.git("update-ref", "HEAD", other)
        self.assertIn("candidate", self.manual().stderr)

    def test_fix_emergency(self):
        self.fix("--no-candidate", "stack unavailable")
        self.assertEqual(self.ship_fix().returncode, 0)
        self.assertFalse(self.marker.exists(), "waived fix ran candidate")
        self.assertEqual(self.log_entries()[-1]["because"], "stack unavailable")
        audit = self.guard("audit", "--run-id", RUN)[1]
        self.assertEqual(audit["driver_fixes"][0]["no_candidate"], "stack unavailable")


class WithoutCheck(Harness):
    def test_unset_preserves_manual_commits(self):
        self.write("pkg/foo.go", "candidate\n")
        self.guard("install-hook", "--run-id", RUN)
        self.findings([])
        word, body, _, err = self.verdict()
        self.assertEqual(word, "VERDICT_CLEAN", err)
        self.commit("manual\n\nPlan-Unit: U1\nShip-Token: %s" % body["commit_token"])
