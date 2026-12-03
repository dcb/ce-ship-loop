"""Tests for the Infection mutation adapter (scripts/mutation_adapters/infection.py):
its command (config copy, hook, arguments, deadline) and its report reading.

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
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("infection_adapter", str(HERE.parent / "scripts" / "mutation_adapters" / "infection.py"))
infection = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(infection)

CONFIG = textwrap.dedent("""\
    {
        // the project's own comments
        "$schema": "vendor/infection/infection/resources/schema.json",
        source: {directories: ["src"], excludes: ["Legacy"]},
        "timeout": 20, /* a block comment */
        "tmpDir": "var/infection",
        "logs": {"text": "infection.log"},
        "phpUnit": {"configDir": ".", "customPath": "bin/phpunit-wrapper"},
        "testFrameworkOptions": "--group=db",
        "minCoveredMsi": 90,
    }
    """)


def executable(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def row(file, line, mutator="Plus", diff="--- Original\n+++ New\n@@ @@\n-    return $a + $b;\n+    return $a - $b;\n"):
    return {"id": "x", "mutator": {"mutatorName": mutator, "originalSourceCode": "", "mutatedSourceCode": "",
                                   "originalFilePath": file, "originalStartLine": line}, "diff": diff, "processOutput": ""}


class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = self.tmp / "repo"
        self.out = self.tmp / "out"
        self.out.mkdir()
        (self.repo / "src").mkdir(parents=True)
        (self.repo / "infection.json5").write_text(CONFIG, encoding="utf-8")
        self.saved = {k: os.environ.pop(k, None) for k in ("INFECTION_CONFIG", "INFECTION_BIN", "INFECTION_TESTS")}

    def tearDown(self):
        shutil.rmtree(str(self.tmp), ignore_errors=True)
        for key, value in self.saved.items():
            if value is not None:
                os.environ[key] = value

    def hook(self, printed: str):
        executable(self.repo / "bin" / "tests-for", "#!/bin/sh\necho \"$@\" > \"%s/hook-args\"\nprintf '%%s' '%s'\n" % (self.tmp, printed))
        (self.repo / ".plan-guard.conf").write_text("CPU_BUDGET=4\nINFECTION_TESTS=bin/tests-for\n", encoding="utf-8")


class CommandTest(Repo):
    def test_problem_names_a_missing_program_then_none(self):
        self.assertIn("Infection is not installed", infection.problem(None, self.repo))
        executable(self.repo / "vendor" / "bin" / "infection", "#!/bin/sh\n")
        self.assertIsNone(infection.problem(None, self.repo))

    def test_the_run_gets_a_copy_of_the_config_with_its_tests_and_folder(self):
        self.hook("tests/api/X/ATest.php tests/api/Y")
        command = infection.command(self.repo, ["src/A.php", "src/B.php"], {"src/A.php": [3, 4], "src/B.php": [9]}, 3, 600, self.out, "ignored")
        self.assertEqual((self.tmp / "hook-args").read_text().split(), ["src/A.php", "src/B.php"])
        at = command.index("--")
        opts = dict(zip(command[2:at:2], command[3:at:2]))
        self.assertEqual((opts["--deadline"], opts["--margin"]), ("570", "30"))
        argv = command[at + 1:]
        self.assertEqual(argv[0], str(self.repo / "vendor" / "bin" / "infection"))
        self.assertIn("--threads=3", argv)
        self.assertIn("--filter=src/A.php,src/B.php", argv)
        self.assertIn("--logger-json=%s" % (self.out / "infection.json"), argv)
        self.assertIn("--with-uncovered", argv)
        config = json.loads((self.out / "infection.config.json").read_text())
        self.assertIn("--configuration=%s" % (self.out / "infection.config.json"), argv)
        root = str(self.repo.resolve())
        self.assertEqual(config["source"], {"directories": [root + "/src"], "excludes": ["Legacy"]})
        self.assertEqual(config["phpUnit"], {"configDir": root, "customPath": root + "/bin/phpunit-wrapper"})
        self.assertTrue(config["tmpDir"].startswith(root + "/var/infection/run-"), config["tmpDir"])
        self.assertEqual(opts["--tmp"], config["tmpDir"])
        self.assertEqual(config["testFrameworkOptions"], "--group=db tests/api/X/ATest.php tests/api/Y")
        self.assertNotIn("logs", config)
        self.assertNotIn("minCoveredMsi", config)
        self.assertEqual(json.loads((self.out / "changed-lines.json").read_text()), {"src/A.php": [3, 4], "src/B.php": [9]})

    def test_the_config_named_in_the_environment_wins(self):
        (self.repo / "infection-db.json5").write_text('{"source": {"directories": ["lib"]}}', encoding="utf-8")
        os.environ["INFECTION_CONFIG"] = "infection-db.json5"
        infection.command(self.repo, ["lib/A.php"], {"lib/A.php": [1]}, 1, 100, self.out, None)
        config = json.loads((self.out / "infection.config.json").read_text())
        self.assertEqual(config["source"]["directories"], [str(self.repo.resolve() / "lib")])
        self.assertEqual(config["tmpDir"], str(self.out / "tmp"))
        self.assertNotIn("testFrameworkOptions", config)

    def test_no_test_named_is_uncovered_without_a_run(self):
        self.hook("")
        command = infection.command(self.repo, ["src/A.php"], {"src/A.php": [7, 8]}, 2, 600, self.out, None)
        self.assertEqual(subprocess.run(command, stdout=subprocess.DEVNULL).returncode, 0)
        self.assertEqual(infection.read_report(self.out, self.repo), {"killed": 0, "survived": [], "uncovered": [
            {"file": "src/A.php", "line": 7, "description": "no test reaches this file (INFECTION_TESTS named none)"}]})

    def test_a_failing_hook_is_a_failed_run(self):
        executable(self.repo / "bin" / "tests-for", "#!/bin/sh\necho broken >&2\nexit 3\n")
        os.environ["INFECTION_TESTS"] = "bin/tests-for"
        done = subprocess.run(infection.command(self.repo, ["src/A.php"], {"src/A.php": [1]}, 1, 60, self.out, None),
                              stdout=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(done.returncode, 2)
        self.assertIn("exited 3: broken", done.stdout)

    def test_at_the_deadline_infection_alone_gets_sigint_and_writes_its_log(self):
        # the stub stands for Infection; its child stands for a test run, which must not be interrupted
        log = json.dumps({"killed": [row("src/A.php", 3)], "escaped": [], "uncovered": []})
        child = "import signal, sys, time; signal.signal(signal.SIGINT, lambda *a: open(sys.argv[1], 'w')); time.sleep(20)"
        executable(self.repo / "vendor" / "bin" / "infection", textwrap.dedent("""\
            #!/bin/bash
            for a in "$@"; do case $a in --logger-json=*) log=${a#*=};; esac; done
            %(py)s -c "%(child)s" %(tmp)s/child-interrupted & child=$!
            sleep 30 & nap=$!
            trap 'kill $child $nap; echo '"'"'%(log)s'"'"' > "$log"; exit 0' INT
            wait $nap
            """ % {"py": sys.executable, "child": child, "tmp": self.tmp, "log": log}))
        (self.repo / "var" / "infection").mkdir(parents=True)
        command = infection.command(self.repo, ["src/A.php"], {"src/A.php": [3]}, 1, 12, self.out, None)
        command[command.index("--deadline") + 1] = "1"
        tmp = command[command.index("--tmp") + 1]
        os.makedirs(tmp)
        done = subprocess.run(command, stdout=subprocess.PIPE, universal_newlines=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(infection.read_report(self.out, self.repo), {"killed": 1, "survived": [], "uncovered": []})
        self.assertFalse((self.tmp / "child-interrupted").exists(), "a test run of Infection was sent SIGINT")
        self.assertFalse(os.path.exists(tmp), "the run's Infection folder should be removed")


    def test_without_a_log_the_reason_is_infections_error_block(self):
        executable(self.repo / "vendor" / "bin" / "infection", textwrap.dedent("""\
            #!/bin/bash
            echo "Running initial tests with PHPUnit version 13"
            echo " [ERROR] Project tests must be in a passing state before running Infection."
            echo "         bestage-run: /x/.run cannot be written" >&2
            exit 1
            """))
        command = infection.command(self.repo, ["src/A.php"], {"src/A.php": [3]}, 1, 60, self.out, None)
        done = subprocess.run(command, stdout=subprocess.PIPE, universal_newlines=True, timeout=30)
        self.assertEqual(done.returncode, 1)
        self.assertIn("Running initial tests", done.stdout, "Infection's output should still be passed on")
        with self.assertRaisesRegex(ValueError, r"no JSON log: Infection ended with exit 1 and wrote no log: \[ERROR\] Project tests must be in a passing state .* bestage-run: /x/.run cannot be written"):
            infection.read_report(self.out, self.repo)


class ReadReportTest(Repo):
    def write(self, data, changed=None):
        (self.out / "infection.json").write_text(json.dumps(data), encoding="utf-8")
        if changed is not None:
            (self.out / "changed-lines.json").write_text(json.dumps(changed), encoding="utf-8")

    def test_sites_on_changed_lines_are_sorted_into_killed_survived_and_uncovered(self):
        a = str(self.repo / "src" / "A.php")
        self.write({
            "stats": {},
            "killed": [row(a, 3), row(a, 4), row(a, 20)],
            "killedByStaticAnalysis": [row(a, 3)],
            "timeouted": [row(a, 4)],
            "errored": [row(a, 3)],
            "syntaxErrors": [row(a, 3)],
            "ignored": [row(a, 3)],
            "escaped": [row(a, 4, "GreaterThan", "--- Original\n+++ New\n@@ @@\n-if ($a > $b) {\n+if ($a >= $b) {\n"), row(a, 21)],
            "uncovered": [row(a, 3, "TrueValue", "")],
        }, {"src/A.php": [3, 4]})
        self.assertEqual(infection.read_report(self.out, self.repo), {
            "killed": 5,
            "survived": [{"file": "src/A.php", "line": 4, "description": "GreaterThan: if ($a > $b) { -> if ($a >= $b) {"}],
            "uncovered": [{"file": "src/A.php", "line": 3, "description": "TrueValue"}],
        })

    def test_without_changed_lines_every_site_counts(self):
        self.write({"killed": [row("src/B.php", 1)], "escaped": [row(str(self.repo / "src" / "B.php"), 2)], "uncovered": []})
        report = infection.read_report(self.out, self.repo)
        self.assertEqual(report["killed"], 1)
        self.assertEqual(report["survived"], [{"file": "src/B.php", "line": 2, "description": "Plus: return $a + $b; -> return $a - $b;"}])

    def test_no_log_is_an_error_that_says_why_infection_was_stopped(self):
        (self.out / "abort.txt").write_text("the service does not answer\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "no JSON log: the service does not answer"):
            infection.read_report(self.out, self.repo)

    def test_two_long_mutants_of_one_line_keep_two_names(self):
        line = "$total = " + " + ".join("$a" for _ in range(80)) + ";"
        one = infection._diff_words("--- a\n+++ b\n-" + line + "\n+" + line.replace("+", "-", 1) + "\n")
        two = infection._diff_words("--- a\n+++ b\n-" + line + "\n+" + line[::-1].replace("+", "-", 1)[::-1] + "\n")
        self.assertNotEqual(one, two)
        self.assertLessEqual(len(one), 160)
        self.assertRegex(one, r" \.\.\. #[0-9a-f]{8}$")
        self.assertEqual(infection._diff_words("--- a\n+++ b\n-$a > $b\n+$a >= $b\n"), "$a > $b -> $a >= $b", "short text unchanged")

    def test_language_and_tests(self):
        self.assertEqual(infection.language_of("src/A.php"), "php")
        self.assertIsNone(infection.language_of("vendor/x/A.php"))
        self.assertIsNone(infection.language_of("src/a.ts"))
        self.assertTrue(infection.is_test("tests/api/X/ATest.php"))
        self.assertTrue(infection.is_test("src/FooTest.php"))
        self.assertFalse(infection.is_test("src/Testing.php"))


class WhyTest(unittest.TestCase):
    def test_a_long_block_keeps_the_lines_that_name_the_red_test(self):
        lines = [" [ERROR] Project tests must be in a passing state before running Infection."]
        lines += ["the command line and its option number %d" % i for i in range(80)]
        lines += ["== tests/api/X/ATest.php", "1) X\\ATest::testRed", "Failed asserting that two strings are identical.", "tests 4, red 1"]
        lines += ["== tests/api/X/BTest.php", "1 test triggered 1 PHP deprecation: strlen(): Passing null is deprecated"]
        lines += ["more of the output, line %d" % i for i in range(80)]
        lines += ["the last line of all"]
        said = infection._why(lines, "exit 1")
        for part in ("[ERROR] Project tests", "== tests/api/X/ATest.php", "1) X\\ATest::testRed", "Failed asserting", "tests 4, red 1", "PHP deprecation", "the last line of all"):
            self.assertIn(part, said)
        self.assertNotIn("option number 40", said)
        self.assertTrue(said.startswith("Infection ended with exit 1 and wrote no log: [ERROR]"))


if __name__ == "__main__":
    unittest.main()
