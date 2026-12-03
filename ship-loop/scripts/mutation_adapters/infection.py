"""Mutation adapter: Infection, for PHP projects that have it (vendor/bin/infection and an infection config).

quality-run.py loads every module in this directory; the contract is in its docstring.

The project's own Infection configuration decides what is mutated and how the tests run;
this adapter only narrows one run to the unit's changed files and lines:

- the config: INFECTION_CONFIG (relative to the repo), else the first of infection.json5,
  infection.json, infection.json5.dist, infection.json.dist. INFECTION_BIN names the program
  (default vendor/bin/infection). INFECTION_TESTS names a command of the project that gets
  the changed source files as arguments and prints the PHPUnit arguments (test files or
  folders) that reach them; they are added to the config's testFrameworkOptions. When it
  prints nothing, no test reaches the files and each one is reported uncovered without a run.
  Each key is read from the environment, else from the repo's .plan-guard.conf.
- a copy of the config is written in the run's output folder, with its paths made absolute,
  its own Infection folder (tmpDir/run-<id>, removed after), no logs and no score thresholds
  (plan-guard applies them); `--filter`, `--threads=<workers>` and `--logger-json` are given.
- the time budget: Infection is sent SIGINT a margin before it, which stops its mutant runs
  and writes the JSON log of what ran. Without a log by the budget it is left to the runner,
  which reports the files as unreached.
- the report: killed = Infection's killed, killed by static analysis, timed out and errored
  (what its MSI counts as found); survived = escaped; uncovered = not covered. Syntax errors,
  skipped and ignored mutants are none of them. Only mutations that start on a changed line
  count. A site's description is "<mutator>: <old> -> <new>" from the mutant's diff.
- a wrapper of the project that cannot test a mutant may stop Infection and write why into
  INFECTION_ABORT_FILE (set for it): the reason is part of the error. When Infection writes no
  log for any other reason (its first test run failed, a wrong option), its error block or its
  last lines are the reason.

The runner's test command is not used: Infection runs the project's test framework itself.

Python 3.9, standard library only.
"""
from __future__ import annotations

import collections
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

NAME = "infection"
CONFIG_NAMES = ("infection.json5", "infection.json", "infection.json5.dist", "infection.json.dist")
TEST_DIRS = {"test", "tests", "__tests__", "spec", "specs"}
KILLED = ("killed", "killedByStaticAnalysis", "timeouted", "errored")
# paths of Infection's configuration, relative to the config's folder when not absolute
PATH_KEYS = (("tmpDir",), ("bootstrap",), ("phpUnit", "configDir"), ("phpUnit", "customPath"),
             ("phpStan", "configDir"), ("phpStan", "customPath"), ("codeception", "configDir"),
             ("codeception", "customPath"), ("phpSpec", "configDir"), ("phpSpec", "customPath"))
LOG = "infection.json"
NO_TESTS = "no-tests.json"
CHANGED = "changed-lines.json"
ABORT = "abort.txt"
HOOK_SECONDS = 120


def language_of(path: str):
    p = Path(path)
    if {"vendor", "node_modules"} & set(p.parts):
        return None
    return "php" if p.suffix == ".php" else None


def is_test(path: str) -> bool:
    p = Path(path)
    return bool(TEST_DIRS & set(p.parts[:-1])) or p.stem.endswith("Test")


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


def config_path(repo: Path):
    named = setting(repo, "INFECTION_CONFIG")
    if named:
        return Path(repo) / named
    return next((Path(repo) / n for n in CONFIG_NAMES if (Path(repo) / n).is_file()), None)


def binary(repo: Path) -> Path:
    return Path(repo) / (setting(repo, "INFECTION_BIN") or "vendor/bin/infection")


def read_config(path: Path) -> dict:
    """JSON5 as Infection configs are written: comments, a last comma, bare keys. ValueError otherwise."""
    text = path.read_text(encoding="utf-8")
    out, i, quote = [], 0, None
    while i < len(text):
        ch = text[i]
        if quote:
            out.append(ch)
            if ch == "\\" and i + 1 < len(text):
                out.append(text[i + 1])
                i += 1
            elif ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
            out.append(ch)
        elif text.startswith("//", i):
            i = text.find("\n", i)
            i = len(text) if i < 0 else i
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = len(text) if end < 0 else end + 2
            continue
        else:
            out.append(ch)
        i += 1
    plain = re.sub(r",(\s*[}\]])", r"\1", "".join(out))
    plain = re.sub(r"([{,]\s*)([A-Za-z_$][\w$]*)(\s*:)", r'\1"\2"\3', plain)
    data = json.loads(plain)
    if not isinstance(data, dict):
        raise ValueError("%s is not an object" % path)
    return data


def problem(tools, repo):
    exe = binary(repo)
    if not os.access(str(exe), os.X_OK):
        return "Infection is not installed at %s (composer require --dev infection/infection, or INFECTION_BIN)" % exe
    path = config_path(repo)
    if path is None or not path.is_file():
        return "no Infection configuration (%s, or INFECTION_CONFIG)" % ", ".join(CONFIG_NAMES)
    try:
        data = read_config(path)
    except (OSError, ValueError) as exc:
        return "%s cannot be read: %s" % (path, exc)
    if not (data.get("source") or {}).get("directories"):
        return "%s names no source.directories" % path
    return None


