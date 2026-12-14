"""Mutation adapter: StrykerJS with the vitest runner, for TypeScript, JavaScript and Svelte projects that choose it.

quality-run.py loads every module in this directory; the contract is in its docstring. This adapter takes the
files of its languages away from `mutator` only when the project names it in MUTATION_ADAPTERS_FIRST (quality-run.py).

Why: `mutator` starts one `npx vitest related --run <file>` per mutant. For a file that hundreds of tests import,
"related" is most of the suite, so each mutant costs minutes. Stryker instruments every mutant once (mutant
switching), keeps its vitest workers alive, and with coverageAnalysis "perTest" runs for each mutant only the tests
that execute it. Stryker's incremental mode is off on purpose: it reuses a Killed verdict when the mutant's span and the
killing test's span are unchanged, and sees nothing else (imports and helpers of the test file, fixtures, snapshots,
setup files, the config, other source files), so a kill could be carried across a change that should lose it. The quality
runner's own result cache, keyed on the content of every file the tests can reach, covers identical reruns.

Settings, each read from the environment, else from the repo's .plan-guard.conf:

- MUTATION_ADAPTERS_FIRST=stryker  (read by quality-run.py) makes this adapter take the .ts, .js and Svelte files before mutator does.
- STRYKER_HOME              the folder with Stryker installed (npm install @stryker-mutator/core
                            @stryker-mutator/vitest-runner there, outside the project; its peer range names vitest).
- STRYKER_VITEST_CONFIG     the project's vitest or vite config (default: the first of vitest.config.*, vite.config.*).
- STRYKER_TIMEOUT_MS, STRYKER_TIMEOUT_FACTOR  Stryker's timeoutMS (default 10000) and timeoutFactor (default 2).
- STRYKER_IN_PLACE=1        mutate the project's own files (Stryker's inPlace) instead of a sandbox copy. Only for a tree
                            no other agent reads while the run lasts (a certification copy): in place, other agents'
                            lint, tests and builds see the mutants. Default off: Stryker copies the project into the
                            run's output folder (tmp/, node_modules symlinked) and mutates the copy. A linked git worktree
                            is not proof of a private tree (a shared working tree can be one), so this is never guessed.
- STRYKER_IGNORE_STATIC=1   do not run static mutants (code that runs when a module loads); each of them otherwise runs
                            the whole suite.
- STRYKER_SUFFIXES            the file suffixes this adapter takes, comma-separated (".ts,.mts,.js,.svelte.ts"); matched against the end of
                            the name, so ".svelte" does not take x.svelte.ts. Default: all of SUFFIXES. Others go to the next adapter.

What a run is:

- the config: written to the run's output folder as stryker.config.json: testRunner vitest, the runner loaded from
  STRYKER_HOME by absolute path, the project's vitest config, coverageAnalysis perTest, `mutate` = each file from its
  first changed line to its end (`path:from-to`; Stryker generates a mutant only when the whole mutant lies inside the
  range, so a mutant that starts on a changed line and ends below it needs the range to run on; read_report keeps only
  the mutants that start on a changed line), with the glob characters of the path escaped (the patterns are minimatch
  globs), concurrency = the workers the runner gives, the JSON reporter writing into the
  output folder (in place with the output folder on another disk: .stryker-tmp in the project, see temp_dir), the sandbox (a copy of the project in the output folder's tmp/; the vitest config is then named relative
  to the project, so that it is the copy's config and the copy's files that are tested) or, with STRYKER_IN_PLACE=1,
  inPlace (no copy of the tree; Stryker keeps a backup in the output folder and puts the files back, the runner's own
  restore covers a killed run), no type-check edits of the source, the project's tsconfig untouched.
- the time budget: Stryker is sent SIGINT a margin before it so that it puts the files back. It writes its report only
  at the end, so a run stopped at the budget has no report: the wrapper then outlives the budget (as infection.py does),
  the runner stops it, and the run reads as partial with the files unreached, not as an error.
- the files Stryker's vitest runner writes into the working folder (stryker-setup-<n>.js) are removed when the wrapper
  ends; the runner removes them too (quality-run.py ARTIFACT_NAMES) when the wrapper itself is killed.
- the count of files Stryker found to mutate (its "Found N of M file(s) to be mutated" line) is kept in found.txt. The
  report lists only files that have mutants, so a given file that is absent from it is either one with nothing to
  mutate or one Stryker skipped; when N is lower than the files given, the absent ones are an error that names them.
- the report (mutation-testing-elements schema): Killed and Timeout = killed; Survived = survived; NoCoverage =
  uncovered; CompileError and RuntimeError = excluded (counted); Ignored by Stryker's static-mutant rule = skipped
  (counted); Ignored for any other reason (a `// Stryker disable` comment, say) = survived, the reason in the site's
  description: equivalents go through the equivalents file, not a comment. Unfinished (counted). Only mutants that start on
  a changed line count. A site's description is "<mutator> col <column>: <original> -> <replacement>", the text cut at
  160 characters with a hash of the whole, so two mutants of one line never share a name. When Stryker writes no report,
  the reason keeps its first error line and every line that names a failure.

The runner's test command is not used: the vitest runner runs the project's tests itself.

Python 3.9, standard library only.
"""
from __future__ import annotations

