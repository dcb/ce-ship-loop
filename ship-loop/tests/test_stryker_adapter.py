"""Tests for the Stryker mutation adapter (scripts/mutation_adapters/stryker.py):
its config, its command (a fake stryker), its report reading and its reasons.

Run: python3 -m unittest discover -s ~/.claude/skills/ship-loop/tests -v
"""
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("stryker_adapter", str(HERE.parent / "scripts" / "mutation_adapters" / "stryker.py"))
stryker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(stryker)
QSPEC = importlib.util.spec_from_file_location("quality_run_for_stryker", str(HERE.parent / "scripts" / "quality-run.py"))
quality = importlib.util.module_from_spec(QSPEC)
QSPEC.loader.exec_module(quality)
STRYKER_HOME = Path(os.environ.get("STRYKER_HOME") or "/nonexistent")  # the real-Stryker tests run only when it names an install
STRYKER_CORE = STRYKER_HOME / "node_modules" / "@stryker-mutator" / "core" / "dist" / "src"
# reads [[pattern, file name], ...] on stdin; prints, for each, whether Stryker's own FileMatcher (as project-reader.js
# uses it for a `mutate` entry: the range suffix cut off by its MUTATION_RANGE_REGEX, hidden files not allowed) matches it
FILE_MATCHER_SCRIPT = """
import {FileMatcher} from '__CORE__/config/file-matcher.js';
import {MUTATION_RANGE_REGEX} from '__CORE__/fs/mutate-pattern-constants.js';
let text = ''; for await (const c of process.stdin) text += c;
console.log(JSON.stringify(JSON.parse(text).map(([pattern, name]) => {
  const range = MUTATION_RANGE_REGEX.exec(pattern);
  return new FileMatcher(range ? range[1] : pattern, false).matches(name);
})));
"""
# reads the ignorePatterns on stdin; prints the files Stryker's own ProjectReader finds under the cwd
READER_SCRIPT = """
import {ProjectReader} from '__CORE__/fs/project-reader.js';
import fs from 'fs/promises';
let text = ''; for await (const c of process.stdin) text += c;
const reader = new ProjectReader(fs, {warn(){}, info(){}, debug(){}}, {mutate: [], tempDirName: '.stryker-tmp', ignorePatterns: JSON.parse(text),
  incremental: false, incrementalFile: 'inc.json', force: false, htmlReporter: {fileName: 'h.html'}, jsonReporter: {fileName: 'j.json'}});
console.log(JSON.stringify(await reader.resolveInputFileNames()));
"""

SOURCE = "export const add = (a, b) => a + b;\nexport const big = (a, b) => a > b;\nexport const name = 'x';\nexport const other = 1 * 2;\n"


def mutant(line, status, name="ArithmeticOperator", replacement="a - b", start=30, end=35, reason=None, to=None):
    row = {"id": str(line), "mutatorName": name, "replacement": replacement, "status": status, "static": False,
           "location": {"start": {"line": line, "column": start}, "end": {"line": to or line, "column": end}}}
    if reason:
        row["statusReason"] = reason
    return row


def report(files):
    return {"schemaVersion": "1.0", "thresholds": {"high": 80, "low": 60}, "projectRoot": "/repo", "files": files}


