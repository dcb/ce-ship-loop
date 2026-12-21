"""Mutation leg speed: arid lines, one mutant per line, per-function result cache, time box ordering.

The pinned mutator is replaced by a stub shell script that reports every line it is given as KILLED
(or SURVIVED for the lines in STUB_SURVIVE) and logs its arguments; the registry query is patched.
"""
import contextlib, importlib.util, io, json, os, stat, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


qr = load("quality_run_speed", "quality-run.py")
capped = load("mutator_capped_speed", "mutator_capped.py")

STUB = r'''#!/bin/bash
printf '%s\n' "$*" >>"$STUB_LOG"
printf 'cap=%s\n' "${QUALITY_RUN_MAX_PER_LINE:-}" >>"$STUB_LOG"
for a; do if [ "$a" = --scan ]; then cat "$STUB_SCAN"; exit 0; fi; done
[ -z "${STUB_HOOK:-}" ] || eval "$STUB_HOOK"
prev=; lines=
for a; do [ "$prev" = --lines ] && lines=$a; prev=$a; done
IFS=,
for n in $lines; do
  case ",${STUB_SURVIVE:-}," in *",$n,"*) echo "SURVIVED  pkg/f.go:$n x -> y" ;; *) echo "KILLED    pkg/f.go:$n x -> y" ;; esac
done
[ -z "${STUB_SURVIVE:-}" ] && exit 0 || exit 3
'''
WRAPPER_PYTHON = '#!/bin/sh\nshift\nexec "$(dirname "$0")/mutator" "$@"\n'


def go_source(v):
    return "\n".join([
        "package pkg",                                  # 1
        "",                                             # 2
        "func Add(a, b int) (int, error) {",            # 3
        "\tif a < 0 {",                                 # 4
        '\t\tslog.Info("neg", %s)' % v,                 # 5  arid: log
        '\t\treturn 0, fmt.Errorf("neg %%d", %s)' % v,  # 6  arid: error message
        "\t}",                                          # 7
        "\treturn a + b + %s, nil" % v,                 # 8
        "}",                                            # 9
        "",                                             # 10
        "func Sub(a, b int) int {",                     # 11
        "\tif b > a - %s {" % v,                        # 12
        "\t\treturn %s" % v,                            # 13
        "\t}",                                          # 14
        "\treturn a - b - %s" % v,                      # 15
        "}",                                            # 16
        "",
    ])


def pertest_map(add_src="a1", sub_src="b1", add_tests=1):
    tests = {"pkg TestSub": {"lines": list(range(11, 17)), "src_sha256": sub_src}}
    for i in range(add_tests):
        tests["pkg TestAdd%d" % i] = {"lines": list(range(3, 10)), "src_sha256": add_src}
    return {"file": "pkg/f.go", "key": "k", "tests": tests}


class CoverageSelection(unittest.TestCase):
    def test_existing_sibling_needs_matching_pins_and_explicit_paths_win(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, QUALITY_TOOLS_DIR=""):
            os.environ["SKILL_ROOT"] = tmp + "/skills"
            primary = Path(tmp + "/skills" + qr.TOOLS_SUFFIX)
            sibling = Path(tmp + "/skills.ship-loop-tools")
            self.assertEqual(qr.tools_dir(None), primary)
            (sibling / "venv/bin").mkdir(parents=True)
            (sibling / "venv/bin/python").symlink_to(sys.executable)
            assets = qr.HERE.parent / "tools"
            pins = dict(x.split("=") for x in (assets / "tools.pin").read_text().splitlines()
                        if x and not x.startswith("#"))
            state = "".join(f"{n.lower()}={pins[n+'_REF']}:{pins[n+'_SHA256']}\n"
                            for n in ("DRYER", "CRAPPER", "MUTATOR"))
            state += "requirements=" + qr.hashlib.sha256((assets / "tools.requirements.txt").read_bytes()).hexdigest()
            record = sibling / "installed.pins"
            record.write_text(state + "mismatch")
            self.assertEqual(qr.tools_dir(None), primary)
            record.write_text(state)
            self.assertEqual(qr.tools_dir(None), sibling)
            primary.mkdir()
            self.assertEqual(qr.tools_dir(None), primary)
            os.environ["QUALITY_TOOLS_DIR"] = tmp
            self.assertEqual(qr.tools_dir(None), Path(tmp))
            self.assertEqual(qr.tools_dir(str(sibling)), sibling)

    def test_only_direct_project_launcher_replaces_inferred_providers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            launcher = root / "checks" / "ship"
            launcher.parent.mkdir()
            packages = [dict(language="typescript", dir=str(root), c8=True)]
            cmd = "checks/ship kit coverage {files}"
            def problems(command):
                return qr.coverage_problems(root, packages, os.environ, command)
            self.assertTrue(problems(cmd))
            launcher.write_text("#!/bin/sh\nexit 1\n")
            self.assertTrue(problems(cmd))
            launcher.chmod(0o755)
            self.assertEqual(problems(cmd), [])
            for other in (None, "npx --yes c8 test", cmd + " || npx c8", "/bin/true"):
                self.assertIn("c8", problems(other)[0])
            packages[0]["problem"] = "broken package"
            self.assertIn("broken package", problems(cmd)[0])