import collections
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

NAME = "stryker"
SUFFIXES = (".ts", ".mts", ".cts", ".tsx", ".js", ".mjs", ".cjs", ".jsx", ".svelte")
TEST_DIRS = {"test", "tests", "__tests__", "spec", "specs", "e2e", "fixtures", "__fixtures__", "__mocks__"}  # fixtures and mocks are test data: never mutated
FIXTURE_NAME = re.compile(r"\.fixtures?\.[cm]?[jt]sx?$")  # forms.fixture.ts, data.fixtures.mjs
TEST_NAME = re.compile(r"\.(test|spec|e2e)(\.svelte)?\.[cm]?[jt]sx?$|\.(test|spec)\.svelte$|\.browser\.test\.[cm]?[jt]sx?$")
CONFIG_NAMES = ("vitest.config.ts", "vitest.config.mts", "vitest.config.js", "vitest.config.mjs",
                "vite.config.ts", "vite.config.mts", "vite.config.js", "vite.config.mjs")
RUNNER = Path("node_modules") / "@stryker-mutator" / "vitest-runner" / "dist" / "src" / "index.js"
BIN = Path("node_modules") / ".bin" / "stryker"
REPORT = "stryker-report.json"
CONFIG = "stryker.config.json"
CHANGED = "changed-lines.json"
ABORT = "abort.txt"
FOUND = "found.txt"
END_OF_FILE = 1000000000
# folders Stryker must not crawl: other units' worktrees and run output change while it reads them (ENOENT in its scandir)
IGNORED_FOLDERS = ("/.run", "/target", "/.metrics", "/coverage")  # a leading slash anchors the rule to the root (project-reader.js matches "/"+entryPath)
STATIC_REASON = 'Static mutant (and "ignoreStatic" was enabled)'
SETUP_FILE = re.compile(r"^stryker-setup-\d+\.js$")
TREE_TMP = ".stryker-tmp"  # in place with the output folder on another disk: Stryker renames its backups, which fails across disks (EXDEV)
WORDS_MAX = 160
FOUND_LINE = re.compile(r"Found (\d+) of \d+ file\(s\) to be mutated")
GLOB_CHARS = re.compile(r"([\[({*?])")
KILLED = ("Killed", "Timeout")
EXCLUDED = ("CompileError", "RuntimeError")


def setting(repo: Path, key: str):
    """The environment first, then the repo's .plan-guard.conf (KEY=VALUE lines)."""
    if os.environ.get(key):
        return os.environ[key]
    conf = Path(repo) / ".plan-guard.conf"
    if not conf.is_file():
        return None
    for raw in conf.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if line.startswith(key + "="):
            value = line[len(key) + 1:].strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            return value or None
    return None



def suffixes(repo=None):
    """SUFFIXES, or the entries of STRYKER_SUFFIXES (".ts,.mts,.svelte.ts") when that is set."""
    named = setting(Path(repo), "STRYKER_SUFFIXES") if repo is not None else os.environ.get("STRYKER_SUFFIXES")
    if not named:
        return SUFFIXES
    entries = tuple(e.strip() for e in named.split(",") if e.strip())
    for entry in entries:
        if not entry.startswith("."):
            raise ValueError("STRYKER_SUFFIXES: \"%s\" does not start with \".\" (write a list such as \".ts,.mts,.svelte.ts\")" % entry)
    return entries