def _absolute(value: str, base: Path) -> str:
    return value if os.path.isabs(value) else str((base / value).resolve())


def run_config(data: dict, base: Path, out_dir: Path, tests: list) -> tuple:
    """The config of this run, and its own Infection folder."""
    data = json.loads(json.dumps(data))
    source = data["source"]
    source["directories"] = [_absolute(d, base) for d in source["directories"]]
    for keys in PATH_KEYS:
        holder = data
        for key in keys[:-1]:
            holder = holder.get(key) if isinstance(holder.get(key), dict) else {}
        if isinstance(holder.get(keys[-1]), str) and holder[keys[-1]]:
            holder[keys[-1]] = _absolute(holder[keys[-1]], base)
    tmp = os.path.join(data["tmpDir"], "run-" + uuid.uuid4().hex[:12]) if data.get("tmpDir") else str(out_dir / "tmp")
    data["tmpDir"] = tmp
    for key in ("logs", "minMsi", "minCoveredMsi"):
        data.pop(key, None)
    if tests:
        data["testFrameworkOptions"] = " ".join(filter(None, [data.get("testFrameworkOptions", ""), " ".join(shlex.quote(t) for t in tests)]))
    return data, tmp


def _tests(repo: Path, files: list):
    """(arguments, error): the hook's PHPUnit arguments for the files; None without a hook."""
    hook = setting(repo, "INFECTION_TESTS")
    if not hook:
        return None, None
    words = shlex.split(hook)
    if "/" in words[0] and not os.path.isabs(words[0]):
        words[0] = str(Path(repo) / words[0])
    try:
        done = subprocess.run(words + list(files), cwd=str(repo), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, universal_newlines=True, timeout=HOOK_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, "INFECTION_TESTS (%s) failed: %s" % (hook, exc)
    if done.returncode != 0:
        return None, "INFECTION_TESTS (%s) exited %d: %s" % (hook, done.returncode, done.stderr.strip()[-300:])
    return shlex.split(done.stdout), None


def command(repo, files, changed_lines, workers, budget_seconds, out_dir, test_command):
    repo, out_dir = Path(repo), Path(out_dir)
    (out_dir / CHANGED).write_text(json.dumps(changed_lines), encoding="utf-8")
    tests, error = _tests(repo, files)
    if error:
        return [sys.executable, "-c", "import sys; print(sys.argv[1]); sys.exit(2)", error]
    if tests == []:
        none = {"killed": 0, "survived": [], "uncovered": [
            {"file": f, "line": (changed_lines.get(f) or [1])[0], "description": "no test reaches this file (INFECTION_TESTS named none)"}
            for f in files]}
        (out_dir / NO_TESTS).write_text(json.dumps(none), encoding="utf-8")
        return [sys.executable, "-c", "print('infection: no test reaches the changed files')"]
    path = config_path(repo)
    data, tmp = run_config(read_config(path), path.parent.resolve(), out_dir, tests or [])
    config = out_dir / "infection.config.json"
    config.write_text(json.dumps(data, indent=2), encoding="utf-8")
    argv = [str(binary(repo)), "--configuration=%s" % config, "--threads=%d" % max(1, int(workers)),
            "--filter=%s" % ",".join(files), "--logger-json=%s" % (out_dir / LOG), "--with-uncovered",
            "--no-progress", "--no-interaction"]
    margin = max(10, int(budget_seconds * 0.05))
    return [sys.executable, str(Path(__file__).resolve()), "--deadline", str(max(1, int(budget_seconds) - margin)),
            "--margin", str(margin), "--tmp", tmp, "--log", str(out_dir / LOG), "--abort", str(out_dir / ABORT), "--"] + argv


def _diff_words(diff: str) -> str:
    old = next((l[1:].strip() for l in diff.splitlines() if l.startswith("-") and not l.startswith("---")), "")
    new = next((l[1:].strip() for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++")), "")
    return _short("%s -> %s" % (old, new)) if old or new else ""


def _short(text: str) -> str:
    """Cut at 160 characters with a hash of the whole text, so two long mutants of one line keep two names (one
    declared equivalent must never excuse another mutant)."""
    if len(text) <= 160:
        return text
    return "%s ... #%s" % (text[:146], hashlib.sha1(text.encode("utf-8")).hexdigest()[:8])


def _site(row: dict, repo: Path) -> dict:
    mutator = row["mutator"]
    path = mutator["originalFilePath"]
    real, root = os.path.realpath(path), os.path.realpath(str(repo))
    file = os.path.relpath(real, root) if real.startswith(root + os.sep) else path
    words = _diff_words(row.get("diff") or "")
    return {"file": file, "line": int(mutator["originalStartLine"]),
            "description": "%s: %s" % (mutator["mutatorName"], words) if words else mutator["mutatorName"]}


def read_report(out_dir, repo) -> dict:
    out_dir, repo = Path(out_dir), Path(repo)
    log = out_dir / LOG
    if not log.is_file():
        if (out_dir / NO_TESTS).is_file():
            return json.loads((out_dir / NO_TESTS).read_text(encoding="utf-8"))
        why = (out_dir / ABORT).read_text(encoding="utf-8").strip() if (out_dir / ABORT).is_file() else ""
        raise ValueError("Infection wrote no JSON log" + (": " + why if why else ""))
    data = json.loads(log.read_text(encoding="utf-8"))
    changed = json.loads((out_dir / CHANGED).read_text(encoding="utf-8")) if (out_dir / CHANGED).is_file() else None

    def sites(key):
        found = [_site(row, repo) for row in data[key]]
        return [s for s in found if changed is None or s["line"] in set(changed.get(s["file"], ()))]

    return {"killed": sum(len(sites(k)) for k in KILLED if k in data),
            "survived": sites("escaped"), "uncovered": sites("uncovered")}


def _infection_pids(pid: int, program: str) -> list:
    """Infection and the copy of itself it may restart without Xdebug: never the test runs it starts,
    whose end on a signal it would count as a found mutant."""
    pids = [pid]
    for entry in os.listdir("/proc") if os.path.isdir("/proc") else []:
        if not entry.isdigit():
            continue
        try:
            with open("/proc/%s/stat" % entry) as stat:
                parent = int(stat.read().rsplit(")", 1)[1].split()[1])
            with open("/proc/%s/cmdline" % entry, "rb") as line:
                words = line.read().decode("utf-8", "replace").split("\0")
        except (OSError, IndexError, ValueError):
            continue
        if parent == pid and program in words:
            pids.append(int(entry))
    return pids


# A line of the test runner's output that says which test failed and how (PHPUnit's "1) Class::test", a failed assertion,
# an exception, a file's "== path" head, a per-file count with a red test in it, a request the service cut).
_FAILED = re.compile(r"^\d+\) |^== |\bred [1-9]|fail|exception|assert|error|warning|deprecat|notice|risky|fatal|ended itself|\bcut:", re.I)


def _why(lines: list, code) -> str:
    """Why Infection wrote no log: its error block (from "[ERROR]"), else its last lines, in one line.
    A long block keeps its first line and every line that names a failure, so the red test is never the part left out."""
    words = [l.strip() for l in lines if l.strip()]
    at = next((i for i in range(len(words) - 1, -1, -1) if "[ERROR]" in words[i]), None)
    picked = words[at:] if at is not None else words[-15:]
    said = re.sub(r"\s+", " ", " ".join(picked))
    if len(said) > 1500:
        failed = [w for w in picked[1:-3] if _FAILED.search(w)]
        said = re.sub(r"\s+", " ", " ".join([picked[0][:400], "...", *failed, *picked[-3:]]))
        said = said if len(said) <= 4000 else said[:4000] + " ..."
    return "Infection ended with %s and wrote no log: %s" % (code, said or "it printed nothing")


def _main(argv: list) -> int:
    """Runs Infection under a deadline: SIGINT at the deadline, then the margin for its log.
    Its output is passed on; when it writes no log, why goes to the abort file, which read_report quotes."""
    at = argv.index("--")
    opts = dict(zip(argv[:at:2], argv[1:at:2]))
    cmd = argv[at + 1:]
    deadline, margin = int(opts["--deadline"]), int(opts["--margin"])
    proc = subprocess.Popen(cmd, env=dict(os.environ, INFECTION_ABORT_FILE=opts["--abort"]), stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, errors="replace")
    tail = collections.deque(maxlen=200)

    def pump():
        for line in proc.stdout:
            tail.append(line.rstrip("\n"))
            sys.stdout.write(line)
            sys.stdout.flush()

    reader = threading.Thread(target=pump)
    reader.daemon = True
    reader.start()
    try:
        try:
            code = proc.wait(timeout=deadline)
        except subprocess.TimeoutExpired:
            print("infection: the time budget is near: SIGINT, it writes what it has", flush=True)
            for pid in _infection_pids(proc.pid, cmd[0]):
                try:
                    os.kill(pid, signal.SIGINT)
                except OSError:
                    pass
            try:
                code = proc.wait(timeout=margin)
            except subprocess.TimeoutExpired:
                code = None
            if code is None or not os.path.isfile(opts["--log"]):
                # no log by the budget: the runner stops the run and calls its files unreached
                with open(opts["--abort"], "a", encoding="utf-8") as abort:
                    abort.write(_why(list(tail), "SIGINT at the deadline, " + ("still running" if code is None else "exit %d" % code)) + "\n")
                time.sleep(2 * margin)
                return 124
        reader.join(timeout=5)
    finally:
        shutil.rmtree(opts["--tmp"], ignore_errors=True)
    if not os.path.isfile(opts["--log"]):
        with open(opts["--abort"], "a", encoding="utf-8") as abort:
            abort.write(_why(list(tail), "exit %d" % code) + "\n")
    if os.path.isfile(opts["--abort"]):
        print(open(opts["--abort"], encoding="utf-8", errors="replace").read().strip(), flush=True)
    return code


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
