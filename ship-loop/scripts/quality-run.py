#!/usr/bin/env python3
"""quality-run: run the quality tools on one unit's changed code and print
normalized JSON. The runner applies no thresholds; plan-guard does (KTD2).

    quality-run.py mutation --repo <worktree> --unit <U> --plan <plan.md> [options]
    quality-run.py dry      --repo <worktree> --unit <U> --plan <plan.md> [--threshold F] [options]
    quality-run.py crap     --repo <worktree> --unit <U> --plan <plan.md> [options]
    quality-run.py removal  --repo <worktree> --unit <U> --plan <plan.md>
                            --baseline <mutation leg> --candidate <test id> [...]
    quality-run.py acceptance --repo <worktree> --unit <U> --plan <plan.md>
    quality-run.py commands --repo <worktree> --plan <plan.md> [--sample FILE ...]

Acceptance. Runs the shell command of the repo's .plan-guard.conf key ACCEPTANCE_COMMAND with {unit}
replaced by the unit id, in the repo, for at most ACCEPTANCE_TIMEOUT_SECONDS (default 1800). The
command is the project's own: it runs the unit's real entry points on realistic data and checks the
project's budgets. The leg is `pass` on exit 0, `fail` on any other exit or on a timeout, and `skipped`
when the key is not set; its data holds the command, the exit code, the seconds and the last 80 lines of
stdout and stderr.

Generated files. GENERATED_PATHS in .plan-guard.conf (comma-separated globs, fnmatch rules: "*" crosses "/";
AUTO_ALLOW_GENERATED is used when it is unset) names files the mutation, dry and crap legs leave out: they
are not selected, so a language whose only changed files are generated is not "missing coverage tooling".
When only generated files changed, a leg is skipped and its reason says so.

Output follows plan-guard.py: the status WORD on line 1 (RAN, PARTIAL, SKIPPED,
ERROR), one line of JSON on line 2. For RAN, PARTIAL and SKIPPED the JSON is a
quality-file leg for `plan-guard.py quality` (kind, status, reason, findings,
data). ERROR prints {"error": ...} and exits 1. Removal prints {"kind": "removal",
"status", "removable", "kept", "unreached"}: it is read by the Lead, not by `quality`.

Cores. A run uses `allowed_cores() // parallel jobs` mutation workers: allowed_cores is
the CPU affinity mask, capped by the cgroup v2 quota and by the CPU_BUDGET key of
.plan-guard.conf. The job count is --width, else PARALLEL_JOBS, else MAX_PARALLEL_UNITS.
When the runner itself is started with SHIP_CPU_WIDTH=W in its environment (as `cpu run
--width W` does), the workers are min(W, allowed_cores) and the other width sources are
ignored. Every tool the runner starts gets SHIP_CPU_WIDTH=<workers> and SHIP_INNER_WORKERS=1:
the project's own test command, run once per mutation worker, is expected to read
SHIP_INNER_WORKERS and use that many test workers, so the levels do not multiply.

Related tests only. A --test-command (mutation) that holds the placeholder {file} is run with
it replaced, once per file mutated, by that file's path as the tool gets it (shell-quoted):
`--test-command "npx vitest related --run {file}"` makes the baseline and every mutant run only
the tests that depend on the file. --coverage-command is the coverage step, with {file} or {files} replaced
by shell-quoted paths: crap hands it to crapper, with all the changed source files; mutation
runs it ONCE for all the files it will mutate, then calls mutator once per file with
--reuse-coverage (read from disk), so coverage is neither collected per file nor by the whole suite;
the command must write LCOV where the tool reads it (target/coverage/**/lcov.info or
coverage/**/lcov.info). A mutation adapter gets all the files of its run, so there {file}
becomes all of them, space-separated. When an option is not given, the repo's .plan-guard.conf
keys MUTATION_TEST_COMMAND and COVERAGE_COMMAND stand in for it: the project's setting. A
command without a placeholder is passed on as it is. (The removal leg takes only a plain
pytest command and does not read the placeholders.)

Defaults. With neither flag nor key, a TypeScript/JavaScript file whose package.json (at the repo
root) names vitest or jest gets that runner's related-tests test and coverage commands
(`npx vitest related --run {file}`, `npx jest --passWithNoTests --findRelatedTests {file}`, and the
coverage forms, which write LCOV under target/coverage/); the legs report them as source
"default:vitest" or "default:jest". Go and Rust keep the tool's own per-package default. A project
that wants the whole suite writes WHOLE_SUITE_REASON=<text> in .plan-guard.conf: the tool's default
runs and the leg carries the text (whole_suite_reason). An explicit flag or key always wins.

    quality-run.py commands --repo <worktree> --plan <plan.md> [--unit U] [--sample FILE ...]
                            [--test-command T] [--coverage-command C]

prints COMMANDS and one JSON line: for the mutation and the coverage leg the template, the command
bound to the samples, its source ("cli", "conf", "default:<runner>", "tool-default"), its selection
("related", "package", "whole-suite", "unknown"), and why; plus settings_digest, a sha256 of the
effective templates and of CPU_AFFINITY and CPU_BUDGET. It shares its code with the legs, so it
prints what they run.

Mutation adapters. MUTATION_ADAPTERS_FIRST=<NAME>[,<NAME>...] (environment, else .plan-guard.conf) names
adapters that claim their files BEFORE mutator does, for languages mutator reads but a better tool exists
for (stryker: per-test coverage, a warm runner); every other file keeps the path below. The setting is part
of the `commands` settings digest. Files mutator has no language for may be claimed by a module in
mutation_adapters/ (NAME, language_of, is_test, problem(tools, repo), command(repo, files,
changed_lines, workers, budget_seconds, out_dir, test_command), read_report(out_dir, repo)
-> {"killed": int, "survived": [site], "uncovered": [site]}, a site being
{"file", "line", "description"}). Optional: the report's "killed_by_file" ({file: kills}) lets each file's
result be stored on its own (without it, the result of a run over several files is stored and reused only as
one whole); related_tests(repo, files) -> {file: [test paths]} names the tests that run for each file;
version(tools, repo) -> str names the version of the tool the adapter runs.

Result cache. With --run-id <id>, the mutation, crap and dry legs keep each file's complete result in the
run's state folder (<runs root>/<id>/quality-cache/<leg>/), and a rerun measures only the files whose key
changed. A file's key is the sha256 of its path and content, the lines measured, the path and content of each
test the leg's selection runs for it, the `commands` settings digest for that file, and the tool's version
(its installed.pins line and the hash of its executable; an adapter's module hash and its `version`). The
tests come from RELATED_TESTS_COMMAND (--related-tests-command; {file}: one test path per line, {files}:
"<file>TAB<test>" lines), else, when the leg runs the vitest or jest related-tests default, from that runner's
own list; Go and Rust take their package's tests; otherwise every test file of the file's language, and the
leg says so in cache.notes. The dry key holds every file of the language instead, since a pair's other side
can be any of them. A partial, failed or stopped measurement is never stored. The leg prints
cache: {used, lookup, dir, files: {file: {cached, key}}, reused, measured, notes}; its totals combine the
reused and the measured files. --no-cache measures every file and stores the results. Without --run-id
nothing is looked up or stored. With a per-test map (MUTATION_PERTEST_MAP) a Go file's results are kept per function:
a function's key is its text, the lines measured, the covering tests the map names, the path and content of each test
file the leg's selection runs for the file, the settings digest and the tool's version. A mutator call's results are
read for the lines it was given only (the tool prints the file's other sites as well: see parse_results). The mutator's own cache stays off (--mutate-all): it keys on a function's
source only.

Prepare. MUTATION_PREPARE_COMMAND in .plan-guard.conf ({file}: the file, shell-quoted) runs in the repo before each
per-file mutator call, within the budget, its exit ignored. mutator times the baseline (the test command on the unmutated
tree) and kills a mutant after MUTATION_TIMEOUT_FACTOR times that, counting the kill: a cache the test command builds on its
first call belongs here, or the baseline's time and every timeout swell with it. The per-test map folder
(MUTATION_PERTEST_MAP's) is never removed with the run's artifacts: the next run reads it. A file's prepare command runs
before its first mutator call of a box, not before each tier's call (a failed one is tried again before the next call).

Baseline cache. With a run state folder, a green baseline is stored under a key of the file's bytes, the bytes of the
tests the leg selects for it, the test command and the scripts it runs, and the tool's version (the commit is not in it).
mutator times the baseline before every call, so a box on a new HEAD that touched other files only no longer pays it
again: --test-command is wrapped so that the baseline run (the one in the project root; a mutant runs below
target/mutation-workers) is measured and recorded on a miss, and on a hit is a 1 s stand-in with --timeout-factor scaled
to carry the cached time, so a mutant is stopped at the same time as after a real baseline. A red baseline is never
stored, --no-cache looks nothing up, and without --run-id nothing is kept. The leg prints baseline: {file: {ran, reused,
seconds}}. Limit: the key holds the leg's selection of tests (Go: the module's _test.go files), not the code a test
imports, as every cached result of this runner; nor is the environment (a database that is down makes every later mutant fail,
which reads as a kill: a cached baseline no longer says so, --no-cache measures it again).

Test-only knobs: QUALITY_RUN_FAKE_CORES,
QUALITY_RUN_CPU_MAX_FILE, QUALITY_RUN_MUTATION_ADAPTERS (one more adapter folder).

Python 3.9, standard library only.
"""
from __future__ import annotations

import argparse
import contextlib
import fnmatch
import hashlib
import importlib.util
import fcntl
import inspect
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOLS_SUFFIX = ".wonderful-ce-tools"
ARTIFACT_NAMES = (".metrics", "target", "coverage", ".coverage", "__pycache__", ".pytest_cache", ".stryker-tmp")
STRYKER_SETUP = re.compile(r"^stryker-setup-\d+\.js$")  # written into the tree by Stryker's vitest runner, removed only when it ends well
NEVER_WALK = {".git", "node_modules", ".venv", "venv"}
STOP_DEADLINE_SECONDS = 20
STOP_GRACE_SECONDS = 5
TOKEN_ENV = "QUALITY_RUN_TOKEN"
RESULT_RE = re.compile(r"^(KILLED|SURVIVED|UNCOVERED)\s+(\S+):(\d+)\s+(.*?)\s*$")
SCAN_RE = re.compile(r"^\s+(\S+):(\d+)\s+(.*?)(\s+uncovered)?\s+\[[^\]]*\]\s*$")


class Stop(Exception):
    def __init__(self, word: str, message: str):
        super().__init__(message)
        self.word, self.message = word, message


def load_plan_guard():
    path = HERE / "plan-guard.py"
    spec = importlib.util.spec_from_file_location("plan_guard_for_quality_run", str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def emit(word: str, doc: dict, code: int = 0) -> int:
    print(word)
    print(json.dumps(doc, sort_keys=True))
    return code


def leg(status: str, reason, data=None, **extra) -> dict:
    out = {"kind": "mutation", "status": status, "reason": reason, "findings": []}
    if data is not None:
        out["data"] = data
    out.update(extra)
    return out


ACCEPTANCE_COMMAND_KEY = "ACCEPTANCE_COMMAND"
ACCEPTANCE_TIMEOUT_KEY, DEFAULT_ACCEPTANCE_TIMEOUT = "ACCEPTANCE_TIMEOUT_SECONDS", 1800
ACCEPTANCE_TAIL_LINES = 80


def acceptance(args) -> int:
    """The project's acceptance command, run once for the unit; no thresholds, the judge is plan-guard."""
    pg = load_plan_guard()
    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        raise Stop("ERROR", "--repo %s is not a directory" % args.repo)
    template = (pg.read_repo_config(repo).get(ACCEPTANCE_COMMAND_KEY) or "").strip()
    if not template:
        return emit("SKIPPED", leg("skipped", "%s is not set" % ACCEPTANCE_COMMAND_KEY, kind="acceptance"))
    timeout = pg.positive_int_conf(repo, ACCEPTANCE_TIMEOUT_KEY, DEFAULT_ACCEPTANCE_TIMEOUT)[0]
    command = template.replace("{unit}", args.unit)
    started = time.monotonic()
    proc = subprocess.Popen(
        ["bash", "-c", command], cwd=str(repo), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL, start_new_session=True, text=True, errors="replace",
    )
    timed_out = False
    try:
        output, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGKILL)
        output, _ = proc.communicate()
    seconds = round(time.monotonic() - started, 1)
    tail = "\n".join((output or "").splitlines()[-ACCEPTANCE_TAIL_LINES:])
    data = {"command": command, "exit_code": None if timed_out else proc.returncode, "seconds": seconds,
            "output_tail": tail}
    if timed_out:
        return emit("RAN", leg("fail", "timed out after %d s" % timeout, data, kind="acceptance"))
    status = "pass" if proc.returncode == 0 else "fail"
    return emit("RAN", leg(status, None if status == "pass" else "exit %d" % proc.returncode, data, kind="acceptance"))


def tools_dir(explicit) -> Path:
    """The tools-sync location: a sibling of SKILL_ROOT (scripts/tools-sync.sh)."""
    if explicit:
        return Path(explicit)
    env = os.environ.get("QUALITY_TOOLS_DIR")
    if env:
        return Path(env)
    root = os.environ.get("SKILL_ROOT")
    if root is None:
        root = str(HERE.parents[1])
    elif not root:
        raise Stop("ERROR", "SKILL_ROOT is set but empty; refusing to guess the tools location")
    root = os.path.realpath(root) if os.path.isdir(root) else os.path.normpath(root)
    root = root.rstrip("/") or "/"
    preferred = Path(root + TOOLS_SUFFIX)
    existing = Path(root + ".ship-loop-tools")
    if not preferred.exists() and installed_tools_match(existing):
        return existing
    return preferred


def installed_tools_match(directory: Path) -> bool:
    """Re-use an existing sibling installation only for the bundled pins."""
    assets = HERE.parent / "tools"
    try:
        pins = dict(line.split("=", 1) for line in (assets / "tools.pin").read_text().splitlines()
                    if line and not line.startswith("#"))
        installed = dict(line.split("=", 1) for line in (directory / "installed.pins").read_text().splitlines())
        requirements = hashlib.sha256((assets / "tools.requirements.txt").read_bytes()).hexdigest()
        return (installed["requirements"] == requirements
                and os.access(directory / "venv/bin/python", os.X_OK)
                and all(installed[name.lower()] == pins[name + "_REF"] + ":" + pins[name + "_SHA256"]
                        for name in ("DRYER", "CRAPPER", "MUTATOR")))
    except (OSError, KeyError, ValueError):
        return False


def run_git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo)] + list(args), capture_output=True, text=True)
    if proc.returncode != 0:
        raise Stop("ERROR", "git %s failed: %s" % (" ".join(args), proc.stderr.strip()))
    return proc.stdout


def base_ref(repo: Path, args) -> str:
    if args.base:
        return args.base
    if args.run_head:
        return run_git(repo, "merge-base", "HEAD", args.run_head).strip()
    return "HEAD"


def changed_paths(repo: Path, base: str) -> list:
    tracked = run_git(repo, "diff", "--name-only", "-z", "--diff-filter=ACMR", base).split("\0")
    untracked = run_git(repo, "ls-files", "-z", "--others", "--exclude-standard").split("\0")
    return sorted({p for p in tracked + untracked if p})


REGISTRY_SCRIPT = r"""
import json, sys
from pathlib import Path
import crapper.discover as discover
import crapper.runners as runners

request = json.load(sys.stdin)
root = Path(request["root"]).resolve()
skip = set(discover.SKIP_DIRS) | set(discover.TEST_DIRS)
files, selected = [], []
for rel in request["paths"]:
    language = discover.language_of(Path(rel))
    test = discover.is_test_file(Path(rel)) or not skip.isdisjoint(Path(rel).parts)
    files.append({"path": rel, "language": language, "test": test})
    if language and not test:
        selected.append(root / rel)
packages = []
def add(language, directory, **extra):
    entry = {"language": language, "dir": str(directory)}
    entry.update(extra)
    packages.append(entry)
by_language = {}
for path in selected:
    by_language.setdefault(discover.language_of(path), []).append(path)
for directory in runners.python_roots(root, by_language.get("python", [])):
    add("python", directory, py=runners._python_executable(directory), pytest=bool(runners.uses_pytest(directory)))
ts = by_language.get("typescript", [])
found = set(runners.typescript_packages(root, ts))
for path in ts:
    if runners._nearest(path, "package.json", root) is None:
        add("typescript", path.parent, problem="no package.json above %s" % path.relative_to(root).as_posix())
for directory in sorted(found):
    try:
        command = runners.typescript_command(directory, ts, directory / "report")
    except runners.PackageJsonError as exc:
        add("typescript", directory, problem=str(exc))
        continue
    if command is None:
        add("typescript", directory, problem="no package.json test or coverage script")
        continue
    add("typescript", directory, c8=command[:2] == ["npx", "--yes"], vitest=bool(runners._needs_vitest_provider(command)))
for suffix, marker, language in ((".rs", "Cargo.toml", "rust"), (".go", "go.mod", "go"), (".java", "pom.xml", "java")):
    members = [p for p in selected if p.suffix == suffix]
    modules = {str(m) for m in runners._modules_with(members, suffix, marker, root)}
    for path in members:
        if runners._nearest(path, marker, root) is None:
            add(language, path.parent, problem="no %s above %s" % (marker, path.relative_to(root).as_posix()))
    for module in sorted(modules):
        add(language, module)
if by_language.get("clojure"):
    add("clojure", root)
print(json.dumps({"files": files, "packages": packages, "skip_dirs": sorted(discover.SKIP_DIRS)}))
"""


def query_tool(tools: Path, repo: Path, paths: list) -> dict:
    """Ask the pinned tool which files it mutates and which packages its coverage step would use."""
    python = tools / "venv" / "bin" / "python"
    proc = subprocess.run(
        [str(python), "-c", REGISTRY_SCRIPT], input=json.dumps({"root": str(repo), "paths": paths}),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, cwd=str(repo),
    )
    if proc.returncode != 0:
        raise Stop("ERROR", "could not query the pinned tool's language registry: %s" % proc.stderr.strip()[-300:])
    return json.loads(proc.stdout)


def generated_globs(pg, repo: Path) -> list:
    """GENERATED_PATHS (else AUTO_ALLOW_GENERATED) from .plan-guard.conf: comma-separated globs.

    Generated files are not the unit's own code: no leg mutates, measures or compares them.
    """
    conf = pg.read_repo_config(repo)
    raw = conf.get("GENERATED_PATHS") or conf.get("AUTO_ALLOW_GENERATED") or ""
    return [g.strip() for g in raw.split(",") if g.strip()]


def is_generated(path: str, globs: list) -> bool:
    # fnmatch's "*" crosses "/", as in plan-guard; a glob that ends in "/" is a directory
    return any(fnmatch.fnmatch(path, g) or fnmatch.fnmatch(path, g.rstrip("/") + "/*") for g in globs)