def language_of(path: str, repo=None):
    p = Path(path)
    if {"vendor", "node_modules"} & set(p.parts) or p.name.endswith(".d.ts"):
        return None
    if repo is None and not os.environ.get("STRYKER_SUFFIXES"):
        return "javascript" if p.suffix in SUFFIXES else None
    return "javascript" if p.name.endswith(suffixes(repo)) else None


def is_test(path: str) -> bool:
    p = Path(path)
    return bool(TEST_DIRS & set(p.parts[:-1])) or bool(TEST_NAME.search(p.name)) or bool(FIXTURE_NAME.search(p.name))


def home(repo: Path):
    named = setting(repo, "STRYKER_HOME")
    return Path(named) if named else None


def vitest_config(repo: Path):
    named = setting(repo, "STRYKER_VITEST_CONFIG")
    if named:
        return Path(repo) / named
    return next((Path(repo) / n for n in CONFIG_NAMES if (Path(repo) / n).is_file()), None)


def problem(tools, repo):
    repo = Path(repo)
    where = home(repo)
    if where is None:
        return "STRYKER_HOME is not set (the folder where @stryker-mutator/core and @stryker-mutator/vitest-runner are installed)"
    if not os.access(str(where / BIN), os.X_OK) or not (where / RUNNER).is_file():
        return "Stryker with its vitest runner is not installed in %s (npm install @stryker-mutator/core @stryker-mutator/vitest-runner there)" % where
    config = vitest_config(repo)
    if config is None or not config.is_file():
        return "no vitest or vite config in %s (STRYKER_VITEST_CONFIG names one)" % repo
    if not (repo / "node_modules" / "vitest").exists():
        return "vitest is not in %s/node_modules" % repo
    return None


def in_place(repo: Path) -> bool:
    """True only when the project asks for it (STRYKER_IN_PLACE): see the module docstring."""
    value = (setting(repo, "STRYKER_IN_PLACE") or "").strip().lower()
    if value in ("", "0", "false", "no"):
        return False
    if value in ("1", "true", "yes"):
        return True
    raise ValueError("STRYKER_IN_PLACE=%s: use 1 (mutate the project's files, for a private copy only) or 0" % value)


def temp_dir(repo: Path, out_dir: Path, here: bool) -> Path:
    """Stryker's temporary folder: the run's output folder, unless the run is in place and that folder is on another
    disk than the project. In place, Stryker moves the original files into it with rename(), which fails across disks
    (EXDEV), so it is then .stryker-tmp in the project (a private copy: in place is only for one). The sandbox stays in
    the output folder: a sandbox inside a shared tree is mutated code other agents' tools could read."""
    if here and os.stat(str(out_dir)).st_dev != os.stat(str(repo)).st_dev:
        return Path(repo).resolve() / TREE_TMP
    return Path(out_dir) / "tmp"


def short_words(text: str) -> str:
    """The site text, cut when long, with a hash of the whole text so two long mutants of one line keep two names
    (one declared equivalent must never excuse another mutant)."""
    if len(text) <= WORDS_MAX:
        return text
    return "%s ... #%s" % (text[:WORDS_MAX - 14], hashlib.sha1(text.encode("utf-8")).hexdigest()[:8])


def glob_escaped(path: str) -> str:
    """The path as a pattern for Stryker's FileMatcher that matches only itself. FileMatcher runs the pattern through
    normalizeFileName, which turns every backslash into '/', so a backslash escape breaks: a character class escapes
    instead ('[' -> '[[]', '(' -> '[(]', '{' -> '[{]', '*' -> '[*]', '?' -> '[?]'). ')', ']', '}' are literal alone."""
    return GLOB_CHARS.sub(r"[\1]", path)


def unmatchable(path: str) -> bool:
    """True for a name no pattern can match literally through FileMatcher: a backslash (normalized to '/'), or a '{' with
    a ',' (brace-expansion splits on the comma even inside a character class)."""
    return "\\" in path or ("{" in path and "," in path)


