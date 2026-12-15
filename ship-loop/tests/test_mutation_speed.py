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

    def test_a_survivor_is_never_reused(self):
        with mock.patch.dict(os.environ, {"STUB_SURVIVE": "13"}):
            _w, first = self.run_leg()
            self.assertEqual(len(first["data"]["survived"]), 1)
            _w, second = self.run_leg()
        (call,) = self.calls()
        self.assertEqual(self.lines_of(call), "12,13,15")  # Sub measured again, Add reused
        self.assertEqual(len(second["data"]["survived"]), 1)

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


if __name__ == "__main__":
    unittest.main()
