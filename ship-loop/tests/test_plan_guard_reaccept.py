"""Acceptance debt across revisions, real hooks and a disposable runner."""
import subprocess
import time
from pathlib import Path

from test_plan_guard_review import Harness, RUN, SCRIPT, UNIT


class Reaccept(Harness):
    base_conf = Harness.base_conf + (
        'REACCEPT_LIST_COMMAND=sh "$LIST"\n'
        'REACCEPT_COMMAND=sh "$CHECK" {entry}\n'
        'STANDALONE_SETUP=echo "$PWD" >> "$STEPS"; touch prepared\n'
        'STANDALONE_RESTORE=echo restore >> "$STEPS"\n'
    )

    def setUp(self):
        super().setUp()
        self.steps = self.tmp / "steps"
        self.scratch = self.tmp / "scratch"
        self.listing = self.tmp / "list"
        self.env.update(STEPS=str(self.steps), LIST=str(self.listing), CHECK=str(self.tmp / "check"),
                        SCRATCH_DIR=str(self.scratch))
        self.listing.write_text("""
test -f docs/plan.md || exit 4
if test -z "$REACCEPT_BASE"; then
    printf '%s\\n' foo 'bar two'
else
    git diff --quiet "$REACCEPT_BASE" "$REACCEPT_REV" -- pkg/foo.go || echo foo
fi
""")
        (self.tmp / "check").write_text("""
test -f prepared && test ! -f dirty && test "$#" = 1 || exit 3
echo "$1 $(git rev-parse HEAD)"
test "$1" != "${FAIL-}"
""")
        self.base = self.git("rev-parse", "HEAD").strip()

    def pg(self, *args):
        return self.guard("reaccept", "--run-id", RUN, *args)

    def status(self):
        word, body, _, err = self.pg("--status")
        self.assertEqual(word, "REACCEPT_STATUS", err)
        return body

    def record(self, entry, rc="0"):
        log = self.tmp / "log"
        log.touch()
        result = self.pg("--record", "--rev", self.base, "--entry", entry, "--exit", rc, "--log", str(log))
        self.assertEqual(result[0], "RECORDED", result)

    def runner(self, *args):
        return subprocess.run([SCRIPT.parent.parent / "tools/bin/reaccept", "--run-id", RUN, *args],
                              env=self.env, cwd=self.repo, text=True, capture_output=True)

    def test_invalidation(self):
        self.assertEqual(self.status()["owed"], ["foo", "bar two"])
        self.record("foo")
        self.record("bar two")
        self.write("docs/other", "unrelated")
        self.commit("docs")
        self.assertEqual(self.status()["owed"], [], "unaffected passes lost")
        self.write("pkg/foo.go", "changed")
        self.commit("edit")
        self.assertEqual(self.status()["owed"], ["foo"], "affected pass reused")
        self.assertEqual(self.status()["last"]["foo"]["rev"], self.base)
        self.git("checkout", "-q", "--orphan", "other")
        self.commit("unrelated root")
        self.assertEqual(self.status()["owed"], ["foo", "bar two"], "borrowed a non-ancestor pass")

    def test_waiver(self):
        self.assertNotEqual(self.pg("--waive", "foo", "--rev", self.base, "--reason", " ")[2], 0)
        self.assertEqual(self.pg("--waive", "foo", "--rev", self.base, "--reason", "urgent")[0], "WAIVED")
        self.assertEqual(self.log_entries()[-1]["because"], "urgent")
        audit = self.guard("audit", "--run-id", RUN)[1]
        self.assertEqual(audit["reaccept_waivers"][0]["entry"], "foo")
        self.write("docs/other", "unrelated")
        self.commit("docs")
        self.assertEqual(self.status()["owed"], ["bar two"])
        self.write("pkg/foo.go", "changed")
        self.commit("edit")
        self.assertIn("foo", self.status()["owed"], "waiver outlived affected change")

    def test_list_errors(self):
        self.record("foo")
        self.write("docs/other", "change")
        self.commit("docs")
        for cmd in ("exit 0", "echo foo; exit 1", 'echo foo; test -z "$REACCEPT_BASE"'):
            self.listing.write_text(cmd)
            self.assertEqual(self.pg("--status")[0], "REFUSED", "invalid list accepted: " + cmd)
        self.conf("REACCEPT_COMMAND=echo {entry}\n")
        self.assertEqual(self.pg("--status")[0], "REFUSED")

    def test_runner(self):
        self.write("dirty", "local")
        self.env["FAIL"] = "foo"
        result = self.runner()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(len(result.stdout.splitlines()), 2, "stopped after first failure")
        setup, restore = self.steps.read_text().splitlines()
        self.assertTrue(setup.startswith(str(self.scratch) + "/"))
        self.assertEqual(restore, "restore")
        self.assertFalse(list(self.scratch.iterdir()), "leaked scratch tree")
        self.assertEqual(len(self.git("worktree", "list").splitlines()), 1)
        status = self.status()
        self.assertEqual(status["owed"], ["foo"], "failed entry cleared")
        for entry in status["entries"]:
            log = Path(status["last"][entry]["log"])
            self.assertIn(self.runs / RUN, log.parents)
            self.assertEqual(log.read_text().strip(), entry + " " + self.base)
        self.env.pop("FAIL")
        self.assertEqual(len(self.runner().stdout.splitlines()), 1)
        self.assertEqual(self.status()["owed"], [])
        self.assertEqual(self.runner().stdout, "")
        self.assertEqual(len(self.steps.read_text().splitlines()), 4, "setup ran with nothing owed")
        self.assertEqual(len(self.runner("--all", "--entry", "bar two").stdout.splitlines()), 1)
        self.assertEqual(len(self.runner("--all", "--entry", "foo", "--entry", "bar two").stdout.splitlines()), 2)
        self.record("foo", "7")
        self.assertEqual(self.status()["owed"], ["foo"], "failure hidden by older pass")
        self.assertNotEqual(self.runner("--entry", "unknown").returncode, 0)

    def test_setup_failure(self):
        self.env["STANDALONE_SETUP"] = "exit 9"
        self.assertNotEqual(self.runner().returncode, 0)
        self.assertFalse(list(self.scratch.iterdir()))
        self.assertEqual(self.steps.read_text(), "restore\n")
        self.assertFalse(self.manifest().get("reaccept"))

    def test_interrupt_cleanup(self):
        (self.tmp / "check").write_text('touch "$STEPS.ready"; sleep 60\n')
        with subprocess.Popen([SCRIPT.parent.parent / "tools/bin/reaccept", "--run-id", RUN],
                              env=self.env, cwd=self.repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                deadline = time.monotonic() + 10
                while not self.steps.with_suffix(".ready").exists():
                    self.assertIsNone(proc.poll())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.05)
            finally:
                proc.terminate()
                proc.communicate(timeout=10)
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(list(self.scratch.iterdir()))
        self.assertEqual(len(self.git("worktree", "list").splitlines()), 1)
        self.assertEqual(self.steps.read_text().splitlines()[-1], "restore")
        self.assertFalse(self.manifest().get("reaccept"))

    def test_registered_head(self):
        wt = self.tmp / "unit"
        self.git("worktree", "add", "-q", "-b", "unit", str(wt))
        self.edit_manifest(lambda man: man["unit_state"][UNIT].update(worktree=str(wt)))
        self.repo = wt
        self.write("pkg/foo.go", "unit")
        self.commit("unit edit")
        self.assertEqual(self.runner().returncode, 0)
        self.assertEqual(self.status()["rev"], self.git("rev-parse", "HEAD").strip(), "wrong checkout")
        self.assertEqual(self.status()["owed"], [])

    def test_revision(self):
        self.write("pkg/foo.go", "changed")
        self.commit("edit")
        result = self.runner("--rev", self.base)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.status()["owed"], ["foo"], "runner recorded moving HEAD")
        self.assertIn(self.base, Path(self.status()["last"]["foo"]["log"]).read_text())

    def test_gates(self):
        self.guard("install-hook", "--run-id", RUN)
        self.write("pkg/foo.go", "changed")
        self.findings([])
        token = self.verdict()[1]["commit_token"]
        args = ("commit-token", "--run-id", RUN, "--unit", UNIT)
        self.assertEqual(self.guard(*args)[0], "BLOCKED", "token bypassed debt")
        self.conf(Harness.base_conf)
        self.assertEqual(self.guard(*args)[0], "BLOCKED", "local config hid debt")
        self.conf(self.base_conf)
        self.git("add", "pkg/foo.go")
        msg = "manual\n\nPlan-Unit: U1\nShip-Token: " + token
        attempt = subprocess.run(["git", "commit", "-m", msg], cwd=self.repo, env=self.env,
                                 capture_output=True, text=True)
        self.assertNotEqual(attempt.returncode, 0, "hook bypassed debt")
        self.assertIn("foo, bar two", attempt.stderr)
        self.assertIn("reaccept --run-id " + RUN, attempt.stderr)
        self.assertEqual(self.runner().returncode, 0)
        self.assertEqual(self.guard(*args)[0], "TOKEN")
        self.git("commit", "-q", "-m", msg)
        report = self.tmp / "report"
        report.write_text("verified " * 200)
        checkpoint = ("checkpoint", "--run-id", RUN, "--area", "all", "--report", str(report))
        self.assertEqual(self.guard(*checkpoint)[0], "BLOCKED", "checkpoint bypassed debt")
        self.assertEqual(self.runner().returncode, 0)
        self.assertEqual(self.guard(*checkpoint)[2], 0)

    def test_area_entries(self):
        self.conf(self.base_conf + 'REACCEPT_AREA_ENTRIES="foo"\n')
        self.record("bar two")
        self.assertEqual(self.status()["owed"], ["foo"])
        self.assertEqual(self.status()["owed_at_commit"], [])
        self.assertEqual(self.runner().stdout, "", "slow entry ran before the area was finished")
        self.write("pkg/foo.go", "changed")
        self.findings([])
        self.verdict()
        token = ("commit-token", "--run-id", RUN, "--unit", UNIT)
        self.assertEqual(self.guard(*token)[0], "TOKEN", "slow entry held a commit")
        self.record("foo", "7")
        self.assertEqual(self.guard(*token)[0], "BLOCKED", "known failure waited for the area")
        self.assertEqual(len(self.runner("--area").stdout.splitlines()), 1)
        self.assertEqual(self.status()["owed"], [])
        self.conf(self.base_conf + "REACCEPT_AREA_ENTRIES=typo\n")
        self.assertEqual(self.pg("--status")[0], "REFUSED")

    def test_area_checkpoint(self):
        self.guard("install-hook", "--run-id", RUN)
        self.conf(self.base_conf + "REACCEPT_AREA_ENTRIES=foo\n")
        self.record("bar two")
        self.write("pkg/foo.go", "changed")
        self.findings([])
        token = self.verdict()[1]["commit_token"]
        self.git("add", "pkg/foo.go")
        self.git("commit", "-q", "-m", "unit\n\nPlan-Unit: U1\nShip-Token: " + token)
        report = self.tmp / "report"
        report.write_text("verified " * 200)
        checkpoint = ("checkpoint", "--run-id", RUN, "--area", "all", "--report", str(report))
        word, _, _, err = self.guard(*checkpoint)
        self.assertEqual(word, "BLOCKED", err)
        self.assertEqual(self.runner("--area").returncode, 0)
        self.assertEqual(self.guard(*checkpoint)[2], 0)

    def test_exceptions(self):
        self.guard("install-hook", "--run-id", RUN)
        self.write("pkg/foo.go", "fix")
        paths = self.tmp / "paths"
        paths.write_text("pkg/foo.go\n")
        fix = self.guard("fix-commit", "--run-id", RUN, "--paths-from", str(paths), "--reason", "repair")[1]
        self.assertEqual(self.guard("commit-token", "--run-id", RUN, "--unit", "FIX-1")[0], "TOKEN")
        self.commit("repair\n\n" + "\n".join(fix["trailers"]))
        self.write("pkg/foo.go", "override")
        self.guard("override", "--run-id", RUN, "--unit", UNIT, "--reason", "urgent")
        token = self.guard("commit-token", "--run-id", RUN, "--unit", UNIT)[1]["commit_token"]
        self.commit("urgent\n\nPlan-Unit: U1\nShip-Token: " + token)

    def test_budget(self):
        adapter = self.tmp / "budget"
        adapter.write_text("""#!/bin/sh
case "$1" in
  summary) echo '{"commit_minutes":4,"today_minutes":17,"slowest":["foo",4]}' ;;
  status) echo '{"recorded":["foo"],"current":["foo"],"commit_minutes":4,"today_minutes":17,"slowest":["foo",4]}' ;;
  plan) test "$REACCEPT_OWNER_REASON" = "approved final check" || { echo "over budget" >&2; exit 1; } ;;
  audit) echo '[{"reason":"approved final check"}]' ;;
  *) exit 2 ;;
esac
""")
        adapter.chmod(0o755)
        self.conf(self.base_conf + f"REACCEPT_BUDGET_SECONDS=600\nREACCEPT_BUDGET_COMMAND={adapter}\n")
        self.assertEqual(self.status()["owed"], ["bar two"])
        self.assertEqual(self.status()["tests"]["today_minutes"], 17)
        for args in ([], ["--unit", UNIT], ["--order"]):
            result = self.guard("status", "--run-id", RUN, *args)
            self.assertEqual(result[0], "STATUS", result)
            self.assertNotIn("remaining_serial_minutes", result[1])
            self.assertEqual(result[1]["tests"]["slowest"], ["foo", 4], result)
        self.assertIn("over budget", self.runner().stderr)
        self.assertFalse(self.steps.exists(), "setup ran before refusal")
        self.assertNotEqual(self.runner("--reason", " ").returncode, 0)
        run = self.runner("--reason", "approved final check")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("today_minutes", run.stderr)
        self.assertGreater(self.manifest()["reaccept"][-1]["seconds"], 0)
        self.assertEqual(self.guard("audit", "--run-id", RUN)[1]["test_budget_overrides"][0]["reason"],
                         "approved final check")
        self.assertNotEqual(self.pg("--record", "--rev", self.base, "--entry", "foo",
                                   "--exit", "0", "--log", "fake")[2], 0)

    def with_scheduler(self, foo=360, bar=300, count=0):
        self.listing.write_text("printf '%s\n' foo 'bar two'\n")
        adapter = self.tmp / "budget"
        adapter.write_text("""#!/bin/sh
case "$1" in
  summary) echo '{"remaining_seconds":600}' ;;
  status)
    key=$(git rev-parse "$2:pkg/foo.go") || exit 1
    echo '{"recorded":[],"current":[],"commit_minutes":0,"today_minutes":0,"slowest":null,
      "remaining_seconds":600,"limit_seconds":600,"expected_seconds":{"foo":%d,"bar two":%d},
      "direct_counts":{"foo":2,"bar two":%d},"direct_keys":{"foo":"'"$key"'","bar two":"unchanged"}}' ;;
  plan|area-plan) exit 0 ;;
  *) exit 2 ;;
esac
""" % (foo, bar, count))
        adapter.chmod(0o755)
        self.conf(self.base_conf + f"REACCEPT_BUDGET_SECONDS=600\nREACCEPT_BUDGET_COMMAND={adapter}\n")

    def test_rank_and_hold_deferred(self):
        self.with_scheduler(count=1)
        self.assertEqual(self.guard("status", "--run-id", RUN)[1]["remaining_serial_minutes"], 11)
        self.assertEqual(self.status()["scheduled"], ["foo"], "ignored direct changes per minute")
        result = self.runner()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("DEFERRED bar two 5.00 min (remaining", result.stderr)
        self.assertIn("scheduled 6.00 min, deferred 5.00 min", result.stderr)
        self.assertIn("ok foo ", result.stdout)
        self.assertEqual(self.status()["owed_at_commit"], [], "fast pass promoted deferred work")
        self.assertEqual(self.status()["owed"], ["bar two"])
        self.assertEqual(self.runner().stdout, "")
        self.assertIn("ok bar two ", self.runner("--area").stdout)
        self.assertEqual(self.status()["owed"], [])

    def test_area_repair_only_reopens_direct_inputs(self):
        self.with_scheduler()
        self.assertIn("indirect input", self.runner().stderr)
        self.env["FAIL"] = "bar two"
        self.assertEqual(self.runner("--area").returncode, 1)
        self.assertEqual(self.status()["owed_at_commit"], ["bar two"])
        self.env.pop("FAIL")
        self.assertIn("ok bar two ", self.runner("--area").stdout)
        self.assertEqual(self.runner("--area").stdout, "")
        self.write("pkg/foo.go", "repair")
        self.commit("repair")
        self.assertEqual(self.status()["owed"], ["foo"])
        self.assertIn("ok foo ", self.runner().stdout)
        self.assertEqual(self.status()["owed"], [])
        self.assertEqual(self.runner("--area").stdout, "")

    def test_oversize_direct_only(self):
        self.with_scheduler(foo=601, bar=900)
        self.assertEqual(self.status()["oversized"], ["foo"])
        result = self.runner()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("foo 10.02 min", result.stderr)
        self.assertIn("DEFERRED bar two 15.00 min", result.stderr)
        self.assertFalse(self.steps.exists())

    def test_deferred_gate_at_checkpoint(self):
        self.with_scheduler()
        self.assertEqual(self.runner().returncode, 0)
        self.guard("install-hook", "--run-id", RUN)
        self.write("pkg/foo.go", "changed")
        self.findings([])
        token = self.verdict()[1]["commit_token"]
        self.git("add", "pkg/foo.go")
        self.git("commit", "-q", "-m", "unit\n\nPlan-Unit: U1\nShip-Token: " + token)
        self.assertEqual(self.runner().returncode, 0)
        report = self.tmp / "report"
        report.write_text("verified " * 200)
        checkpoint = ("checkpoint", "--run-id", RUN, "--area", "all", "--report", str(report))
        self.assertEqual(self.guard(*checkpoint)[0], "BLOCKED")
        self.assertIn("ok bar two ", self.runner("--area").stdout)
        self.assertEqual(self.guard(*checkpoint)[2], 0)

    def test_run_sweep_only_at_exit_and_retry(self):
        self.with_scheduler()
        self.conf((self.repo / ".plan-guard.conf").read_text() + "REACCEPT_FULL_AT=run\n")
        self.assertIn("step end", self.runner("--area").stderr)
        self.assertEqual(self.status()["owed"], ["bar two"])
        self.assertNotEqual(self.runner("--step-end").returncode, 0)
        self.guard("install-hook", "--run-id", RUN)
        self.write("pkg/foo.go", "changed")
        self.findings([])
        token = self.verdict()[1]["commit_token"]
        self.git("add", "pkg/foo.go")
        self.git("commit", "-q", "-m", "unit\n\nPlan-Unit: U1\nShip-Token: " + token)
        self.assertEqual(self.runner().returncode, 0)
        self.edit_manifest(lambda m: m["units"].update(U2=dict(m["units"][UNIT], order=2, area="exit")))
        report = self.tmp / "report"
        report.write_text("verified " * 200)
        checkpoint = ("checkpoint", "--run-id", RUN, "--report", str(report), "--area")
        self.assertEqual(self.guard(*checkpoint, "all")[2], 0)
        self.assertEqual(self.guard("status", "--run-id", RUN)[1]["deferred"]["bar two"]["minutes"], 5)
        self.assertNotEqual(self.runner("--step-end").returncode, 0)
        # Move the completed fixture unit to the last area.
        def finish(m):
            del m["units"]["U2"]
            m["units"][UNIT]["area"] = "exit"
        self.edit_manifest(finish)
        self.assertEqual(self.guard(*checkpoint, "exit")[0], "BLOCKED")
        self.env["FAIL"] = "bar two"
        self.assertEqual(self.runner("--step-end").returncode, 1)
        self.assertEqual(self.status()["owed_at_commit"], ["bar two"])
        self.env.pop("FAIL")
        retry = self.runner("--step-end")
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(len(retry.stdout.splitlines()), 1)
        self.assertEqual(self.guard(*checkpoint, "exit")[2], 0)
        self.assertEqual(self.runner("--step-end").stdout, "")