def run_config(repo: Path, files: list, changed_lines: dict, workers: int, budget_seconds: int, out_dir: Path) -> dict:
    mutate = []
    for path in files:
        lines = changed_lines.get(path) or []
        mutate.append("%s:%d-%d" % (glob_escaped(path), min(lines), END_OF_FILE) if lines else glob_escaped(path))
    here = in_place(repo)
    config_file = vitest_config(repo).resolve()
    return {
        "testRunner": "vitest",
        "plugins": [str(home(repo) / RUNNER)],
        # in the sandbox the runner's cwd is the copy: a relative name finds the copy's config, an absolute one the project's
        "vitest": {"configFile": str(config_file) if here else os.path.relpath(str(config_file), str(Path(repo).resolve()))},
        "coverageAnalysis": "perTest",
        "mutate": mutate,
        "concurrency": max(1, int(workers)),
        "inPlace": here,
        "disableTypeChecks": False,
        "reporters": ["json", "progress-append-only"],
        "jsonReporter": {"fileName": str(Path(out_dir) / REPORT)},
        "tempDirName": str(temp_dir(repo, out_dir, here)),
        "incremental": False,
        "ignorePatterns": list(IGNORED_FOLDERS),
        "timeoutMS": int(setting(repo, "STRYKER_TIMEOUT_MS") or 10000),
        "timeoutFactor": float(setting(repo, "STRYKER_TIMEOUT_FACTOR") or 2),
        "dryRunTimeoutMinutes": max(5, int(budget_seconds) // 60 + 1),
        "cleanTempDir": True,
        "ignoreStatic": (setting(repo, "STRYKER_IGNORE_STATIC") or "") in ("1", "true", "yes"),
    }


def left_mutated(repo: Path, files: list) -> str:
    """Why the project's files cannot be trusted as the originals, or ''. An in-place run that failed in its initial test
    run has been seen to leave its instrumented files in the tree, with its backup beside them: a run on top of them
    instruments them twice ('stryNS_... has already been declared') and its copies of the 'originals' are mutated code."""
    backups = sorted((Path(repo) / TREE_TMP).glob("backup-*")) if (Path(repo) / TREE_TMP).is_dir() else []
    if backups:
        return "a former in-place run left its backup in %s: its files may still be mutated; put them back from it, then delete %s" % (backups[0], TREE_TMP)
    marked = [f for f in files if (Path(repo) / f).is_file() and "stryNS_" in (Path(repo) / f).read_text(encoding="utf-8", errors="replace")]
    return "Stryker's instrumentation is in the project's files: %s" % ", ".join(marked) if marked else ""


def command(repo, files, changed_lines, workers, budget_seconds, out_dir, test_command):
    repo, out_dir = Path(repo), Path(out_dir)
    why = left_mutated(repo, list(files))
    if why:
        raise ValueError(why)
    (out_dir / CHANGED).write_text(json.dumps(changed_lines), encoding="utf-8")
    config = out_dir / CONFIG
    config.write_text(json.dumps(run_config(repo, list(files), changed_lines, workers, budget_seconds, out_dir), indent=2), encoding="utf-8")
    margin = max(10, int(budget_seconds * 0.05))
    argv = [str(home(repo) / BIN), "run", "--logLevel", "info", str(config)]
    tmp = temp_dir(repo, out_dir, in_place(repo))
    tree_tmp = ["--tree-tmp", str(tmp)] if tmp.name == TREE_TMP else []
    return [sys.executable, str(Path(__file__).resolve()), "--deadline", str(max(1, int(budget_seconds) - margin)),
            "--margin", str(margin), "--abort", str(out_dir / ABORT)] + tree_tmp + ["--"] + argv


def _original(source: str, loc: dict) -> str:
    """The source text a mutant replaces (Stryker's locations: 1-based lines and columns, the end column excluded)."""
    rows = source.split("\n")
    (a, b), (c, d) = (loc["start"]["line"] - 1, loc["start"]["column"] - 1), (loc["end"]["line"] - 1, loc["end"]["column"] - 1)
    if not 0 <= a <= c < len(rows):
        return ""
    text = rows[a][b:d] if a == c else "\n".join([rows[a][b:]] + rows[a + 1:c] + [rows[c][:d]])
    return re.sub(r"\s+", " ", text).strip()


def _site(path: str, mutant: dict, source: str, note: str = "") -> dict:
    words = "%s -> %s" % (_original(source, mutant["location"]), re.sub(r"\s+", " ", str(mutant.get("replacement", ""))).strip())
    start = mutant["location"]["start"]
    return {"file": path, "line": int(start["line"]),
            "description": "%s col %d: %s%s" % (mutant["mutatorName"], int(start["column"]), short_words(words), note)}


def _found(out_dir: Path):
    """How many files Stryker found to mutate (from its log), or None when it did not say."""
    try:
        return int((out_dir / FOUND).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def _missing(changed: dict, listed: set, found) -> list:
    """The files that were given with changed lines and are not in the report. Stryker lists only files that have
    mutants, so with every given file found they have nothing to mutate; when it found fewer files than were given,
    it skipped some, and these are the suspects (or when it did not say how many it found)."""
    absent = sorted(path for path, lines in changed.items() if lines and path not in listed)
    return absent if absent and (found is None or found < len(changed)) else []


def _relative(path: str, root: str) -> str:
    return os.path.relpath(path, root) if os.path.isabs(path) and path.startswith(root.rstrip("/") + "/") else path


def read_report(out_dir, repo) -> dict:
    out_dir, repo = Path(out_dir), Path(repo)
    report = out_dir / REPORT
    if not report.is_file():
        why = (out_dir / ABORT).read_text(encoding="utf-8").strip() if (out_dir / ABORT).is_file() else ""
        raise ValueError("Stryker wrote no JSON report" + (": " + why if why else ""))
    data = json.loads(report.read_text(encoding="utf-8"))
    changed = json.loads((out_dir / CHANGED).read_text(encoding="utf-8")) if (out_dir / CHANGED).is_file() else None
    root = str(data.get("projectRoot") or repo)
    listed = {_relative(raw, root) for raw in data["files"]}
    absent = _missing(changed, listed, _found(out_dir)) if changed is not None else []
    if absent:
        raise ValueError("Stryker did not mutate %s: given with changed lines, absent from its report (found %s of %d file(s); "
                         "a path with glob characters or a hidden folder is skipped without an error)%s"
                         % (", ".join(absent), _found(out_dir) if _found(out_dir) is not None else "an unknown number", len(changed),
                            "".join("; %s is a name Stryker cannot match literally (a backslash, or a brace group with a comma)" % p
                                    for p in absent if unmatchable(p))))
    killed, survived, uncovered, other = 0, [], [], collections.Counter()
    for raw, entry in data["files"].items():
        path = _relative(raw, root)
        counted = None if changed is None else set(changed.get(path, ()))
        for mutant in entry["mutants"]:
            status = mutant["status"]
            if counted is not None and int(mutant["location"]["start"]["line"]) not in counted:
                continue
            if status in KILLED:
                killed += 1
            elif status == "Survived":
                survived.append(_site(path, mutant, entry.get("source", "")))
            elif status == "NoCoverage":
                uncovered.append(_site(path, mutant, entry.get("source", "")))
            elif status in EXCLUDED:
                other["excluded"] += 1
            elif status == "Ignored" and str(mutant.get("statusReason", "")).startswith(STATIC_REASON):
                other["skipped"] += 1
            elif status == "Ignored":
                # a `// Stryker disable` comment or any other ignore: a survivor, so a comment cannot hide it
                survived.append(_site(path, mutant, entry.get("source", ""), " (ignored: %s)" % (mutant.get("statusReason") or "no reason given")))
            else:
                other["unfinished"] += 1
    return {"killed": killed, "survived": survived, "uncovered": uncovered,
            "excluded": other["excluded"], "skipped": other["skipped"], "unfinished": other["unfinished"]}


# A line of Stryker's output that names a failure: an ERROR or WARN of its logger, a test that failed, an exception.
_FAILED = re.compile(r"\bERROR\b|\bWARN\b|\bFAIL\b|fail|exception|error:|assert|\bcut:|cannot|could not|no files", re.I)


def _why(lines: list, code) -> str:
    """Why Stryker wrote no report, in one line: from its first ERROR on, else its last lines. A long block keeps its
    first line and every line that names a failure, so the red test is never the part left out."""
    words = [re.sub(r"\x1b\[[0-9;]*m", "", l).strip() for l in lines if l.strip()]
    at = next((i for i, w in enumerate(words) if re.search(r"\bERROR\b", w)), None)
    picked = words[at:] if at is not None else words[-15:]
    said = re.sub(r"\s+", " ", " ".join(picked))
    if len(said) > 1500:
        # the lines right after the first ERROR name what failed (Stryker lists the red tests there, in no words of _FAILED)
        failed = picked[1:9] + [w for w in picked[9:-3] if _FAILED.search(w)]
        said = re.sub(r"\s+", " ", " ".join([picked[0][:400], *failed, "...", *picked[-3:]]))
        said = said if len(said) <= 4000 else said[:4000] + " ..."
    return "Stryker ended with %s and wrote no report: %s" % (code, said or "it printed nothing")


def _setup_files(folder: str) -> set:
    try:
        return {n for n in os.listdir(folder) if SETUP_FILE.match(n)}
    except OSError:
        return set()


def _main(argv: list) -> int:
    """Runs Stryker under a deadline: SIGINT at the deadline (it puts the files back), then the margin. Its output is
    passed on; when it writes no report, why goes to the abort file, which read_report quotes. A run that has no report
    by the deadline outlives its budget (as infection.py does), so that quality-run stops it and reads the run as
    partial. The stryker-setup-<n>.js files the vitest runner writes into the working folder are removed at the end, and
    so is the in-tree temporary folder (--tree-tmp) when this run made it."""
    at = argv.index("--")
    opts = dict(zip(argv[:at:2], argv[1:at:2]))
    cmd = argv[at + 1:]
    deadline, margin = int(opts["--deadline"]), int(opts["--margin"])
    out_dir = os.path.dirname(opts["--abort"])
    report = os.path.join(out_dir, REPORT)
    already = _setup_files(os.getcwd())
    tree_tmp = opts.get("--tree-tmp")
    ours = tree_tmp is not None and not os.path.exists(tree_tmp)  # a .stryker-tmp the project had stays
    try:
        return _run(cmd, opts, deadline, margin, out_dir, report, already)
    finally:
        _remove_setup_files(already)
        if ours:
            shutil.rmtree(tree_tmp, ignore_errors=True)


def _remove_setup_files(already: set) -> None:
    for name in _setup_files(os.getcwd()) - already:
        try:
            os.unlink(os.path.join(os.getcwd(), name))
        except OSError:
            pass


def _run(cmd: list, opts: dict, deadline: int, margin: int, out_dir: str, report: str, already: set) -> int:
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            universal_newlines=True, errors="replace")
    tail = collections.deque(maxlen=300)

    def pump():
        for line in proc.stdout:
            tail.append(line.rstrip("\n"))
            sys.stdout.write(line)
            sys.stdout.flush()
            hit = FOUND_LINE.search(re.sub(r"\x1b\[[0-9;]*m", "", line))
            if hit:
                with open(os.path.join(out_dir, FOUND), "w", encoding="utf-8") as found:
                    found.write(hit.group(1) + "\n")

    reader = threading.Thread(target=pump)
    reader.daemon = True
    reader.start()
    try:
        code = proc.wait(timeout=deadline)
    except subprocess.TimeoutExpired:
        print("stryker: the time budget is near: SIGINT, it puts the files back", flush=True)
        proc.send_signal(signal.SIGINT)
        try:
            code = proc.wait(timeout=margin)
        except subprocess.TimeoutExpired:
            code = None
        reader.join(timeout=5)
        if code is None or not os.path.isfile(report):
            # no report by the budget: quality-run stops the run at its budget and calls the files unreached
            with open(opts["--abort"], "a", encoding="utf-8") as abort:
                abort.write(_why(list(tail), "SIGINT at the deadline, " + ("still running" if code is None else "exit %d" % code)) + "\n")
            _remove_setup_files(already)
            time.sleep(2 * margin)
            return 124
        return code
    reader.join(timeout=5)
    if not os.path.isfile(report):
        with open(opts["--abort"], "a", encoding="utf-8") as abort:
            abort.write(_why(list(tail), "exit %d" % code) + "\n")
        print(open(opts["--abort"], encoding="utf-8", errors="replace").read().strip(), flush=True)
    return code


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