def executable(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def fake_stryker(home: Path, body: str):
    """A Stryker that writes `body` as its JSON report, named in the config it is given (its last argument)."""
    executable(home / "node_modules" / ".bin" / "stryker", textwrap.dedent("""\
        #!/bin/bash
        echo "args: $*"
        %(py)s -c "import json, sys; open(json.load(open(sys.argv[-1]))['jsonReporter']['fileName'], 'w').write(sys.argv[1])" '%(body)s' "${@: -1}"
        """) % {"py": sys.executable, "body": body})


class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = self.tmp / "repo"
        self.out = self.tmp / "out"
        self.home = self.tmp / "tooling"
        self.out.mkdir()
        (self.repo / "node_modules" / "vitest").mkdir(parents=True)
        (self.repo / "assets").mkdir()
        (self.repo / "vite.config.ts").write_text("export default {};\n", encoding="utf-8")
        (self.repo / "assets" / "a.ts").write_text(SOURCE, encoding="utf-8")
        (self.repo / ".plan-guard.conf").write_text("STRYKER_HOME=%s\n" % self.home, encoding="utf-8")
        runner = self.home / "node_modules" / "@stryker-mutator" / "vitest-runner" / "dist" / "src" / "index.js"
        runner.parent.mkdir(parents=True)
        runner.write_text("export {};\n", encoding="utf-8")
        self.keys = ("STRYKER_HOME", "STRYKER_VITEST_CONFIG", "STRYKER_TIMEOUT_MS", "STRYKER_TIMEOUT_FACTOR", "STRYKER_IGNORE_STATIC", "STRYKER_SUFFIXES", "STRYKER_IN_PLACE")
        self.saved = {k: os.environ.pop(k, None) for k in self.keys}

    def tearDown(self):
        shutil.rmtree(str(self.tmp), ignore_errors=True)
        for key, value in self.saved.items():
            if value is not None:
                os.environ[key] = value

    def run_command(self, lines=None, width=3, budget=600, timeout=30):
        lines = lines or {"assets/a.ts": [1, 2, 3, 4]}
        command = stryker.command(self.repo, list(lines), lines, width, budget, self.out, None)
        return command, subprocess.run(command, stdout=subprocess.PIPE, universal_newlines=True, timeout=timeout)


class ProblemTest(Repo):
    def test_it_names_what_is_missing_then_nothing(self):
        (self.repo / ".plan-guard.conf").unlink()
        self.assertIn("STRYKER_HOME is not set", stryker.problem(None, self.repo))
        (self.repo / ".plan-guard.conf").write_text("STRYKER_HOME=%s\n" % self.home, encoding="utf-8")
        self.assertIn("is not installed in %s" % self.home, stryker.problem(None, self.repo))
        fake_stryker(self.home, "{}")
        (self.repo / "vite.config.ts").unlink()
        self.assertIn("no vitest or vite config", stryker.problem(None, self.repo))
        (self.repo / "vitest.config.mts").write_text("export default {};\n", encoding="utf-8")
        shutil.rmtree(str(self.repo / "node_modules" / "vitest"))
        self.assertIn("vitest is not in", stryker.problem(None, self.repo))
        (self.repo / "node_modules" / "vitest").mkdir()
        self.assertIsNone(stryker.problem(None, self.repo))

    def test_language_and_tests(self):
        for path in ("assets/a.ts", "x/b.mts", "x/c.js", "x/D.svelte", "x/e.svelte.ts"):
            self.assertTrue(stryker.language_of(path), path)
        for path in ("node_modules/x/a.js", "vendor/a.js", "x/a.d.ts", "x/a.php", "x/a.css"):
            self.assertIsNone(stryker.language_of(path), path)
        for path in ("assets/a.test.ts", "assets/a.spec.js", "assets/D.test.svelte.ts", "tests/helpers.ts", "assets/island.browser.test.ts", "src/__tests__/x.ts"):
            self.assertTrue(stryker.is_test(path), path)
        for path in ("assets/a.ts", "assets/latest.ts", "assets/D.svelte", "assets/testing.ts"):
            self.assertFalse(stryker.is_test(path), path)

    def test_fixtures_and_mocks_are_test_data_and_never_mutated(self):
        for path in ("assets/shared/forms/forms.fixture.ts", "assets/lockers.fixture.js", "x/data.fixtures.mts", "x/a.fixture.tsx",
                     "assets/shared/forms/fixtures/legacy.ts", "src/__fixtures__/order.ts", "src/__mocks__/api.js"):
            self.assertTrue(stryker.is_test(path), path)
        for path in ("assets/fixture.ts", "assets/fixtures.ts", "assets/fixtureLoader.ts", "assets/mocks/api.ts", "assets/a.fixture.css"):
            self.assertFalse(stryker.is_test(path), path)


    def test_suffixes_unset_takes_svelte(self):
        self.assertTrue(stryker.language_of("x/D.svelte", self.repo))

    def test_suffixes_setting_takes_only_the_listed_ends_of_names(self):
        os.environ["STRYKER_SUFFIXES"] = ".ts"
        self.assertIsNone(stryker.language_of("x/a.svelte", self.repo))
        self.assertTrue(stryker.language_of("x/b.svelte.ts", self.repo))
        self.assertTrue(stryker.language_of("x/c.ts", self.repo))
        os.environ["STRYKER_SUFFIXES"] = ".svelte"
        self.assertTrue(stryker.language_of("x/a.svelte", self.repo))
        self.assertIsNone(stryker.language_of("x/b.svelte.ts", self.repo))
        del os.environ["STRYKER_SUFFIXES"]
        (self.repo / ".plan-guard.conf").write_text("STRYKER_SUFFIXES=\".js, .svelte.ts\"\n", encoding="utf-8")
        self.assertTrue(stryker.language_of("x/b.svelte.ts", self.repo))
        self.assertIsNone(stryker.language_of("x/c.ts", self.repo))

    def test_a_suffix_without_a_dot_is_an_error_naming_the_setting(self):
        os.environ["STRYKER_SUFFIXES"] = ".ts,svelte"
        with self.assertRaisesRegex(ValueError, "STRYKER_SUFFIXES.*svelte"):
            stryker.language_of("x/a.ts", self.repo)


class ConfigTest(Repo):
    def config(self):
        return json.loads((self.out / "stryker.config.json").read_text())

    def test_the_config_has_the_files_their_lines_the_width_and_the_folders(self):
        (self.repo / "assets" / "b.svelte").write_text("<script>let a = 1;</script>\n", encoding="utf-8")
        fake_stryker(self.home, json.dumps(report({})))
        command, done = self.run_command({"assets/a.ts": [1, 2, 4, 5, 9], "assets/b.svelte": [1]}, width=5, budget=1200)
        self.assertEqual(done.returncode, 0, done.stdout)
        config = self.config()
        self.assertEqual([m.rsplit(":", 1)[0] for m in config["mutate"]], ["assets/a.ts", "assets/b.svelte"])
        self.assertTrue(config["mutate"][0].startswith("assets/a.ts:1-") and config["mutate"][1].startswith("assets/b.svelte:1-"))
        self.assertEqual(config["concurrency"], 5)
        self.assertEqual(config["testRunner"], "vitest")
        self.assertEqual(config["coverageAnalysis"], "perTest")
        self.assertEqual(config["vitest"], {"configFile": "vite.config.ts"}, "the sandbox copy's config, named relative to the copy")
        self.assertEqual(config["plugins"], [str(self.home / "node_modules/@stryker-mutator/vitest-runner/dist/src/index.js")])
        self.assertEqual(config["reporters"][0], "json")
        self.assertEqual(config["jsonReporter"], {"fileName": str(self.out / "stryker-report.json")})
        self.assertEqual(config["tempDirName"], str(self.out / "tmp"))
        self.assertEqual(config["timeoutMS"], 10000)
        self.assertEqual(config["timeoutFactor"], 2)
        self.assertFalse(config["inPlace"], "the sandbox by default: in place, other agents would see the mutants")
        self.assertNotIn("tsconfigFile", config)
        self.assertIn("args: run --logLevel info %s" % (self.out / "stryker.config.json"), done.stdout)
        self.assertEqual(json.loads((self.out / "changed-lines.json").read_text())["assets/a.ts"], [1, 2, 4, 5, 9])

    def test_settings_come_from_the_environment_or_the_conf(self):
        os.environ["STRYKER_TIMEOUT_MS"] = "2500"
        os.environ["STRYKER_TIMEOUT_FACTOR"] = "4"
        os.environ["STRYKER_IGNORE_STATIC"] = "1"
        os.environ["STRYKER_VITEST_CONFIG"] = "other.config.ts"
        (self.repo / "other.config.ts").write_text("export default {};\n", encoding="utf-8")
        stryker.command(self.repo, ["assets/a.ts"], {"assets/a.ts": [1]}, 1, 60, self.out, None)
        config = self.config()
        self.assertEqual((config["timeoutMS"], config["timeoutFactor"], config["ignoreStatic"]), (2500, 4, True))
        self.assertEqual(config["vitest"]["configFile"], "other.config.ts")

    def test_in_place_only_when_the_project_asks_and_then_the_config_is_the_projects_own(self):
        for value, expected in (("1", True), ("yes", True), ("0", False), ("", False)):
            os.environ["STRYKER_IN_PLACE"] = value
            stryker.command(self.repo, ["assets/a.ts"], {"assets/a.ts": [1]}, 1, 60, self.out, None)
            config = self.config()
            self.assertIs(config["inPlace"], expected, value)
            wanted = str((self.repo / "vite.config.ts").resolve()) if expected else "vite.config.ts"
            self.assertEqual(config["vitest"]["configFile"], wanted, value)
        del os.environ["STRYKER_IN_PLACE"]
        (self.repo / ".plan-guard.conf").write_text("STRYKER_HOME=%s\nSTRYKER_IN_PLACE=1\n" % self.home, encoding="utf-8")
        stryker.command(self.repo, ["assets/a.ts"], {"assets/a.ts": [1]}, 1, 60, self.out, None)
        self.assertTrue(self.config()["inPlace"], "read from the conf too")

    def test_a_linked_worktree_alone_does_not_turn_in_place_on(self):
        """A shared working tree can itself be a linked worktree, so the adapter never guesses privacy from git."""
        subprocess.run(["git", "init", "-q", str(self.tmp / "main")], check=True)
        subprocess.run(["git", "-C", str(self.tmp / "main"), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x"], check=True)
        subprocess.run(["git", "-C", str(self.tmp / "main"), "worktree", "add", "-q", str(self.repo / "wt")], check=True)
        self.assertFalse(stryker.in_place(self.repo / "wt"))

    def test_a_wrong_in_place_value_is_an_error_naming_the_setting(self):
        os.environ["STRYKER_IN_PLACE"] = "maybe"
        with self.assertRaisesRegex(ValueError, "STRYKER_IN_PLACE=maybe"):
            stryker.command(self.repo, ["assets/a.ts"], {"assets/a.ts": [1]}, 1, 60, self.out, None)

    def test_a_mutant_that_starts_on_a_changed_line_and_ends_on_an_unchanged_one_is_generated(self):
        """Stryker keeps a mutant only when it lies wholly inside the range, so the range runs to the end of the file."""
        stryker.command(self.repo, ["assets/a.ts"], {"assets/a.ts": [2, 3]}, 1, 60, self.out, None)
        (pattern,) = self.config()["mutate"]
        lo, hi = pattern.rsplit(":", 1)[1].split("-")
        self.assertEqual(int(lo), 2, "from the first changed line")
        self.assertGreaterEqual(int(hi), len(SOURCE.splitlines()), "to the end of the file, not to the last changed line")
        self.assertEqual(pattern.rsplit(":", 1)[0], "assets/a.ts")

    def test_one_range_per_file_even_when_the_changes_are_apart(self):
        stryker.command(self.repo, ["assets/a.ts"], {"assets/a.ts": [1, 4]}, 1, 60, self.out, None)
        self.assertEqual(len(self.config()["mutate"]), 1)
        self.assertTrue(self.config()["mutate"][0].startswith("assets/a.ts:1-"))

    def test_stryker_does_not_crawl_worktrees_and_run_output(self):
        stryker.command(self.repo, ["assets/a.ts"], {"assets/a.ts": [1]}, 1, 60, self.out, None)
        self.assertIn("/.run", self.config()["ignorePatterns"])
        self.assertIn("/target", self.config()["ignorePatterns"])

    def test_incremental_mode_is_off(self):
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        stryker.command(self.repo, ["assets/a.ts"], {"assets/a.ts": [1]}, 1, 60, self.out, None)
        config = self.config()
        self.assertFalse(config.get("incremental", False))
        self.assertNotIn("incrementalFile", config)
        self.assertFalse((self.repo / ".git" / "quality-run-incremental").exists())

    def test_glob_characters_in_a_path_are_escaped_with_character_classes_not_backslashes(self):
        name = "assets/[id]/a (1) {x} *?.ts"
        stryker.command(self.repo, [name], {name: [3]}, 1, 60, self.out, None)
        (pattern,) = self.config()["mutate"]
        path = pattern.rsplit(":", 1)[0]
        self.assertEqual(path, "assets/[[]id]/a [(]1) [{]x} [*][?].ts")
        self.assertNotIn("\\", pattern)
        # the range suffix is still read as a range
        self.assertRegex(pattern, r":3-\d+$")

    @unittest.skipUnless(STRYKER_CORE.is_dir() and shutil.which("node"), "node or STRYKER_HOME (the installed StrykerJS) is not here")
    def test_every_such_name_is_matched_by_the_real_file_matcher_with_and_without_a_range(self):
        names = ["src/routes/(app)/x.ts", "src/routes/[slug]/x.ts", "src/routes/[[opt]]/x.ts", "src/routes/[...rest]/x.ts",
                 "a*b.ts", "q?.ts", "a{b}.ts", "a{1..3}.ts", "a!b.ts", "!x.ts", "src/(a)/[b]/{c}.ts"]
        patterns = []
        for name in names:
            stryker.command(self.repo, [name, "other.ts"], {name: [4, 9], "other.ts": []}, 1, 60, self.out, None)
            patterns.append(self.config()["mutate"][0])
            patterns.append(stryker.glob_escaped(name))
        script = FILE_MATCHER_SCRIPT.replace("__CORE__", str(STRYKER_CORE))
        done = subprocess.run(["node", "--input-type=module", "-e", script], input=json.dumps(list(zip(patterns, [n for n in names for _ in (0, 1)]))),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, cwd=str(self.repo), timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        for (pattern, name), matched in zip(zip(patterns, [n for n in names for _ in (0, 1)]), json.loads(done.stdout)):
            self.assertTrue(matched, "%s (pattern %s) is not matched by Stryker's FileMatcher" % (name, pattern))

    def test_a_name_no_pattern_can_match_is_named_in_the_error(self):
        for name in ("a{b,c}.ts", "a\\b.ts"):
            self.assertTrue(stryker.unmatchable(name), name)
        for name in ("a{b}.ts", "[a,b]/x.ts", "(a)/x.ts"):
            self.assertFalse(stryker.unmatchable(name), name)
        (self.out / "stryker-report.json").write_text(json.dumps(report({})), encoding="utf-8")
        (self.out / "changed-lines.json").write_text(json.dumps({"a{b,c}.ts": [1]}), encoding="utf-8")
        (self.out / "found.txt").write_text("0", encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            stryker.read_report(self.out, self.repo)
        self.assertIn("a{b,c}.ts is a name Stryker cannot match literally", str(ctx.exception))

    def test_the_ignore_patterns_are_anchored_to_the_root(self):
        self.assertEqual(self.config_ignore(), ["/.run", "/target", "/.metrics", "/coverage"])

    @unittest.skipUnless(STRYKER_CORE.is_dir() and shutil.which("node"), "node or STRYKER_HOME (the installed StrykerJS) is not here")
    def test_a_folder_named_like_an_ignored_one_below_the_root_is_still_found(self):
        for rel in ("coverage/x.ts", "src/coverage/a.ts", "src/target/b.ts", "src/.run/c.ts", ".run/d.ts", "target/e.ts"):
            (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / rel).write_text("x", encoding="utf-8")
        script = READER_SCRIPT.replace("__CORE__", str(STRYKER_CORE))
        done = subprocess.run(["node", "--input-type=module", "-e", script], input=json.dumps(self.config_ignore()),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, cwd=str(self.repo), timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        found = sorted(os.path.relpath(f, str(self.repo.resolve())) for f in json.loads(done.stdout))
        self.assertIn("src/coverage/a.ts", found)
        self.assertIn("src/target/b.ts", found)
        self.assertIn("src/.run/c.ts", found)
        for root_only in ("coverage/x.ts", ".run/d.ts", "target/e.ts"):
            self.assertNotIn(root_only, found)

    def config_ignore(self):
        stryker.command(self.repo, ["assets/a.ts"], {"assets/a.ts": [1]}, 1, 60, self.out, None)
        return self.config()["ignorePatterns"]


class NamesAndTempTest(Repo):
    """Two mutants never share a name; in place, Stryker's temporary folder is on the project's disk."""

    def test_two_mutants_of_one_line_have_two_names_even_when_long_or_alike(self):
        long_line = "export const f = (a, b) => " + " + ".join("a" for _ in range(80)) + ";\n"
        source = long_line + "export const g = (a, b) => [a + b, a + b];\n"
        (self.repo / "assets" / "a.ts").write_text(source, encoding="utf-8")
        end = len(long_line) - 1
        rows = [mutant(1, "Survived", "ArithmeticOperator", "x", 28, end), mutant(1, "Survived", "ArithmeticOperator", "y", 28, end),
                mutant(2, "Survived", "ArithmeticOperator", "a - b", 29, 34), mutant(2, "Survived", "ArithmeticOperator", "a - b", 36, 41)]
        (self.out / "stryker-report.json").write_text(json.dumps(report({"assets/a.ts": {"language": "typescript", "source": source, "mutants": rows}})), encoding="utf-8")
        (self.out / "changed-lines.json").write_text(json.dumps({"assets/a.ts": [1, 2]}), encoding="utf-8")
        names = [s["description"] for s in stryker.read_report(self.out, self.repo)["survived"]]
        self.assertEqual(len(set(names)), 4, names)
        self.assertTrue(all(len(n) < 200 for n in names), names)
        self.assertRegex(names[0], r" \.\.\. #[0-9a-f]{8}$", "a cut name carries a hash of the whole text")

    def config(self):
        return json.loads((self.out / "stryker.config.json").read_text())

    def other_disk(self, here):
        real = os.stat
        def stat(path, *a, **k):
            result = real(path, *a, **k)
            if Path(path) == here:
                return os.stat_result((result.st_mode, result.st_ino, result.st_dev + 1) + tuple(result)[3:])
            return result
        return mock.patch.object(stryker.os, "stat", stat)

    def test_in_place_with_the_output_on_another_disk_uses_the_projects_disk(self):
        os.environ["STRYKER_IN_PLACE"] = "1"
        self.assertEqual(stryker.temp_dir(self.repo, self.out, True), self.out / "tmp", "same disk: the output folder")
        with self.other_disk(self.out):
            self.assertEqual(stryker.temp_dir(self.repo, self.out, True), self.repo.resolve() / ".stryker-tmp")
            self.assertEqual(stryker.temp_dir(self.repo, self.out, False), self.out / "tmp", "the sandbox never goes into the tree")
            command = stryker.command(self.repo, ["assets/a.ts"], {"assets/a.ts": [1]}, 1, 60, self.out, None)
        self.assertEqual(self.config()["tempDirName"], str(self.repo.resolve() / ".stryker-tmp"))
        self.assertIn("--tree-tmp", command)

    def test_the_wrapper_removes_the_tree_folder_it_made_and_keeps_one_the_project_had(self):
        os.environ["STRYKER_IN_PLACE"] = "1"
        tree_tmp = self.repo.resolve() / ".stryker-tmp"
        executable(self.home / "node_modules" / ".bin" / "stryker", textwrap.dedent("""\
            #!/bin/bash
            %(py)s -c "import json, os, sys; c = json.load(open(sys.argv[-1])); os.makedirs(os.path.join(c['tempDirName'], 'sandbox-1'), exist_ok=True); open(c['jsonReporter']['fileName'], 'w').write('{}')" "${@: -1}"
            """) % {"py": sys.executable})
        with self.other_disk(self.out):
            command = stryker.command(self.repo, ["assets/a.ts"], {"assets/a.ts": [1]}, 1, 60, self.out, None)
        subprocess.run(command, stdout=subprocess.PIPE, universal_newlines=True, timeout=30, check=True)
        self.assertFalse(tree_tmp.exists(), "made by this run: removed")
        (tree_tmp / "theirs").mkdir(parents=True)
        subprocess.run(command, stdout=subprocess.PIPE, universal_newlines=True, timeout=30, check=True)
        self.assertTrue((tree_tmp / "theirs").is_dir(), "the project's own folder stays")


class ReadReportTest(Repo):
    def write(self, files, changed=None):
        (self.out / "stryker-report.json").write_text(json.dumps(report(files)), encoding="utf-8")
        if changed is not None:
            (self.out / "changed-lines.json").write_text(json.dumps(changed), encoding="utf-8")

    def test_every_status_goes_where_the_contract_says(self):
        rows = [
            mutant(1, "Killed", reason="expected 3 to be 4"),
            mutant(1, "Timeout"),
            mutant(2, "Survived", "EqualityOperator", ">=", 30, 35),
            mutant(3, "NoCoverage", "StringLiteral", '""', 21, 24),
            mutant(1, "CompileError"),
            mutant(1, "RuntimeError"),
            mutant(2, "Ignored", reason=stryker.STATIC_REASON),
            mutant(4, "Survived"),
            mutant(1, "Pending"),
        ]
        self.write({"assets/a.ts": {"language": "typescript", "source": SOURCE, "mutants": rows}}, {"assets/a.ts": [1, 2, 3]})
        self.assertEqual(stryker.read_report(self.out, self.repo), {
            "killed": 2,
            "survived": [{"file": "assets/a.ts", "line": 2, "description": "EqualityOperator col 30: a > b -> >="}],
            "uncovered": [{"file": "assets/a.ts", "line": 3, "description": "StringLiteral col 21: 'x' -> \"\""}],
            "excluded": 2, "skipped": 1, "unfinished": 1,
        })

    def test_a_mutant_that_spans_lines_is_one_line_of_words(self):
        source = "const f = (a) => {\n  return a +\n    1;\n};\n"
        row = mutant(2, "Survived", "BlockStatement", "{}", 3, 7, to=3)
        row["location"] = {"start": {"line": 2, "column": 3}, "end": {"line": 3, "column": 7}}
        self.write({"assets/a.ts": {"source": source, "mutants": [row]}})
        site = stryker.read_report(self.out, self.repo)["survived"][0]
        self.assertEqual(site, {"file": "assets/a.ts", "line": 2, "description": "BlockStatement col 3: return a + 1; -> {}"})

    def test_without_changed_lines_every_mutant_counts_and_absolute_paths_become_relative(self):
        self.write({"/repo/assets/a.ts": {"source": SOURCE, "mutants": [mutant(4, "Survived"), mutant(1, "Killed")]}})
        found = stryker.read_report(self.out, self.repo)
        self.assertEqual(found["killed"], 1)
        self.assertEqual([s["file"] for s in found["survived"]], ["assets/a.ts"])
        self.assertEqual(found["uncovered"], [])

    def test_a_mutant_that_starts_on_a_changed_line_and_ends_on_an_unchanged_one_is_counted(self):
        source = "const f = (a, b) => {\n  if (a &&\n      b) {\n    return 1;\n  }\n};\n"
        row = mutant(2, "Survived", "ConditionalExpression", "false", 7, 13)
        row["location"] = {"start": {"line": 2, "column": 7}, "end": {"line": 3, "column": 8}}
        self.write({"assets/a.ts": {"source": source, "mutants": [row]}}, {"assets/a.ts": [2]})
        found = stryker.read_report(self.out, self.repo)
        self.assertEqual([(s["line"], s["description"]) for s in found["survived"]], [(2, "ConditionalExpression col 7: a && b -> false")])

    def test_a_mutant_that_starts_on_an_unchanged_line_is_dropped(self):
        row = mutant(3, "Survived")
        self.write({"assets/a.ts": {"source": SOURCE, "mutants": [row]}}, {"assets/a.ts": [4]})
        self.assertEqual(stryker.read_report(self.out, self.repo)["survived"], [])

    def test_a_given_file_missing_from_the_report_is_an_error_naming_it_when_stryker_skipped_a_file(self):
        self.write({"assets/a.ts": {"source": SOURCE, "mutants": [mutant(1, "Killed")]}},
                   {"assets/a.ts": [1], "assets/[id]/b.ts": [2]})
        (self.out / "found.txt").write_text("1\n", encoding="utf-8")  # Stryker found 1 file to mutate, 2 were given
        with self.assertRaisesRegex(ValueError, r"assets/\[id\]/b\.ts"):
            stryker.read_report(self.out, self.repo)

    def test_a_given_file_missing_from_the_report_is_zero_sites_when_stryker_found_every_file(self):
        """Stryker's report lists only files that have mutants: a file of types and comments is absent from it."""
        self.write({"assets/a.ts": {"source": SOURCE, "mutants": [mutant(1, "Killed")]}},
                   {"assets/a.ts": [1], "assets/types.ts": [2]})
        (self.out / "found.txt").write_text("2\n", encoding="utf-8")
        self.assertEqual(stryker.read_report(self.out, self.repo)["killed"], 1)

    def test_without_the_count_of_found_files_a_missing_file_is_an_error(self):
        self.write({"assets/a.ts": {"source": SOURCE, "mutants": [mutant(1, "Killed")]}},
                   {"assets/a.ts": [1], "assets/b.ts": [2]})
        with self.assertRaisesRegex(ValueError, "assets/b.ts"):
            stryker.read_report(self.out, self.repo)

    def test_an_ignored_mutant_is_a_survivor_unless_stryker_ignored_it_as_static(self):
        rows = [mutant(1, "Ignored", reason=stryker.STATIC_REASON),
                mutant(2, "Ignored", "EqualityOperator", ">=", 30, 35, reason="Ignored by comment"),
                mutant(3, "Ignored", "StringLiteral", '""', 21, 24)]
        self.write({"assets/a.ts": {"source": SOURCE, "mutants": rows}}, {"assets/a.ts": [1, 2, 3]})
        found = stryker.read_report(self.out, self.repo)
        self.assertEqual(found["skipped"], 1)
        self.assertEqual([(s["line"], s["description"]) for s in found["survived"]], [
            (2, "EqualityOperator col 30: a > b -> >= (ignored: Ignored by comment)"),
            (3, "StringLiteral col 21: 'x' -> \"\" (ignored: no reason given)")])

    def test_no_report_is_an_error_that_says_why(self):
        with self.assertRaisesRegex(ValueError, "wrote no JSON report$"):
            stryker.read_report(self.out, self.repo)
        (self.out / "abort.txt").write_text("the host is out of memory\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "wrote no JSON report: the host is out of memory"):
            stryker.read_report(self.out, self.repo)


class RunTest(Repo):
    def test_a_run_of_the_fake_stryker_is_read_back(self):
        fake_stryker(self.home, json.dumps(report({"assets/a.ts": {"source": SOURCE, "mutants": [
            mutant(1, "Killed"), mutant(2, "Survived"), mutant(3, "NoCoverage")]}})))
        command, done = self.run_command()
        self.assertEqual(done.returncode, 0, done.stdout)
        found = stryker.read_report(self.out, self.repo)
        self.assertEqual((found["killed"], len(found["survived"]), len(found["uncovered"])), (1, 1, 1))
        self.assertFalse((self.out / "abort.txt").exists())

    def test_without_a_report_the_reason_keeps_the_error_and_the_red_test(self):
        executable(self.home / "node_modules" / ".bin" / "stryker", textwrap.dedent("""\
            #!/bin/bash
            echo "\033[32m07:03:39 INFO Stryker\033[39m Starting"
            echo "\033[91m07:03:42 ERROR Stryker\033[39m Initial test run failed"
            for i in $(seq 1 80); do echo "stack line $i of the log that says nothing"; done
            echo "FAIL assets/shared/phone.test.ts > what a telephone dials"
            echo "AssertionError: expected [] to equal ['+40']"
            for i in $(seq 1 80); do echo "more output $i"; done
            echo "the last line of all"
            exit 1
            """))
        command, done = self.run_command()
        self.assertEqual(done.returncode, 1)
        self.assertIn("stack line 3 ", done.stdout, "Stryker's output should still be passed on")
        with self.assertRaises(ValueError) as caught:
            stryker.read_report(self.out, self.repo)
        said = str(caught.exception)
        for part in ("Stryker ended with exit 1 and wrote no report: 07:03:42 ERROR Stryker Initial test run failed",
                     "FAIL assets/shared/phone.test.ts", "AssertionError: expected [] to equal", "the last line of all"):
            self.assertIn(part, said)
        self.assertNotIn("stack line 40 ", said)
        self.assertNotIn("\x1b", said)

    def test_at_the_deadline_stryker_gets_sigint_and_the_reason_says_so(self):
        executable(self.home / "node_modules" / ".bin" / "stryker", textwrap.dedent("""\
            #!/bin/bash
            echo "\033[91mERROR Stryker\033[39m still working"
            sleep 30 & pid=$!
            trap 'kill $pid; echo restored > "%s/restored"; exit 130' INT
            wait $pid
            """ % self.tmp))
        command = stryker.command(self.repo, ["assets/a.ts"], {"assets/a.ts": [1]}, 1, 12, self.out, None)
        command[command.index("--deadline") + 1] = "1"
        command[command.index("--margin") + 1] = "1"
        done = subprocess.run(command, stdout=subprocess.PIPE, universal_newlines=True, timeout=30)
        self.assertEqual(done.returncode, 124, done.stdout)
        self.assertEqual((self.tmp / "restored").read_text().strip(), "restored")
        with self.assertRaisesRegex(ValueError, "no JSON report: Stryker ended with SIGINT at the deadline, exit 130 and wrote no report"):
            stryker.read_report(self.out, self.repo)

    def test_the_count_of_files_stryker_found_is_kept_for_the_report_reader(self):
        executable(self.home / "node_modules" / ".bin" / "stryker", textwrap.dedent("""\
            #!/bin/bash
            echo "\033[32m07:03:39 INFO Stryker\033[39m Found 1 of 812 file(s) to be mutated."
            """))
        command, done = self.run_command({"assets/a.ts": [1], "assets/[id]/b.ts": [1]})
        self.assertEqual((self.out / "found.txt").read_text().strip(), "1")

    def _hanging_stryker(self, setup_file=True):
        executable(self.home / "node_modules" / ".bin" / "stryker", textwrap.dedent("""\
            #!/bin/bash
            %s
            sleep 30 & pid=$!
            trap 'kill $pid; exit 130' INT
            wait $pid
            """ % ("echo 1 > stryker-setup-0.js; echo 1 > stryker-setup-1.js" if setup_file else "")))

    def _short_adapter(self):
        """The adapter as quality-run sees it, with the margins cut to a second so the test is short."""
        outer = self

        class Short:
            NAME = "stryker"
            read_report = staticmethod(stryker.read_report)

            @staticmethod
            def command(repo, files, changed, workers, budget, out, test_command):
                argv = stryker.command(repo, files, changed, workers, budget, out, test_command)
                argv[argv.index("--deadline") + 1] = "1"
                argv[argv.index("--margin") + 1] = "2"
                return argv
        return Short

    def test_a_run_stopped_at_the_deadline_reads_as_partial_through_quality_run(self):
        """infection.py's way: no report at the deadline, so the run outlives its budget and quality-run reads it as
        'budget ran out' (exit code None, files unreached), not as a read error."""
        self._hanging_stryker(setup_file=False)
        env = dict(os.environ)
        report, code, lines = quality.run_adapter_mutation(self._short_adapter(), self.repo, env, ["assets/a.ts"],
                                                           {"assets/a.ts": [1]}, 1, 3, None)
        self.assertIsNone(code)
        self.assertEqual((report["killed"], report["survived"], report["uncovered"]), (0, [], []))

    def test_a_killed_run_leaves_no_setup_files_in_the_tree(self):
        """The vitest runner writes stryker-setup-<n>.js into the working folder and deletes it only when it ends well."""
        self._hanging_stryker()
        before = quality.artifact_paths(self.repo, [])
        report, code, lines = quality.run_adapter_mutation(self._short_adapter(), self.repo, dict(os.environ), ["assets/a.ts"],
                                                           {"assets/a.ts": [1]}, 1, 3, None)
        self.assertIsNone(code)
        quality.remove_new_artifacts(self.repo, [], before)
        self.assertEqual(sorted(p.name for p in self.repo.glob("stryker-setup-*")), [])

    def test_a_run_that_is_killed_hard_is_cleaned_by_the_runner(self):
        (self.repo / "stryker-setup-3.js").write_text("x", encoding="utf-8")
        (self.repo / "stryker-setup.js").write_text("a file of the project", encoding="utf-8")
        quality.remove_new_artifacts(self.repo, [], set())
        self.assertFalse((self.repo / "stryker-setup-3.js").exists())
        self.assertTrue((self.repo / "stryker-setup.js").exists())

    def test_the_adapter_removes_the_setup_files_it_saw_appear_when_the_run_ends(self):
        executable(self.home / "node_modules" / ".bin" / "stryker", "#!/bin/bash\necho 1 > stryker-setup-0.js\nexit 1\n")
        (self.repo / "stryker-setup-9.js").write_text("old", encoding="utf-8")
        command = stryker.command(self.repo, ["assets/a.ts"], {"assets/a.ts": [1]}, 1, 60, self.out, None)
        subprocess.run(command, cwd=str(self.repo), stdout=subprocess.PIPE, universal_newlines=True, timeout=30)
        self.assertFalse((self.repo / "stryker-setup-0.js").exists())
        self.assertTrue((self.repo / "stryker-setup-9.js").exists(), "one that was there before is not the run's")

    def test_the_counts_of_excluded_skipped_and_unfinished_mutants_reach_the_leg(self):
        found = quality.adapter_counts({"killed": 3, "survived": [], "uncovered": [], "excluded": 2, "skipped": 1, "unfinished": 4})
        self.assertEqual(found, {"mutants_excluded": 2, "mutants_skipped": 1, "mutants_unfinished": 4})
        # an adapter whose report does not count them (Infection) leaves them out, not 0
        self.assertEqual(quality.adapter_counts({"killed": 0, "survived": [], "uncovered": []}), {})

    def test_the_counts_are_left_out_of_the_leg_for_a_report_that_gives_none(self):
        totals = {}
        quality.add_counts(totals, quality.adapter_counts({"killed": 1, "survived": [], "uncovered": []}))
        self.assertEqual(totals, {})
        quality.add_counts(totals, quality.adapter_counts({"killed": 1, "survived": [], "uncovered": [], "excluded": 2}))
        self.assertEqual(totals, {"mutants_excluded": 2})

    def test_a_cached_result_gives_the_same_counts_as_the_fresh_run(self):
        fresh = quality.adapter_result({"killed": 3, "survived": [], "uncovered": [], "excluded": 2, "skipped": 1, "unfinished": 0})
        cache = quality.ResultCache(self.out, True, None)
        cache.put("k", ["assets/a.ts"], fresh)
        fresh_totals, cached_totals = {}, {}
        quality.add_counts(fresh_totals, fresh)
        quality.add_counts(cached_totals, cache.get("k"))
        self.assertEqual(cached_totals, fresh_totals)
        self.assertEqual(cached_totals, {"mutants_excluded": 2, "mutants_skipped": 1, "mutants_unfinished": 0})
        bare = quality.adapter_result({"killed": 3, "survived": [], "uncovered": []})
        self.assertEqual(sorted(bare), ["killed", "survived", "uncovered"])


class WhyTest(unittest.TestCase):
    def test_a_long_block_keeps_the_lines_that_name_a_failure(self):
        lines = ["INFO Stryker Starting", "ERROR Stryker something broke"]
        lines += ["the stack and its line number %d" % i for i in range(80)]
        lines += ["FAIL a.test.ts > red test", "Error: boom", "WARN Sandbox cannot reset one file"]
        lines += ["more of the output, line %d" % i for i in range(80)]
        lines += ["the last line of all"]
        said = stryker._why(lines, "exit 1")
        for part in ("ERROR Stryker something broke", "FAIL a.test.ts > red test", "Error: boom", "WARN Sandbox cannot reset", "the last line of all"):
            self.assertIn(part, said)
        self.assertNotIn("line number 40", said)
        self.assertNotIn("INFO Stryker Starting", said)

    def test_a_silent_run_says_so(self):
        self.assertTrue(stryker._why([], "exit 2").endswith("it printed nothing"))


if __name__ == "__main__":
    unittest.main()