def declared_changes(pg, repo: Path, args, keep_generated: bool = False) -> list:
    parsed = pg.parse_plan(Path(args.plan).read_text(encoding="utf-8"))
    unit = parsed["units"].get(args.unit)
    if unit is None:
        raise Stop("ERROR", "%s is not a unit in %s" % (args.unit, args.plan))
    # The unit's scope is its declared files plus what it claimed during the run (an authorized scope expansion is
    # still the unit's code, and the commit takes it): the legs measure exactly what the commit will carry.
    scope = list(unit["files"])
    if getattr(args, "run_id", None):
        try:
            man = pg.load_manifest(args.run_id, touch=False)
            scope += pg.own_claimed(man, args.unit)
        except pg.Operational:
            pass  # a run id used only to name the result cache has no lock and so no claims
        else:
            # Deferred work runs on a committed tree. HEAD vs HEAD silently
            # skipped every unit in Step 2. Bound the diff to that unit's files.
            if (not args.base and not args.run_head and man.get("base_head")
                    and not run_git(repo, "status", "--porcelain")):
                commits = [r["sha"] for r in pg.commit_records(repo, man["base_head"]) if r["unit"] == args.unit]
                if commits:
                    args.base = commits[0] + "^"
                    args.committed_paths = set()
                    for sha in commits:
                        args.committed_paths.update(changed for changed in run_git(
                            repo, "diff", "--name-only", "-z", sha + "^", sha).split("\0") if changed)
                elif man.get("unit_state", {}).get(args.unit, {}).get("deferred_quality"):
                    raise Stop("REFUSED", "deferred unit has no matching commit here, provide its --base")
    paths = [p for p in changed_paths(repo, base_ref(repo, args)) if pg._covered_by_declared(p, scope)]
    if hasattr(args, "committed_paths"):
        paths = [p for p in paths if p in args.committed_paths]
    if keep_generated:
        return paths
    globs = generated_globs(pg, repo)
    return [p for p in paths if not is_generated(p, globs)]


def nothing_to_measure(pg, repo: Path, args) -> str:
    """Why a leg has no candidates: only generated files changed, or no source file did."""
    if declared_changes(pg, repo, args, keep_generated=True):
        return "only generated files changed (GENERATED_PATHS in .plan-guard.conf): nothing hand-written to measure"
    return "no changed source files in the declared set"


def tool_path(repo: Path):
    venv_bin = repo / ".venv" / "bin"
    return (str(venv_bin) + os.pathsep if venv_bin.is_dir() else "") + os.environ.get("PATH", "")


def _check(command: list, cwd: str, env: dict) -> bool:
    try:
        return subprocess.run(
            command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ).returncode == 0
    except OSError:
        return False


def project_coverage(repo: Path, command) -> bool:
    """Only a direct, executable project launcher replaces inferred JS providers.

    Shell expressions and package runners can invoke the default or fetch dependencies.
    Keep the usual prerequisite checks for those, including explicit npx commands.
    """
    match = re.fullmatch(r"([\w./+-]+/[\w.+-]+)(?: +[\w./{}+-]+)*", command or "")
    if not match:
        return False
    launcher = (repo / match[1]).resolve()
    return (launcher.is_relative_to(repo.resolve()) and launcher.is_file()
            and launcher.name not in {"npx", "npm", "bunx", "pnpm", "yarn"}
            and os.access(launcher, os.X_OK))


def coverage_problems(repo: Path, packages: list, env: dict, command=None) -> list:
    """KTD5: for every package the pinned tool would cover, name the tooling it
    would otherwise install or fetch. Installs nothing."""
    problems, path = [], env["PATH"]

    def where(entry):
        return os.path.relpath(entry["dir"], str(repo)) or "."

    for entry in packages:
        language, label = entry["language"], "%s package %s" % (entry["language"], where(entry))
        if entry.get("problem"):
            problems.append("%s: %s" % (label, entry["problem"]))
        elif language == "python":
            py = entry["py"]
            for module in ["coverage"] + (["pytest"] if entry["pytest"] else []):
                if not _check([py, "-c", "import " + module], entry["dir"], env):
                    problems.append("%s: %s is not importable by %s" % (label, module, py))
        elif language == "typescript":
            if project_coverage(repo, command):
                continue
            modules = Path(entry["dir"]) / "node_modules"
            if entry.get("vitest") and not (modules / "@vitest" / "coverage-v8").is_dir():
                problems.append("%s: @vitest/coverage-v8 is not in node_modules" % label)
            if entry.get("c8") and not (modules / ".bin" / "c8").exists():
                problems.append("%s: c8 is not in node_modules (npx would fetch it)" % label)
        elif language == "rust":
            if not (shutil.which("cargo-llvm-cov", path=path) or shutil.which("cargo-tarpaulin", path=path)):
                problems.append("%s: cargo-llvm-cov or cargo-tarpaulin must be on PATH" % label)
        elif language == "go":
            if not shutil.which("go", path=path):
                problems.append("%s: go is not on PATH" % label)
        elif language == "java":
            plugin = Path(os.path.expanduser("~")) / ".m2" / "repository" / "org" / "jacoco" / "jacoco-maven-plugin"
            if not shutil.which("mvn", path=path):
                problems.append("%s: mvn is not on PATH" % label)
            elif not (plugin / "0.8.12").is_dir():
                problems.append("%s: jacoco-maven-plugin 0.8.12 is not in ~/.m2 (mvn would download it)" % label)
        elif language == "clojure":
            deps = Path(entry["dir"]) / "deps.edn"
            text = deps.read_text(encoding="utf-8", errors="replace") if deps.is_file() else ""
            if not shutil.which("clj", path=path):
                problems.append("%s: clj is not on PATH" % label)
            elif ":cov" not in text:
                problems.append("%s: no :cov alias in deps.edn" % label)
    return problems


def is_artifact(name: str) -> bool:
    return name in ARTIFACT_NAMES or name.startswith(".coverage.") or bool(STRYKER_SETUP.match(name))


def artifact_paths(repo: Path, skip_dirs) -> set:
    """Every artifact-named path in the worktree, at any depth, and every path inside an
    artifact directory, so what a run adds to an existing one shows in the difference. The
    other skipped directories are not walked."""
    skip = (set(skip_dirs) | NEVER_WALK) - set(ARTIFACT_NAMES)
    found = set()
    for dirpath, dirnames, filenames in os.walk(str(repo)):
        inside = any(is_artifact(part) for part in os.path.relpath(dirpath, str(repo)).split(os.sep))
        keep = []
        for name in dirnames:
            if inside or is_artifact(name):
                found.add(os.path.join(dirpath, name))
            if inside or name not in skip:
                keep.append(name)
        dirnames[:] = keep
        found.update(os.path.join(dirpath, n) for n in filenames if inside or is_artifact(n))
    return found


def remove_new_artifacts(repo: Path, skip_dirs, before: set, keep=None) -> None:
    """keep: a folder that stays, with its parents (the per-test coverage maps: the next run reads them)."""
    held = lambda p: keep is not None and (p == keep or p.startswith(keep + os.sep) or keep.startswith(p + os.sep))
    for path in sorted(artifact_paths(repo, skip_dirs) - before):
        if held(path):
            continue
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path, ignore_errors=True)
        elif os.path.lexists(path):
            os.unlink(path)


def state_dir(repo: Path, unit: str) -> Path:
    gitdir = run_git(repo, "rev-parse", "--absolute-git-dir").strip()
    return Path(gitdir) / "quality-run" / unit


def restore_from(state: Path, repo: Path) -> list:
    """Put back every file whose bytes differ from its pre-run copy. Only for the run that made the copies (its own end,
    or its own failure): an earlier run's copies are stale_state's."""
    index = state / "index.json"
    if not index.exists():
        return []
    restored = []
    for rel in json.loads(index.read_text(encoding="utf-8")):
        copy, target = state / "copies" / rel, repo / rel
        if not copy.exists():
            continue
        if not target.exists() or target.read_bytes() != copy.read_bytes():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(copy), str(target))
            restored.append(rel)
    return restored


def stale_state(state: Path, repo: Path) -> None:
    """An earlier run's state, found at the start of a new one. Its copies are never written back: a file that differs
    may hold the earlier run's leftover change or an agent's edit made since, and a copy back would destroy the edit
    (U11, 2026-12-16). Nothing differs: the state is dropped. Something differs: the copies are kept beside the state and
    the run stops, naming the files, so whoever knows which bytes are right compares and decides."""
    index = state / "index.json"
    changed = []
    if index.exists():
        for rel in json.loads(index.read_text(encoding="utf-8")):
            copy, target = state / "copies" / rel, repo / rel
            if copy.exists() and (not target.exists() or target.read_bytes() != copy.read_bytes()):
                changed.append(rel)
    if not changed:
        shutil.rmtree(str(state), ignore_errors=True)
        return
    kept = state.parent / ("%s.kept-%d" % (state.name, time.time_ns()))
    shutil.move(str(state), str(kept))
    raise Stop("ERROR", "an earlier run was interrupted and these files differ from its pre-run copies: %s. The copies are"
               " kept in %s (and any in-place backup there). Compare each file: restore the copy if the difference is the"
               " tool's leftover, keep the file if it is a later edit; then delete that folder and run again"
               % ("; ".join(changed), kept))


def save_copies(state: Path, repo: Path, files: list) -> None:
    shutil.rmtree(str(state), ignore_errors=True)
    for rel in files:
        dest = state / "copies" / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(repo / rel), str(dest))
    (state / "index.json").write_text(json.dumps(files), encoding="utf-8")


def tracked_snapshot(repo: Path, extra=()) -> dict:
    """Content hash of every tracked path that differs from HEAD, so a rewrite of
    an already-modified file still shows."""
    names = set(p for p in run_git(repo, "diff", "--name-only", "-z", "HEAD").split("\0") if p) | set(extra)
    snap = {}
    for rel in names:
        path = repo / rel
        snap[rel] = hashlib.sha1(path.read_bytes()).hexdigest() if path.is_file() else None
    return snap