class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.repo, self.tools = root / "repo", root / "tools"
        (self.repo / "pkg").mkdir(parents=True)
        (self.tools / "venv" / "bin").mkdir(parents=True)
        for name, text in (("mutator", STUB), ("python", WRAPPER_PYTHON)):
            path = self.tools / "venv" / "bin" / name
            path.write_text(text)
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
        git = lambda *a: subprocess.run(["git", "-C", str(self.repo)] + list(a), check=True, stdout=subprocess.PIPE)
        git("init", "-q")
        git("config", "user.email", "t@example.com"); git("config", "user.name", "t"); git("config", "commit.gpgsign", "false")
        (self.repo / "go.mod").write_text("module pkg\n")
        (self.repo / "pkg" / "f.go").write_text(go_source("1"))
        (self.repo / "pkg" / "f_test.go").write_text("package pkg\n")
        (self.repo / "plan.md").write_text("## Implementation Units\n\n### U1. Pkg\n**Goal** - g\n**Dependencies** - none\n**Files** - `pkg/`\n**Approach** - x\n")
        git("add", "-A"); git("commit", "-qm", "base")
        (self.repo / "pkg" / "f.go").write_text(go_source("2"))
        (root / "runs" / "r1").mkdir(parents=True)
        self.log, self.scan = root / "stub.log", root / "scan"
        self.log.write_text(""); self.scan.write_text("")
        env = {"STUB_LOG": str(self.log), "STUB_SCAN": str(self.scan), "SHIP_LOOP_RUNS_ROOT": str(root / "runs"),
               "QUALITY_RUN_FAKE_CORES": "4"}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start(); self.addCleanup(patcher.stop)
        for name, value in (("query_tool", {"files": [{"path": "pkg/f.go", "language": "go", "test": False}], "packages": [], "skip_dirs": []}),
                            ("coverage_problems", [])):
            p = mock.patch.object(qr, name, return_value=value) if name == "query_tool" else mock.patch.object(qr, name, return_value=value)
            p.start(); self.addCleanup(p.stop)

    def conf(self, **keys):
        text = "".join("%s=%s\n" % kv for kv in keys.items())
        (self.repo / ".plan-guard.conf").write_text(text)

    def map(self, **kw):
        path = self.repo / ".pertest" / "pkg"
        path.mkdir(parents=True, exist_ok=True)
        (path / "f.go.json").write_text(json.dumps(pertest_map(**kw)))

    def run_leg(self, *extra, run_id=True):
        self.log.write_text("")
        argv = ["mutation", "--repo", str(self.repo), "--unit", "U1", "--plan", str(self.repo / "plan.md"),
                "--tools-dir", str(self.tools), "--test-command", "true"] + (["--run-id", "r1"] if run_id else []) + list(extra)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            qr.main(argv)
        word, doc = out.getvalue().splitlines()[:2]
        return word, json.loads(doc)

    def calls(self):
        return [l for l in self.log.read_text().splitlines() if "--mutate-all" in l]

    def lines_of(self, call):
        return call.split("--lines ")[1].split(" ")[0]