def cgroup_cores():
    """The cgroup v2 CPU quota in whole cores (rounded down, at least 1), or None when there is none."""
    path = os.environ.get("QUALITY_RUN_CPU_MAX_FILE", "/sys/fs/cgroup/cpu.max")  # the variable is test-only
    try:
        quota, period = Path(path).read_text(encoding="utf-8").split()[:2]
        return max(1, int(quota) // int(period)) if quota != "max" else None
    except (OSError, ValueError, ZeroDivisionError):
        return None


def allowed_cores(pg, repo: Path) -> int:
    """The cores this run may really use: the CPU affinity mask, capped by the cgroup quota
    and by the CPU_BUDGET key. QUALITY_RUN_FAKE_CORES replaces the affinity and the cgroup
    reading; it is for the selftest only."""
    fake = os.environ.get("QUALITY_RUN_FAKE_CORES")
    if fake:
        cores = max(1, int(fake))
    else:
        try:
            cores = len(os.sched_getaffinity(0))
        except (AttributeError, OSError):
            cores = os.cpu_count() or 1
        quota = cgroup_cores()
        if quota is not None:
            cores = min(cores, quota)
    budget = pg.positive_int_conf(repo, "CPU_BUDGET", None)[0]
    return max(1, min(cores, budget) if budget else cores)


def width_plan(pg, repo: Path, args) -> dict:
    """How many mutation workers one run gets, and why. A `cpu run --width W` wrapper
    exports SHIP_CPU_WIDTH=W: that is the share this job was given, and --width and
    PARALLEL_JOBS are then ignored."""
    cores = allowed_cores(pg, repo)
    token = os.environ.get("SHIP_CPU_WIDTH", "")
    if token.isdigit() and int(token) >= 1:
        return {"allowed_cores": cores, "workers": max(1, min(int(token), cores)), "width_source": "cpu-token"}
    if args.width:
        jobs, source = args.width, "width"
    else:
        jobs = pg.positive_int_conf(repo, "PARALLEL_JOBS", None)[0]
        source = "conf"
        if not jobs:
            jobs, source = pg.max_parallel_units(repo)[0], "units"
    return {"allowed_cores": cores, "workers": max(1, cores // max(1, jobs)), "width_source": source}


def timeout_factor_args(repo) -> list:
    """`--timeout-factor` for mutator from MUTATION_TIMEOUT_FACTOR in .plan-guard.conf; empty keeps mutator's default (10).
    A mutant that hangs (a test waiting out its deadline) costs this multiple of the baseline before it counts as killed."""
    value = (load_plan_guard().read_repo_config(repo).get("MUTATION_TIMEOUT_FACTOR") or "").strip()
    if not value:
        return []
    try:
        factor = float(value)
    except ValueError:
        factor = 0
    if factor < 2:
        raise Stop("ERROR", "MUTATION_TIMEOUT_FACTOR=%s in .plan-guard.conf: give a number of at least 2" % value)
    return ["--timeout-factor", value]


def mutator_width(pg, repo: Path, args) -> int:
    return width_plan(pg, repo, args)["workers"]


def inner_env(env: dict, workers: int) -> dict:
    """The environment of every tool the runner starts: one worker for the project's own
    test command inside each mutation worker."""
    return dict(env, SHIP_INNER_WORKERS="1", SHIP_CPU_WIDTH=str(workers))


class WorkloadStuck(Stop):
    pass


def _ps(*args: str) -> list:
    proc = subprocess.run(["ps"] + list(args), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, universal_newlines=True, errors="replace")
    return proc.stdout.splitlines()


def _descendants(root_pid: int) -> set:
    children = {}
    for line in _ps("-A", "-o", "pid=,ppid="):
        fields = line.split()
        if len(fields) == 2 and all(f.isdigit() for f in fields):
            children.setdefault(int(fields[1]), []).append(int(fields[0]))
    found, queue = set(), [root_pid]
    while queue:
        for child in children.get(queue.pop(), []):
            if child not in found:
                found.add(child)
                queue.append(child)
    return found


def _token_pids(token: str) -> set:
    """Own-user processes whose environment carries the token, wherever they were reparented."""
    needle = ("%s=%s" % (TOKEN_ENV, token)).encode()
    found = set()
    if os.path.isdir("/proc/self"):
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            try:
                with open("/proc/%s/environ" % name, "rb") as handle:
                    if needle in handle.read().split(b"\0"):
                        found.add(int(name))
            except OSError:
                continue
    else:
        for line in _ps("eww", "-A", "-o", "pid=,command="):
            fields = line.split(None, 1)
            if len(fields) == 2 and fields[0].isdigit() and needle.decode() in fields[1].split():
                found.add(int(fields[0]))
    return found


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _remaining(proc, pids) -> list:
    proc.poll()
    return [pid for pid in pids if _alive(pid)]


def stop_workload(proc, token: str) -> None:
    """Terminate mutator and every test process it started, including ones in their own
    session or reparented away. Returns only when none remain."""
    deadline = time.time() + STOP_DEADLINE_SECONDS
    me = os.getpid()
    while True:
        targets = (_descendants(proc.pid) | _token_pids(token)) - {me}
        if proc.poll() is None:
            targets.add(proc.pid)
        targets = set(_remaining(proc, targets))
        if not targets:
            return
        if time.time() > deadline:
            raise WorkloadStuck("ERROR", "could not stop test processes: pids %s" % sorted(targets))
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except OSError:
                pass
        for sig, wait in ((signal.SIGTERM, STOP_GRACE_SECONDS), (signal.SIGKILL, 2)):
            for pid in targets:
                try:
                    os.kill(pid, sig)
                except OSError:
                    pass
            limit = time.time() + wait
            while time.time() < limit and _remaining(proc, targets):
                time.sleep(0.1)
            if not _remaining(proc, targets):
                break


def check_revision(repo, env):
    ref = env.get("SHIP_MUTATION_WATCH_REF")
    if ref and run_git(repo, "rev-parse", "--verify", ref).strip() != env.get("SHIP_MUTATION_PIN"):
        raise Stop("REFUSED", "superseded mutation job, discard this checkout's evidence")


def run_tool(command: list, repo: Path, env: dict, budget: int):
    """Run with a deadline, streaming lines so a killed run keeps what it reached.
    Always ends with the whole workload stopped. Returns (lines, exit code or None
    when the budget ran out, elapsed seconds)."""
    check_revision(repo, env)
    token = uuid.uuid4().hex
    lines = []
    proc = subprocess.Popen(
        command, cwd=str(repo), env=dict(env, **{TOKEN_ENV: token, "PYTHONDONTWRITEBYTECODE": "1"}), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL, universal_newlines=True, errors="replace", start_new_session=True,
    )

    def pump():
        for line in proc.stdout:
            lines.append(line.rstrip("\n"))

    reader = threading.Thread(target=pump)
    reader.daemon = True
    reader.start()
    started = time.time()
    code = None
    try:
        deadline = time.monotonic() + budget
        while True:
            left = deadline - time.monotonic()
            try:
                code = proc.wait(timeout=min(5, left) if env.get("SHIP_MUTATION_WATCH_REF") else left)
                break
            except subprocess.TimeoutExpired:
                if time.monotonic() >= deadline:
                    break
                check_revision(repo, env)
        check_revision(repo, env)
        elapsed = time.time() - started
    finally:
        stop_workload(proc, token)
        reader.join(timeout=10)
        if not reader.is_alive():
            proc.stdout.close()
    return lines, code, elapsed


def parse_results(lines: list, only=None, wanted=None):
    """(killed, survived, uncovered, seen) from one mutator call's output. `wanted`: the lines the call was given
    (--lines); a result on another line is not this call's. mutator prints, after its mutants, the status of every site
    of the file that has one: each uncovered site whatever --lines says, and each outcome it carries from its history
    in .metrics/mutate (an earlier call for another tier of the same file, or an earlier run). Read whole, a file
    measured in two calls reported its first call's sites twice (and counted their kills twice), and a call reported
    a survivor remembered from a run before its killing test existed (Step 2's U2, 2026-12-17)."""
    killed, survived, uncovered, seen = 0, [], [], set()
    for line in lines:
        hit = RESULT_RE.match(line)
        if not hit:
            continue
        verdict, file, lineno, desc = hit.group(1), hit.group(2), int(hit.group(3)), hit.group(4)
        if only is not None and file != only:
            continue
        if wanted is not None and lineno not in wanted:
            continue
        seen.add("%s:%d %s" % (file, lineno, desc))
        if verdict == "KILLED":
            killed += 1
        else:
            site = {"file": file, "line": lineno, "description": desc}
            (survived if verdict == "SURVIVED" else uncovered).append(site)
    return killed, survived, uncovered, seen


def unreached_sites(mutator, repo: Path, env: dict, files: list, seen: set, lines=None) -> list:
    """mutator: the tool's path, or the command prefix that starts it (the capped wrapper)."""
    proc = subprocess.run(
        (mutator if isinstance(mutator, list) else [mutator]) + ["--root", str(repo), "--scan"] + files, cwd=str(repo), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, errors="replace",
        stdin=subprocess.DEVNULL, timeout=120,
    )
    out = []
    for line in proc.stdout.splitlines():
        hit = SCAN_RE.match(line)
        if not hit or hit.group(4):
            continue
        if hit.group(1) not in files or (lines is not None and int(hit.group(2)) not in lines.get(hit.group(1), ())):
            continue
        site = "%s:%s %s" % (hit.group(1), hit.group(2), hit.group(3))
        if site not in seen:
            out.append(site)
    return out


def mutation_adapters() -> list:
    """The mutation tools for languages mutator does not read, one module each in
    mutation_adapters/. QUALITY_RUN_MUTATION_ADAPTERS names one more folder (used by the selftest)."""
    folders = [HERE / "mutation_adapters"]
    if os.environ.get("QUALITY_RUN_MUTATION_ADAPTERS"):
        folders.append(Path(os.environ["QUALITY_RUN_MUTATION_ADAPTERS"]))
    return [m for folder in folders if folder.is_dir() for m in load_adapters(folder, "mutation_adapter")]


def adapters_first(conf: dict) -> list:
    """The names in MUTATION_ADAPTERS_FIRST (environment, else .plan-guard.conf), in the order written."""
    return [n for n in re.split(r"[,\s]+", conf_setting(conf, "MUTATION_ADAPTERS_FIRST")) if n]


def adapters_in_order(adapters: list, first: list) -> list:
    """The adapters named in `first` come before the others, in the order named."""
    named = [a for n in first for a in adapters if a.NAME == n]
    return named + [a for a in adapters if a not in named]


def bind_file(command, files):
    """The command with {file} and {files} replaced by the shell-quoted path(s); no placeholder: unchanged."""
    if not command:
        return command
    joined = " ".join(shlex.quote(f) for f in files)
    return command.replace("{files}", joined).replace("{file}", joined)


def project_setting(given, pg, repo: Path, key: str):
    """The option as given on the command line, else the repo's .plan-guard.conf key, else None."""
    return given or pg.read_repo_config(repo).get(key) or None


JS_SUFFIXES = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
LANGUAGE_SUFFIXES = (("js", JS_SUFFIXES), ("go", (".go",)), ("rust", (".rs",)), ("python", (".py",)))
LEG_KEYS = {"mutation": "MUTATION_TEST_COMMAND", "coverage": "COVERAGE_COMMAND"}
PLACEHOLDER_RE = re.compile(r"\{files?\}")
# The related-tests form of each JavaScript runner the runner knows: the mutation test command ({file}
# is the file mutated) and the coverage command ({files} are all the files). Coverage goes where the
# tools read LCOV from (target/coverage/**/lcov.info). vitest exits 0 when nothing is related;
# jest needs --passWithNoTests for that.
RELATED_DEFAULTS = {
    "vitest": {
        "mutation": "npx vitest related --run {file}",
        "coverage": "npx vitest related --run --coverage --coverage.reporter=lcov"
                    " --coverage.reportsDirectory=target/coverage/typescript --coverage.reportOnFailure=true {files}",
    },
    "jest": {
        "mutation": "npx jest --passWithNoTests --findRelatedTests {file}",
        "coverage": "npx jest --passWithNoTests --coverage --coverageReporters=lcov"
                    " --coverageDirectory=target/coverage/javascript --findRelatedTests {files}",
    },
}
WHOLE_SUITE_HEADS = (
    ("npm", "test"), ("npm", "t"), ("npm", "run", "test"), ("yarn", "test"), ("yarn", "run", "test"),
    ("pnpm", "test"), ("pnpm", "run", "test"), ("bun", "test"), ("vitest",), ("vitest", "run"),
    ("jest",), ("pytest",), ("python", "pytest"), ("python3", "pytest"), ("phpunit",), ("go", "test", "./..."),
)


def suffix_language(path: str):
    suffix = os.path.splitext(path)[1].lower()
    return next((name for name, suffixes in LANGUAGE_SUFFIXES if suffix in suffixes), None)


def looks_like_test(path: str) -> bool:
    name = os.path.basename(path)
    return bool(re.search(r"(\.|_)(test|spec)\.\w+$|^test_|_test\.\w+$", name)) or \
        any(part in ("test", "tests", "__tests__", "spec") for part in Path(path).parts[:-1])


def package_runner(data) -> str:
    """'vitest' or 'jest' when package.json's test script runs it, else when it is a dependency (vitest first)."""
    scripts = data.get("scripts") if isinstance(data.get("scripts"), dict) else {}
    script = str(scripts.get("test", ""))
    for name in RELATED_DEFAULTS:
        if re.search(r"\b%s\b" % name, script):
            return name
    deps = {}
    for key in ("dependencies", "devDependencies", "peerDependencies"):
        if isinstance(data.get(key), dict):
            deps.update(data[key])
    return next((name for name in RELATED_DEFAULTS if name in deps), "")


def nearest_package(repo: Path, rel):
    """(runner, directory) of the nearest package.json at or above `rel` (the repo root when rel is None),
    never above the repo; runner is '' when it names neither vitest nor jest; directory None without a package.json."""
    directory = (repo / rel).parent if rel else repo
    while True:
        manifest = directory / "package.json"
        if manifest.is_file():
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise Stop("ERROR", "%s is not valid JSON: %s" % (manifest, exc))
            return (package_runner(data) if isinstance(data, dict) else ""), directory
        if directory == repo or repo not in directory.parents:
            return "", None
        directory = directory.parent


def root_language(repo: Path):
    for marker, language in (("package.json", "js"), ("go.mod", "go"), ("Cargo.toml", "rust")):
        if (repo / marker).is_file():
            return language
    return None


def default_for(repo: Path, rel, leg: str, reason: str) -> dict:
    """The built-in choice for one file (rel None: the repo's own runner): its related-tests command,
    or the tool's own default (template None) with what that runs."""
    def chosen(template, source, selection, why):
        return {"template": template, "source": source, "selection": selection, "why": why}
    language = suffix_language(rel) if rel else root_language(repo)
    if language == "js":
        runner, directory = nearest_package(repo, rel)
        if directory is None:
            return chosen(None, "tool-default", "unknown", "no package.json at or above the file: the tool cannot run its tests")
        if not runner:
            return chosen(None, "tool-default", "whole-suite", "package.json names neither vitest nor jest: the tool runs npm test")
        if directory != repo:
            return chosen(None, "tool-default", "whole-suite", "the related-tests default is for a package.json at the repo root; this package is %s: the tool runs npm test" % directory.relative_to(repo).as_posix())
        if reason:
            return chosen(None, "tool-default", "whole-suite", "WHOLE_SUITE_REASON: " + reason)
        return chosen(RELATED_DEFAULTS[runner][leg], "default:" + runner, "related", "%s related runs only the tests that import the file" % runner)
    if language in ("go", "rust"):
        return chosen(None, "tool-default", "package", "the tool runs the tests of the file's own %s" % ("module" if language == "go" else "crate"))
    if language == "python":
        return chosen(None, "tool-default", "whole-suite", "the tool runs pytest over the whole project")
    return chosen(None, "tool-default", "unknown", "no related-tests default for this language")


def classify_command(command: str):
    """(selection, why) for a command given by a flag or a conf key."""
    if PLACEHOLDER_RE.search(command):
        return "related", "the command carries {file} or {files}, so it is narrowed to the files"
    try:
        words = shlex.split(command)
    except ValueError:
        return "unknown", "the command could not be split into words"
    words = [os.path.basename(w) if "/" in w and not w.startswith(".") else w for w in words if not re.match(r"^\w+=", w)]
    positional = tuple(w for w in words if not w.startswith("-"))
    if positional[:1] == ("npx",):
        positional = positional[1:]
    if positional in WHOLE_SUITE_HEADS:
        return "whole-suite", "'%s' with no file filter runs every test" % " ".join(positional)
    if positional == ("go", "test") or positional == ("cargo", "test"):
        return "package", "'%s' runs the tests of the package it is started in" % " ".join(positional)
    return "unknown", "the command has no file placeholder and is not a known whole-suite command"


def leg_plan(repo: Path, conf: dict, leg: str, given, files: list) -> dict:
    """What one leg runs, as groups of files that share a template. The flag wins over the conf key,
    the conf key over the built-in default; WHOLE_SUITE_REASON switches the built-in default off.
    One code path for `commands`, mutation and crap."""
    explicit, source = (given, "cli") if given else (conf.get(LEG_KEYS[leg]) or None, "conf")
    if explicit:
        selection, why = classify_command(explicit)
        return {"leg": leg, "groups": [{"template": explicit, "source": source, "selection": selection, "why": why, "files": list(files)}]}
    reason = (conf.get("WHOLE_SUITE_REASON") or "").strip()
    groups, index = [], {}
    for rel in files or [None]:
        choice = default_for(repo, rel, leg, reason)
        key = (choice["template"], choice["source"], choice["selection"], choice["why"])
        if key not in index:
            index[key] = dict(choice, files=[])
            groups.append(index[key])
        if rel:
            index[key]["files"].append(rel)
    return {"leg": leg, "groups": groups}


def template_for(plan: dict, path: str):
    return next((g["template"] for g in plan["groups"] if path in g["files"]), None)


def plan_summary(plan: dict) -> dict:
    """The leg's extra fields: where its command came from and how much it runs."""
    return {k: ",".join(dict.fromkeys(g[k] for g in plan["groups"])) for k in ("source", "selection")}


def use_scratch(repo: Path) -> None:
    """SCRATCH_DIR (.plan-guard.conf, the environment wins): the temp dir for this run and the
    commands it starts, as the shell tools do it."""
    scratch = conf_setting(load_plan_guard().read_repo_config(repo), "SCRATCH_DIR")
    if scratch:
        os.makedirs(scratch, exist_ok=True)
        os.environ["TMPDIR"] = scratch
        tempfile.tempdir = scratch


def conf_setting(conf: dict, key: str) -> str:
    return os.environ.get(key) or conf.get(key) or ""


SELECTION_RANK = {"whole-suite": 0, "unknown": 1, "package": 2, "related": 3}


def describe(plan: dict, per_file: bool) -> dict:
    """One leg of the `commands` answer, from the BROADEST group of its plan: when the
    samples fall into several groups (two languages, two packages), the leg is only as
    narrow as its widest group, so equip-check must see that one. per_file binds the
    group's first file ({file}); otherwise all its files ({files})."""
    group = min(plan["groups"], key=lambda g: SELECTION_RANK.get(g["selection"], 1))
    others = [g["selection"] for g in plan["groups"] if g is not group]
    why = group["why"] + ("; the other group(s) of the samples: %s" % ", ".join(others) if others else "")
    bind = group["files"][:1] if per_file else group["files"]
    command = bind_file(group["template"], bind) if group["template"] and bind else group["template"]
    return {"leg": plan["leg"], "template": group["template"], "command": command,
            "source": group["source"], "selection": group["selection"], "why": why}


def unit_samples(pg, repo: Path, args) -> list:
    """No --sample given: the unit's changed files that are source code of a known language."""
    return [p for p in declared_changes(pg, repo, args) if suffix_language(p) and not looks_like_test(p)]


def commands(args) -> int:
    pg = load_plan_guard()
    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        raise Stop("ERROR", "--repo %s is not a directory" % args.repo)
    conf = pg.read_repo_config(repo)
    samples = [os.path.relpath(s, str(repo)) if os.path.isabs(s) else os.path.normpath(s) for s in args.sample or []]
    if not samples and args.unit:
        samples = unit_samples(pg, repo, args)
    plans = [leg_plan(repo, conf, leg, given, samples)
             for leg, given in (("mutation", args.test_command), ("coverage", args.coverage_command))]
    legs = [describe(plans[0], per_file=True), describe(plans[1], per_file=False)]
    digest = settings_digest(conf, plans, adapter_fingerprints())
    return emit("COMMANDS", {"legs": legs, "settings_digest": digest})


def adapter_fingerprints() -> list:
    """(NAME, sha256 of the module) of every mutation adapter."""
    return sorted((a.NAME, hashlib.sha256(Path(a.__file__).read_bytes()).hexdigest()) for a in mutation_adapters())


def claims(adapter, path: str, repo):
    """Whether the adapter takes the file; an adapter whose language_of accepts `repo` can read the project's settings."""
    if "repo" in inspect.signature(adapter.language_of).parameters:
        return adapter.language_of(path, repo)
    return adapter.language_of(path)


def settings_digest(conf: dict, plans: list, adapters: list) -> str:
    """The `commands` settings digest: the effective templates of the plans, the CPU keys and the
    mutation adapters. Each cached result's key carries it, computed for that one file."""
    effective = {p["leg"]: sorted({g["template"] or "" for g in p["groups"]}) for p in plans}
    effective.update(affinity=conf_setting(conf, "CPU_AFFINITY"), budget=conf_setting(conf, "CPU_BUDGET"))
    # The adapters are part of what a leg runs: one added or changed means earlier
    # measurements (e.g. "unsupported language") no longer describe today's tooling.
    effective["adapters_first"] = adapters_first(conf)
    effective["adapters"] = adapters
    return hashlib.sha256(json.dumps(effective, sort_keys=True).encode("utf-8")).hexdigest()


# ----------------------------------------------------------------- result cache
# A leg's result for one file is reused only when its key is unchanged. The key is the sha256 of: the
# file's path and content, the lines measured, the path and content of every test the leg's test
# selection runs for that file, the `commands` settings digest for that file, and the version of the
# tool that measured it. Only a complete result is stored, in the run's state folder
# (<runs root>/<run id>/quality-cache/<leg>/<key>.json), never in the repository.
CACHE_FORMAT = 1
RELATED_LIST_TIMEOUT_SECONDS = 600
# One vitest context for all the files: for each, the test files `vitest related` would run for it,
# printed as "<file>\t<test file>" (vitest has no `related --list`).
VITEST_LIST_SCRIPT = (
    'const path = await import("node:path"); const { createVitest } = await import("vitest/node");'
    ' const files = process.argv.slice(1);'
    ' const ctx = await createVitest("test", { related: files.map((f) => path.resolve(f)), watch: false, run: true });'
    ' try { for (const f of files) { ctx.config.related = [path.resolve(f)];'
    ' for (const s of await ctx.getRelevantTestSpecifications()) console.log(f + "\\t" + s.moduleId); } }'
    ' finally { await ctx.close(); }'
)
RELATED_LIST_DEFAULTS = {
    "vitest": "node --input-type=module -e %s {files}" % shlex.quote(VITEST_LIST_SCRIPT),
    "jest": "npx jest --listTests --findRelatedTests {file}",
}
PACKAGE_MARKERS = {"go": "go.mod", "rust": "Cargo.toml"}


class ResultCache:
    """The stored per-file results of one leg. `folder` None: no run state folder, nothing is
    looked up or stored. `lookup` False (--no-cache): every file is measured, and stored."""

    def __init__(self, folder, lookup: bool, why):
        self.folder, self.lookup, self.why = folder, lookup, why
        self.files, self.notes = {}, []

    def get(self, key: str):
        if self.folder is None or not self.lookup:
            return None
        path = self.folder / (key + ".json")
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            self.notes.append("cache entry %s could not be read (%s): measured again" % (path.name, exc))
            return None
        if not isinstance(entry, dict) or entry.get("key") != key or entry.get("complete") is not True:
            return None
        return entry.get("result")

    def put(self, key: str, files: list, result: dict) -> None:
        if self.folder is None:
            return
        fd, tmp = tempfile.mkstemp(dir=str(self.folder), prefix=".entry-")
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"key": key, "files": files, "complete": True, "result": result}, handle, sort_keys=True)
        os.replace(tmp, str(self.folder / (key + ".json")))

    def summary(self) -> dict:
        if self.folder is None:
            return {"used": False, "why": self.why}
        out = {"used": True, "lookup": self.lookup, "dir": str(self.folder), "files": self.files,
               "reused": sum(1 for f in self.files.values() if f["cached"]),
               "measured": sum(1 for f in self.files.values() if not f["cached"])}
        if self.why:
            out["why"] = self.why
        if self.notes:
            out["notes"] = sorted(set(self.notes))
        return out


def open_cache(pg, repo: Path, args, leg_name: str) -> ResultCache:
    """The leg's cache in the run's state folder; without --run-id there is none."""
    if not getattr(args, "run_id", None):
        return ResultCache(None, False, "no --run-id: no run state folder to keep results in")
    if not pg.RUN_ID_RE.match(args.run_id):
        raise Stop("ERROR", "--run-id %r is not a run id" % args.run_id)
    run = pg.run_dir(args.run_id)
    if not run.is_dir():
        raise Stop("ERROR", "--run-id %s has no run state folder at %s" % (args.run_id, run))
    folder = run.resolve() / "quality-cache" / leg_name
    if folder == repo or repo in folder.parents:
        raise Stop("ERROR", "the run state folder %s is inside the repository; the cache must stay outside it" % run)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    why = "--no-cache: every file is measured, and its result stored" if args.no_cache else None
    return ResultCache(folder, not args.no_cache, why)


def blob_id(data: bytes) -> str:
    """git's blob id of the bytes, so a file that matches the index gets the index's id."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def path_blob(path: Path):
    if path.is_symlink():
        return blob_id(os.readlink(str(path)).encode("utf-8", "surrogateescape"))
    return blob_id(path.read_bytes()) if path.is_file() else None


def content_ids(repo: Path) -> dict:
    """Every tracked and untracked (not ignored) file of the worktree -> the blob id of its content
    now: the index's id when the file matches the index, else the id of its bytes."""
    ids = {}
    for entry in run_git(repo, "ls-files", "-s", "-z").split("\0"):
        if entry:
            meta, path = entry.split("\t", 1)
            mode, blob = meta.split()[:2]
            if mode != "160000":
                ids[path] = blob
    differ = run_git(repo, "diff", "--name-only", "-z", "--no-renames").split("\0")
    differ += run_git(repo, "ls-files", "-z", "--others", "--exclude-standard").split("\0")
    for path in filter(None, differ):
        blob = path_blob(repo / path)
        if blob is None:
            ids.pop(path, None)
        else:
            ids[path] = blob
    return ids


def tool_version(tools: Path, name: str) -> str:
    """The tool's line in the tools folder's installed.pins (its pinned commit and digest), and the
    sha256 of its executable."""
    pins, pin = tools / "installed.pins", ""
    if pins.is_file():
        pin = next((l.strip() for l in pins.read_text(encoding="utf-8").splitlines() if l.startswith(name + "=")), "")
    exe = tools / "venv" / "bin" / name
    return "%s|%s" % (pin, hashlib.sha256(exe.read_bytes()).hexdigest() if exe.is_file() else "")


def adapter_version(adapter, tools: Path, repo: Path) -> str:
    """The adapter's own version (the sha256 of its module) and, when it says, its tool's (`version`)."""
    own = hashlib.sha256(Path(adapter.__file__).read_bytes()).hexdigest()
    hook = getattr(adapter, "version", None)
    return "%s|%s" % (own, hook(tools, repo) if hook else "")


def language_key(path: str) -> str:
    return suffix_language(path) or os.path.splitext(path)[1].lower() or os.path.basename(path)


def tests_of_language(ids: dict, path: str, memo: dict) -> list:
    lang = language_key(path)
    if lang not in memo:
        memo[lang] = sorted(p for p in ids if looks_like_test(p) and language_key(p) == lang)
    return memo[lang]


def package_tests(repo: Path, ids: dict, path: str) -> list:
    """The tool's per-package default: Go runs the _test.go files of the file's module; a Rust crate's
    tests live in its sources, so all its .rs files."""
    lang = suffix_language(path)
    directory = (repo / path).parent
    while directory != repo and not (directory / PACKAGE_MARKERS[lang]).is_file():
        directory = directory.parent
    prefix = "" if directory == repo else directory.relative_to(repo).as_posix() + "/"
    suffix = "_test.go" if lang == "go" else ".rs"
    return sorted(p for p in ids if p.startswith(prefix) and p.endswith(suffix))


def repo_relative(repo: Path, name: str):
    """A test path a list command printed, relative to the repo; None when it names no file."""
    path = Path(name) if os.path.isabs(name) else repo / name
    if not path.is_file():
        return None
    real, root = os.path.realpath(str(path)), os.path.realpath(str(repo))
    return os.path.relpath(real, root) if real.startswith(root + os.sep) else real


def run_related_list(repo: Path, template: str, files: list, env: dict):
    """({file: [test paths]}, None) from a list command, or (None, why it failed). With {files} it runs
    once and prints "<file>\\t<test>" lines; with {file} it runs per file and prints one test per line."""
    batch = "{files}" in template
    found = {f: set() for f in files}
    for group in ([files] if batch else [[f] for f in files]):
        try:
            proc = subprocess.run(["sh", "-c", bind_file(template, group)], cwd=str(repo), env=env,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  universal_newlines=True, errors="replace", timeout=RELATED_LIST_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            return None, "ran past %d seconds" % RELATED_LIST_TIMEOUT_SECONDS
        if proc.returncode != 0:
            return None, "exited %d: %s" % (proc.returncode, " | ".join(proc.stderr.strip().splitlines()[-3:]))
        for line in proc.stdout.splitlines():
            source, sep, test = line.partition("\t") if batch else (group[0], "\t", line)
            test = repo_relative(repo, test.strip()) if sep and source in found and test.strip() else None
            if test:
                found[source].add(test)
    return {f: sorted(tests) for f, tests in found.items()}, None


def related_tests(repo: Path, conf: dict, leg: str, given, list_command, files: list, ids: dict, env: dict, notes: list) -> dict:
    """file -> the tests the leg's selection runs for it. A list command (RELATED_TESTS_COMMAND, else
    the runner's own when the leg runs the runner's related-tests default) names them; the tool's
    per-package default names its package's; otherwise every test file of the file's language."""
    out, by_list, memo = {}, {}, {}
    for path in files:
        group = leg_plan(repo, conf, leg, given, [path])["groups"][0]
        default = default_for(repo, path, leg, "")
        if list_command:
            by_list.setdefault(list_command, []).append(path)
        elif default["source"].startswith("default:") and group["template"] == default["template"]:
            by_list.setdefault(RELATED_LIST_DEFAULTS[default["source"].split(":", 1)[1]], []).append(path)
        elif group["selection"] == "package" and suffix_language(path) in PACKAGE_MARKERS:
            out[path] = package_tests(repo, ids, path)
        else:
            out[path] = tests_of_language(ids, path, memo)
            notes.append("%s: the key takes every %s test file (%s)" % (path, language_key(path), group["why"]))
    for template, paths in by_list.items():
        listed, why = run_related_list(repo, template, paths, env)
        if listed is None:
            notes.append("the related-tests list command %s; the key takes every test file of the language" % why)
            listed = {p: tests_of_language(ids, p, memo) for p in paths}
        out.update(listed)
    return out


def adapter_tests(adapter, repo: Path, files: list, ids: dict, notes: list) -> dict:
    """file -> the tests the adapter runs for it: its `related_tests(repo, files)` when it has one and
    it answers, else every test file of its languages."""
    hook = getattr(adapter, "related_tests", None)
    named = hook(repo, files) if hook else None
    if isinstance(named, dict) and all(isinstance(named.get(f), list) for f in files):
        return {f: sorted(named[f]) for f in files}
    notes.append("%s names no covering tests: the key takes every test file of its languages" % adapter.NAME)
    every = sorted(p for p in ids if adapter.language_of(p) and adapter.is_test(p))
    return {f: every for f in files}


def test_ids(ids: dict, tests: list) -> list:
    """[[test path, the blob id of its content now]]: what a key holds of the tests a leg runs for a file."""
    return [[t, ids.get(t) or (path_blob(Path(t)) if os.path.isabs(t) else None)] for t in tests]


def result_key(leg_name: str, path: str, ids: dict, tests: list, **parts) -> str:
    material = dict(parts, format=CACHE_FORMAT, leg=leg_name, file=path, content=ids.get(path), tests=test_ids(ids, tests))
    return hashlib.sha256(json.dumps(material, sort_keys=True).encode("utf-8")).hexdigest()


def file_settings(repo: Path, conf: dict, test_command, coverage_command, path: str, adapters: list) -> str:
    """The `commands` settings digest with this one file as the sample."""
    plans = [leg_plan(repo, conf, "mutation", test_command, [path]),
             leg_plan(repo, conf, "coverage", coverage_command, [path])]
    templates = [g["template"] or "" for p in plans for g in p["groups"]]
    scripts = command_scripts(repo, templates)
    if not scripts:
        return settings_digest(conf, plans, adapters)
    return hashlib.sha256((settings_digest(conf, plans, adapters) + json.dumps(scripts, sort_keys=True)).encode("utf-8")).hexdigest()


def command_scripts(repo: Path, templates: list) -> dict:
    """The content of the repository scripts a leg's commands run, with their neighbours in the same folder (a
    script calls the ones beside it): a fixed script must not leave results measured by the broken one in the cache."""
    out = {}
    for template in templates:
        for word in template.split():
            target = repo / word
            if not word or word.startswith("{") or not target.is_file():
                continue
            if not target.is_relative_to(repo):
                out[str(target)] = path_blob(target)
                continue
            for sibling in sorted(target.parent.iterdir()):
                if sibling.is_file():
                    out[str(sibling.relative_to(repo))] = path_blob(sibling)
    return out


BASELINE_STAND_IN_SECONDS = 1  # how long the stand-in for a cached baseline lasts (a whole number of seconds: it is `sleep`ed)
MUTATION_WORKERS_MARK = "*/target/mutation-workers/*"  # mutator runs a mutant in an overlay below this; its baseline runs in the project root
DEFAULT_TIMEOUT_FACTOR = 10.0  # mutator's own default


def baseline_command(command: str, cached_seconds, record: Path) -> str:
    """The --test-command to give mutator for one file: `command`, except that its baseline run (the one in the project
    root, before any mutant) is either measured and recorded in `record` (nothing cached yet), or, when `cached_seconds`
    says an earlier box measured it green on the same content, replaced by a stand-in that passes after
    BASELINE_STAND_IN_SECONDS. mutator times the baseline and kills a mutant after factor times that, so the caller
    passes --timeout-factor scaled to carry the cached time (see stand_in_factor). A mutant (a cwd below
    target/mutation-workers) always runs the real command."""
    real = "sh -c %s" % shlex.quote(command)
    head = 'case "$(pwd -P)" in %s) exec %s ;; esac; ' % (MUTATION_WORKERS_MARK, real)
    if cached_seconds is not None:
        return head + "sleep %d" % BASELINE_STAND_IN_SECONDS
    # date +%s%N: nanoseconds; the record is "<exit code> <start> <end>", written after the command, whatever its exit
    return (head + 's=$(date +%%s%%N); %s; rc=$?; e=$(date +%%s%%N); echo "$rc $s $e" >>%s; exit $rc' % (real, shlex.quote(str(record))))


def read_baseline_record(record: Path):
    """(exit code, seconds) of the baseline run baseline_command recorded, or None when it recorded nothing."""
    try:
        code, start, end = record.read_text(encoding="utf-8").split()[-3:]
        return int(code), (int(end) - int(start)) / 1e9
    except (OSError, ValueError):
        return None


def stand_in_factor(factor: float, cached_seconds: float) -> str:
    """--timeout-factor for a call whose baseline is the stand-in: the stand-in lasts BASELINE_STAND_IN_SECONDS, the real
    baseline lasted `cached_seconds`, so a mutant gets the same time as when the real one was measured."""
    return "%.6g" % max(factor * cached_seconds / BASELINE_STAND_IN_SECONDS, 1e-6)


PREPARE_LIMIT_SECONDS = 3600  # one file's set-up (MUTATION_PREPARE_COMMAND) may not run longer than this


def partial_reason(budget: int, unreached: int, spent: dict, workers: int) -> str:
    """Why a box ended short, with what one mutant cost: U12 (2026-12-16) ran four boxes in a row that never reached its
    sign-up files, because nobody read that each mutant took over a minute; the cause was the test runner, not the code."""
    reason = "budget of %ds exceeded; %d site(s) not reached" % (budget, unreached)
    if not spent["mutants"]:
        return reason + "; no mutant finished inside the box: time one mutant's test command before running another box"
    cost = spent["seconds"] * max(1, workers) / spent["mutants"]
    return reason + ("; %.1f s per mutant over %d measured, so about %d more boxes for the rest: make the test command "
                     "cheaper (stop at the first failure, slow tests last) before running another box"
                     % (cost, spent["mutants"], -(-int(unreached * cost) // max(1, workers * budget))))


COST_LIMIT_KEY = "MUTATION_MAX_SECONDS_PER_MUTANT"
MUTATION_EXCLUDE_KEY = "MUTATION_EXCLUDE_PATHS"  # comma-separated globs, as GENERATED_PATHS
COST_LIMIT_DEFAULT = 30.0


def cost_file(pg, args, state: Path) -> Path:
    """Where a partial box leaves its cost: in the run (so a box from another worktree of the unit sees it), else the state."""
    if getattr(args, "run_id", None) and pg.RUN_ID_RE.match(args.run_id) and pg.run_dir(args.run_id).is_dir():
        return pg.run_dir(args.run_id) / "mutation-cost" / ("%s.json" % args.unit)
    return state / "mutation-cost.json"


def cost_gate(path: Path, limit: float, accepted: str):
    """Refuse a box while the unit's last box ended partial at more than `limit` worker-seconds per mutant: U12
    (2026-12-16) ran five boxes over nine hours at 60-150 s per mutant because a printed warning was read and overridden."""
    if not path.is_file():
        return
    last = json.loads(path.read_text(encoding="utf-8"))
    if last["cost"] > limit:
        raise Stop("REFUSED", "the last box ended partial at %.1f s per mutant (limit %.0f, %s); fix the test command "
                   "and use --probe for a bounded sample. A reason alone cannot override the limit"
                   % (last["cost"], limit, COST_LIMIT_KEY))


def record_cost(path: Path, spent: dict, workers: int, partial: bool):
    if not partial:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    cost = spent["seconds"] * max(1, workers) / spent["mutants"] if spent["mutants"] else float("inf")
    path.write_text(json.dumps({"cost": cost, "mutants": spent["mutants"]}), encoding="utf-8")


def bundle_key(keys: dict, files: list) -> str:
    """The key of one adapter run over several files whose report has no per-file kill count."""
    return hashlib.sha256(json.dumps(sorted([f, keys[f]] for f in files)).encode("utf-8")).hexdigest()


def split_report(report: dict, files: list):
    """{file: its own result} from an adapter's report, or None when the kills cannot be split by file
    (no `killed_by_file`, several files) or a site names a file the run was not given."""
    by_file = report.get("killed_by_file")
    if not isinstance(by_file, dict) and len(files) != 1:
        return None
    if any(s["file"] not in files for s in report["survived"] + report["uncovered"]):
        return None
    kills = by_file if isinstance(by_file, dict) else {files[0]: report["killed"]}
    return {f: {"killed": int(kills.get(f, 0)), "survived": [s for s in report["survived"] if s["file"] == f],
                "uncovered": [s for s in report["uncovered"] if s["file"] == f]} for f in files}


def mutation_keys(pg, repo: Path, conf: dict, args, tools: Path, targets: list, groups: dict, changed: dict, env: dict, cache, policy: str = "",
                  baselines: dict = None, selected: dict = None) -> dict:
    """file -> key, for every file the mutation leg would measure. `baselines`, when given, is filled with file ->
    the key of that file's baseline: what decides whether the unmutated tree passes its tests, and how long that
    takes (see baseline_command). `selected`, when given, is filled with file -> the test files the leg's selection
    runs for it, each with the id of its content now (test_ids): the per-function keys hold them too."""
    ids, adapters = content_ids(repo), adapter_fingerprints()
    list_command = project_setting(args.related_tests_command, pg, repo, "RELATED_TESTS_COMMAND")
    tests = related_tests(repo, conf, "mutation", args.test_command, list_command, targets, ids, env, cache.notes)
    keys, version = {}, tool_version(tools, "mutator")
    for path in targets:
        settings = file_settings(repo, conf, args.test_command, args.coverage_command, path, adapters)
        # Invalidate file and site results from before the clean Python worker check.
        if path.endswith(".py") and max_per_line(conf):
            settings += "|python-worker-baseline-v1"
        keys[path] = result_key("mutation", path, ids, tests[path], lines=changed[path], tool=version, settings=settings,
                                **({"policy": policy} if policy else {}))
        if selected is not None:
            selected[path] = test_ids(ids, tests[path])
        if baselines is not None:
            # No lines, no policy: the baseline runs no mutant. The file's bytes, its tests' bytes, the test command and the
            # scripts it runs (in `settings`) decide it; the commit does not, so a box on a new HEAD that touched other files reuses it.
            baselines[path] = result_key("mutation-baseline", path, ids, tests[path], tool=version, settings=settings)
    for adapter, files in groups.items():
        live = [f for f in files if changed[f]]
        named = adapter_tests(adapter, repo, live, ids, cache.notes) if live else {}
        version = adapter_version(adapter, tools, repo)
        for path in live:
            keys[path] = result_key("mutation", path, ids, named[path], lines=changed[path], tool=version,
                                    settings=file_settings(repo, conf, args.test_command, args.coverage_command, path, adapters))
    return keys


# Arid lines: mutants there change output nobody asserts on (a log line, an error message), so they survive for
# no reason and cost a test run each. Per language: (kind, regex on the source line or, for "func", on the
# function's header line, why). A project adds line patterns with MUTATION_ARID_PATTERNS (regexes separated by
# ";;"). shortcut: the match is per line, so the continuation lines of a multi-line log call are not caught;
# upgrade to a syntax-tree rule if that shows up in a unit's survivors.
# A fourth kind, "after", has a fourth field: (kind, regex on the line, why, regex on the previous non-blank line). The
# line's regex captures an identifier in group 1, and "<ident>" in the previous line's regex stands for it escaped: the
# line is arid only when both match, so a rule can lean on the line above (an error known to be non-nil there).
ARID_TABLE = {
    "go": [
        ("line", r"^\s*(?:[\w.]+\.)?(?:slog|log|logger|Logger)\.\w+\(", "log call: output only"),
        ("line", r"^\s*(?:return\s+(?:[^,()]+,\s*)*|\w+\s*:?=\s*)?(?:fmt\.Errorf|errors\.New|apierr\.\w+)\(", "builds an error message"),
        ("line", r"^\s*(?:[\w.]+\.)?(?:prometheus|\w*(?:[Mm]etrics?|[Cc]ounter|[Gg]auge|[Hh]istogram)\w*)\.\w+",
         "updates a metric"),
        ("line", r"^\s*defer\s+[\w.]+\.Close\(\)\s*$", "deferred Close: its error is not asserted"),
        ("func", r"^func\s+\([^)]*\)\s*(?:String|GoString|LogValue|Error)\(", "formatting method"),
        # `return 0, err` right under `if err != nil {`: err is non-nil there and the caller reads only err. A final
        # `return 0, err` is not matched: its err may be nil, so its zero is a value callers read.
        ("after", r"^\s*return\s+(?:(?:0|0\.0|false|\"\"|``|nil)\s*,\s*)+(\w+)\s*$",
         "zero value beside a non-nil error: callers read only the error", r"^\s*if\s+<ident>\s*!=\s*nil\s*\{\s*$"),
    ],
    "python": [
        ("line", r"^\s*(?:self\.)?(?:logging|logger|log|_log|LOG)\.\w+\(", "log call: output only"),
        ("line", r"^\s*raise\s+\w+\(\s*f?[\"']", "builds an error message"),
        ("line", r"^\s*[\w.]*(?:metric|counter|gauge|histogram)\w*\.(?:inc|dec|set|observe|labels)\b", "updates a metric"),
    ],
    "js": [
        ("line", r"^\s*(?:console|logger|log)\.\w+\(", "log call: output only"),
        ("line", r"^\s*throw\s+new\s+\w*Error\(\s*[`\"']", "builds an error message"),
        ("line", r"^\s*[\w.]*(?:[Mm]etric|[Cc]ounter|[Gg]auge|[Hh]istogram)\w*\.(?:inc|dec|set|observe|labels)\(",
         "updates a metric"),
    ],
    "java": [
        ("line", r"^\s*(?:LOG|LOGGER|log|logger)\.\w+\(", "log call: output only"),
        ("line", r"^\s*throw\s+new\s+\w+\(\s*\"", "builds an error message"),
    ],
    "rust": [
        ("line", r"^\s*(?:log::|tracing::)?(?:trace|debug|info|warn|error|println|eprintln)!\(", "log call: output only"),
    ],
}
MAX_PER_LINE_KEY, ARID_PATTERNS_KEY, PERTEST_MAP_KEY = "MUTATION_MAX_PER_LINE", "MUTATION_ARID_PATTERNS", "MUTATION_PERTEST_MAP"
PREPARE_KEY = "MUTATION_PREPARE_COMMAND"
NARROW_TESTS = 2  # a site reached by at most this many tests runs in the first tier of a time-boxed run


def arid_language(path: str):
    return suffix_language(path) or ("java" if path.endswith(".java") else None)


def arid_rows(path: str, conf: dict) -> list:
    """[(kind, compiled regex, why, previous-line regex template or None)]."""
    rows = [(row[0], re.compile(row[1]), row[2], row[3] if len(row) > 3 else None) for row in ARID_TABLE.get(arid_language(path), [])]
    for rx in filter(None, (p.strip() for p in conf_setting(conf, ARID_PATTERNS_KEY).split(";;"))):
        try:
            rows.append(("line", re.compile(rx), "%s: %s" % (ARID_PATTERNS_KEY, rx), None))
        except re.error as exc:
            raise Stop("ERROR", "%s in .plan-guard.conf: %r is not a regex (%s)" % (ARID_PATTERNS_KEY, rx, exc))
    return rows


def go_functions(text: str) -> list:
    """[(start, end, header)] of the top-level functions of gofmt'd Go source: `func` at column 0 up to the `}` at column 0."""
    lines, out, start = text.split("\n"), [], None
    for number, line in enumerate(lines, 1):
        if start is None and line.startswith("func "):
            if line.rstrip().endswith("}") and not line.rstrip().endswith("{"):
                out.append((number, number, line.strip()))
            else:
                start = number
        elif start is not None and line.startswith("}"):
            out.append((start, number, lines[start - 1].strip()))
            start = None
    return out


def arid_lines(path: str, text: str, wanted: set, rows: list) -> dict:
    """{line: reason} for the wanted lines no mutant is worth running on."""
    lines, found = text.split("\n"), {}
    for kind, rx, why, before in rows:
        if kind == "func" and path.endswith(".go"):
            for start, end, header in go_functions(text):
                if rx.search(header):
                    found.update({n: why for n in wanted if start <= n <= end})
        elif kind == "line":
            found.update({n: why for n in wanted if n <= len(lines) and rx.search(lines[n - 1])})
        elif kind == "after":
            for n in wanted:
                match = rx.search(lines[n - 1]) if n <= len(lines) else None
                above = next((l for l in reversed(lines[:n - 1]) if l.strip()), "") if match else ""
                if match and re.search(before.replace("<ident>", re.escape(match.group(1))), above):
                    found[n] = why
    return found


def max_per_line(conf: dict):
    value = conf_setting(conf, MAX_PER_LINE_KEY).strip()
    if not value:
        return None
    if not value.isdigit() or int(value) < 1:
        raise Stop("ERROR", "%s=%s in .plan-guard.conf: give a whole number of at least 1" % (MAX_PER_LINE_KEY, value))
    return int(value)


def policy_digest(conf: dict, cap) -> str:
    """What decides which sites a run measures: a change must not reuse results measured under another policy."""
    table = json.dumps(ARID_TABLE, sort_keys=True) + conf_setting(conf, ARID_PATTERNS_KEY)
    return hashlib.sha256((table + "|go-joins-v1|%s" % cap).encode("utf-8")).hexdigest()


def read_pertest_map(repo: Path, conf: dict, path: str, notes: list):
    """The per-test coverage map of one file (MUTATION_PERTEST_MAP, {file} replaced), or None: it is never required."""
    template = conf_setting(conf, PERTEST_MAP_KEY).strip()
    if not template:
        return None
    where = Path(template.replace("{file_sha256}", hashlib.sha256(path.encode("utf-8")).hexdigest()).replace("{file}", path))
    where = where if where.is_absolute() else repo / where
    try:
        doc = json.loads(where.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        notes.append("per-test map %s could not be read (%s): the per-file rule applies" % (where, exc))
        return None
    tests = doc.get("tests") if isinstance(doc, dict) else None
    if not isinstance(tests, dict) or not all(isinstance(t, dict) and isinstance(t.get("lines"), list) for t in tests.values()):
        notes.append("per-test map %s has no usable \"tests\": the per-file rule applies" % where)
        return None
    return tests


def pertest_dir(repo: Path, conf: dict):
    """The folder MUTATION_PERTEST_MAP writes to, or None: it outlives the run, so the per-function cache can use it."""
    template = conf_setting(conf, PERTEST_MAP_KEY).strip()
    if not template:
        return None
    where = Path(template.split("{", 1)[0] + "x").parent  # the folder part, before any placeholder
    return str(where if where.is_absolute() else repo / where)


def covering_tests(tmap: dict, start: int, end: int) -> list:
    """[[test, source hash]] of the tests whose covered lines meet start..end."""
    return sorted([name, t.get("src_sha256")] for name, t in tmap.items() if any(start <= n <= end for n in t["lines"]))


def tiered_lines(lines: list, tmap) -> list:
    """[(tier, lines)]: sites few tests reach first (a mutant there is the likeliest to survive and the cheapest to
    judge), then the rest. Without a map one tier."""
    if not tmap or not lines:
        return [(0, lines)] if lines else []
    count = lambda n: sum(1 for t in tmap.values() if n in t["lines"])
    narrow = [n for n in lines if count(n) <= NARROW_TESTS]
    rest = [n for n in lines if count(n) > NARROW_TESTS]
    return ([(0, narrow)] if narrow else []) + ([(1, rest)] if rest else [])


def function_key(path: str, header: str, text: str, tests: list, lines: list, **parts) -> str:
    material = dict(parts, format=CACHE_FORMAT, leg="mutation-function", file=path, header=header, text=text, tests=tests, lines=lines)
    return hashlib.sha256(json.dumps(material, sort_keys=True).encode("utf-8")).hexdigest()


def killed_by_line(lines: list, only: str, wanted=None) -> dict:
    """{line: kills} of one mutator call, for the lines it was given (`wanted`, as parse_results)."""
    out = {}
    for line in lines:
        hit = RESULT_RE.match(line)
        if hit and hit.group(1) == "KILLED" and hit.group(2) == only and (wanted is None or int(hit.group(3)) in wanted):
            out[int(hit.group(3))] = out.get(int(hit.group(3)), 0) + 1
    return out


def representative_lines(lines, text, limit):
    """Spread a bounded pilot over functions, preferring conditionals to constants."""
    owners = {n: start for start, end, _ in go_functions(text) for n in range(start, end + 1)}
    source = text.splitlines()
    def priority(n):
        line = source[n - 1] if 0 < n <= len(source) else ""
        return (not re.search(r"\b(if|case|for|switch)\b|==|!=|<=|>=|&&|\|\||[<>!]", line), n)
    ranked = sorted(lines, key=priority)
    seen, first, rest = set(), [], []
    for n in ranked:
        owner = owners.get(n, 0)
        (rest if owner in seen else first).append(n)
        seen.add(owner)
    return sorted((first + rest)[:limit])


def reach_batches(items, reach, probe, limit=10):
    """Run the least exercised lines first, grouping calls to share baselines.
    No count (including an uncovered line) is grounds to drop a site."""
    ranked = sorted((reach.get((i["path"], n), float("inf")), i["path"], n)
                    for i in items for n in i["lines"])
    batches = []
    for deferred, part in ((False, ranked[:limit]), (probe, ranked[limit:])):
        grouped = {}
        for _, path, n in part:
            grouped.setdefault(path, []).append(n)
        batches.extend(dict(path=path, lines=sorted(lines), deferred=deferred)
                       for path, lines in grouped.items())
    return batches


def scan_counts(mutator: str, repo: Path, env: dict, path: str, lines: list, verified=None) -> dict:
    """{line: how many sites the tool finds there}; empty when the scan fails."""
    try:
        proc = subprocess.run([mutator, "--root", str(repo), "--scan", "--lines", ",".join(str(n) for n in lines), path],
                              cwd=str(repo), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              universal_newlines=True, errors="replace", stdin=subprocess.DEVNULL, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return {}
    out = {}
    for row in proc.stdout.splitlines():
        hit = SCAN_RE.match(row)
        if hit and hit.group(1) == path:
            out[int(hit.group(2))] = out.get(int(hit.group(2)), 0) + 1
    # Only a complete, parseable scan may remove lines from the baseline.
    if verified is not None and proc.returncode == 0:
        header = re.search(r"^Scan: (\d+) mutation sites? in (.+)$", proc.stdout, re.M)
        if header and header[2] == path and int(header[1]) == sum(out.values()) and set(out) <= set(lines):
            verified.add(path)
    return out


ADAPTER_COUNT_NAMES = ("mutants_excluded", "mutants_skipped", "mutants_unfinished")


def adapter_counts(report: dict) -> dict:
    """What an adapter's report counts besides killed, survived and uncovered, for the leg's data: mutants that did
    not compile or crashed (excluded), that the tool ignored (skipped), that it did not finish (unfinished).
    Only what the report gives: an adapter that does not count one leaves it out, not 0."""
    names = {"mutants_excluded": "excluded", "mutants_skipped": "skipped", "mutants_unfinished": "unfinished"}
    return {name: int(report[key]) for name, key in names.items() if key in report}


def add_counts(totals: dict, source: dict) -> None:
    """Add the adapter counts a report or a cached result holds to the leg's totals."""
    for name in ADAPTER_COUNT_NAMES:
        if name in source:
            totals[name] = totals.get(name, 0) + source[name]


def adapter_result(report: dict) -> dict:
    """What the result cache keeps of an adapter run that gave no per-file split: the sites, and the run's counts."""
    return {"killed": report["killed"], "survived": report["survived"], "uncovered": report["uncovered"], **adapter_counts(report)}


def run_adapter_mutation(adapter, repo: Path, env: dict, files: list, changed: dict, workers: int, remaining: float, test_command):
    """(report, exit code or None, output lines). The adapter writes its report to a
    directory outside the worktree."""
    with tempfile.TemporaryDirectory(prefix="quality-mutation-") as tmp:
        out = Path(tmp)
        command = adapter.command(repo, files, {f: changed[f] for f in files}, workers, int(remaining), out, test_command)
        lines, code, _elapsed = run_tool(command, repo, env, remaining)
        try:
            report = adapter.read_report(out, repo)
        except (KeyError, TypeError, ValueError, OSError) as exc:
            if code is None:
                return {"killed": 0, "survived": [], "uncovered": []}, code, lines
            said = " | ".join(l.strip() for l in lines if l.strip())[-1500:]  # the tool's own words: without them the cause is lost with its folder
            raise Stop("ERROR", "%s's report could not be read: %s: %s; exit %s; its last output: %s" % (adapter.NAME, type(exc).__name__, exc, code, said))
    return report, code, lines


def mutation(args) -> int:
    """Charge failed attempts too. One database-heavy mutation job at a time per run."""
    pg = load_plan_guard()
    repo = Path(args.repo).resolve()
    critical = args.rigor == "critical"
    cap = min(pg.mutation_budget(repo)[0], 900 if critical else
              min(300, pg.positive_int_conf(repo, "MUTATION_TIME_BUDGET_SECONDS_NONCRITICAL", 300)[0]))
    if args.budget_seconds is not None and not 0 < args.budget_seconds <= cap:
        raise Stop("REFUSED", "mutation budget must be between 1 and %d seconds" % cap)
    args.budget_seconds = args.budget_seconds or cap
    if args.probe:
        args.budget_seconds = min(120, args.budget_seconds)
    args.started = time.monotonic()
    if not args.run_id:
        return measured_mutation(args)
    if not pg.RUN_ID_RE.fullmatch(args.run_id) or args.run_id in (".", ".."):
        raise Stop("REFUSED", "invalid run ID")
    root = pg.run_dir(args.run_id)
    if not root.is_dir():
        raise Stop("REFUSED", "missing run directory")
    with (root / "mutation.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Stop("REFUSED", "mutation already active for this run; queue behind it")
        log = root / "mutation-attempts.jsonl"
        untracked = run_git(repo, "ls-files", "--others", "--exclude-standard", "-z").split("\0")
        key = hashlib.sha256(json.dumps([args.unit, run_git(repo, "rev-parse", "HEAD"),
                                         tracked_snapshot(repo, filter(None, untracked))], sort_keys=True).encode()).hexdigest()
        used = 0
        if log.exists():
            for line in log.read_text().splitlines():
                row = json.loads(line)
                if row["key"] == key:
                    used += row["seconds"]
        args.budget_seconds = min(args.budget_seconds, int(cap - used))
        if args.budget_seconds <= 0:
            raise Stop("REFUSED", "mutation budget spent for this unit and tree; fix the inputs before retrying")
        args.performance = {}
        status = "error"
        try:
            result = measured_mutation(args)
            status = args.performance.get("status", "unknown")
            return result
        except Stop as exc:
            status = exc.word.lower()
            args.performance["reason"] = exc.message[:250]
            raise
        finally:
            with log.open("a") as out:
                print(json.dumps(dict(args.performance, key=key, unit=args.unit, status=status,
                                      seconds=round(time.monotonic() - args.started, 3),
                                      at=time.time(), probe=args.probe)), file=out)


def measured_mutation(args) -> int:
    pg = load_plan_guard()
    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        raise Stop("ERROR", "--repo %s is not a directory" % args.repo)
    conf = pg.read_repo_config(repo)
    adapter_test_command = project_setting(args.test_command, pg, repo, "MUTATION_TEST_COMMAND")
    state = state_dir(repo, args.unit)
    stale_state(state, repo)
    restored = []

    def finish(status, reason, data=None, diagnostics=None, **extra):
        check_revision(repo, watch)
        if hasattr(args, "performance"):
            args.performance.update(status=status, reason=reason,
                                    timing=(data or {}).get("timing"), reused=extra.get("reused_sites", 0))
        if restored:
            extra["restored"] = sorted(set(restored))
        if diagnostics is not None:
            extra["diagnostics"] = diagnostics
        word = {"ran": "RAN", "partial": "PARTIAL", "skipped": "SKIPPED"}[status]
        return emit(word, leg(status, reason, data, **extra))

    watch = {}
    if args.watch_ref:
        if not args.base or not args.watch_ref.startswith("refs/heads/") or run_git(repo, "status", "--porcelain"):
            raise Stop("REFUSED", "--watch-ref needs a clean isolated checkout, --base and a full branch ref")
        watch = dict(SHIP_MUTATION_WATCH_REF=args.watch_ref, SHIP_MUTATION_PIN=run_git(repo, "rev-parse", "HEAD").strip())
        check_revision(repo, watch)
    if args.rigor == "trivial":
        return finish("skipped", "rigor is trivial: mutation is skipped")
    candidates = declared_changes(pg, repo, args)
    if not candidates:
        return finish("skipped", nothing_to_measure(pg, repo, args), files=[])
    # test support that is not a test file (a rig, a fixture package): mutating it tests the tests (U13, 2026-12-16)
    excluded = [g.strip() for g in conf_setting(conf, MUTATION_EXCLUDE_KEY).split(",") if g.strip()]
    candidates = [p for p in candidates if not is_generated(p, excluded)]
    if not candidates:
        return finish("skipped", "every changed file is excluded by %s" % MUTATION_EXCLUDE_KEY, files=[])
    costs = cost_file(pg, args, state)
    limit = float(conf_setting(conf, COST_LIMIT_KEY) or COST_LIMIT_DEFAULT)
    if not args.probe:
        cost_gate(costs, limit, args.accept_cost or "")
    tools = tools_dir(args.tools_dir)
    mutator = tools / "venv" / "bin" / "mutator"
    if not (os.access(str(mutator), os.X_OK) and os.access(str(tools / "venv" / "bin" / "python"), os.X_OK)):
        return finish("skipped", "mutator is not installed at %s; run make tools-sync" % mutator, files=[])
    registry = query_tool(tools, repo, candidates)
    adapters = adapters_in_order(mutation_adapters(), adapters_first(conf))
    firsts = [a for a in adapters if a.NAME in adapters_first(conf)]
    first_paths = {f["path"] for f in registry["files"] if any(claims(a, f["path"], repo) for a in firsts)}
    source = [f["path"] for f in registry["files"] if f["language"] and not f["test"] and f["path"] not in first_paths]
    unsupported = [f["path"] for f in registry["files"] if not f["language"] or f["path"] in first_paths]
    groups, adapter_skips, unclaimed = {}, [], []
    for path in unsupported:
        owner = next((a for a in adapters if claims(a, path, repo)), None)
        if owner is None:
            unclaimed.append(path)
        elif not owner.is_test(path):
            groups.setdefault(owner, []).append(path)
    unsupported = unclaimed
    for adapter in list(groups):
        why = adapter.problem(tools, repo)
        if why:
            adapter_skips.append("%s: %s" % (adapter.NAME, why))
            unsupported += groups.pop(adapter)
    adapter_files = [f for adapter in groups for f in groups[adapter]]
    if not source and not adapter_files:
        reasons = []
        if unsupported and not adapter_skips:
            exts = sorted({os.path.splitext(p)[1] or p for p in unsupported})
            reasons.append("unsupported language: %s; a mutation adapter for it can be added in mutation_adapters/" % ", ".join(exts))
        if adapter_skips:
            reasons.append("mutation adapter cannot run: " + "; ".join(adapter_skips))
        if reasons:
            return finish("skipped", "; ".join(reasons), files=[], excluded=unsupported)
        return finish("skipped", "no changed source files in the declared set", files=[])
    env = dict(os.environ, PATH=tool_path(repo), **watch)
    batch_lines = conf.get("MUTATION_BATCH_LINES") == "on"
    if args.run_id and not args.no_cache:
        env["SHIP_MUTATION_RUN"] = args.run_id
    problems = coverage_problems(repo, registry["packages"], env,
                                 args.coverage_command or conf.get("COVERAGE_COMMAND")) if source else []
    if problems:
        return finish("skipped", "coverage tooling missing (the runner installs nothing): " + "; ".join(problems), files=source)

    everything = source + adapter_files
    ranges = changed_ranges(repo, base_ref(repo, args), everything)
    changed = {f: sorted({n for lo, hi in ranges[f] for n in range(lo, hi + 1)}) for f in everything}
    unchanged = [f for f in everything if not changed[f]]
    targets = [f for f in source if changed[f]]
    if not targets and not any(changed[f] for f in adapter_files):
        return finish("skipped", "no changed lines in the declared source files", files=everything, unchanged=unchanged)
    line_sets = {f: set(changed[f]) for f in everything}
    test_plan = leg_plan(repo, conf, "mutation", args.test_command, targets)
    cover_plan = leg_plan(repo, conf, "coverage", args.coverage_command, targets)
    cache = open_cache(pg, repo, args, "mutation")
    cap = max_per_line(conf)
    policy = policy_digest(conf, cap)
    bkeys = {}  # file -> the key of its baseline (what mutator times before its mutants), see baseline_command
    ftests = {}  # file -> the test files the leg runs for it, with their content ids: part of each of its functions' keys
    keys = mutation_keys(pg, repo, conf, args, tools, targets, groups, changed, env, cache, policy, bkeys, ftests) if cache.folder else {}
    site_keys = dict(keys) if cap == 1 else {}
    # per file: the lines no mutant is worth running on, the lines left to measure, and (Go, with a per-test map) the
    # per-function cache: a function's result is reused while its text, the tests covering it and the file's test files are unchanged
    arid, todo, tmaps, fplan = {}, {}, {}, {}
    version = tool_version(tools, "mutator")
    for path in targets:
        text = (repo / path).read_text(encoding="utf-8", errors="replace")
        arid[path] = arid_lines(path, text, set(changed[path]), arid_rows(path, conf))
        todo[path] = [n for n in changed[path] if n not in arid[path]]
        tmaps[path] = read_pertest_map(repo, conf, path, cache.notes)
        if not (cache.folder and tmaps[path] and suffix_language(path) == "go"):
            continue
        keys.pop(path, None)  # the per-function rule replaces the per-file one for this file
        source_lines, entries = text.split("\n"), []
        settings = file_settings(repo, conf, args.test_command, args.coverage_command, path, adapter_fingerprints())
        for start, end, header in go_functions(text):
            wanted = [n for n in todo[path] if start <= n <= end]
            if not wanted:
                continue
            covering = covering_tests(tmaps[path], start, end)
            # test_files: the map on disk is the one an earlier run left (the prepare command and the baseline rebuild it
            # later, after the keys), so by itself it cannot say that a test was added or changed since: U2's follow-up
            # commit added the test that kills a survivor, and the function's key, and so its cached survivor, stayed.
            key = function_key(path, header, "\n".join(source_lines[start - 1:end]), covering,
                               wanted, tool=version, settings=settings, policy=policy, test_files=ftests[path])
            hit = cache.get(key) if covering else None  # no mapped test reaches it: only tests of unknown coverage do, and those always run
            hit = hit if isinstance(hit, dict) and isinstance(hit.get("killed"), int) else None
            # a reused function reports its survivors and unreached sites as its run found them: the key (its text and the
            # tests covering it) is unchanged, so measuring it again finds the same ones and only spends the time box
            entries.append({"name": header, "lines": wanted, "key": key, "covered": bool(covering), "reused": hit is not None,
                            "killed": hit["killed"] if hit else 0,
                            "survived": list(hit.get("survived") or []) if hit else [],
                            "uncovered": list(hit.get("uncovered") or []) if hit else []})
        fplan[path] = entries
        todo[path] = [n for n in todo[path] if not any(e["reused"] and n in e["lines"] for e in entries)]
    # what the cache already holds: (files, their result), per file, or per adapter run (a bundle)
    reused = [([path], cache.get(key)) for path, key in keys.items()]
    reused = [(files, result) for files, result in reused if result is not None]
    for adapter, group in groups.items():
        rest = [f for f in group if changed[f] and f in keys and not any(f in files for files, _r in reused)]
        found = cache.get(bundle_key(keys, rest)) if len(rest) > 1 else None
        if found is not None:
            reused.append((rest, found))
    done = {f for files, _r in reused for f in files}
    done |= {f for f in targets if not todo[f]}  # nothing left to run: every changed line is arid or in a reused function
    fresh = []  # (files, complete result) measured by this run

    budget = args.budget_seconds if args.budget_seconds else pg.mutation_budget(repo)[0]
    plan = width_plan(pg, repo, args)
    workers = plan["workers"]
    timed_tests = (cap == 1 and batch_lines and args.run_id and cache.lookup and
                   conf.get("MUTATION_PACKAGE_BASELINES") == "on" and conf.get("MUTATION_TEST_TIMING") == "on")
    build_threads = 2 if timed_tests and workers >= 2 else 1
    workers //= build_threads
    env = inner_env(env, workers)
    if timed_tests:
        env.update(SHIP_GO_BUILD_THREADS=str(build_threads), SHIP_TEST_LANES=str(max(1, workers // 4)))
    # the pinned tool, or the wrapper that keeps at most `cap` mutants per line (its CLI selects whole lines only)
    prefix = [str(tools / "venv" / "bin" / "python"), str(HERE / "mutator_capped.py")] if cap else [str(mutator)]
    run_env = dict(env, QUALITY_RUN_MAX_PER_LINE=str(cap)) if cap else env
    line_sets.update({f: set(todo[f]) for f in targets})
    skip_dirs = registry.get("skip_dirs", [])
    before_artifacts = artifact_paths(repo, skip_dirs)
    before_snapshot = tracked_snapshot(repo)
    if args.probe and (cap != 1 or groups):
        raise Stop("REFUSED", "--probe requires native mutation and one site per line")
    killed, survived, uncovered, unreached = 0, [], [], []
    adapter_totals = {}
    skipped_arid = skipped_cap = 0
    scanned, verified = {}, set()
    reused_files = {f for files, _r in reused for f in files}
    for path in targets:
        if path in reused_files or not (arid[path] or cap):
            continue
        counts = scan_counts(str(mutator), repo, env, path, changed[path], verified)
        scanned[path] = counts
        if batch_lines and path in verified and path.endswith(".go"):
            todo[path] = [n for n in todo[path] if n in counts]
        skipped_arid += sum(counts.get(n, 0) for n in arid[path])
        skipped_cap += sum(max(0, counts.get(n, 0) - cap) for n in todo[path]) if cap else 0
    for entries in fplan.values():
        for e in entries:
            if e["reused"]:
                killed += e["killed"]
                survived += e["survived"]
                uncovered += e["uncovered"]
    for _files, result in reused:
        killed += result["killed"]
        survived += result["survived"]
        uncovered += result["uncovered"]
        add_counts(adapter_totals, result)  # a cached result keeps the counts of its run: a cached leg shows what a fresh one does
    bad_run, exhausted = None, False
    prepared, baseline_seen = set(), {}  # files whose prepare command succeeded in this box; file -> {ran, reused, seconds}: mutator calls that timed its baseline, calls that used the cached one
    spent = {"seconds": 0.0, "mutants": 0, "prepare_seconds": 0.0}  # the mutator's own time (baselines included) and the mutants it measured
    started = args.started
    measured = [f for f in targets if f not in done]
    unresolved = []
    reused_sites, completed_sites = 0, []
    def site_key_for(path, n):
        return hashlib.sha256(("site-v1:%s:%s" % (site_keys[path], n)).encode()).hexdigest()

    # Only the single-site-per-line policy gives a line an unambiguous outcome.
    for path in measured:
        if path not in site_keys:
            continue
        missing = []
        for n in todo[path]:
            saved = cache.get(site_key_for(path, n))
            if not saved:
                missing.append(n)
                continue
            killed += saved["killed"]
            survived.extend(saved["survived"])
            uncovered.extend(saved["uncovered"])
            reused_sites += 1
        todo[path] = missing
    # most valuable first: the sites the fewest tests reach (a stable sort keeps the unit's file order inside a tier)
    items = sorted(({"path": f, "lines": lines, "tier": tier} for f in measured for tier, lines in tiered_lines(todo[f], tmaps[f])),
                   key=lambda item: item["tier"])
    pilot_left = 10
    batches = []
    for item in items:
        counts = scanned.get(item["path"], {})
        candidates = sorted(n for n in item["lines"] if counts.get(n))
        if args.probe and item["path"] not in verified:
            candidates = sorted(item["lines"])
        if args.probe and not pilot_left:
            batches.append(dict(item, deferred=True))
            continue
        if cap == 1 and candidates and pilot_left and len(candidates) > pilot_left:
            sample = (representative_lines(candidates, (repo / item["path"]).read_text(errors="replace"), pilot_left)
                      if counts else candidates[:pilot_left])
            batches.append(dict(item, lines=sample))
            pilot_left -= len(sample)
            rest = sorted(set(item["lines"]) - set(sample))
            if rest:
                batches.append(dict(item, lines=rest, deferred=args.probe))
        else:
            batches.append(item)
            if cap == 1:
                pilot_left = max(0, pilot_left - len(candidates))
    items = batches
    stop_reason = None
    save_copies(state, repo, everything)
    try:
        reuse = set()
        items_to_run = items
        reach_file = state / "reach.tsv"
        if batch_lines and cap == 1 and items and all(i["path"] in verified for i in items):
            reach_file.write_text("".join("%s\t%d\n" % (i["path"], n) for i in items for n in i["lines"]))
            env["SHIP_MUTATION_REACH"] = str(reach_file)
        # one coverage run per group of files that share a command (all targets, when the flag or the conf
        # gives the command); each per-file mutator call then reads that coverage from disk
        for group in cover_plan["groups"] if measured else []:
            group_files = [f for f in group["files"] if f not in done]
            if not group["template"] or not group_files:
                continue
            remaining = budget - (time.monotonic() - started)
            lines, code, _elapsed = run_tool(["sh", "-c", bind_file(group["template"], group_files)], repo, env, remaining) if remaining > 0 else ([], None, 0)
            if code is None:
                exhausted = True
                unreached += unreached_sites(prefix, repo, run_env, measured, set(), line_sets)
                items_to_run = []
                break
            if code != 0:
                bad_run = (code, lines, "the coverage command exited %d" % code)
                items_to_run = []
                break
            reuse.update(group_files)
        counts_file = state / "reach.tsv.counts"
        if items_to_run and counts_file.exists():
            reach = {}
            for row in counts_file.read_text().splitlines():
                f, n, count = row.split("\t")
                reach[f, int(n)] = int(count)
            if reach:
                items_to_run = reach_batches(items, reach, args.probe)
        acc = {f: {"pending": sum(1 for i in (items_to_run or items) if i["path"] == f), "killed": 0,
                   "survived": [], "uncovered": [], "by_line": {}} for f in measured}
        prepare = conf_setting(conf, PREPARE_KEY).strip()
        real_baseline_ran = False
        for index, item in enumerate(items_to_run):
            path = item["path"]
            remaining = budget - (time.monotonic() - started)
            if item.get("deferred"):
                stop_reason = "bounded probe finished, remaining lines still require mutation"
                remaining = 0
            elif spent["mutants"] >= 10 and spent["seconds"] * workers > limit * spent["mutants"]:
                stop_reason = "mutation cost exceeded the project limit after sampling"
                remaining = 0
            if prepare and path not in prepared and remaining > 0:
                # outside mutator: its baseline's time sets every mutant's timeout, so a cache the test command builds on
                # its first call (per-test maps) must not land in it. Its exit is not checked: the tests still run without it.
                _l, pcode, took = run_tool(["sh", "-c", bind_file(prepare, [path])], repo, run_env,
                                           min(remaining, PREPARE_LIMIT_SECONDS))
                remaining = budget - (time.monotonic() - started)
                spent["prepare_seconds"] += took or 0
                if pcode == 0:
                    prepared.add(path)  # a file's later tiers in this box find what it built; a failed one is tried again
            if remaining <= 0:
                exhausted = True
                pending = {}
                for rest in items_to_run[index:]:
                    pending.setdefault(rest["path"], set()).update(rest["lines"])
                unreached += unreached_sites(prefix, repo, run_env, list(pending), set(), pending)
                break
            factor_args, record, cached = timeout_factor_args(repo), None, None
            command = prefix + ["--root", str(repo), "--mutate-all", "--max-workers", str(workers)]
            batch_env = run_env
            if template_for(test_plan, path):
                test_command = bind_file(template_for(test_plan, path), [path])
                baseline_key = bkeys.get(path)
                if batch_lines and path.endswith(".go"):
                    selected = ",".join(map(str, sorted(item["lines"])))
                    batch_env = dict(run_env, SHIP_MUTATION_LINES=selected)
                    if baseline_key:
                        baseline_key = hashlib.sha256((baseline_key + ":" + selected).encode()).hexdigest()
                package_baselines = (cap and batch_lines and path.endswith(".go") and args.run_id
                                     and cache.lookup and conf.get("MUTATION_PACKAGE_BASELINES") == "on")
                if package_baselines:
                    if timed_tests:
                        batch_env = dict(batch_env, SHIP_TEST_TIMING="1")
                    # The timed adapter checks each test. The older adapter refreshes its first selection.
                    batch_env = dict(batch_env, SHIP_PACKAGE_BASELINES="reuse" if real_baseline_ran or timed_tests else "refresh")
                    real_baseline_ran = True
                elif path in bkeys:
                    # the baseline is cached by content (bkeys[path]): a box on a new HEAD that left this file and its tests alone
                    # does not time it again. A miss runs it, as before, and records it for the next call and box.
                    hit = cache.get(baseline_key)
                    cached = hit["seconds"] if isinstance(hit, dict) and isinstance(hit.get("seconds"), (int, float)) and hit["seconds"] > 0 else None
                    if not real_baseline_ran:  # one real baseline per box: the cache key holds no environment, so a database
                        cached = None          # that is down must still fail a baseline instead of reading as every kill
                    real_baseline_ran = True
                    handle, name = tempfile.mkstemp(prefix="baseline-record-")
                    os.close(handle)
                    record = Path(name)
                    test_command = baseline_command(test_command, cached, record)
                    if cached is not None:
                        base = float(factor_args[1]) if factor_args else DEFAULT_TIMEOUT_FACTOR
                        factor_args = ["--timeout-factor", stand_in_factor(base, cached)]
                command += factor_args + ["--test-command", test_command]
            else:
                command += factor_args
            if path in reuse:
                command += ["--reuse-coverage"]
            command += ["--lines", ",".join(str(n) for n in item["lines"]), path]
            run_lines, code, run_elapsed = run_tool(command, repo, batch_env, remaining)
            if record is not None:
                measured_baseline = read_baseline_record(record)
                record.unlink(missing_ok=True)
                seen_before = baseline_seen.setdefault(path, {"ran": 0, "reused": 0, "seconds": 0})
                if cached is not None:
                    seen_before.update(reused=seen_before["reused"] + 1, seconds=round(cached, 1))
                elif measured_baseline and measured_baseline[0] == 0:  # only a green baseline is kept; a red one stops the leg below
                    cache.put(baseline_key, [path], {"seconds": measured_baseline[1]})
                    seen_before.update(ran=seen_before["ran"] + 1, seconds=round(measured_baseline[1], 1))
            wanted = set(item["lines"])  # the tool prints the file's other sites too (see parse_results)
            unresolved.extend(json.loads(row[len("SHIP_UNRESOLVED "):]) for row in run_lines
                              if row.startswith("SHIP_UNRESOLVED "))
            k, sv, un, seen = parse_results(run_lines, only=path, wanted=wanted)
            spent["seconds"] += run_elapsed or 0
            spent["mutants"] += k + len(sv)
            if hasattr(args, "performance"):
                package = args.performance.setdefault("packages", {}).setdefault(
                    str(Path(path).parent), {"seconds": 0, "mutants": 0})
                package["seconds"] += run_elapsed or 0
                package["mutants"] += k + len(sv)
                if path in site_keys:
                    for n in set(killed_by_line(run_lines, path, wanted)) | {s["line"] for s in sv}:
                        args.performance.setdefault("executed_sites", []).append(site_key_for(path, n))
            killed += k
            survived += sv
            uncovered += un
            if code not in (None, 0, 3):
                bad_run = (code, run_lines, None)
                break
            if path in site_keys and code is not None:
                kills = killed_by_line(run_lines, path, wanted)
                for n in wanted:
                    result = {"killed": kills.get(n, 0), "survived": [s for s in sv if s["line"] == n],
                              "uncovered": [s for s in un if s["line"] == n]}
                    if result["killed"] + len(result["survived"]) + len(result["uncovered"]) == 1:
                        completed_sites.append((site_key_for(path, n), path, result))
            if code is None:
                exhausted = True
                pending = {}
                for rest in items_to_run[index:]:
                    pending.setdefault(rest["path"], set()).update(rest["lines"])
                unreached += unreached_sites(prefix, repo, run_env, list(pending), seen, pending)
                break
            a = acc[path]
            a["pending"] -= 1
            a["killed"] += k
            a["survived"] += sv
            a["uncovered"] += un
            for n, count in killed_by_line(run_lines, path, wanted).items():
                a["by_line"][n] = a["by_line"].get(n, 0) + count
            if a["pending"] == 0 and path not in fplan:
                fresh.append(([path], {"killed": a["killed"], "survived": a["survived"], "uncovered": a["uncovered"]}))
        for adapter, group in groups.items():
            files = [f for f in group if changed[f] and f not in done]
            remaining = budget - (time.monotonic() - started)
            if not files or bad_run:
                continue
            if remaining <= 0:
                exhausted = True
                unreached += ["%s:%d not mutated: budget exhausted" % (f, changed[f][0]) for f in files]
                continue
            report, code, run_lines = run_adapter_mutation(adapter, repo, env, files, changed, workers, remaining, bind_file(adapter_test_command, files))
            killed += report["killed"]
            survived += report["survived"]
            uncovered += report["uncovered"]
            add_counts(adapter_totals, adapter_counts(report))
            reached = {s["file"] for s in report["survived"] + report["uncovered"]}
            if code is None:
                exhausted = True
                unreached += ["%s:%d not mutated: budget exhausted" % (f, changed[f][0]) for f in files if f not in reached]
            elif code != 0 and report["killed"] + len(report["survived"]) + len(report["uncovered"]) == 0:
                bad_run = (code, run_lines, "%s exited %d" % (adapter.NAME, code))
            elif code == 0 and not report.get("unfinished"):
                parts = split_report(report, files)
                fresh += [([f], parts[f]) for f in files] if parts else [(files, adapter_result(report))]
    except WorkloadStuck:
        raise
    except BaseException:
        restored += restore_from(state, repo)
        shutil.rmtree(str(state), ignore_errors=True)
        remove_new_artifacts(repo, skip_dirs, before_artifacts, pertest_dir(repo, conf))
        raise
    elapsed = time.monotonic() - started
    restored += restore_from(state, repo)
    shutil.rmtree(str(state), ignore_errors=True)
    remove_new_artifacts(repo, skip_dirs, before_artifacts, pertest_dir(repo, conf))
    after_snapshot = tracked_snapshot(repo, before_snapshot)
    dirty = sorted(p for p in after_snapshot if after_snapshot[p] != before_snapshot.get(p))
    if dirty:
        raise Stop("ERROR", "tool-modified-source: %s (a tool, or an agent editing during the run: the result is void either way)" % "; ".join(dirty))
    uncertain = {row["file"] for row in unresolved}
    for key, path, result in completed_sites:
        if path in uncertain:
            continue
        cache.put(key, [path], result)
    if bad_run:
        code, lines, why = bad_run
        if hasattr(args, "performance"):
            args.performance["failure_stage"] = ("coverage" if why and why.startswith("the coverage command")
                                                 else "baseline" if not why and code == 2 else "mutator")
        why = why or {2: "the baseline tests failed", 1: "mutator rejected its arguments"}.get(code, "mutator exited %d" % code)
        failed = [l for l in lines if re.search(r"(^|\s)(FAIL|×|✗)\s|Error:|AssertionError|Test Files .*failed|Tests .*failed", l)][:12]
        raise Stop("ERROR", "%s: %s" % (why, " | ".join(failed + lines[-5:])))
    for files, result in fresh if cache.folder and not reused_sites else []:
        if uncertain.intersection(files):
            continue
        cache.put(keys[files[0]] if len(files) == 1 else bundle_key(keys, files), files, result)
    for path, key in keys.items():
        cache.files[path] = {"cached": path in done, "key": key}
    for path, entries in fplan.items():
        a = acc.get(path)
        for e in entries:
            if path not in uncertain and not reused_sites and not e["reused"] and e["covered"] and a and a["pending"] == 0 and cache.folder:
                cache.put(e["key"], [path], {"killed": sum(a["by_line"].get(n, 0) for n in e["lines"]),
                                             "survived": [x for x in a["survived"] if x["line"] in e["lines"]],
                                             "uncovered": [x for x in a["uncovered"] if x["line"] in e["lines"]]})
        cache.files[path] = {"cached": all(e["reused"] for e in entries),
                             "key": hashlib.sha256("".join(e["key"] for e in entries).encode("utf-8")).hexdigest(),
                             "functions": {"reused": [e["name"] for e in entries if e["reused"]],
                                           "measured": [e["name"] for e in entries if not e["reused"]]}}
    overrun = round(max(0.0, elapsed - budget), 1) if exhausted else 0
    extra = {"files": everything, "max_workers": workers, "changed_lines": changed, "reused_sites": reused_sites,
             "base": base_ref(repo, args), "verified_scans": sorted(verified),
             "allowed_cores": plan["allowed_cores"], "width_source": plan["width_source"],
             "test_command": plan_summary(test_plan), "coverage_command": plan_summary(cover_plan),
             "cache": cache.summary()}
    if conf.get("WHOLE_SUITE_REASON"):
        extra["whole_suite_reason"] = conf["WHOLE_SUITE_REASON"]
    if adapter_files:
        extra["adapter_files"] = adapter_files
    if unsupported:
        extra["excluded"] = unsupported
    if unchanged:
        extra["unchanged"] = unchanged
    if baseline_seen:
        extra["baseline"] = baseline_seen
    skips = {"skipped_arid": skipped_arid, "skipped_per_line_cap": skipped_cap} if (skipped_arid or skipped_cap or cap) else {}
    if any(arid.values()):
        extra["arid_lines"] = {f: {str(n): why for n, why in sorted(lines.items())} for f, lines in arid.items() if lines}
    diagnostics = {"uncovered": uncovered, "unreached": unreached, "overrun_seconds": overrun, **adapter_totals, **skips}
    # a budget spent before any site is measured is a partial run, never a skip: a skip would read as nothing to test
    if killed + len(survived) == 0 and uncovered and not exhausted:
        return finish("skipped", "no coverage data: every mutation site is uncovered", diagnostics=diagnostics, **extra)
    if killed + len(survived) + len(uncovered) == 0 and not exhausted:
        return finish("skipped", "no mutation sites were reached", diagnostics=diagnostics, **extra)
    data = {"killed": killed, "survived": survived, "uncovered": uncovered, "unreached": unreached, "overrun_seconds": overrun,
            "timing": {"mutator_seconds": round(spent["seconds"], 1), "mutants_measured": spent["mutants"],
                       "prepare_seconds": round(spent["prepare_seconds"], 1), "elapsed_seconds": round(elapsed, 1)},
            **adapter_totals, **skips}
    if unresolved:
        data["unresolved"] = unresolved  # also in survived until positively resolved
    record_cost(costs, spent, workers, exhausted)
    if exhausted:
        return finish("partial", stop_reason or partial_reason(budget, len(unreached), spent, workers), data, **extra)
    return finish("ran", None, data, **extra)


def site_key(site) -> str:
    return "%s:%s %s" % (site["file"], site["line"], site["description"])


def load_baseline(path: str) -> dict:
    """The mutation leg of a prior run, bare or inside a quality file."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Stop("ERROR", "--baseline %s is not readable JSON: %s" % (path, exc))
    legs = doc.get("legs") if isinstance(doc, dict) and "legs" in doc else [doc]
    found = [l for l in legs if isinstance(l, dict) and l.get("kind") == "mutation"]
    if len(found) != 1:
        raise Stop("ERROR", "--baseline must hold exactly one mutation leg, found %d" % len(found))
    return found[0]


def mutate_backup(state: Path, repo: Path) -> None:
    """Back up .metrics/mutate/: mutator's differential cache keys on function source only."""
    shutil.rmtree(str(state / "mutate-backup"), ignore_errors=True)
    live = repo / ".metrics" / "mutate"
    (state / "mutate-existed").write_text("1" if live.is_dir() else "0", encoding="utf-8")
    if live.is_dir():
        shutil.copytree(str(live), str(state / "mutate-backup"))


def mutate_restore(state: Path, repo: Path) -> None:
    marker = state / "mutate-existed"
    if not marker.exists():
        return
    live = repo / ".metrics" / "mutate"
    shutil.rmtree(str(live), ignore_errors=True)
    if marker.read_text(encoding="utf-8") == "1" and (state / "mutate-backup").is_dir():
        live.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(str(state / "mutate-backup"), str(live))


def project_python(repo: Path) -> str:
    for rel in (".venv/bin/python", "venv/bin/python"):
        if (repo / rel).is_file():
            return str(repo / rel)
    return "python3"


SHELL_CHARS = (";", "&", "|", "<", ">", "`", "$", "\n")


def plain_pytest(command: str) -> bool:
    """A command shlex reads as one plain argv, with no shell control, that runs pytest."""
    try:
        tokens = shlex.split(command)
    except ValueError:
        return False
    if not tokens or any(ch in tok for tok in tokens for ch in SHELL_CHARS):
        return False
    names = [os.path.basename(tok) for tok in tokens]
    return "pytest" in names or "py.test" in names


def collect_ids(argv: list, repo: Path, env: dict, timeout: float):
    """The test ids pytest collects for argv, or None when the time ran out.
    Runs under run_tool, so the whole workload is stopped. Raises Stop when collection fails."""
    lines, code, _elapsed = run_tool(argv + ["--collect-only", "-q"], repo, env, max(1, int(timeout)))
    if code is None:
        return None
    if code not in (0, 5):
        raise Stop("ERROR", "pytest --collect-only exited %d: %s" % (code, " | ".join(lines[-3:])))
    return [line.strip() for line in lines if "::" in line and not line.startswith(("=", "-", " "))]


def parse_exempt(spec: str):
    """<test id>=<reason>; an id may carry =  inside its [parametrization]."""
    start = 0
    bracket = spec.find("[")
    first = spec.find("=")
    if bracket != -1 and (first == -1 or bracket < first):
        close = spec.find("]", bracket)
        start = close + 1 if close != -1 else 0
    cut = spec.find("=", start)
    if cut <= 0 or not spec[cut + 1:].strip():
        raise Stop("ERROR", "--exempt needs <test id>=<reason> with a reason: %r" % spec)
    return spec[:cut], spec[cut + 1:].strip()


def removal(args) -> int:
    pg = load_plan_guard()
    started = time.time()
    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        raise Stop("ERROR", "--repo %s is not a directory" % args.repo)
    exempt = {}
    for spec in args.exempt or []:
        ident, reason = parse_exempt(spec)
        exempt.setdefault(ident, reason)
    candidates = [c for c in dict.fromkeys(args.candidate or []) if c not in exempt]
    if not candidates and not exempt:
        raise Stop("ERROR", "removal needs at least one --candidate or --exempt")
    state = state_dir(repo, args.unit + ".removal")
    mutate_restore(state, repo)
    stale_state(state, repo)
    restored = []
    budget_used = [0]

    def finish(status, reason, removable=(), kept=(), flagged=(), unreached=(), **extra):
        if restored:
            extra["restored"] = sorted(set(restored))
        elapsed = time.time() - started
        doc = {"kind": "removal", "status": status, "reason": reason, "removable": list(removable),
               "kept": list(kept), "flagged": list(flagged),
               "exempt": [{"candidate": c, "reason": r} for c, r in exempt.items()],
               "unreached": list(unreached), "elapsed_seconds": round(elapsed, 1),
               "overrun_seconds": round(max(0.0, elapsed - budget_used[0]), 1) if budget_used[0] else 0}
        doc.update(extra)
        return emit({"ran": "RAN", "partial": "PARTIAL", "skipped": "SKIPPED"}[status], doc)

    def cannot(reason):
        return finish("skipped", reason, flagged=[{"candidate": c, "reason": reason} for c in candidates])

    baseline = load_baseline(args.baseline)
    data = baseline.get("data")
    if baseline.get("status") != "ran" or not isinstance(data, dict):
        return cannot("the baseline is not a complete mutation run (status %s)" % baseline.get("status"))
    files = baseline.get("files")
    if not isinstance(files, list) or not files or not all(isinstance(f, str) for f in files):
        raise Stop("ERROR", "the baseline leg names no files; rerun mutation mode with this runner")
    missing = [f for f in files if not (repo / f).is_file()]
    if missing:
        raise Stop("ERROR", "baseline files are missing from the worktree: %s" % ", ".join(missing))
    if args.test_command and not plain_pytest(args.test_command):
        return cannot("removal supports only a plain pytest command")
    tools = tools_dir(args.tools_dir)
    mutator = tools / "venv" / "bin" / "mutator"
    if not (os.access(str(mutator), os.X_OK) and os.access(str(tools / "venv" / "bin" / "python"), os.X_OK)):
        return cannot("mutator is not installed at %s; run make tools-sync" % mutator)
    registry = query_tool(tools, repo, files)
    unsupported = ["%s package %s" % (e["language"], os.path.relpath(e["dir"], str(repo)) or ".")
                   for e in registry["packages"] if not (e["language"] == "python" and e.get("pytest"))]
    if unsupported:
        return cannot("removal check supports pytest suites only: " + "; ".join(unsupported))
    env = dict(os.environ, PATH=tool_path(repo))
    problems = coverage_problems(repo, registry["packages"], env)
    if problems:
        return cannot("coverage tooling missing (the runner installs nothing): " + "; ".join(problems))

    scope = baseline.get("changed_lines")

    def in_scope(site):
        return not isinstance(scope, dict) or site["line"] in scope.get(site["file"], ())

    baseline_bad = {site_key(s) for s in list(data["survived"]) + list(data["uncovered"])}
    baseline_killed = data["killed"]
    budget = args.budget_seconds if args.budget_seconds else pg.mutation_budget(repo)[0]
    budget_used[0] = budget
    workers = mutator_width(pg, repo, args)
    skip_dirs = registry.get("skip_dirs", [])
    before_artifacts = artifact_paths(repo, skip_dirs)
    before_snapshot = tracked_snapshot(repo)
    save_copies(state, repo, files)
    mutate_backup(state, repo)
    base_command = args.test_command or "%s -m pytest" % shlex.quote(project_python(repo))
    accepted, removable, kept, flagged, unreached = [], [], [], [], []
    deadline = started + budget
    try:
        everything = None
        for index, candidate in enumerate(candidates):
            def left():
                return deadline - time.time()
            if left() <= 0:
                unreached = candidates[index:]
                break
            if everything is None:
                everything = collect_ids(shlex.split(base_command), repo, env, left())
                if everything is None:
                    unreached = candidates[index:]
                    break
            if candidate not in everything:
                flagged.append({"candidate": candidate, "reason": "test id not collected"})
                continue
            excluded = accepted + [candidate]
            test_command = base_command + "".join(" --deselect " + shlex.quote(c) for c in excluded)
            remaining_ids = collect_ids(shlex.split(test_command), repo, env, left())
            if remaining_ids is None:
                unreached = candidates[index:]
                break
            if any(c in remaining_ids for c in excluded) or len(remaining_ids) != len(everything) - len(excluded):
                flagged.append({"candidate": candidate, "reason": "exclusion not confirmed"})
                continue
            if left() <= 0:
                unreached = candidates[index:]
                break
            if isinstance(scope, dict):
                runs = [(path, ["--lines", ",".join(str(n) for n in scope[path]), path])
                        for path in files if scope.get(path)]
            else:
                runs = [(None, files)]
            killed, survived, uncovered = 0, [], []
            timed_out, suite_broken, bad_run = False, False, None
            for path, targets in runs:
                if left() <= 0:
                    timed_out = True
                    break
                command = [str(mutator), "--root", str(repo), "--mutate-all", "--max-workers", str(workers),
                           "--test-command", test_command] + timeout_factor_args(repo) + targets
                lines, code, _elapsed = run_tool(command, repo, env, max(1, int(left())))
                restored += restore_from(state, repo)
                mutate_restore(state, repo)
                if code is None:
                    timed_out = True
                    break
                if code == 2:
                    suite_broken = True
                    break
                if code not in (0, 3):
                    bad_run = (code, lines)
                    break
                k, sv, un, _seen = parse_results(lines, only=path)
                killed += k
                survived += sv
                uncovered += un
            if timed_out:
                unreached = candidates[index:]
                break
            if suite_broken:
                kept.append({"candidate": candidate, "lost": ["the suite no longer passes without it"]})
                continue
            if bad_run:
                raise Stop("ERROR", "mutator exited %d with %s excluded: %s" % (bad_run[0], candidate, " | ".join(bad_run[1][-5:])))
            lost = sorted(site_key(s) for s in survived + uncovered if in_scope(s) and site_key(s) not in baseline_bad)
            if not lost and killed < baseline_killed:
                lost = ["%d fewer kills than the baseline" % (baseline_killed - killed)]
            if lost:
                kept.append({"candidate": candidate, "lost": lost})
            else:
                accepted.append(candidate)
                removable.append(candidate)
    except WorkloadStuck:
        raise
    except BaseException:
        restored += restore_from(state, repo)
        mutate_restore(state, repo)
        shutil.rmtree(str(state), ignore_errors=True)
        remove_new_artifacts(repo, skip_dirs, before_artifacts)
        raise
    restored += restore_from(state, repo)
    mutate_restore(state, repo)
    shutil.rmtree(str(state), ignore_errors=True)
    remove_new_artifacts(repo, skip_dirs, before_artifacts)
    after_snapshot = tracked_snapshot(repo, before_snapshot)
    dirty = sorted(p for p in after_snapshot if after_snapshot[p] != before_snapshot.get(p))
    if dirty:
        raise Stop("ERROR", "tool-modified-source: %s (a tool, or an agent editing during the run: the result is void either way)" % "; ".join(dirty))
    extra = {"files": files, "max_workers": workers}
    if unreached:
        return finish("partial", "budget of %ds exceeded; %d candidate(s) not reached" % (budget, len(unreached)),
                      removable, kept, flagged, unreached, **extra)
    return finish("ran", None, removable, kept, flagged, unreached, **extra)


DRY_TIMEOUT_SECONDS = 600
MAX_DRY_PAIRS = 200
HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")

DRY_REGISTRY_SCRIPT = r"""
import json, sys
from pathlib import Path
import dryer.discover as discover

request = json.load(sys.stdin)
files = []
for rel in request["paths"]:
    path = Path(rel)
    language = discover.language_of(path)
    if language and not discover.SKIP_DIRS.isdisjoint(path.parts):
        language = None
    files.append({"path": rel, "language": language, "test": bool(language) and discover.is_test_file(path)})
print(json.dumps({"files": files, "skip_dirs": sorted(discover.SKIP_DIRS)}))
"""


def query_dryer(tools: Path, repo: Path, paths: list) -> dict:
    """Ask the pinned dryer which files it reads and which of them it filters out as tests."""
    proc = subprocess.run(
        [str(tools / "venv" / "bin" / "python"), "-c", DRY_REGISTRY_SCRIPT], input=json.dumps({"paths": paths}),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, cwd=str(repo),
    )
    if proc.returncode != 0:
        raise Stop("ERROR", "could not query the pinned dryer's language registry: %s" % proc.stderr.strip()[-300:])
    return json.loads(proc.stdout)


def changed_ranges(repo: Path, base: str, paths: list) -> dict:
    """Each path's changed line ranges in the working tree: git diff -U0 per tracked file,
    the whole file for untracked ones."""
    untracked = {p for p in run_git(repo, "ls-files", "-z", "--others", "--exclude-standard").split("\0") if p}
    tracked = {p for p in run_git(repo, "diff", "--name-only", "-z", "--no-renames", base).split("\0") if p}
    ranges = {p: [] for p in paths}
    for path in paths:
        if path in untracked:
            with open(str(repo / path), "rb") as handle:
                ranges[path].append((1, max(1, handle.read().count(b"\n") + 1)))
        elif path in tracked:
            diff = run_git(repo, "diff", "-U0", "--no-color", "--no-ext-diff", base, "--", path)
            for line in diff.splitlines():
                hit = HUNK_RE.match(line)
                if hit:
                    start, count = int(hit.group(1)), int(hit.group(2) if hit.group(2) is not None else 1)
                    if count:
                        ranges[path].append((start, start + count - 1))
                    else:
                        ranges[path].append((max(1, start), start + 1))
    return ranges


class EdnError(ValueError):
    pass


EDN_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\"}
EDN_TOKEN = re.compile(r"[^\s,\[\]{}\"]+")


def read_edn(text: str):
    """The first EDN value in text: maps, vectors, strings, numbers, keywords, nil and booleans.
    Enough for dryer's `{:candidates [...]}`."""
    pos = [0]

    def skip():
        while pos[0] < len(text) and (text[pos[0]].isspace() or text[pos[0]] == ","):
            pos[0] += 1

    def value():
        skip()
        if pos[0] >= len(text):
            raise EdnError("unexpected end of EDN")
        ch = text[pos[0]]
        if ch in "[{":
            close = "]" if ch == "[" else "}"
            pos[0] += 1
            items = []
            while True:
                skip()
                if pos[0] >= len(text):
                    raise EdnError("unterminated collection")
                if text[pos[0]] == close:
                    pos[0] += 1
                    break
                items.append(value())
            if ch == "[":
                return items
            if len(items) % 2:
                raise EdnError("map with an odd number of forms")
            return dict(zip(items[0::2], items[1::2]))
        if ch == '"':
            pos[0] += 1
            out = []
            while pos[0] < len(text) and text[pos[0]] != '"':
                if text[pos[0]] == "\\":
                    pos[0] += 1
                    out.append(EDN_ESCAPES.get(text[pos[0]], text[pos[0]]))
                else:
                    out.append(text[pos[0]])
                pos[0] += 1
            if pos[0] >= len(text):
                raise EdnError("unterminated string")
            pos[0] += 1
            return "".join(out)
        hit = EDN_TOKEN.match(text, pos[0])
        if not hit:
            raise EdnError("unexpected %r" % ch)
        pos[0] = hit.end()
        token = hit.group(0)
        if token in ("nil", "true", "false"):
            return {"nil": None, "true": True, "false": False}[token]
        for cast in (int, float):
            try:
                return cast(token)
            except ValueError:
                pass
        return token

    return value()


def edn_document(lines: list):
    """The EDN map dryer prints on stdout, found among any stderr lines merged with it."""
    for index, line in enumerate(lines):
        if line.startswith("{:candidates"):
            return read_edn("\n".join(lines[index:]))
    raise Stop("ERROR", "dryer printed no EDN report: %s" % " | ".join(lines[-3:]))


def touches(side: dict, ranges: dict) -> bool:
    return any(side["start"] <= hi and lo <= side["end"] for lo, hi in ranges.get(side["file"], []))


def dry_pairs(report, threshold: float, ranges: dict, tests: set) -> list:
    """The candidate pairs that touch the unit, classified; the touching side is `a`."""
    if not isinstance(report, dict) or not isinstance(report.get(":candidates"), list):
        raise Stop("ERROR", "dryer's EDN has no :candidates vector")
    pairs = []
    for item in report[":candidates"]:
        try:
            score = float(item[":score"])
            sides = [{"file": item[key][":file"], "start": item[key][":start-line"], "end": item[key][":end-line"]}
                     for key in (":left", ":right")]
        except (KeyError, TypeError, ValueError):
            raise Stop("ERROR", "dryer's EDN has a candidate without :score, :left or :right")
        if score < threshold:
            continue
        left, right = sides
        hits = [touches(left, ranges), touches(right, ranges)]
        if not any(hits):
            continue
        if not hits[0]:
            left, right = right, left
        kinds = {left["file"] in tests, right["file"] in tests}
        if kinds == {True, False}:
            continue
        pairs.append({"class": "test-test" if kinds == {True} else "production", "a": left, "b": right,
                      "score": round(score, 3)})
    return pairs


def load_adapters(folder: Path, prefix: str) -> list:
    """Every module in `folder` whose name does not start with an underscore."""
    modules = []
    for path in sorted(folder.glob("*.py")):
        if path.name.startswith("_"):
            continue
        spec = importlib.util.spec_from_file_location("%s_%s" % (prefix, path.stem), str(path))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        modules.append(module)
    return modules


def dry_adapters() -> list:
    """The duplication tools for languages dryer does not read, one module each in dry_adapters/."""
    return load_adapters(HERE / "dry_adapters", "dry_adapter")


def run_adapter(adapter, tools: Path, repo: Path, env: dict, threshold: float, files: list, ranges: dict):
    """(pairs, why it could not run). Reports go to a directory outside the worktree."""
    with tempfile.TemporaryDirectory(prefix="quality-dry-") as tmp:
        out = Path(tmp)
        lines, code, _elapsed = run_tool(adapter.command(tools, threshold, out), repo, env, DRY_TIMEOUT_SECONDS)
        if code is None:
            return [], "%s ran past %d seconds and was stopped" % (adapter.NAME, DRY_TIMEOUT_SECONDS)
        if code != 0:
            raise Stop("ERROR", "%s exited %d: %s" % (adapter.NAME, code, " | ".join(lines[-5:])))
        try:
            report = adapter.read_report(out, files, read_edn)
        except (KeyError, TypeError, ValueError) as exc:
            raise Stop("ERROR", "%s's report could not be read: %s: %s" % (adapter.NAME, type(exc).__name__, exc))
    sides = {item[key][":file"] for item in report[":candidates"] for key in (":left", ":right")}
    return dry_pairs(report, threshold, ranges, {f for f in sides if adapter.is_test(f)}), None


def dry(args) -> int:
    pg = load_plan_guard()
    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        raise Stop("ERROR", "--repo %s is not a directory" % args.repo)

    def finish(status, reason, data=None, **extra):
        return emit({"ran": "RAN", "partial": "PARTIAL", "skipped": "SKIPPED"}[status],
                    leg(status, reason, data, kind="dry", **extra))

    threshold = args.threshold if args.threshold is not None else pg.dry_threshold(repo)[0]
    if not 0 < threshold <= 1:
        raise Stop("ERROR", "--threshold must be above 0 and at most 1")
    candidates = declared_changes(pg, repo, args)
    base = base_ref(repo, args)
    if not candidates:
        return finish("skipped", nothing_to_measure(pg, repo, args), files=[])
    tools = tools_dir(args.tools_dir)
    dryer = tools / "venv" / "bin" / "dryer"
    problems = []
    if os.access(str(dryer), os.X_OK) and os.access(str(tools / "venv" / "bin" / "python"), os.X_OK):
        registry = query_dryer(tools, repo, candidates)
    else:
        registry = {"files": [{"path": p, "language": None, "test": False} for p in candidates]}
        problems.append("dryer is not installed at %s; run make tools-sync" % dryer)
    read = [f for f in registry["files"] if f["language"]]
    unsupported = [f["path"] for f in registry["files"] if not f["language"]]
    assigned = []
    for adapter in dry_adapters():
        claimed = [p for p in unsupported if adapter.language_of(p)]
        if not claimed:
            continue
        missing = adapter.problem(tools)
        if missing:
            problems.append(missing)
            continue
        unsupported = [p for p in unsupported if p not in set(claimed)]
        assigned.append((adapter, claimed))
    if not read and not assigned:
        exts = sorted({os.path.splitext(p)[1] or p for p in unsupported})
        reason = "; ".join(problems) or "unsupported language: %s" % ", ".join(exts)
        return finish("skipped", reason, files=[], **({"excluded": unsupported} if registry.get("skip_dirs") else {}))
    changed_tests = [f["path"] for f in read if f["test"]]
    files = [f["path"] for f in read] + [p for _adapter, claimed in assigned for p in claimed]
    ranges = changed_ranges(repo, base, files)
    env = dict(os.environ, PATH=tool_path(repo))
    dryer_files = [f["path"] for f in read]
    cache = open_cache(pg, repo, args, "dry")
    keys = dry_keys(repo, pg.read_repo_config(repo), tools, threshold, dryer_files, assigned, ranges) if cache.folder else {}
    reused = {f: cache.get(k) for f, k in keys.items()}
    reused = {f: r for f, r in reused.items() if r is not None}
    # dryer and each adapter read the whole project: one runs when any of its files must be measured
    run_dryer = any(f not in reused for f in dryer_files)
    skip_dirs = registry.get("skip_dirs", [])
    before_artifacts = artifact_paths(repo, skip_dirs)
    before_snapshot = tracked_snapshot(repo)
    pairs, evaluated, lines, code = [], bool(reused), [], 0
    fresh = []  # (files, pairs) of each tool that finished
    try:
        if run_dryer:
            command = [str(dryer), "--root", str(repo), "--edn", "--threshold", repr(threshold), "."] + changed_tests
            lines, code, _elapsed = run_tool(command, repo, env, DRY_TIMEOUT_SECONDS)
        for adapter, claimed in assigned:
            if all(f in reused for f in claimed):
                continue
            found, stopped = run_adapter(adapter, tools, repo, env, threshold, claimed, ranges)
            pairs.extend(p for p in found if p["a"]["file"] not in reused)
            if stopped:
                problems.append(stopped)
            else:
                evaluated = True
                fresh.append((claimed, found))
    except WorkloadStuck:
        raise
    except BaseException:
        remove_new_artifacts(repo, skip_dirs, before_artifacts)
        raise
    remove_new_artifacts(repo, skip_dirs, before_artifacts)
    after_snapshot = tracked_snapshot(repo, before_snapshot)
    dirty = sorted(p for p in after_snapshot if after_snapshot[p] != before_snapshot.get(p))
    if dirty:
        raise Stop("ERROR", "tool-modified-source: %s (a tool, or an agent editing during the run: the result is void either way)" % "; ".join(dirty))
    extra = {"files": files}
    if unsupported:
        extra["excluded"] = unsupported
    if run_dryer and code is None:
        problems.append("dryer ran past %d seconds and was stopped" % DRY_TIMEOUT_SECONDS)
    elif run_dryer and code != 0:
        raise Stop("ERROR", "dryer exited %d: %s" % (code, " | ".join(lines[-5:])))
    elif run_dryer:
        found = dry_pairs(edn_document(lines), threshold, ranges, set(changed_tests))
        pairs = [p for p in found if p["a"]["file"] not in reused] + pairs
        evaluated = True
        fresh.append((dryer_files, found))
    for claimed, found in fresh if cache.folder else []:
        for path in claimed:
            if path not in reused:
                cache.put(keys[path], [path], {"pairs": [p for p in found if p["a"]["file"] == path]})
    pairs = [p for path in files if path in reused for p in reused[path]["pairs"]] + pairs
    for path, key in keys.items():
        cache.files[path] = {"cached": path in reused, "key": key}
    extra["cache"] = cache.summary()
    if not evaluated:
        return finish("skipped", "; ".join(problems), **extra)
    if len(pairs) > MAX_DRY_PAIRS:
        problems.append("%d pairs found; the %d highest-scoring are listed" % (len(pairs), MAX_DRY_PAIRS))
        pairs = sorted(pairs, key=lambda pair: -pair["score"])[:MAX_DRY_PAIRS]
    return finish("partial" if problems else "ran", "; ".join(problems) or None, {"pairs": pairs}, **extra)


def dry_keys(repo: Path, conf: dict, tools: Path, threshold: float, dryer_files: list, assigned: list, ranges: dict) -> dict:
    """file -> key, for every file the dry leg reads. A pair's other side can be any file of the same
    language, so the key carries all of them (and the lines measured in each of the unit's files)."""
    ids, adapters = content_ids(repo), adapter_fingerprints()
    tools_files = [("dryer", tool_version(tools, "dryer"), dryer_files)]
    tools_files += [(a.NAME, adapter_version(a, tools, repo), claimed) for a, claimed in assigned]
    keys = {}
    for name, version, files in tools_files:
        if not files:
            continue
        if name == "dryer":
            lang = {f["path"]: f["language"] for f in query_dryer(tools, repo, sorted(set(ids) | set(files)))["files"]}
        else:
            adapter = next(a for a, _c in assigned if a.NAME == name)
            lang = {p: adapter.language_of(p) for p in set(ids) | set(files)}
        corpus = {}
        for path in files:
            if lang[path] not in corpus:
                same = sorted(p for p in ids if lang.get(p) == lang[path])
                measured = {p: ranges[p] for p in files if lang[p] == lang[path]}
                corpus[lang[path]] = hashlib.sha256(json.dumps([[[p, ids[p]] for p in same], measured], sort_keys=True)
                                                    .encode("utf-8")).hexdigest()
            keys[path] = result_key("dry", path, ids, [], lines=ranges[path], threshold=threshold, tool=version,
                                    corpus=corpus[lang[path]], settings=file_settings(repo, conf, None, None, path, adapters))
    return keys


CRAP_TIMEOUT_SECONDS = 900
CRAP_FUNCTIONS_SCRIPT = r"""
import json, sys
from pathlib import Path
import crapper.discover as discover
from crapper.languages import functions_in_file

request = json.load(sys.stdin)
root = Path(request["root"]).resolve()
found = []
for rel in request["paths"]:
    file = (root / rel).resolve()
    language = discover.language_of(file)
    if language is None:
        continue
    try:
        relative = file.relative_to(root).as_posix()
    except ValueError:
        relative = file.as_posix()
    source = file.read_text(encoding="utf-8", errors="replace")
    for f in functions_in_file(language, source, relative, str(root)):
        found.append({"file": rel, "namespace": f.namespace, "name": f.name, "complexity": f.complexity,
                      "start": f.start_line, "end": f.end_line})
print(json.dumps(found))
"""


def query_functions(tools: Path, repo: Path, paths: list) -> list:
    """Each file's functions as the pinned tool derives them: the namespace crapper
    prints for a row is made by the same call, so the join back to files is exact."""
    proc = subprocess.run(
        [str(tools / "venv" / "bin" / "python"), "-c", CRAP_FUNCTIONS_SCRIPT],
        input=json.dumps({"root": str(repo), "paths": paths}),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, cwd=str(repo),
    )
    if proc.returncode != 0:
        raise Stop("ERROR", "could not list functions with the pinned tool: %s" % proc.stderr.strip()[-300:])
    return json.loads(proc.stdout)


def crap_rows(text: str) -> dict:
    report = read_edn(text)
    if not isinstance(report, dict) or not isinstance(report.get(":entries"), list):
        raise Stop("ERROR", "crapper's .metrics/crap.edn has no :entries vector")
    rows = {}
    for item in report[":entries"]:
        try:
            key = (item[":namespace"], item[":name"])
            score = item.get(":crap")
            row = None if score is None else float(score)
        except (KeyError, TypeError, ValueError, AttributeError):
            raise Stop("ERROR", "crapper's .metrics/crap.edn has an entry without :namespace, :name or :crap")
        rows.setdefault(key, []).append(row)
    return rows


def crap_functions(functions: list, rows: dict, ranges: dict):
    """The scored functions overlapping the unit's changed lines. Rows carry no path, so each
    function is joined on (namespace, name); a key shared by several functions takes its worst row."""
    shared = {}
    for fn in functions:
        shared.setdefault((fn["namespace"], fn["name"]), []).append(fn)
    kept, ambiguous = [], []
    for fn in functions:
        if not any(fn["start"] <= hi and lo <= fn["end"] for lo, hi in ranges.get(fn["file"], [])):
            continue
        group = rows.get((fn["namespace"], fn["name"]), [])
        score = None if not group or None in group else round(max(group), 2)
        if len(shared[(fn["namespace"], fn["name"])]) > 1:
            ambiguous.append("%s:%s" % (fn["file"], fn["name"]))
        kept.append({"file": fn["file"], "name": fn["name"], "complexity": fn["complexity"], "score": score,
                     "start": fn["start"]})
    names = {}
    for fn in kept:
        names[(fn["file"], fn["name"])] = names.get((fn["file"], fn["name"]), 0) + 1
    out = []
    for fn in kept:
        name = fn["name"] if names[(fn["file"], fn["name"])] == 1 else "%s@%d" % (fn["name"], fn["start"])
        out.append({"file": fn["file"], "name": name, "complexity": fn["complexity"], "score": fn["score"]})
    return sorted(out, key=lambda f: (f["file"], f["name"])), sorted(set(ambiguous))


def crap(args) -> int:
    pg = load_plan_guard()
    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        raise Stop("ERROR", "--repo %s is not a directory" % args.repo)
    conf = pg.read_repo_config(repo)

    state = state_dir(repo, args.unit)
    stale_state(state, repo)
    restored = []

    def finish(status, reason, data=None, **extra):
        if restored:
            extra["restored"] = sorted(set(restored))
        return emit({"ran": "RAN", "skipped": "SKIPPED"}[status], leg(status, reason, data, kind="crap", **extra))

    candidates = declared_changes(pg, repo, args)
    base = base_ref(repo, args)
    if not candidates:
        return finish("skipped", nothing_to_measure(pg, repo, args), files=[])
    tools = tools_dir(args.tools_dir)
    crapper = tools / "venv" / "bin" / "crapper"
    if not (os.access(str(crapper), os.X_OK) and os.access(str(tools / "venv" / "bin" / "python"), os.X_OK)):
        return finish("skipped", "crapper is not installed at %s; run make tools-sync" % crapper, files=[])
    registry = query_tool(tools, repo, candidates)
    source = [f["path"] for f in registry["files"] if f["language"] and not f["test"]]
    unsupported = [f["path"] for f in registry["files"] if not f["language"]]
    if not source:
        if unsupported:
            exts = sorted({os.path.splitext(p)[1] or p for p in unsupported})
            return finish("skipped", "unsupported language: %s" % ", ".join(exts), files=[], excluded=unsupported)
        return finish("skipped", "no changed source files in the declared set", files=[])
    env = dict(os.environ, PATH=tool_path(repo))
    if args.run_id and not args.no_cache:
        env["SHIP_MUTATION_RUN"] = args.run_id
    problems = coverage_problems(repo, registry["packages"], env,
                                 args.coverage_command or conf.get("COVERAGE_COMMAND"))
    cover_plan = leg_plan(repo, conf, "coverage", args.coverage_command, source)
    # crapper takes one coverage command for all its files: the one every file shares, else its own per-language steps
    cover_group = cover_plan["groups"][0] if len(cover_plan["groups"]) == 1 else None
    extra = {"files": source, "coverage_command": plan_summary(cover_plan)}
    if conf.get("WHOLE_SUITE_REASON"):
        extra["whole_suite_reason"] = conf["WHOLE_SUITE_REASON"]
    if unsupported:
        extra["excluded"] = unsupported
    if problems:
        return finish("skipped", "coverage tooling missing (the runner installs nothing): " + "; ".join(problems), **extra)
    ranges = changed_ranges(repo, base, source)
    cache = open_cache(pg, repo, args, "crap")
    keys = crap_keys(pg, repo, conf, args, tools, source, ranges, env, cache) if cache.folder else {}
    reused = {f: cache.get(k) for f, k in keys.items()}
    reused = {f: r for f, r in reused.items() if r is not None}
    measured = [f for f in source if f not in reused]
    functions = query_functions(tools, repo, measured) if measured else []
    skip_dirs = registry.get("skip_dirs", [])
    before_artifacts = artifact_paths(repo, skip_dirs)
    before_snapshot = tracked_snapshot(repo)
    metrics = repo / ".metrics" / "crap.edn"
    report, lines, code = None, [], 0
    save_copies(state, repo, source)
    try:
        cover = ["--coverage-command", bind_file(cover_group["template"], measured)] if cover_group and cover_group["template"] else []
        if measured:
            lines, code, _elapsed = run_tool([str(crapper), "--root", str(repo)] + cover + measured, repo, env, CRAP_TIMEOUT_SECONDS)
        if code == 0 and metrics.is_file():
            report = metrics.read_text(encoding="utf-8")
    except WorkloadStuck:
        raise
    except BaseException:
        restored += restore_from(state, repo)
        shutil.rmtree(str(state), ignore_errors=True)
        remove_new_artifacts(repo, skip_dirs, before_artifacts, pertest_dir(repo, conf))
        raise
    restored += restore_from(state, repo)
    shutil.rmtree(str(state), ignore_errors=True)
    remove_new_artifacts(repo, skip_dirs, before_artifacts, pertest_dir(repo, conf))
    after_snapshot = tracked_snapshot(repo, before_snapshot)
    dirty = sorted(p for p in after_snapshot if after_snapshot[p] != before_snapshot.get(p))
    if dirty:
        raise Stop("ERROR", "tool-modified-source: %s (a tool, or an agent editing during the run: the result is void either way)" % "; ".join(dirty))
    if code is None:
        return finish("skipped", "crapper ran past %d seconds and was stopped" % CRAP_TIMEOUT_SECONDS, **extra)
    if code != 0:
        raise Stop("ERROR", "crapper exited %d: %s" % (code, " | ".join(lines[-5:])))
    if report is None and measured:
        raise Stop("ERROR", "crapper wrote no .metrics/crap.edn")
    scored, ambiguous = crap_functions(functions, crap_rows(report), ranges) if measured else ([], [])
    for path in measured if cache.folder else []:
        cache.put(keys[path], [path], {"functions": [f for f in scored if f["file"] == path],
                                       "ambiguous": [a for a in ambiguous if a.startswith(path + ":")]})
    for path, key in keys.items():
        cache.files[path] = {"cached": path in reused, "key": key}
    scored = sorted(scored + [f for r in reused.values() for f in r["functions"]], key=lambda f: (f["file"], f["name"]))
    ambiguous = sorted(set(ambiguous) | {a for r in reused.values() for a in r["ambiguous"]})
    extra["cache"] = cache.summary()
    if ambiguous:
        extra["diagnostics"] = {"ambiguous": ambiguous}
    return finish("ran", None, {"functions": scored}, **extra)


def crap_keys(pg, repo: Path, conf: dict, args, tools: Path, source: list, ranges: dict, env: dict, cache) -> dict:
    """file -> key, for every file the crap leg scores: its coverage command's tests decide its coverage."""
    ids, adapters = content_ids(repo), adapter_fingerprints()
    list_command = project_setting(args.related_tests_command, pg, repo, "RELATED_TESTS_COMMAND")
    tests = related_tests(repo, conf, "coverage", args.coverage_command, list_command, source, ids, env, cache.notes)
    version = tool_version(tools, "crapper")
    return {path: result_key("crap", path, ids, tests[path], lines=ranges[path], tool=version,
                             settings=file_settings(repo, conf, None, args.coverage_command, path, adapters))
            for path in source}


def cache_flags(parser) -> None:
    parser.add_argument("--run-id", help="the ship-loop run: its state folder keeps each file's result for reuse")
    parser.add_argument("--no-cache", action="store_true", help="measure every file; the results are still stored")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="quality-run.py", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="mode", required=True)
    p = sub.add_parser("mutation", help="run mutator on the unit's changed source files")
    p.add_argument("--repo", required=True, help="the unit's worktree")
    p.add_argument("--unit", required=True)
    p.add_argument("--plan", required=True)
    p.add_argument("--rigor", choices=("critical", "normal", "trivial"))
    p.add_argument("--budget-seconds", type=int)
    p.add_argument("--accept-cost", help="legacy argument, cannot bypass the cost gate")
    p.add_argument("--watch-ref", help="cancel deferred work when the unit branch moves from this checkout's HEAD")
    p.add_argument("--probe", action="store_true", help="bounded retry after a cost stop, up to 120 seconds")
    p.add_argument("--width", type=int, help="parallel units sharing the cores; default MAX_PARALLEL_UNITS")
    p.add_argument("--test-command", help="the tests run for the baseline and every mutant; {file} is the file being mutated")
    p.add_argument("--coverage-command", help="run once for all the files to mutate ({files}), before the per-file mutator calls, which then reuse its coverage")
    p.add_argument("--tools-dir")
    p.add_argument("--base", help="diff against this SHA instead of HEAD")
    p.add_argument("--run-head", help="diff against its merge-base with HEAD")
    p.add_argument("--related-tests-command",
                   help="prints the tests the test command runs for {file} (one per line), or for {files} (<file>TAB<test> lines); default RELATED_TESTS_COMMAND")
    cache_flags(p)
    r = sub.add_parser("removal", help="check which flagged tests can go without losing a kill")
    r.add_argument("--repo", required=True, help="the unit's worktree")
    r.add_argument("--unit", required=True)
    r.add_argument("--plan", required=True, help="accepted for symmetry with mutation; unused by removal")
    r.add_argument("--baseline", required=True, help="the mutation-mode leg this removal is measured against")
    r.add_argument("--candidate", action="append", help="a pytest node id to try removing; repeat, in order")
    r.add_argument("--exempt", action="append", metavar="ID=REASON",
                   help="a test that must stay (for example the sole test of a plan behavior mutation cannot observe); never run, never removable")
    r.add_argument("--budget-seconds", type=int)
    r.add_argument("--width", type=int)
    r.add_argument("--test-command", help="a plain pytest command (no shell control); each exclusion appends --deselect <id>")
    r.add_argument("--tools-dir")
    r.add_argument("--run-id", help="accepted for symmetry with the other legs; unused by removal")
    d = sub.add_parser("dry", help="find near-duplicates that touch the unit's changed lines with dryer and the dry_adapters tools")
    d.add_argument("--repo", required=True, help="the unit's worktree")
    d.add_argument("--unit", required=True)
    d.add_argument("--plan", required=True)
    d.add_argument("--threshold", type=float, help="minimum score; default DRY_THRESHOLD")
    d.add_argument("--tools-dir")
    d.add_argument("--base", help="diff against this SHA instead of HEAD")
    d.add_argument("--run-head", help="diff against its merge-base with HEAD")
    cache_flags(d)
    c = sub.add_parser("crap", help="score the functions the unit changed with crapper")
    c.add_argument("--repo", required=True, help="the unit's worktree")
    c.add_argument("--unit", required=True)
    c.add_argument("--plan", required=True)
    c.add_argument("--coverage-command", help="the tool's coverage step; {files} are the changed source files")
    c.add_argument("--tools-dir")
    c.add_argument("--base", help="diff against this SHA instead of HEAD")
    c.add_argument("--run-head", help="diff against its merge-base with HEAD")
    c.add_argument("--related-tests-command", help="as for mutation, for the coverage command's tests")
    cache_flags(c)
    a = sub.add_parser("acceptance", help="run the project's ACCEPTANCE_COMMAND for the unit (its real entry points on realistic data)")
    a.add_argument("--repo", required=True, help="the unit's worktree")
    a.add_argument("--unit", required=True)
    a.add_argument("--plan", required=True)
    a.add_argument("--tools-dir")
    a.add_argument("--base", help="accepted for symmetry with the other legs")
    a.add_argument("--run-head", help="accepted for symmetry with the other legs")
    a.add_argument("--rigor", choices=("critical", "normal", "trivial"), help="accepted for symmetry; plan-guard judges with the recorded rigor")
    cache_flags(a)
    m = sub.add_parser("commands", help="print the test and coverage commands the mutation and crap legs would run, and where they come from")
    m.add_argument("--repo", required=True, help="the unit's worktree")
    m.add_argument("--plan", required=True)
    m.add_argument("--unit", help="without --sample: the unit's changed source files are the samples")
    m.add_argument("--sample", action="append", help="a source file the legs would work on; repeat for several (the mutation command is bound to the first)")
    m.add_argument("--test-command", help="as for mutation")
    m.add_argument("--coverage-command", help="as for mutation and crap")
    m.add_argument("--base", help="diff against this SHA instead of HEAD")
    m.add_argument("--run-head", help="diff against its merge-base with HEAD")
    args = parser.parse_args(argv)
    try:
        use_scratch(Path(args.repo))
        return {"mutation": mutation, "removal": removal, "dry": dry, "crap": crap, "commands": commands, "acceptance": acceptance}[args.mode](args)
    except Stop as stop:
        return emit(stop.word, {"error": stop.message}, 1)
    except Exception as exc:  # pg.Operational and unexpected failures read the same to the caller
        return emit("ERROR", {"error": "%s: %s" % (type(exc).__name__, exc)}, 1)


if __name__ == "__main__":
    sys.exit(main())