class Performance(Repo):
    def test_failed_custom_coverage_stops_before_mutation(self):
        script = self.repo / "pkg" / "cover"
        script.write_text("#!/bin/sh\nexit 7\n")
        script.chmod(0o755)
        self.conf(COVERAGE_COMMAND="pkg/cover {files}")
        word, leg = self.run_leg()
        self.assertIn("coverage command exited 7", str(leg))
        self.assertEqual(self.calls(), [])
        self.assertEqual(qr.coverage_problems.call_args.args[-1], "pkg/cover {files}")

    def test_pilot_uses_fresh_counts_across_files_and_preserves_every_site(self):
        items = [dict(path="a", lines=[1, 2, 3]), dict(path="b", lines=[4])]
        reach = {("a", 1): 625, ("a", 2): 10, ("b", 4): 2}
        batches = qr.reach_batches(items, reach, True, 2)
        self.assertEqual([(i["path"], i["lines"], i["deferred"]) for i in batches],
                         [("b", [4], False), ("a", [2], False), ("a", [1, 3], True)])
    def test_committed_unit_uses_its_own_changes(self):
        git = lambda *a: qr.run_git(self.repo, *a).strip()
        base = git("rev-parse", "HEAD")
        git("add", "-A")
        git("commit", "-qm", "unit\n\nPlan-Unit: U1")
        unit = git("rev-parse", "HEAD")
        (self.repo / "pkg/other.go").write_text("package pkg\n")
        git("add", "-A")
        git("commit", "-qm", "later\n\nPlan-Unit: U2")
        pg = qr.load_plan_guard()
        with mock.patch.object(qr, "load_plan_guard", return_value=pg), mock.patch.object(
                pg, "load_manifest", return_value={"base_head": base}):
            word, leg = self.run_leg()
        self.assertEqual(word, "RAN", leg)
        self.assertEqual(leg["base"], unit + "^")
        self.assertEqual(leg["files"], ["pkg/f.go"])

    def test_pilot_favors_conditions_and_distinct_functions(self):
        src = "func A() {\nx = 3\nif x > 0 {\nif y > 0 {\n}\nfunc B() {\nif !ok {\n}\n"
        self.assertEqual(qr.representative_lines([2, 3, 4, 7], src, 2), [3, 7])

    def test_verified_scan_scopes_baseline_and_incomplete_scan_cannot(self):
        self.conf(MUTATION_BATCH_LINES="on", MUTATION_MAX_PER_LINE="1")
        self.scan.write_text("Scan: 1 mutation site in pkg/f.go\n  pkg/f.go:8 + -> -  [defn/Add]\n")
        with mock.patch.dict(os.environ, {"STUB_HOOK": 'echo "batch=$SHIP_MUTATION_LINES:$SHIP_MUTATION_RUN" >> "$STUB_LOG"'}):
            word, leg = self.run_leg()
        self.assertEqual(word, "RAN", leg)
        self.assertIn("batch=8:r1", self.log.read_text())
        self.scan.write_text("Scan: 4 mutation sites in pkg/f.go\n  pkg/f.go:8 + -> -  [defn/Add]\n")
        word, leg = self.run_leg("--no-cache")
        self.assertEqual((word, leg["data"]["killed"]), ("RAN", 4))

    def test_external_coverage_script_fingerprinted_without_siblings(self):
        self.assertEqual(list(qr.command_scripts(self.repo, [str(self.scan) + " {files}"])), [str(self.scan)])

    def test_watch_ref_rejects_superseded_work(self):
        git = lambda *a: qr.run_git(self.repo, *a).strip()
        git("branch", "old")
        git("add", "-A")
        git("commit", "-qm", "new")
        self.assertEqual(self.run_leg("--base", "HEAD^", "--watch-ref", "refs/heads/old")[0], "REFUSED")
        self.assertEqual(self.calls(), [])
        git("branch", "current")
        self.assertEqual(self.run_leg("--base", "HEAD^", "--watch-ref", "refs/heads/current")[0], "RAN")

    def test_probe_is_bounded_even_when_scan_is_empty(self):
        self.conf(MUTATION_MAX_PER_LINE="1")
        with mock.patch.object(qr, "tiered_lines", return_value=[(1, list(range(1, 17)))]):
            word, leg = self.run_leg("--probe")
        self.assertEqual(word, "PARTIAL", leg)
        self.assertIn("probe", leg["reason"])
        self.assertEqual(self.lines_of(self.calls()[0]), "1,2,3,4,5,6,7,8,9,10")
        self.assertEqual(len(self.calls()), 1)

    def test_no_override_or_parallel_box(self):
        import fcntl
        root = Path(os.environ["SHIP_LOOP_RUNS_ROOT"]) / "r1"
        with (root / "mutation.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(self.run_leg()[0], "REFUSED")
        self.assertEqual(self.run_leg("--budget-seconds", "3600")[0], "REFUSED")
        self.assertEqual(self.calls(), [])

    def test_retries_charge_the_same_tree(self):
        self.conf(MUTATION_TIME_BUDGET_SECONDS="30")
        self.assertEqual(self.run_leg()[0], "RAN")
        log = Path(os.environ["SHIP_LOOP_RUNS_ROOT"]) / "r1/mutation-attempts.jsonl"
        row = json.loads(log.read_text())
        self.assertEqual(row["packages"]["pkg"]["mutants"], 4)
        row["seconds"] = 31
        log.write_text(json.dumps(row) + "\n")
        self.assertEqual(self.run_leg("--accept-cost", "again")[0], "REFUSED")

    def test_only_completed_sites_are_reused_after_partial(self):
        self.conf(MUTATION_MAX_PER_LINE="1", MUTATION_PERTEST_MAP=".pertest/{file}.json")
        self.map(add_tests=10)
        self.scan.write_text("Scan: x\n  pkg/f.go:8 + -> -  [defn/Add]\n")
        with mock.patch.dict(os.environ, {"STUB_HOOK": 'case "$*" in *"--lines 8 "*) sleep 8 ;; esac'}):
            word, leg = self.run_leg("--budget-seconds", "3")
        self.assertEqual(word, "PARTIAL", leg)
        word, leg = self.run_leg()
        self.assertEqual((word, leg["reused_sites"], leg["data"]["killed"]), ("RAN", 3, 4))
        self.assertEqual([self.lines_of(c) for c in self.calls()], ["8"])


class Exclude(Repo):
    def test_an_excluded_path_is_not_mutated(self):
        self.conf(MUTATION_EXCLUDE_PATHS="pkg/*")
        word, leg = self.run_leg(run_id=False)
        self.assertEqual(word, "SKIPPED", leg)
        self.assertEqual(self.calls(), [])
        self.assertIn("MUTATION_EXCLUDE_PATHS", leg["reason"])

    def test_a_path_outside_the_globs_is_still_mutated(self):
        self.conf(MUTATION_EXCLUDE_PATHS="other/*")
        word, _leg = self.run_leg(run_id=False)
        self.assertEqual(word, "RAN")


class AridLines(Repo):
    def test_log_and_error_message_lines_are_not_mutated_but_a_comparison_is(self):
        self.scan.write_text("Scan: x\n  pkg/f.go:5 delete x  [defn/Add]\n  pkg/f.go:6 a -> b  [defn/Add]\n  pkg/f.go:6 c -> d  [defn/Add]\n")
        word, leg = self.run_leg(run_id=False)
        self.assertEqual(word, "RAN", leg)
        (call,) = self.calls()
        self.assertEqual(self.lines_of(call), "8,12,13,15")  # 5 (slog) and 6 (fmt.Errorf) left out, 12 (a comparison) kept
        self.assertEqual(leg["data"]["killed"], 4)
        self.assertEqual(leg["data"]["skipped_arid"], 3)  # sites, from the scan: never counted as killed
        self.assertEqual(sorted(leg["arid_lines"]["pkg/f.go"]), ["5", "6"])

    def test_a_project_pattern_adds_a_row(self):
        self.conf(MUTATION_ARID_PATTERNS=r"return a - b;;^\s*return \d")
        _w, leg = self.run_leg(run_id=False)
        self.assertEqual(self.lines_of(self.calls()[0]), "8,12")  # 13 and 15 matched the project's patterns

    def test_string_and_formatting_methods_are_arid(self):
        text = "package p\n\nfunc (t T) String() string {\n\treturn a + b\n}\n\nfunc F() int {\n\treturn 1 + 2\n}\n"
        rows = qr.arid_rows("p.go", {})
        self.assertEqual(sorted(qr.arid_lines("p.go", text, {4, 8}, rows)), [4])


class PerLineCap(Repo):
    def test_cap_goes_through_the_wrapper_and_is_reported(self):
        self.conf(MUTATION_MAX_PER_LINE="1")
        self.scan.write_text("Scan: x\n  pkg/f.go:8 + -> -  [defn/Add]\n  pkg/f.go:8 + -> -  [defn/Add]\n  pkg/f.go:8 + -> -  [defn/Add]\n")
        _w, leg = self.run_leg(run_id=False)
        self.assertIn("cap=1", self.log.read_text())
        self.assertEqual(leg["data"]["skipped_per_line_cap"], 2)
        self.assertEqual(leg["data"]["killed"], 4)

    def test_unset_keeps_todays_behaviour(self):
        _w, leg = self.run_leg(run_id=False)
        self.assertIn("cap=\n", self.log.read_text())
        self.assertNotIn("skipped_per_line_cap", leg["data"])

    def test_one_deterministic_mutant_per_line_boundary_and_logic_first(self):
        S = lambda line, start, original, category: type("S", (), {"line": line, "start": start, "original": original, "mutant": "m", "category": category})()
        sites = [S(1, 9, "+", "arithmetic"), S(1, 5, "1", "arithmetic"), S(1, 7, "<", "comparison"), S(2, 3, "!", "arithmetic"), S(2, 1, "-", "arithmetic")]
        kept = capped.keep_sites(sites, 1)
        self.assertEqual([(s.line, s.original) for s in kept], [(1, "<"), (2, "!")])
        self.assertEqual({id(s) for s in capped.keep_sites(list(reversed(sites)), 1)}, {id(s) for s in kept})
        self.assertEqual(len(capped.keep_sites(sites, 2)), 4)


class FunctionCache(Repo):
    def setUp(self):
        super().setUp()
        self.conf(MUTATION_PERTEST_MAP=".pertest/{file}.json")
        self.map()

    def names(self, leg, which):
        return leg["cache"]["files"]["pkg/f.go"]["functions"][which]

    def test_unchanged_function_and_tests_are_reused_and_said_so(self):
        _w, first = self.run_leg()
        self.assertEqual([self.lines_of(c) for c in self.calls()], ["8,12,13,15"])
        self.assertEqual(first["data"]["killed"], 4)
        self.assertEqual(len(self.names(first, "measured")), 2)
        word, second = self.run_leg()
        self.assertEqual(self.calls(), [])
        self.assertEqual(second["data"]["killed"], 4)
        self.assertEqual(len(self.names(second, "reused")), 2)
        self.assertTrue(second["cache"]["files"]["pkg/f.go"]["cached"])

    def test_a_changed_covering_test_remeasures_only_its_function(self):
        self.run_leg()
        self.map(sub_src="b2")
        _w, leg = self.run_leg()
        (call,) = self.calls()
        self.assertEqual(self.lines_of(call), "12,13,15")
        self.assertEqual([n.split("(")[0] for n in self.names(leg, "reused")], ["func Add"])
        self.assertEqual(leg["data"]["killed"], 4)

    def test_a_changed_function_text_remeasures_only_that_function(self):
        self.run_leg()
        path = self.repo / "pkg" / "f.go"
        path.write_text(path.read_text().replace("a - b - 2", "a - b - 3"))
        self.run_leg()
        (call,) = self.calls()
        self.assertEqual(self.lines_of(call), "12,13,15")

    def test_a_function_no_mapped_test_reaches_is_never_reused(self):
        tests = pertest_map()["tests"]
        tests.pop("pkg TestSub")  # Sub is covered only by tests of unknown coverage
        path = self.repo / ".pertest" / "pkg" / "f.go.json"
        path.write_text(json.dumps({"tests": tests}))
        self.run_leg()
        self.run_leg()
        (call,) = self.calls()
        self.assertEqual(self.lines_of(call), "12,13,15")

    def test_file_sha256_placeholder(self):
        import hashlib
        digest = hashlib.sha256(b"pkg/f.go").hexdigest()
        self.conf(MUTATION_PERTEST_MAP=".pertest/map-{file_sha256}.json")
        (self.repo / ".pertest" / ("map-%s.json" % digest)).write_text(json.dumps(pertest_map()))
        self.run_leg()
        self.run_leg()
        self.assertEqual(self.calls(), [])

    def test_a_survivor_is_reused_and_still_reported(self):
        # U12 lost two 20-minute boxes re-measuring functions whose only open sites were already known: their key (text
        # and covering tests) was unchanged, so the box never reached the files it was for.
        with mock.patch.dict(os.environ, {"STUB_SURVIVE": "13"}):
            _w, first = self.run_leg()
            self.assertEqual(len(first["data"]["survived"]), 1)
            _w, second = self.run_leg()
        self.assertEqual(self.calls(), [])
        self.assertEqual(second["data"]["survived"], first["data"]["survived"])
        self.assertEqual(second["data"]["killed"], first["data"]["killed"])

    def test_a_survivor_is_measured_again_once_its_function_changes(self):
        with mock.patch.dict(os.environ, {"STUB_SURVIVE": "13"}):
            self.run_leg()
        path = self.repo / "pkg" / "f.go"
        path.write_text(path.read_text().replace("a - b - 2", "a - b - 3"))
        _w, leg = self.run_leg()
        (call,) = self.calls()
        self.assertEqual(self.lines_of(call), "12,13,15")
        self.assertEqual(leg["data"]["survived"], [])

    def test_a_map_written_during_the_run_outlives_it(self):
        # U11, 2026-12-16: maps the test command wrote under target/ were removed with the run's other artifacts, so the
        # next run had no map, measured every function again and rebuilt the maps inside its own mutants.
        self.conf(MUTATION_PERTEST_MAP="target/pertest/{file}.json")
        src = Path(self.tmp.name) / "built.json"
        src.write_text(json.dumps(pertest_map()))
        made, junk = self.repo / "target" / "pertest" / "pkg" / "f.go.json", self.repo / "target" / "coverage" / "junk"
        hook = 'mkdir -p "%s" "%s"; cp "%s" "%s"; touch "%s"' % (made.parent, junk.parent, src, made, junk)
        with mock.patch.dict(os.environ, {"STUB_HOOK": hook}):
            self.run_leg()
        self.assertTrue(made.is_file(), "the per-test map was removed with the run's artifacts")
        self.assertFalse(junk.exists(), "a run's other artifacts are still removed")
        _w, leg = self.run_leg()
        self.assertIn("functions", leg["cache"]["files"]["pkg/f.go"])  # the next run reads the map: the per-function rule

    def test_without_a_map_the_per_file_rule_applies(self):
        self.conf()
        self.run_leg()
        self.assertEqual(len(self.calls()), 1)
        _w, leg = self.run_leg()
        self.assertEqual(self.calls(), [])
        self.assertNotIn("functions", leg["cache"]["files"]["pkg/f.go"])
        # one function's test change cannot be told apart: the whole file is measured again once its test file changes
        (self.repo / "pkg" / "f_test.go").write_text("package pkg\n// changed\n")
        self.run_leg()
        (call,) = self.calls()
        self.assertEqual(self.lines_of(call), "8,12,13,15")


class Prepare(Repo):
    def test_the_prepare_command_runs_before_each_mutator_call_outside_it(self):
        # U11, 2026-12-16: related-tests built its per-test maps inside mutator's timed baseline (163 s, not 24), so a
        # hanging mutant waited 3 x 163 s; built in a mutant instead, it ran past the mutant's timeout and counted as a kill.
        self.conf(MUTATION_PREPARE_COMMAND='echo "prepare {file}" >>"$STUB_LOG"')
        word, leg = self.run_leg(run_id=False)
        self.assertEqual(word, "RAN", leg)
        log = [l for l in self.log.read_text().splitlines() if l.startswith("prepare") or "--mutate-all" in l]
        self.assertEqual(len(log), 2, log)
        self.assertEqual(log[0], "prepare pkg/f.go")
        self.assertIn("--mutate-all", log[1])

    def test_a_failing_prepare_command_is_not_fatal(self):
        self.conf(MUTATION_PREPARE_COMMAND="false")
        word, leg = self.run_leg(run_id=False)
        self.assertEqual((word, leg["data"]["killed"]), ("RAN", 4))


class TimeBox(Repo):
    def test_sites_with_the_fewest_tests_run_first_and_the_rest_are_listed_when_the_box_ends(self):
        self.conf(MUTATION_PERTEST_MAP=".pertest/{file}.json")
        self.map(add_tests=3)  # Add is reached by 3 tests, Sub by 1
        self.scan.write_text("Scan: x\n  pkg/f.go:8 + -> -  [defn/Add]\n")
        with mock.patch.dict(os.environ, {"STUB_HOOK": 'case "$*" in *"--lines 8 "*) sleep 8 ;; esac'}):
            word, leg = self.run_leg("--budget-seconds", "3", run_id=False)
        self.assertEqual(word, "PARTIAL", leg)
        self.assertEqual([self.lines_of(c) for c in self.calls()], ["12,13,15", "8"])
        self.assertEqual(leg["data"]["killed"], 3)
        self.assertEqual(leg["data"]["unreached"], ["pkg/f.go:8 + -> -"])
        # the cost of one mutant is in the reason, so a short box is answered by a cheaper runner, not another box
        self.assertRegex(leg["reason"], r"s per mutant over 3 measured, so about \d+ more boxes .*before running another box")

    def test_the_prepare_command_spends_the_box(self):
        # U12, 2026-12-16: after a rebase the per-test maps were rebuilt inside the box, which then measured 17 mutants.
        self.conf(MUTATION_PREPARE_COMMAND="sleep 4")
        word, leg = self.run_leg("--budget-seconds", "3", run_id=False)
        self.assertEqual((word, leg["data"]["killed"]), ("PARTIAL", 0), leg)
        self.assertLess(leg["data"]["timing"]["prepare_seconds"], 4)
        self.assertEqual(self.calls(), [])

    def test_a_box_where_no_mutant_finished_says_to_time_one(self):
        with mock.patch.dict(os.environ, {"STUB_HOOK": "sleep 8"}):
            word, leg = self.run_leg("--budget-seconds", "3", run_id=False)
        self.assertEqual(word, "PARTIAL", leg)
        self.assertIn("no mutant finished inside the box: time one mutant's test command", leg["reason"])


class AridAfter(unittest.TestCase):
    """`return <zero>, err` right under `if err != nil {`: the error is non-nil there, so the zero beside it is a value no caller reads."""

    def found(self, body, wanted):
        text = "package p\n\nfunc F() (int, error) {\n%s}\n" % body
        return sorted(qr.arid_lines("p.go", text, set(wanted), qr.arid_rows("p.go", {})))

    def test_a_zero_value_beside_a_guarded_error_is_arid(self):
        body = "\tx, err := g()\n\tif err != nil {\n\t\treturn 0, err\n\t}\n\treturn x, nil\n"
        self.assertEqual(self.found(body, [6]), [6])  # line 6: the return under the guard

    def test_each_zero_literal_and_several_of_them(self):
        for ret in ("return 0, err", "return false, err", 'return "", err', "return nil, err", "return 0.0, err", "return 0, nil, err", "return nil, false, err"):
            body = "\tif err != nil {\n\t\t%s\n\t}\n\treturn 1, nil\n" % ret
            self.assertEqual(self.found(body, [5]), [5], ret)

    def test_blank_lines_between_the_guard_and_the_return_do_not_matter(self):
        body = "\tif err != nil {\n\n\t\treturn 0, err\n\t}\n\treturn 1, nil\n"
        self.assertEqual(self.found(body, [6]), [6])

    def test_a_final_return_where_err_may_be_nil_is_not_arid(self):
        body = "\tx, err := g()\n\tif x > 0 {\n\t\treturn 1, nil\n\t}\n\treturn 0, err\n"
        self.assertEqual(self.found(body, [4, 6, 7]), [])

    def test_the_guard_must_test_the_same_identifier(self):
        body = "\tif e != nil {\n\t\treturn 0, err\n\t}\n\treturn 1, nil\n"
        self.assertEqual(self.found(body, [5]), [])

    def test_the_guard_must_be_the_line_right_above(self):
        body = "\tif err != nil {\n\t\tcleanup()\n\t\treturn 0, err\n\t}\n\treturn 1, nil\n"
        self.assertEqual(self.found(body, [6]), [])

    def test_a_non_literal_value_is_not_arid(self):
        body = "\tif err != nil {\n\t\treturn n, err\n\t}\n\treturn 1, nil\n"
        self.assertEqual(self.found(body, [5]), [])
        body = "\tif err != nil {\n\t\treturn n + 0, err\n\t}\n\treturn 1, nil\n"
        self.assertEqual(self.found(body, [5]), [])

    def test_an_error_that_is_not_a_bare_identifier_is_not_arid(self):
        body = "\tif err != nil {\n\t\treturn 0, wrap(err)\n\t}\n\treturn 1, nil\n"
        self.assertEqual(self.found(body, [5]), [])

    def test_the_existing_kinds_still_match(self):
        rows = qr.arid_rows("p.go", {})
        self.assertTrue({"line", "func", "after"} <= {r[0] for r in rows})
        text = 'package p\n\nfunc F() {\n\tslog.Info("x")\n}\n'
        self.assertEqual(sorted(qr.arid_lines("p.go", text, {4}, rows)), [4])

    def test_a_change_of_the_table_changes_the_policy_digest(self):
        self.assertIn("after", json.dumps(qr.ARID_TABLE))



BASELINE_HOOK = (
    # what the pinned mutator does first: run the --test-command once in the project root (cwd), and stop when it fails
    'prev=; for a; do if [ "$prev" = --test-command ]; then sh -c "$a" >/dev/null 2>&1 || exit 2; fi; prev=$a; done; '
    'case "$*" in *"--lines 8 "*) [ -z "${STUB_SLOW8:-}" ] || sleep 8 ;; esac'
)


class BaselineCache(Repo):
    """mutator times the unmutated tree before every call; the box before U12's lost most of its 20 minutes to it, on a new HEAD each time."""

    def setUp(self):
        super().setUp()
        self.conf(MUTATION_PERTEST_MAP=".pertest/{file}.json", MUTATION_TIMEOUT_FACTOR="3")
        self.map(add_tests=3)  # two tiers: Sub (1 test) then Add (3), so a box with a short budget stops between the calls
        self.count = Path(self.tmp.name) / "baseline-count"
        self.count.write_text("")
        env = {"STUB_HOOK": BASELINE_HOOK, "STUB_SLOW8": "1"}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start(); self.addCleanup(patcher.stop)
        self.test_command = 'echo ran >>"%s"' % self.count

    def baselines(self):
        return len(self.count.read_text().splitlines())

    def box(self, *extra):
        return self.run_leg("--test-command", self.test_command, "--budget-seconds", "3", *extra)

    def commit_other_file(self, name="other.txt"):
        (self.repo / name).write_text("x")
        subprocess.run(["git", "-C", str(self.repo), "add", name], check=True)  # only this file: the unit's change to f.go stays uncommitted
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", name], check=True)

    def test_a_second_call_of_the_same_box_does_not_run_the_baseline_again(self):
        word, leg = self.box()
        self.assertEqual(word, "PARTIAL", leg)
        self.assertEqual([self.lines_of(c) for c in self.calls()], ["12,13,15", "8"])
        self.assertEqual(self.baselines(), 1)

    def test_a_new_commit_that_touches_other_files_reuses_the_baseline(self):
        self.box()
        self.assertEqual(self.baselines(), 1)
        self.commit_other_file()
        word, leg = self.box()
        self.assertEqual([self.lines_of(c) for c in self.calls()], ["12,13,15", "8"])  # the calls are made again: only their baseline is not
        # one real baseline per box (the key holds no environment: a database that is down must fail it); the rest reused
        self.assertEqual(self.baselines(), 2)
        self.assertEqual(leg["baseline"]["pkg/f.go"]["ran"], 1)
        self.assertEqual(leg["baseline"]["pkg/f.go"]["reused"], 1)

    def test_a_changed_test_file_runs_the_baseline_again(self):
        self.box()
        (self.repo / "pkg" / "f_test.go").write_text("package pkg\n// changed\n")
        _w, leg = self.box()
        self.assertEqual(self.baselines(), 2)  # the box's first call timed it again, its second used that
        self.assertEqual((leg["baseline"]["pkg/f.go"]["ran"], leg["baseline"]["pkg/f.go"]["reused"]), (1, 1))

    def test_a_changed_source_file_runs_the_baseline_again(self):
        self.box()
        path = self.repo / "pkg" / "f.go"
        path.write_text(path.read_text().replace("a + b + 2", "a + b + 3"))  # in Add: its function is measured again, Sub's is not
        self.box()
        self.assertEqual(self.baselines(), 2)

    def test_a_changed_test_command_runs_the_baseline_again(self):
        self.box()
        self.test_command += " # other"
        self.box()
        self.assertEqual(self.baselines(), 2)

    def test_a_failing_baseline_is_never_stored(self):
        self.test_command = 'echo ran >>"%s"; exit 1' % self.count
        self.assertEqual(self.box()[0], "ERROR")
        self.assertEqual(self.box()[0], "ERROR")
        self.assertEqual(self.baselines(), 2)

    def test_no_cache_runs_the_baseline_and_stores_it(self):
        self.box()
        self.box("--no-cache")
        self.assertEqual(self.baselines(), 3)  # --no-cache looks nothing up: both calls of the box time it, and store it
        self.box()
        self.assertEqual(self.baselines(), 4)  # the box's one real baseline; its second call reuses

    def test_without_a_run_state_folder_nothing_is_kept(self):
        self.run_leg("--test-command", self.test_command, "--budget-seconds", "3", run_id=False)
        self.run_leg("--test-command", self.test_command, "--budget-seconds", "3", run_id=False)
        self.assertEqual(self.baselines(), 4)  # a baseline per call, as before

    def test_the_mutants_timeout_is_still_the_factor_times_the_measured_baseline(self):
        self.box()
        first = [c for c in self.log.read_text().splitlines() if "--mutate-all" in c]
        self.box()
        second = [c for c in self.log.read_text().splitlines() if "--mutate-all" in c]
        factor = lambda call: float(call.split("--timeout-factor ")[1].split(" ")[0])
        self.assertEqual(factor(first[0]), 3.0)  # the first call times the real baseline: the configured factor
        self.assertGreater(factor(second[0]), 0)  # the stand-in baseline lasts about 1 s, the factor carries the cached time

    def test_the_wrapper_runs_the_command_for_a_mutant_and_stands_in_for_the_baseline(self):
        tmp = Path(self.tmp.name)
        mark = tmp / "mark"
        record = tmp / "record"
        cmd = 'echo ran >>"%s"' % mark
        hit = qr.baseline_command(cmd, 12.5, record)
        root, worker = tmp / "root", tmp / "root" / "target" / "mutation-workers" / "run-1" / "worker-0"
        worker.mkdir(parents=True); mark.write_text("")
        subprocess.run(["sh", "-c", hit], cwd=str(root), check=True)
        self.assertEqual(mark.read_text(), "")  # baseline: not run
        subprocess.run(["sh", "-c", hit], cwd=str(worker), check=True)
        self.assertEqual(mark.read_text(), "ran\n")  # a mutant: run
        miss = qr.baseline_command(cmd, None, record)
        subprocess.run(["sh", "-c", miss], cwd=str(root), check=True)
        self.assertEqual(mark.read_text(), "ran\nran\n")
        code, seconds = qr.read_baseline_record(record)
        self.assertEqual(code, 0)
        self.assertGreaterEqual(seconds, 0)
        failing = qr.baseline_command("exit 7", None, record)
        self.assertEqual(subprocess.run(["sh", "-c", failing], cwd=str(root)).returncode, 7)
        self.assertEqual(qr.read_baseline_record(record)[0], 7)


class PrepareOnce(Repo):
    def test_the_prepare_command_runs_once_per_file_in_a_box(self):
        self.conf(MUTATION_PERTEST_MAP=".pertest/{file}.json", MUTATION_PREPARE_COMMAND='echo "prepare {file}" >>"$STUB_LOG"')
        self.map(add_tests=3)  # two tiers: two mutator calls for the one file
        word, leg = self.run_leg(run_id=False)
        self.assertEqual(word, "RAN", leg)
        log = [l for l in self.log.read_text().splitlines() if l.startswith("prepare") or "--mutate-all" in l]
        self.assertEqual([l.split(" ")[0] for l in log], ["prepare", "--root", "--root"], log)

    def test_a_failing_prepare_is_tried_again_before_the_next_call(self):
        self.conf(MUTATION_PERTEST_MAP=".pertest/{file}.json", MUTATION_PREPARE_COMMAND='echo "prepare {file}" >>"$STUB_LOG"; exit 1')
        self.map(add_tests=3)
        self.run_leg(run_id=False)
        log = [l for l in self.log.read_text().splitlines() if l.startswith("prepare")]
        self.assertEqual(len(log), 2)


if __name__ == "__main__":
    unittest.main()


class CostGate(unittest.TestCase):
    """A box that ended partial over the per-mutant limit refuses the next box until the cost is fixed or accepted."""

    def test_gate(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "cost" / "U1.json"
            qr.cost_gate(path, 30, "")  # no box yet: runs
            qr.record_cost(path, {"seconds": 100.0, "mutants": 4}, 4, True)  # 100 s per mutant, partial
            with self.assertRaises(qr.Stop) as refused:
                qr.cost_gate(path, 30, "")
            self.assertEqual(refused.exception.word, "REFUSED")
            self.assertRaises(qr.Stop, qr.cost_gate, path, 30, "a reason")
            qr.cost_gate(path, 200, "")  # a higher project limit: runs
            qr.record_cost(path, {"seconds": 1000.0, "mutants": 0}, 4, True)  # nothing finished in the box
            self.assertRaises(qr.Stop, qr.cost_gate, path, 30, "")
            qr.record_cost(path, {"seconds": 20.0, "mutants": 4}, 4, False)  # a complete box clears it
            qr.cost_gate(path, 30, "")
            qr.record_cost(path, {"seconds": 20.0, "mutants": 4}, 1, True)  # 5 s per mutant, partial: under the limit
            qr.cost_gate(path, 30, "")
