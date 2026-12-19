#!/bin/bash
# Offline test for quality-run.py: a stub `mutator` replays recorded output, so
# nothing here needs the real tools, a network, or Python 3.11. Prints
# QUALITY-RUN SELFTEST PASS on success.
#
#   quality-run-selftest.sh            the offline selftest
#   quality-run-selftest.sh --smoke    run the real tools if installed, else say skipped
set -eu
# The CI and design gates are covered by tests/test_plan_guard_gates.py; the runs locked here do without them.
export PLAN_GUARD_GATES=none

HERE="$(cd "$(dirname "$0")" && pwd)"
RUNNER="$HERE/quality-run.py"
GUARD="$HERE/plan-guard.py"
PY=/usr/bin/python3
WORK="$(cd "$(mktemp -d)" && pwd -P)"
trap 'rm -rf "$WORK"' EXIT
ERR="$WORK/err"

fail() { echo "QUALITY-RUN SELFTEST FAIL: $*" >&2; exit 1; }

if [ "${1:-}" = "--smoke" ]; then
  ROOT="${SKILL_ROOT:-$HOME/.claude/skills}"
  ROOT="${ROOT%/}"
  TOOLS="$ROOT.wonderful-ce-tools"
  if [ ! -x "$TOOLS/venv/bin/mutator" ]; then
    echo "quality-smoke: skipped (mutator is not installed at $TOOLS; run the tools sync)"
    exit 0
  fi
  SMOKE_PY=""
  for cand in "$TOOLS/venv/bin/python" python3; do
    if "$cand" -c 'import coverage, pytest' >/dev/null 2>&1; then SMOKE_PY="$cand"; break; fi
  done
  if [ -z "$SMOKE_PY" ]; then
    echo "quality-smoke: skipped (no Python with coverage and pytest to test a fixture with)"
    exit 0
  fi
  SM="$WORK/smoke"
  mkdir -p "$SM/src" "$SM/tests" "$SM/.venv/bin"
  git -C "$SM" init -q
  git -C "$SM" config user.email smoke@example.com
  git -C "$SM" config user.name smoke
  git -C "$SM" config commit.gpgsign false
  printf '#!/bin/sh\nexec "%s" "$@"\n' "$(command -v "$SMOKE_PY")" >"$SM/.venv/bin/python"
  chmod +x "$SM/.venv/bin/python"
  printf '.venv/\n' >"$SM/.gitignore"
  printf 'seed\n' >"$SM/seed.txt"
  printf '[pytest]\ntestpaths = tests\npythonpath = src\n' >"$SM/pytest.ini"
  printf '## Implementation Units\n\n### U1. Smoke\n**Goal** - g\n**Dependencies** - none\n**Files** - `src/`\n**Approach** - x\n' >"$SM/plan.md"
  git -C "$SM" add -A; git -C "$SM" commit -qm base
  printf 'def classify(n, limit):\n    if n < 0:\n        return "neg"\n    if n > limit:\n        return "big"\n    return "small"\n' >"$SM/src/core.py"
  printf 'from core import classify\n\n\ndef test_classify():\n    assert classify(-1, 5) == "neg"\n    assert classify(0, 5) == "small"\n    assert classify(9, 5) == "big"\n    assert classify(1, 5) == "small"\n' >"$SM/tests/test_core.py"
  set +e
  OUT="$("$PY" "$RUNNER" mutation --repo "$SM" --unit U1 --plan "$SM/plan.md" --tools-dir "$TOOLS" 2>"$ERR")"
  RC=$?
  set -e
  WORD="$(printf '%s\n' "$OUT" | sed -n '1p')"
  [ "$RC" = 0 ] || { echo "$OUT"; cat "$ERR"; fail "smoke: exit $RC"; }
  [ "$WORD" != RAN ] || printf '%s\n' "$OUT" | sed -n '2p' | "$PY" -c '
import json, sys
leg = json.load(sys.stdin)
sites = [(s["file"], s["line"], s["description"]) for s in leg["data"]["survived"]]
if leg["data"]["killed"] != 2 or sites != [("src/core.py", 4, "> -> >=")]:
    sys.exit("smoke: expected 2 killed and the boundary survivor src/core.py:4 > -> >=, got %r" % leg["data"])
' || fail "smoke: the real mutator did not kill what the fixture's tests should kill"
  case "$WORD" in
    RAN|PARTIAL|SKIPPED) echo "quality-smoke: $WORD against the real mutator"; printf '%s\n' "$OUT" | sed -n '2p' ;;
    *) fail "smoke: unexpected word $WORD" ;;
  esac
  [ ! -e "$SM/.metrics" ] && [ ! -e "$SM/target" ] || fail "smoke: the runner left .metrics or target behind"
  if [ "$WORD" = RAN ]; then
    git -C "$SM" add -A; git -C "$SM" commit -qm "core"
    sed -i.bak 's/if n < 0:/if n <= -1:/' "$SM/src/core.py"; rm -f "$SM/src/core.py.bak"
    set +e
    OUT="$("$PY" "$RUNNER" mutation --repo "$SM" --unit U1 --plan "$SM/plan.md" --tools-dir "$TOOLS" 2>"$ERR")"
    RC=$?
    set -e
    [ "$RC" = 0 ] || { echo "$OUT"; cat "$ERR"; fail "smoke changed-line run: exit $RC"; }
    printf '%s\n' "$OUT" | sed -n '2p' | "$PY" -c '
import json, sys
leg = json.load(sys.stdin)
if leg["changed_lines"] != {"src/core.py": [2]}:
    sys.exit("smoke: expected changed line 2 only, got %r" % leg["changed_lines"])
data = leg["data"]
sites = [s["line"] for s in data["survived"] + data["uncovered"]] + [int(s.split(":")[1].split()[0]) for s in data["unreached"]]
if data["killed"] < 1 or any(line != 2 for line in sites):
    sys.exit("smoke: mutation sites outside the changed line 2 leaked into the result: %r" % data)
' || fail "smoke: only the changed line should be mutated"
    echo "quality-smoke: changed-line run mutated only src/core.py:2"; printf '%s\n' "$OUT" | sed -n '2p'
  fi
  exit 0
fi

LAST_OUT=""
expect() {   # <word> <exit> -- cmd...
  want_word="$1"; want_exit="$2"; shift 3
  set +e
  LAST_OUT="$("$@" 2>"$ERR")"
  rc=$?
  set -e
  word="$(printf '%s\n' "$LAST_OUT" | sed -n '1p')"
  [ "$rc" = "$want_exit" ] || fail "$* -> exit $rc (wanted $want_exit); word=$word; out=$LAST_OUT; stderr=$(cat "$ERR")"
  [ "$word" = "$want_word" ] || fail "$* -> word '$word' (wanted '$want_word'); out=$LAST_OUT; stderr=$(cat "$ERR")"
}
jget() { printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c "import json,sys;print(json.load(sys.stdin)$1)"; }

# ---- stub mutator: replays $STUB_OUT, logs its arguments, optionally runs $STUB_HOOK or sleeps
TOOLS="$WORK/tools"
mkdir -p "$TOOLS/venv/bin"
cat >"$TOOLS/venv/bin/mutator" <<'STUBEOF'
#!/bin/bash
printf '%s\n' "$*" >>"${STUB_LOG:-/dev/null}"
printf 'cwd=%s path0=%s\n' "$PWD" "${PATH%%:*}" >>"${STUB_LOG:-/dev/null}"
printf 'inner=%s cpuw=%s\n' "${SHIP_INNER_WORKERS:-}" "${SHIP_CPU_WIDTH:-}" >>"${STUB_LOG:-/dev/null}"
for a in "$@"; do
  if [ "$a" = "--scan" ]; then cat "${STUB_SCAN:-/dev/null}"; exit 0; fi
done
[ -z "${STUB_HOOK:-}" ] || eval "$STUB_HOOK"
cat "${STUB_OUT:-/dev/null}"
[ -z "${STUB_SLEEP:-}" ] || sleep "$STUB_SLEEP"
exit "${STUB_EXIT:-3}"
STUBEOF
chmod +x "$TOOLS/venv/bin/mutator"
export STUB_LOG="$WORK/stub.log"
unset SKILL_ROOT QUALITY_TOOLS_DIR SHIP_CPU_WIDTH SHIP_INNER_WORKERS
export QUALITY_RUN_FAKE_CORES=16   # test-only: the allowed cores no longer depend on this machine

# ---- a stand-in for the pinned tool's crapper package, run by the stub venv's python
FAKE="$WORK/fakesite/crapper"
mkdir -p "$FAKE"
: >"$FAKE/__init__.py"
cat >"$FAKE/discover.py" <<'FAKEEOF'
from pathlib import Path
EXTENSIONS = {".clj": "clojure", ".cljc": "clojure", ".cljs": "clojure", ".bb": "clojure", ".java": "java",
              ".go": "go", ".ts": "typescript", ".tsx": "typescript", ".mts": "typescript", ".cts": "typescript",
              ".js": "typescript", ".jsx": "typescript", ".mjs": "typescript", ".cjs": "typescript",
              ".rs": "rust", ".py": "python"}
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "target", "dist", "build", "out", "coverage", ".metrics", "testdata", "__pycache__"}
TEST_DIRS = {"test", "tests", "spec", "specs", "__tests__"}
JS_TEST = tuple(".%s.%s" % (k, e) for k in ("test", "spec") for e in ("ts", "tsx", "mts", "cts", "js", "jsx", "mjs", "cjs"))
def language_of(path):
    name = Path(path).name
    return None if name.endswith(".d.ts") else EXTENSIONS.get(Path(path).suffix)
def is_test_file(path):
    p = Path(path); name = p.name
    if name.endswith(("_test.go", "_test.clj", "_test.cljc", "_test.cljs", "_test.bb")) or name.endswith(JS_TEST):
        return True
    if name == "conftest.py" or name.endswith("_test.py") or (name.startswith("test_") and name.endswith(".py")):
        return True
    return any(part in TEST_DIRS for part in p.parts)
FAKEEOF
cat >"$FAKE/runners.py" <<'FAKEEOF'
import json
from pathlib import Path
class PackageJsonError(Exception):
    pass
def _nearest(start, marker, stop):
    cur = (start if start.is_dir() else start.parent).resolve(); stop = stop.resolve()
    while True:
        if (cur / marker).is_file():
            return cur
        if cur == stop or cur.parent == cur:
            return None
        cur = cur.parent
def python_roots(root, files):
    found = set()
    for f in files:
        mod = None
        for marker in ("pyproject.toml", "setup.cfg", "setup.py", "pytest.ini", "tox.ini"):
            mod = _nearest(Path(f), marker, root)
            if mod is not None:
                break
        found.add((mod or root).resolve())
    return sorted(found)
def _python_executable(package):
    for rel in (".venv/bin/python", "venv/bin/python"):
        if (package / rel).is_file():
            return str(package / rel)
    return "python3"
def uses_pytest(package):
    if (package / "pytest.ini").is_file() or (package / "conftest.py").is_file():
        return True
    return any((package / n).is_file() and "pytest" in (package / n).read_text() for n in ("pyproject.toml", "setup.cfg", "tox.ini"))
def typescript_packages(root, files):
    return sorted({m.resolve() for m in (_nearest(f, "package.json", root) for f in files) if m is not None})
def typescript_command(package, files, report_dir):
    try:
        scripts = json.loads((package / "package.json").read_text()).get("scripts") or {}
    except ValueError as exc:
        raise PackageJsonError(str(exc))
    if "coverage" in scripts:
        return ["npm", "run", "coverage"]
    if "test" in scripts:
        return ["npx", "--yes", "c8", "npm", "test"]
    return None
def _needs_vitest_provider(command):
    return any(Path(p).name == "vitest" for p in command)
def _modules_with(files, suffix, marker, root):
    return sorted({m for m in (_nearest(f, marker, root) for f in files if Path(f).suffix == suffix) if m is not None})
FAKEEOF
cat >"$FAKE/languages.py" <<'FAKEEOF'
import re
from collections import namedtuple
Function = namedtuple("Function", "name namespace complexity start_line end_line path language")
def functions_in_file(language, source, path, source_root=None):
    module = path[:-3].replace("/", ".")
    lines = source.split("\n")
    starts = [i for i, line in enumerate(lines) if re.match(r"def \w+\(", line)]
    found = []
    for n, i in enumerate(starts):
        end = (starts[n + 1] if n + 1 < len(starts) else len(lines)) - 1
        while end > i and not lines[end].strip():
            end -= 1
        body = "\n".join(lines[i:end + 1])
        found.append(Function(re.match(r"def (\w+)", lines[i]).group(1), module, 1 + body.count(" if "), i + 1, end + 1, path, language))
    return found
FAKEEOF
fake_python() {  # <tools dir>
  mkdir -p "$1/venv/bin"
  printf '#!/bin/sh\nPYTHONPATH="%s${PYTHONPATH:+:$PYTHONPATH}" exec /usr/bin/python3 "$@"\n' "$WORK/fakesite" >"$1/venv/bin/python"
  chmod +x "$1/venv/bin/python"
}
fake_python "$TOOLS"

# ---- the fixture repo: U1 declares src/ and tools/run.sh, U2 only shell
R="$WORK/repo"
mkdir -p "$R/src" "$R/tests" "$R/other" "$R/scripts" "$R/.venv/bin"
git -C "$R" init -q
git -C "$R" config user.email selftest@example.com
git -C "$R" config user.name selftest
git -C "$R" config commit.gpgsign false
printf '.venv/\n' >"$R/.gitignore"
printf 'def a():\n    return 1\n' >"$R/src/a.py"
printf 'def b():\n    return 2\n' >"$R/src/b.py"
printf 'def t():\n    pass\n' >"$R/tests/test_a.py"
printf 'z = 1\n' >"$R/other/z.py"
printf '#!/bin/sh\ntrue\n' >"$R/scripts/x.sh"
cat >"$R/plan.md" <<'PLAN'
## Implementation Units

### U1. Source
**Goal** - g
**Dependencies** - none
**Files** - `src/`, `tools/run.sh`
**Approach** - x

### U2. Shell
**Goal** - g
**Dependencies** - none
**Files** - `scripts/x.sh`
**Approach** - x

### U3. Nested package
**Goal** - g
**Dependencies** - none
**Files** - `packages/mod/`
**Approach** - x

### U4. Polyglot
**Goal** - g
**Dependencies** - none
**Files** - `polyglot/`
**Approach** - x

### U6. Fake language
**Goal** - g
**Dependencies** - none
**Files** - `fk/`
**Approach** - x

### U5. Go package
**Goal** - g
**Dependencies** - none
**Files** - `packages/gomod/`
**Approach** - x
PLAN
git -C "$R" add -A; git -C "$R" commit -qm base
set_python() { printf '#!/bin/sh\nexit %s\n' "$([ "$1" = ok ] && echo 0 || echo 1)" >"$R/.venv/bin/python"; chmod +x "$R/.venv/bin/python"; }
set_python ok
SRC_ORIG="$(cat "$R/src/a.py")"

# the unit's change: a source file, a new nested file, test files, and a file outside its set
printf 'def a():\n    return 11\n' >"$R/src/a.py"
mkdir -p "$R/src/sub"; printf 'def c():\n    return 3\n' >"$R/src/sub/c.py"
printf 'def tb():\n    pass\n' >"$R/src/test_b.py"
printf 'def tc():\n    pass\n' >"$R/src/c_test.py"
printf 'z = 2\n' >"$R/other/z.py"
printf 'def t():\n    return 0\n' >"$R/tests/test_a.py"

STUB_OUT="$WORK/out"; export STUB_OUT
STUB_SCAN="$WORK/scan"; export STUB_SCAN
: >"$WORK/out"
run_mutation() { "$PY" "$RUNNER" mutation --repo "$R" --unit "${UNIT:-U1}" --plan "$R/plan.md" --tools-dir "$TOOLS" "$@"; }
reset_stub() { rm -f "$STUB_LOG"; unset STUB_HOOK STUB_SLEEP STUB_EXIT; export STUB_EXIT=3; }

# a directory declaration includes a changed file under it; test files and files outside the set are excluded
reset_stub
printf 'KILLED    src/a.py:2 0 -> 1\n' >"$STUB_OUT"
expect RAN 0 -- run_mutation
[ "$(jget '["files"]')" = "['src/a.py', 'src/sub/c.py']" ] || fail "the file set should be src/a.py and src/sub/c.py: $LAST_OUT"
grep -qx "cwd=$R path0=$R/.venv/bin" "$STUB_LOG" || fail "mutator should run in the worktree with its .venv first on PATH: $(cat "$STUB_LOG")"
grep -qE -- "^--root $R --mutate-all --max-workers [0-9]+ --lines 2 src/a.py$" "$STUB_LOG" || fail "mutator argv contract changed: $(cat "$STUB_LOG")"
grep -qE -- "^--root $R --mutate-all --max-workers [0-9]+ --lines 1,2,3 src/sub/c.py$" "$STUB_LOG" || fail "each changed file is mutated alone with its own --lines: $(cat "$STUB_LOG")"
[ "$(grep -c -- '--mutate-all' "$STUB_LOG")" = 2 ] || fail "one mutator run per changed file: $(cat "$STUB_LOG")"
grep -q -- "--mutate-all" "$STUB_LOG" || fail "mutator should rerun every site"

# one survivor yields that survivor with file, line, and mutation (every site on a line the call was given: a result on
# another line is the tool's memory of an earlier call or run, not this call's, and is not read)
reset_stub
printf 'KILLED    src/a.py:2 0 -> 1\nKILLED    src/a.py:2 + -> -\nSURVIVED  src/a.py:2 > -> >=\nUNCOVERED src/sub/c.py:2 - -> +\n' >"$STUB_OUT"
expect RAN 0 -- run_mutation
[ "$(jget '["status"]')" = ran ] && [ "$(jget '["data"]["killed"]')" = 2 ] || fail "two sites were killed: $LAST_OUT"
[ "$(jget '["data"]["survived"]')" = "[{'description': '> -> >=', 'file': 'src/a.py', 'line': 2}]" ] || fail "the survivor should carry file, line, and mutation: $LAST_OUT"
[ "$(jget '["data"]["uncovered"]')" = "[{'description': '- -> +', 'file': 'src/sub/c.py', 'line': 2}]" ] || fail "the uncovered site should be listed: $LAST_OUT"

# a shell-only unit is skipped for its language (AE5); mutator is never started
reset_stub
printf '#!/bin/sh\nfalse\n' >"$R/scripts/x.sh"
UNIT=U2 expect SKIPPED 0 -- run_mutation
case "$(jget '["reason"]')" in *"unsupported language"*"mutation_adapters/"*) ;; *) fail "shell should be unsupported, with the adapter hint: $LAST_OUT" ;; esac
[ ! -e "$STUB_LOG" ] || fail "mutator should not run for an unsupported language"
git -C "$R" checkout -q scripts/x.sh

# missing coverage tooling is skipped, and nothing is installed or run
reset_stub
set_python bad
expect SKIPPED 0 -- run_mutation
case "$(jget '["reason"]')" in *"coverage tooling missing"*"installs nothing"*) ;; *) fail "missing coverage should be named: $LAST_OUT" ;; esac
[ ! -e "$STUB_LOG" ] || fail "mutator should not run without coverage tooling"
set_python ok

# every site uncovered is no coverage data, not a clean run (R36)
reset_stub
printf 'UNCOVERED src/a.py:2 0 -> 1\nUNCOVERED src/a.py:2 + -> -\n' >"$STUB_OUT"
export STUB_EXIT=0
expect SKIPPED 0 -- run_mutation
export STUB_EXIT=3
case "$(jget '["reason"]')" in "no coverage data"*) ;; *) fail "all-uncovered should read no coverage data: $LAST_OUT" ;; esac
[ "$(jget '.get("data")')" = None ] || fail "a skipped leg must carry no judgeable data: $LAST_OUT"
[ "$(jget '["diagnostics"]["uncovered"].__len__()')" = 2 ] || fail "the uncovered sites belong under diagnostics: $LAST_OUT"
printf '{"legs":[%s]}\n' "$(printf '%s\n' "$LAST_OUT" | sed -n '2p')" >"$WORK/uncovered-leg.json"

# a run that reached no sites is skipped too
reset_stub
: >"$STUB_OUT"
export STUB_EXIT=0
expect SKIPPED 0 -- run_mutation
export STUB_EXIT=3
[ "$(jget '["reason"]')" = "no mutation sites were reached" ] || fail "an empty run reached no sites: $LAST_OUT"
[ "$(jget '.get("data")')" = None ] || fail "a zero-site skip must carry no judgeable data: $LAST_OUT"

# exceeding the budget is partial, with the sites reached and the sites not
reset_stub
printf 'KILLED    src/a.py:2 0 -> 1\nSURVIVED  src/a.py:2 + -> -\n' >"$STUB_OUT"
printf 'Scan: 4 mutation sites\n  src/a.py:2 0 -> 1  [defn/a]\n  src/a.py:3 + -> -  [defn/a]\n  src/a.py:5 < -> <=  [defn/a]\n  src/a.py:7 > -> >=  [defn/a]\n  src/a.py:9 - -> +  uncovered  [defn/a]\n  src/sub/c.py:1 0 -> 1  [defn/c]\n  src/sub/c.py:2 - -> +  [defn/c]\n  src/sub/c.py:9 < -> <=  [defn/c]\n' >"$STUB_SCAN"
export STUB_SLEEP=30
expect PARTIAL 0 -- run_mutation --budget-seconds 2
[ "$(jget '["status"]')" = partial ] && [ "$(jget '["data"]["killed"]')" = 1 ] && [ "$(jget '["data"]["survived"][0]["line"]')" = 2 ] || fail "the sites reached should be kept: $LAST_OUT"
[ "$(jget '["data"]["unreached"]')" = "['src/sub/c.py:1 0 -> 1', 'src/sub/c.py:2 - -> +']" ] || fail "the unit's changed sites not reached should be listed, and only those: $LAST_OUT"
[ "$(grep -c -- '--mutate-all' "$STUB_LOG")" = 1 ] || fail "after the budget ran out in the first file the second must not start: $(cat "$STUB_LOG")"
"$PY" -c "import sys; sys.exit(0 if float(sys.argv[1]) >= 0 else 1)" "$(jget '["data"]["overrun_seconds"]')" || fail "overrun should be a non-negative number"
: >"$WORK/scan"

# a budget spent before any site is measured is partial too, never a skip: a skip would read as nothing to test
reset_stub
: >"$STUB_OUT"
export STUB_SLEEP=30
expect PARTIAL 0 -- run_mutation --budget-seconds 2
[ "$(jget '["data"]["killed"]')" = 0 ] || fail "an exhausted run that reached nothing should be partial with nothing killed: $LAST_OUT"

# only the unit's changed lines are mutated: a changed line in one of two functions reaches the mutator as --lines,
# and a declared file whose diff holds no line (a mode change) is not mutated at all
reset_stub
printf 'def f():\n    return 1\n\n\ndef g():\n    return 2\n' >"$R/src/m.py"
printf 'def n():\n    return 5\n' >"$R/src/n.py"
git -C "$R" add src/m.py src/n.py; git -C "$R" commit -qm "m and n"
printf 'def f():\n    return 1\n\n\ndef g():\n    return 22\n' >"$R/src/m.py"
chmod +x "$R/src/n.py"
printf 'KILLED    src/m.py:6 0 -> 1\n' >"$STUB_OUT"
expect RAN 0 -- run_mutation
grep -qE -- "--lines 6 src/m.py$" "$STUB_LOG" || fail "mutator should get exactly the changed line of m.py as --lines: $(cat "$STUB_LOG")"
if grep -q "src/n.py" "$STUB_LOG"; then fail "an unchanged declared file must not be mutated: $(cat "$STUB_LOG")"; fi
[ "$(jget '["unchanged"]')" = "['src/n.py']" ] || fail "the unchanged declared file should be listed: $LAST_OUT"
[ "$(jget '["changed_lines"]["src/m.py"]')" = "[6]" ] || fail "the leg should record the changed lines: $LAST_OUT"
git -C "$R" rm -q -f src/m.py src/n.py; git -C "$R" commit -qm "drop m and n"

# a stub that alters a declared file is restored byte for byte
reset_stub
printf 'KILLED src/a.py:2 0 -> 1\n' >"$STUB_OUT"
BEFORE="$(shasum "$R/src/a.py" | cut -d' ' -f1)"
export STUB_HOOK='echo mutated >src/a.py'
expect RAN 0 -- run_mutation
[ "$(jget '["restored"]')" = "['src/a.py']" ] || fail "the altered file should be reported restored: $LAST_OUT"
[ "$(shasum "$R/src/a.py" | cut -d' ' -f1)" = "$BEFORE" ] || fail "the restored bytes should match the pre-run copy"

# a copy left by an interrupted run is never written back at the next call: the file may hold a later edit. The call
# stops naming the file, keeps the copies aside and leaves the file as it is; once the folder is dealt with, it runs.
reset_stub
GITDIR="$(git -C "$R" rev-parse --absolute-git-dir)"
mkdir -p "$GITDIR/quality-run/U1/copies/src"
cp "$R/src/a.py" "$GITDIR/quality-run/U1/copies/src/a.py"
printf '["src/a.py"]' >"$GITDIR/quality-run/U1/index.json"
BEFORE="$(shasum "$R/src/a.py" | cut -d' ' -f1)"
printf 'a later edit\n' >"$R/src/a.py"
expect ERROR 1 -- run_mutation
case "$LAST_OUT" in *"an earlier run was interrupted"*"src/a.py"*) ;; *) fail "the stale state should stop the call, naming the file: $LAST_OUT" ;; esac
[ "$(cat "$R/src/a.py")" = "a later edit" ] || fail "a stale copy must never overwrite the file"
ls -d "$GITDIR"/quality-run/U1.kept-* >/dev/null 2>&1 || fail "the stale copies should be kept aside"
cp "$GITDIR"/quality-run/U1.kept-*/copies/src/a.py "$R/src/a.py"; rm -rf "$GITDIR"/quality-run/U1.kept-*
[ "$(shasum "$R/src/a.py" | cut -d' ' -f1)" = "$BEFORE" ] || fail "the kept copy should hold the pre-run bytes"
expect RAN 0 -- run_mutation
[ ! -e "$GITDIR/quality-run/U1" ] || fail "the state directory should be gone after a run"

# a .metrics/ the runner created is removed; one that was there stays
reset_stub
printf 'KILLED src/a.py:2 0 -> 1\n' >"$STUB_OUT"
export STUB_HOOK='mkdir -p .metrics target; touch .metrics/made'
expect RAN 0 -- run_mutation
[ ! -e "$R/.metrics" ] && [ ! -e "$R/target" ] || fail "the artifact directories the run created should be removed"
mkdir -p "$R/.metrics"; touch "$R/.metrics/keep"
export STUB_HOOK='mkdir -p .metrics target; touch .metrics/made'
expect RAN 0 -- run_mutation
[ -f "$R/.metrics/keep" ] || fail "a pre-existing .metrics should be left in place"
[ ! -e "$R/.metrics/made" ] || fail "what the run added inside a pre-existing .metrics should be removed"
[ ! -e "$R/target" ] || fail "target/ was created by the run and should be removed"
rm -rf "$R/.metrics"

# --max-workers is cores divided by the width, minimum 1; the width defaults to MAX_PARALLEL_UNITS
CORES=16
for width in 1 2 1000; do
  reset_stub
  expect RAN 0 -- run_mutation --width "$width"
  want=$(( CORES / width )); [ "$want" -ge 1 ] || want=1
  [ "$(jget '["max_workers"]')" = "$want" ] || fail "width $width on $CORES cores should give $want workers: $LAST_OUT"
  grep -q -- "--max-workers $want " "$STUB_LOG" || fail "mutator should receive --max-workers $want: $(cat "$STUB_LOG")"
done
printf 'MAX_PARALLEL_UNITS=4\n' >"$R/.plan-guard.conf"
reset_stub
expect RAN 0 -- run_mutation
want=$(( CORES / 4 )); [ "$want" -ge 1 ] || want=1
[ "$(jget '["max_workers"]')" = "$want" ] || fail "the configured width 4 should give $want workers: $LAST_OUT"
rm -f "$R/.plan-guard.conf"

# CPU_BUDGET caps the allowed cores; the leg reports them and where the width came from
printf 'CPU_BUDGET=6\nMAX_PARALLEL_UNITS=2\n' >"$R/.plan-guard.conf"
reset_stub
expect RAN 0 -- run_mutation
[ "$(jget '["allowed_cores"]')" = 6 ] && [ "$(jget '["max_workers"]')" = 3 ] && [ "$(jget '["width_source"]')" = units ] || fail "CPU_BUDGET=6 and 2 units should give 3 workers from units: $LAST_OUT"
printf 'CPU_BUDGET=6\nPARALLEL_JOBS=3\n' >"$R/.plan-guard.conf"
expect RAN 0 -- run_mutation
[ "$(jget '["max_workers"]')" = 2 ] && [ "$(jget '["width_source"]')" = conf ] || fail "PARALLEL_JOBS=3 on 6 cores should give 2 workers from conf: $LAST_OUT"
expect RAN 0 -- run_mutation --width 6
[ "$(jget '["max_workers"]')" = 1 ] && [ "$(jget '["width_source"]')" = width ] || fail "--width beats PARALLEL_JOBS: $LAST_OUT"
rm -f "$R/.plan-guard.conf"
# a cgroup v2 quota caps the affinity mask (the fake-cores override is switched off for this)
printf '200000 100000\n' >"$WORK/cpu.max"
AFF="$("$PY" -c 'import os; print(len(os.sched_getaffinity(0)))')"
want=$(( AFF < 2 ? AFF : 2 ))
QUALITY_RUN_FAKE_CORES= QUALITY_RUN_CPU_MAX_FILE="$WORK/cpu.max" expect RAN 0 -- run_mutation --width 1
[ "$(jget '["allowed_cores"]')" = "$want" ] || fail "a quota of 2 cores on $AFF should allow $want: $LAST_OUT"
printf 'max 100000\n' >"$WORK/cpu.max"
QUALITY_RUN_FAKE_CORES= QUALITY_RUN_CPU_MAX_FILE="$WORK/cpu.max" expect RAN 0 -- run_mutation --width 1
[ "$(jget '["allowed_cores"]')" = "$AFF" ] || fail "no quota leaves the affinity ($AFF): $LAST_OUT"
# the tool's environment: one inner worker, and the workers it was given
reset_stub
expect RAN 0 -- run_mutation --width 4
grep -qx "inner=1 cpuw=4" "$STUB_LOG" || fail "the tool should get SHIP_INNER_WORKERS=1 and SHIP_CPU_WIDTH=4: $(cat "$STUB_LOG")"
# a cpu token in the runner's own environment gives the workers and ignores --width
reset_stub
SHIP_CPU_WIDTH=3 expect RAN 0 -- run_mutation --width 8
[ "$(jget '["max_workers"]')" = 3 ] && [ "$(jget '["width_source"]')" = cpu-token ] || fail "SHIP_CPU_WIDTH=3 should give 3 workers: $LAST_OUT"
grep -qx "inner=1 cpuw=3" "$STUB_LOG" || fail "the tool should see SHIP_CPU_WIDTH=3: $(cat "$STUB_LOG")"
SHIP_CPU_WIDTH=40 expect RAN 0 -- run_mutation --width 8
[ "$(jget '["max_workers"]')" = 16 ] || fail "a token larger than the allowed cores is capped to them: $LAST_OUT"

# --test-command and --base reach the tool and the diff
reset_stub
expect RAN 0 -- run_mutation --test-command "make quick"
grep -q -- "--test-command make quick" "$STUB_LOG" || fail "the test command should reach mutator"
# {file} in the test command is replaced, per file mutated, by that file's path
reset_stub
expect RAN 0 -- run_mutation --test-command "runner related {file} -q"
grep -qE -- "^--root $R --mutate-all --max-workers [0-9]+ --test-command runner related src/a.py -q --lines 2 src/a.py$" "$STUB_LOG" || fail "{file} should become src/a.py for src/a.py: $(cat "$STUB_LOG")"
grep -qE -- "--test-command runner related src/sub/c.py -q --lines 1,2,3 src/sub/c.py$" "$STUB_LOG" || fail "{file} should become src/sub/c.py for src/sub/c.py: $(cat "$STUB_LOG")"
! grep -q '{file}' "$STUB_LOG" || fail "no placeholder should reach mutator: $(cat "$STUB_LOG")"
expect SKIPPED 0 -- run_mutation --base "$(git -C "$R" rev-parse HEAD)" --rigor trivial
[ "$(jget '["reason"]')" = "rigor is trivial: mutation is skipped" ] || fail "trivial rigor should skip: $LAST_OUT"

# a failing baseline, an absent tool, and a tracked file changed outside the copied set are not clean runs
reset_stub
export STUB_EXIT=2
expect ERROR 1 -- run_mutation
export STUB_EXIT=3
grep -q "baseline tests failed" <<<"$LAST_OUT" || fail "exit 2 means the baseline failed: $LAST_OUT"
expect SKIPPED 0 -- "$PY" "$RUNNER" mutation --repo "$R" --unit U1 --plan "$R/plan.md" --tools-dir "$WORK/nowhere"
case "$(jget '["reason"]')" in *"mutator is not installed"*) ;; *) fail "an absent tool should be skipped: $LAST_OUT" ;; esac
reset_stub
printf 'KILLED src/a.py:2 0 -> 1\n' >"$STUB_OUT"
export STUB_HOOK='echo tampered >other/z.py'
expect ERROR 1 -- run_mutation
grep -q "tool-modified-source: other/z.py" <<<"$LAST_OUT" || fail "a tracked file changed by the tool should fail the leg: $LAST_OUT"
git -C "$R" checkout -q other/z.py
printf 'z = 2\n' >"$R/other/z.py"

# the tools are found beside SKILL_ROOT, as tools-sync derives them, with or without a trailing slash
mkdir -p "$WORK/skills" "$WORK/skills.wonderful-ce-tools/venv/bin"
cp "$TOOLS/venv/bin/mutator" "$WORK/skills.wonderful-ce-tools/venv/bin/mutator"
fake_python "$WORK/skills.wonderful-ce-tools"
reset_stub
for spelling in "$WORK/skills" "$WORK/skills/"; do
  expect RAN 0 -- env SKILL_ROOT="$spelling" "$PY" "$RUNNER" mutation --repo "$R" --unit U1 --plan "$R/plan.md"
done
expect ERROR 1 -- env SKILL_ROOT= "$PY" "$RUNNER" mutation --repo "$R" --unit U1 --plan "$R/plan.md"

# every language the pinned tool reports is selected, tests and non-source are not
reset_stub
printf 'KILLED polyglot/core.js:1 a -> b\n' >"$STUB_OUT"
mkdir -p "$R/polyglot" "$WORK/bin" "$WORK/home/.m2/repository/org/jacoco/jacoco-maven-plugin/0.8.12"
printf 'x\n' >"$R/polyglot/core.js"; printf 'x\n' >"$R/polyglot/core.mts"; printf 'x\n' >"$R/polyglot/Core.java"
printf 'x\n' >"$R/polyglot/core.clj"; printf 'x\n' >"$R/polyglot/core.test.js"; printf '<project/>\n' >"$R/polyglot/pom.xml"
printf '{"scripts":{"coverage":"true"}}\n' >"$R/polyglot/package.json"
printf '{:aliases {:cov {}}}\n' >"$R/deps.edn"
printf '#!/bin/sh\n' >"$WORK/bin/mvn"; printf '#!/bin/sh\n' >"$WORK/bin/clj"; chmod +x "$WORK/bin/mvn" "$WORK/bin/clj"
UNIT=U4 expect RAN 0 -- env PATH="$WORK/bin:$PATH" HOME="$WORK/home" "$PY" "$RUNNER" mutation --repo "$R" --unit U4 --plan "$R/plan.md" --tools-dir "$TOOLS"
[ "$(jget '["files"]')" = "['polyglot/Core.java', 'polyglot/core.clj', 'polyglot/core.js', 'polyglot/core.mts']" ] || fail "js, mts, java and clj should all be selected: $LAST_OUT"
for f in Core.java core.clj core.js core.mts; do grep -q -- "--lines 1,2 polyglot/$f\$" "$STUB_LOG" || fail "mutator should be given $f: $(cat "$STUB_LOG")"; done
# a package without its coverage tooling stops the run before mutator starts
reset_stub
expect SKIPPED 0 -- env PATH="$WORK/bin:$PATH" HOME="$WORK/nowhere" "$PY" "$RUNNER" mutation --repo "$R" --unit U4 --plan "$R/plan.md" --tools-dir "$TOOLS"
case "$(jget '["reason"]')" in *"java package polyglot"*"jacoco-maven-plugin"*) ;; *) fail "the Java package's missing plugin should be named: $LAST_OUT" ;; esac
[ ! -e "$STUB_LOG" ] || fail "mutator must not start when a package lacks coverage tooling"

# coverage is checked in each package's own interpreter: root passes, the nested package does not
reset_stub
mkdir -p "$R/packages/mod/.venv/bin"
printf 'def f(x):\n    return x > 0\n' >"$R/packages/mod/core.py"
printf '[project]\nname = "mod"\n' >"$R/packages/mod/pyproject.toml"
printf '#!/bin/sh\necho "$*" >>"%s"\nexit 1\n' "$WORK/nested-py.log" >"$R/packages/mod/.venv/bin/python"
chmod +x "$R/packages/mod/.venv/bin/python"
expect SKIPPED 0 -- run_mutation --unit U3
case "$(jget '["reason"]')" in *"python package packages/mod: coverage is not importable"*) ;; *) fail "the nested package should be named: $LAST_OUT" ;; esac
[ ! -e "$STUB_LOG" ] || fail "mutator must not start when a nested package lacks coverage"
grep -q -- "-c import coverage" "$WORK/nested-py.log" || fail "the nested interpreter should be asked to import coverage"
! grep -q -- "-m pip install" "$WORK/nested-py.log" || fail "the nested interpreter must never be asked to install: $(cat "$WORK/nested-py.log")"

# artifacts a nested package's coverage step wrote are removed; ones that were already there stay
reset_stub
printf 'KILLED packages/gomod/main.go:3 a -> b\n' >"$STUB_OUT"
mkdir -p "$R/packages/gomod" "$R/packages/other/target"
printf 'module gomod\n' >"$R/packages/gomod/go.mod"; printf 'package main\n\nfunc main() {}\n' >"$R/packages/gomod/main.go"
printf '#!/bin/sh\n' >"$WORK/bin/go"; chmod +x "$WORK/bin/go"
printf 'x\n' >"$R/packages/other/target/keep"
export STUB_HOOK='mkdir -p packages/gomod/target/coverage/go; touch packages/gomod/target/coverage/go/coverage.out packages/gomod/.coverage.123'
expect RAN 0 -- env PATH="$WORK/bin:$PATH" "$PY" "$RUNNER" mutation --repo "$R" --unit U5 --plan "$R/plan.md" --tools-dir "$TOOLS"
[ ! -e "$R/packages/gomod/target" ] || fail "the nested package's target/ should be removed"
[ ! -e "$R/packages/gomod/.coverage.123" ] || fail "a nested .coverage.* file should be removed"
[ -f "$R/packages/other/target/keep" ] || fail "a pre-existing nested target/ must survive"
unset STUB_HOOK

# the whole workload stops before cleanup: a detached test child cannot write afterwards
reset_stub
printf 'KILLED src/a.py:2 0 -> 1\n' >"$STUB_OUT"
cat >"$WORK/late_child.py" <<'CHILDEOF'
import pathlib, time
time.sleep(3)
pathlib.Path(".metrics").mkdir(exist_ok=True)
pathlib.Path(".metrics/late").write_text("after runner cleanup")
pathlib.Path("src/a.py").write_text("late edit\n")
CHILDEOF
cat >"$WORK/launch.py" <<'LAUNCHEOF'
import subprocess, sys
subprocess.Popen([sys.executable, sys.argv[1]], start_new_session=True,
                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
LAUNCHEOF
BEFORE="$(shasum "$R/src/a.py" | cut -d' ' -f1)"
export STUB_HOOK="/usr/bin/python3 $WORK/launch.py $WORK/late_child.py"
export STUB_SLEEP=30
expect PARTIAL 0 -- run_mutation --budget-seconds 1
sleep 5
[ ! -e "$R/.metrics" ] || fail "a detached test child wrote .metrics after the runner returned"
[ "$(shasum "$R/src/a.py" | cut -d' ' -f1)" = "$BEFORE" ] || fail "a detached test child edited a declared file after the runner returned"
unset STUB_HOOK STUB_SLEEP

# ---- removal mode: the stub mutator kills a site while any test that covers it is still selected
RTOOLS="$WORK/rtools"
mkdir -p "$RTOOLS/venv/bin"
fake_python "$RTOOLS"
cat >"$RTOOLS/venv/bin/mutator" <<'RSTUBEOF'
#!/usr/bin/python3
import json, os, shlex, sys, time
args = sys.argv[1:]
if "--scan" in args:
    sys.exit(0)
command = args[args.index("--test-command") + 1]
tokens = shlex.split(command)
gone = {tokens[i + 1] for i, tok in enumerate(tokens) if tok == "--deselect"}
with open(os.environ["STUB_LOG"], "a") as log:
    log.write(command + "\n")
if os.environ.get("STUB_ARGS"):
    with open(os.environ["STUB_ARGS"], "a") as log:
        log.write(" ".join(args[args.index("--test-command") + 2:]) + "\n")
if os.environ.get("STUB_DIRTY_MUTATE"):
    os.makedirs(".metrics/mutate", exist_ok=True)
    with open(".metrics/mutate/core.edn", "w") as f:
        f.write("rewritten by the run\n")
    with open(".metrics/mutate/new.edn", "w") as f:
        f.write("created by the run\n")
time.sleep(float(os.environ.get("STUB_SLEEP", "0")))
sites = json.load(open(os.environ["STUB_KILLMAP"]))
code = 0
only_lines = set(args[args.index("--lines") + 1].split(",")) if "--lines" in args else None
for site, tests in sites.items():
    if only_lines is not None and site.split(" ")[0].rsplit(":", 1)[1] not in only_lines:
        continue
    if any(t not in gone for t in tests):
        print("KILLED   " + site)
    else:
        print("SURVIVED " + site)
        code = 3
sys.exit(code)
RSTUBEOF
chmod +x "$RTOOLS/venv/bin/mutator"
export STUB_KILLMAP="$WORK/killmap.json"
cat >"$STUB_KILLMAP" <<'MAPEOF'
{"src/a.py:2 0 -> 1": ["tests/test_a.py::tA", "tests/test_a.py::tB"],
 "src/a.py:3 + -> -": ["tests/test_a.py::tA", "tests/test_a.py::tB"],
 "src/a.py:5 < -> <=": ["tests/test_a.py::tC"],
 "src/a.py:7 > -> >=": []}
MAPEOF
cat >"$WORK/baseline.json" <<'BASEEOF'
{"kind": "mutation", "status": "ran", "reason": null, "findings": [], "files": ["src/a.py"],
 "data": {"killed": 3, "overrun_seconds": 0, "unreached": [],
          "survived": [{"file": "src/a.py", "line": 7, "description": "> -> >="}], "uncovered": []}}
BASEEOF
cat >"$WORK/pytest" <<'PYTESTEOF'
#!/usr/bin/python3
import os, sys
args = sys.argv[1:]
if "--collect-only" in args:
    gone = set() if os.environ.get("STUB_IGNORE_DESELECT") else {args[i + 1] for i, a in enumerate(args) if a == "--deselect"}
    keep = [l.strip() for l in open(os.environ["STUB_TESTS"]) if l.strip() and l.strip() not in gone]
    print("\n".join(keep))
    print()
    print("%d tests collected in 0.01s" % len(keep))
    sys.exit(0 if keep else 5)
sys.exit(0)
PYTESTEOF
chmod +x "$WORK/pytest"
printf 'tests/test_a.py::tA\ntests/test_a.py::tB\ntests/test_a.py::tC\ntests/test_a.py::test_required_message\n' >"$WORK/tests.txt"
export STUB_TESTS="$WORK/tests.txt"
printf '[pytest]\n' >"$R/pytest.ini"
run_removal() { "$PY" "$RUNNER" removal --repo "$R" --unit U1 --plan "$R/plan.md" --baseline "$WORK/baseline.json" --tools-dir "$RTOOLS" --test-command "${PYTEST_CMD:-$WORK/pytest}" "$@"; }
TA=tests/test_a.py::tA; TB=tests/test_a.py::tB; TC=tests/test_a.py::tC
reset_stub

# a candidate whose removal keeps the killed set is removable; one that loses a kill is kept
expect RAN 0 -- run_removal --candidate "$TA" --candidate "$TC"
[ "$(jget '["removable"]')" = "['$TA']" ] || fail "tA is covered by tB and should be removable: $LAST_OUT"
[ "$(jget '["kept"]')" = "[{'candidate': '$TC', 'lost': ['src/a.py:5 < -> <=']}]" ] || fail "tC should be kept with the kill it loses: $LAST_OUT"
[ "$(jget '["kind"]')" = removal ] && [ "$(jget '["unreached"]')" = "[]" ] || fail "kind and unreached: $LAST_OUT"
grep -q -- "$WORK/pytest --deselect $TA --deselect $TC" "$STUB_LOG" || fail "the shrinking suite should exclude the accepted candidate too: $(cat "$STUB_LOG")"

# two tests that cover each other: the first goes, the second stays
rm -f "$STUB_LOG"
expect RAN 0 -- run_removal --candidate "$TA" --candidate "$TB"
[ "$(jget '["removable"]')" = "['$TA']" ] || fail "the first of two mutual covers should be removable: $LAST_OUT"
[ "$(jget '["kept"]')" = "[{'candidate': '$TB', 'lost': ['src/a.py:2 0 -> 1', 'src/a.py:3 + -> -']}]" ] || fail "the second should be kept: $LAST_OUT"
[ "$(wc -l <"$STUB_LOG" | tr -d ' ')" = 2 ] || fail "one mutator run per candidate"

# a baseline scoped to changed lines is measured against per-file, line-scoped removal runs
cat >"$WORK/scoped-killmap.json" <<'MAPEOF'
{"src/a.py:2 0 -> 1": ["tests/test_a.py::tA", "tests/test_a.py::tB"],
 "src/a.py:3 + -> -": ["tests/test_a.py::tA", "tests/test_a.py::tB"],
 "src/a.py:5 < -> <=": ["tests/test_a.py::tC"],
 "src/a.py:7 > -> >=": [],
 "src/a.py:9 - -> +": ["tests/test_a.py::tC"],
 "src/sub/c.py:1 0 -> 1": ["tests/test_a.py::tC"]}
MAPEOF
cat >"$WORK/scoped-baseline.json" <<'BASEEOF'
{"kind": "mutation", "status": "ran", "reason": null, "findings": [], "files": ["src/a.py", "src/sub/c.py"],
 "changed_lines": {"src/a.py": [2, 3, 5, 7], "src/sub/c.py": [1]},
 "data": {"killed": 5, "overrun_seconds": 0, "unreached": [],
          "survived": [{"file": "src/a.py", "line": 7, "description": "> -> >="}], "uncovered": []}}
BASEEOF
rm -f "$STUB_LOG" "$WORK/stub-args"
STUB_KILLMAP="$WORK/scoped-killmap.json" STUB_ARGS="$WORK/stub-args" expect RAN 0 -- "$PY" "$RUNNER" removal --repo "$R" --unit U1 --plan "$R/plan.md" --baseline "$WORK/scoped-baseline.json" --tools-dir "$RTOOLS" --test-command "$WORK/pytest" --candidate "$TA"
[ "$(cat "$WORK/stub-args")" = "--lines 2,3,5,7 src/a.py
--lines 1 src/sub/c.py" ] || fail "removal should run the mutator per file with the baseline's lines: $(cat "$WORK/stub-args")"
[ "$(jget '["kept"]')" = "[{'candidate': '$TA', 'lost': ['1 fewer kills than the baseline']}]" ] || fail "a removal run is compared with the baseline on the same lines: $LAST_OUT"

# a baseline that is not a complete run is not a measuring stick
printf '{"kind":"mutation","status":"partial","reason":"x","findings":[],"files":["src/a.py"],"data":{"killed":1,"survived":[],"uncovered":[],"unreached":[],"overrun_seconds":1}}\n' >"$WORK/partial-baseline.json"
rm -f "$STUB_LOG"
expect SKIPPED 0 -- "$PY" "$RUNNER" removal --repo "$R" --unit U1 --plan "$R/plan.md" --baseline "$WORK/partial-baseline.json" --candidate "$TA" --tools-dir "$RTOOLS"
[ ! -e "$STUB_LOG" ] || fail "no mutator run for an unusable baseline"
[ ! -e "$R/.metrics" ] || fail "removal should leave no .metrics behind"

# candidates the budget does not reach stay flagged
rm -f "$STUB_LOG"
export STUB_SLEEP=3
expect PARTIAL 0 -- run_removal --candidate "$TA" --candidate "$TB" --candidate "$TC" --budget-seconds 5
unset STUB_SLEEP
[ "$(jget '["removable"]')" = "['$TA']" ] || fail "the candidate that fit the budget should be judged: $LAST_OUT"
[ "$(jget '["unreached"]')" = "['$TB', '$TC']" ] || fail "the candidates past the budget should be unreached: $LAST_OUT"
"$PY" - "$(jget '["elapsed_seconds"]')" "$(jget '["overrun_seconds"]')" <<'CHECKEOF' || fail "a partial removal run should report elapsed and overrun: $LAST_OUT"
import sys
elapsed, overrun = float(sys.argv[1]), float(sys.argv[2])
assert elapsed >= 4, elapsed
assert abs(overrun - max(0.0, elapsed - 5)) <= 0.11, (elapsed, overrun)
CHECKEOF

# .metrics/mutate/ is byte-identical afterwards, and one that was absent is gone
mkdir -p "$R/.metrics/mutate"; printf 'original cache\n' >"$R/.metrics/mutate/core.edn"
SUM_BEFORE="$(cd "$R/.metrics" && find . -type f | sort | xargs shasum | shasum)"
export STUB_DIRTY_MUTATE=1
expect RAN 0 -- run_removal --candidate "$TA" --candidate "$TC"
[ "$(cd "$R/.metrics" && find . -type f | sort | xargs shasum | shasum)" = "$SUM_BEFORE" ] || fail "a pre-existing .metrics/mutate must be byte-identical after removal"
rm -rf "$R/.metrics"
expect RAN 0 -- run_removal --candidate "$TA"
[ ! -e "$R/.metrics" ] || fail "a .metrics the removal run created should be removed"
unset STUB_DIRTY_MUTATE


# a command the shell would split is not a verified exclusion; the flag is never a removal
reset_stub
rm -f "$STUB_LOG"
PYTEST_CMD="$WORK/pytest && true" expect SKIPPED 0 -- run_removal --candidate "$TA"
case "$(jget '["reason"]')" in "removal supports only a plain pytest command") ;; *) fail "a shell command should be refused: $LAST_OUT" ;; esac
[ "$(jget '["flagged"][0]["candidate"]')" = "$TA" ] && [ "$(jget '["removable"]')" = "[]" ] || fail "the candidate should be flagged, not removable: $LAST_OUT"
[ ! -e "$STUB_LOG" ] || fail "mutator must not run for an unverified command"

# a test id pytest does not collect, and a runner that ignores --deselect, are flagged
expect RAN 0 -- run_removal --candidate tests/test_a.py::not_there --candidate "$TA"
[ "$(jget '["flagged"][0]')" = "{'candidate': 'tests/test_a.py::not_there', 'reason': 'test id not collected'}" ] || fail "an uncollected id should be flagged: $LAST_OUT"
[ "$(jget '["removable"]')" = "['$TA']" ] || fail "the collected candidate is still judged: $LAST_OUT"
export STUB_IGNORE_DESELECT=1
expect RAN 0 -- run_removal --candidate "$TA"
unset STUB_IGNORE_DESELECT
[ "$(jget '["flagged"][0]["reason"]')" = "exclusion not confirmed" ] && [ "$(jget '["removable"]')" = "[]" ] || fail "an unconfirmed exclusion must not be removable: $LAST_OUT"

# AE4: the sole test of a plan behavior mutation cannot see is exempt when the flagger says so
TE=tests/test_a.py::test_required_message
expect RAN 0 -- run_removal --candidate "$TE"
[ "$(jget '["removable"]')" = "['$TE']" ] || fail "without --exempt the runner cannot know it is required: $LAST_OUT"
expect RAN 0 -- run_removal --candidate "$TE" --candidate "$TA" --exempt "$TE=sole test of the plan's required error message"
[ "$(jget '["exempt"]')" = "[{'candidate': '$TE', 'reason': \"sole test of the plan's required error message\"}]" ] || fail "the exemption should be reported: $LAST_OUT"
[ "$(jget '["removable"]')" = "['$TA']" ] || fail "an exempt test is never removable: $LAST_OUT"
expect ERROR 1 -- run_removal --candidate "$TA" --exempt "$TE="

# a collection that leaves a detached child holding stdout is cut off at the budget and leaves nothing behind
mkdir -p "$WORK/hang"
cat >"$WORK/hang/pytest" <<'HANGEOF'
#!/usr/bin/python3
import os, subprocess, sys, time
if "--collect-only" in sys.argv:
    subprocess.Popen([sys.executable, "-c", "import os, time; time.sleep(4); open(os.environ['STUB_LATE'], 'w').write('late')"],
                     start_new_session=True)
    time.sleep(30)
sys.exit(0)
HANGEOF
chmod +x "$WORK/hang/pytest"
export STUB_LATE="$WORK/collect-late"
rm -f "$STUB_LATE" "$STUB_LOG"
T0=$(date +%s)
PYTEST_CMD="$WORK/hang/pytest" expect PARTIAL 0 -- run_removal --candidate "$TA" --budget-seconds 2
T1=$(date +%s)
[ $((T1 - T0)) -le 12 ] || fail "a hung collection should end within the budget plus the shutdown bound, took $((T1 - T0))s"
[ "$(jget '["unreached"]')" = "['$TA']" ] && [ "$(jget '["removable"]')" = "[]" ] || fail "the candidate should be unreached: $LAST_OUT"
[ ! -e "$STUB_LOG" ] || fail "mutator must not run after a cut-off collection"
"$PY" - "$(jget '["elapsed_seconds"]')" "$(jget '["overrun_seconds"]')" <<'CHECKEOF' || fail "overrun should be reported: $LAST_OUT"
import sys
elapsed, overrun = float(sys.argv[1]), float(sys.argv[2])
assert 1 <= elapsed <= 12, elapsed
assert abs(overrun - max(0.0, elapsed - 2)) <= 0.11, (elapsed, overrun)
CHECKEOF
sleep 5
[ ! -e "$STUB_LATE" ] || fail "the detached collection child survived the shutdown"
unset STUB_LATE

# a suite that is not pytest is not checked: nothing is run and every flag stays
printf '{"kind":"mutation","status":"ran","reason":null,"findings":[],"files":["packages/gomod/main.go"],"data":{"killed":1,"survived":[],"uncovered":[],"unreached":[],"overrun_seconds":0}}\n' >"$WORK/go-baseline.json"
rm -f "$STUB_LOG"
expect SKIPPED 0 -- "$PY" "$RUNNER" removal --repo "$R" --unit U5 --plan "$R/plan.md" --baseline "$WORK/go-baseline.json" --tools-dir "$RTOOLS" --candidate "$TA"
case "$(jget '["reason"]')" in "removal check supports pytest suites only: go package packages/gomod") ;; *) fail "a Go package should be refused: $LAST_OUT" ;; esac
[ "$(jget '["flagged"][0]["candidate"]')" = "$TA" ] && [ ! -e "$STUB_LOG" ] || fail "nothing should run for a non-pytest package: $LAST_OUT"
rm -f "$R/pytest.ini"

# ---- dry mode: a stub dryer prints recorded EDN in dryer's own shape
mkdir -p "$WORK/fakesite/dryer"
: >"$WORK/fakesite/dryer/__init__.py"
cat >"$WORK/fakesite/dryer/discover.py" <<'FAKEDRYEOF'
from pathlib import Path
EXTENSIONS = {".py": "python", ".go": "go", ".ts": "typescript"}
SKIP_DIRS = {".git", "node_modules", ".metrics", "target"}
def language_of(path):
    return EXTENSIONS.get(Path(path).suffix)
def is_test_file(path):
    p = Path(path)
    return p.name.startswith("test_") or "tests" in p.parts
FAKEDRYEOF
DTOOLS="$WORK/dtools"
mkdir -p "$DTOOLS/venv/bin"
fake_python "$DTOOLS"
cat >"$DTOOLS/venv/bin/dryer" <<'DSTUBEOF'
#!/usr/bin/python3
import os, sys
with open(os.environ["STUB_LOG"], "a") as log:
    log.write(" ".join(sys.argv[1:]) + "\n")
os.makedirs(".metrics", exist_ok=True)
open(".metrics/dry.edn", "w").write("stub\n")
sys.stderr.write("dryer: warning before the report\n")
sys.stdout.write(open(os.environ["STUB_EDN"]).read())
sys.stderr.write("Wrote .metrics/dry.edn\n")
DSTUBEOF
chmod +x "$DTOOLS/venv/bin/dryer"
D="$WORK/dryrepo"
mkdir -p "$D/src" "$D/tests" "$D/js"
git -C "$D" init -q
git -C "$D" config user.email selftest@example.com
git -C "$D" config user.name selftest
git -C "$D" config commit.gpgsign false
printf '.metrics/\n' >"$D/.gitignore"
printf 'def helper():\n    return 1\n\n\ndef other():\n    return 2\n' >"$D/src/helper.py"
printf 'x = 0\n' >"$D/src/spaced name.py"
printf 'a = 1\nb = 2\nc = 3\nd = 4\ne = 5\nf = 6\ng = 7\nh = 8\ni = 9\nj = 10\n' >"$D/src/old.py"
cat >"$D/plan.md" <<'DPLANEOF'
## Implementation Units

### U1. Dry
**Goal** - g
**Dependencies** - none
**Files** - `src/`, `tests/`
**Approach** - x

### U2. Script
**Goal** - g
**Dependencies** - none
**Files** - `js/`
**Approach** - x
DPLANEOF
git -C "$D" add -A && git -C "$D" commit -qm seed
sed -i.bak 's/^e = 5/e = 50/;s/^f = 6/f = 60/' "$D/src/old.py" && rm "$D/src/old.py.bak"
printf 'def helper():\n    return 1\n\n\ndef other():\n    return 2\n' >"$D/src/spaced name.py"
printf 'def fresh():\n    return 1\n\n\ndef more():\n    return 2\n' >"$D/src/new.py"
printf 'def test_a():\n    assert 1\n\n' >"$D/tests/test_a.py"
printf 'def test_b():\n    assert 1\n\n' >"$D/tests/test_b.py"
printf 'console.log(1)\n' >"$D/js/app.js"
cat >"$WORK/dry.edn" <<'DEDNEOF'
{:candidates [
 {:score 0.9
  :language "python"
  :left {:file "src/new.py", :start-line 1, :end-line 6}
  :right {:file "src/helper.py", :start-line 1, :end-line 6}
  :left-nodes 24
  :right-nodes 24}
 {:score 0.95
  :language "python"
  :left {:file "tests/test_a.py", :start-line 1, :end-line 3}
  :right {:file "tests/test_b.py", :start-line 1, :end-line 3}
  :left-nodes 30
  :right-nodes 30}
 {:score 0.99
  :language "python"
  :left {:file "src/helper.py", :start-line 1, :end-line 2}
  :right {:file "src/helper.py", :start-line 5, :end-line 6}
  :left-nodes 20
  :right-nodes 20}
 {:score 0.97
  :language "python"
  :left {:file "src/spaced name.py", :start-line 1, :end-line 6}
  :right {:file "src/helper.py", :start-line 1, :end-line 6}
  :left-nodes 24
  :right-nodes 24}
 {:score 0.5
  :language "python"
  :left {:file "src/new.py", :start-line 1, :end-line 2}
  :right {:file "src/helper.py", :start-line 5, :end-line 6}
  :left-nodes 20
  :right-nodes 20}
 {:score 0.88
  :language "python"
  :left {:file "src/helper.py", :start-line 1, :end-line 2}
  :right {:file "src/old.py", :start-line 6, :end-line 9}
  :left-nodes 21
  :right-nodes 21}
 {:score 0.91
  :language "python"
  :left {:file "src/old.py", :start-line 1, :end-line 3}
  :right {:file "src/helper.py", :start-line 5, :end-line 6}
  :left-nodes 21
  :right-nodes 21}
]}
DEDNEOF
export STUB_EDN="$WORK/dry.edn"
run_dry() { "$PY" "$RUNNER" dry --repo "$D" --unit "${UNIT:-U1}" --plan "$D/plan.md" --tools-dir "$DTOOLS" "$@"; }
reset_stub
expect RAN 0 -- run_dry
[ "$(jget '["kind"]')" = dry ] || fail "the dry leg should say so: $LAST_OUT"
"$PY" - "$LAST_OUT" <<'PAIREOF' || fail "new-vs-helper, test-test and changed-lines pairs should stay; unchanged and below-threshold pairs should go: $LAST_OUT"
import json, sys
def span(f, s, e): return {"file": f, "start": s, "end": e}
want = [
    {"class": "production", "a": span("src/new.py", 1, 6), "b": span("src/helper.py", 1, 6), "score": 0.9},
    {"class": "test-test", "a": span("tests/test_a.py", 1, 3), "b": span("tests/test_b.py", 1, 3), "score": 0.95},
    {"class": "production", "a": span("src/spaced name.py", 1, 6), "b": span("src/helper.py", 1, 6), "score": 0.97},
    {"class": "production", "a": span("src/old.py", 6, 9), "b": span("src/helper.py", 1, 2), "score": 0.88},
]
got = json.loads(sys.argv[1].splitlines()[1])["data"]["pairs"]
assert got == want, got
PAIREOF
grep -q -- "--root $D --edn --threshold 0.82 . tests/test_a.py tests/test_b.py\$" "$STUB_LOG" || fail "the whole tree plus each changed test file should be passed: $(cat "$STUB_LOG")"
[ ! -e "$D/.metrics" ] || fail ".metrics/dry.edn is the runner's to remove"
mkdir -p "$D/.metrics"; touch "$D/.metrics/keep"
expect RAN 0 -- run_dry
[ -f "$D/.metrics/keep" ] && [ ! -e "$D/.metrics/dry.edn" ] || fail "dry.edn created inside a pre-existing .metrics should be removed, the rest kept"
rm -rf "$D/.metrics"
"$PY" - "$LAST_OUT" "$GUARD" <<'VALEOF' || fail "the dry leg should be a valid quality-file leg"
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("pg", sys.argv[2])
pg = importlib.util.module_from_spec(spec); spec.loader.exec_module(pg)
leg = json.loads(sys.argv[1].splitlines()[1])
errors = pg.validate_quality({"legs": [leg]}, require_sha=False)
assert not errors, errors
VALEOF
expect RAN 0 -- run_dry --threshold 0.96
[ "$(jget '["data"]["pairs"][0]["a"]["file"]')" = "src/spaced name.py" ] && [ "$(jget '["data"]["pairs"]' | grep -o "'class'" | wc -l | tr -d ' ')" = 1 ] || fail "--threshold should raise the bar: $LAST_OUT"
printf 'DRY_THRESHOLD=0.99\n' >"$D/.plan-guard.conf"
rm -f "$STUB_LOG"
expect RAN 0 -- run_dry
grep -q -- "--threshold 0.99 " "$STUB_LOG" && [ "$(jget '["data"]["pairs"]')" = "[]" ] || fail "DRY_THRESHOLD should be the default: $LAST_OUT"
rm -f "$D/.plan-guard.conf"

# only plain JavaScript changed and jscpd absent: skipped, naming the missing tool
rm -f "$STUB_LOG"
UNIT=U2 expect SKIPPED 0 -- run_dry
case "$(jget '["reason"]')" in "jscpd is not installed at "*) ;; *) fail "a missing jscpd should be named: $LAST_OUT" ;; esac
[ ! -e "$STUB_LOG" ] || fail "dryer must not run for a unit it reads nothing of"

# a language no tool reads is still unsupported
mkdir -p "$D/rb" && printf 'puts 1\n' >"$D/rb/a.rb"
printf '\n### U3. Ruby\n**Goal** - g\n**Dependencies** - none\n**Files** - `rb/`\n**Approach** - x\n\n### U4. Mixed\n**Goal** - g\n**Dependencies** - none\n**Files** - `src/`, `js/`\n**Approach** - x\n' >>"$D/plan.md"
UNIT=U3 expect SKIPPED 0 -- run_dry
[ "$(jget '["reason"]')" = "unsupported language: .rb" ] || fail "Ruby should be unsupported: $LAST_OUT"

# Python plus JavaScript without jscpd: what ran is kept, and the gap is said
UNIT=U4 expect PARTIAL 0 -- run_dry
case "$(jget '["reason"]')" in "jscpd is not installed at "*) ;; *) fail "a partial leg should say what is missing: $LAST_OUT" ;; esac
[ "$(jget '["excluded"]')" = "['js/app.js']" ] || fail "the unread file should be listed: $LAST_OUT"

# ---- the jscpd adapter: a stub writes both of jscpd's reports
mkdir -p "$DTOOLS/jscpd"
cat >"$DTOOLS/jscpd/jscpd" <<'JSTUBEOF'
#!/usr/bin/python3
import os, shutil, sys
args = sys.argv[1:]
open(os.environ["STUB_LOG"], "a").write("jscpd " + " ".join(args) + "\n")
if os.environ.get("JSTUB_EXIT"):
    sys.exit(int(os.environ["JSTUB_EXIT"]))
out = args[args.index("--output") + 1]
for name in ("json", "edn"):
    shutil.copy(os.environ["JSTUB_DIR"] + "/report." + name, out + "/jscpd-report." + name)
JSTUBEOF
chmod +x "$DTOOLS/jscpd/jscpd"
export JSTUB_DIR="$WORK/jstub"; mkdir -p "$JSTUB_DIR"
mkdir -p "$D/js/vendor" "$D/js/tests"
printf 'a\nb\nc\nd\n' >"$D/js/shop cart.coffee"; printf '<?php\na();\nb();\n' >"$D/js/cart.php"
printf 'x\n' >"$D/js/vendor/lib.js"; printf 'x\n' >"$D/js/lib.min.js"; printf 'x\ny\n' >"$D/js/tests/a.test.js"
cat >"$JSTUB_DIR/report.edn" <<'JEDNEOF'
{:candidates [
 {:score 0.9
  :language "php"
  :left {:file "lib/old.php", :start-line 1, :end-line 3}
  :right {:file "js/cart.php", :start-line 1, :end-line 3}
  :left-nodes 30
  :right-nodes 30}
 {:score 0.7
  :language "php"
  :left {:file "lib/low.php", :start-line 1, :end-line 3}
  :right {:file "js/cart.php", :start-line 1, :end-line 3}
  :left-nodes 30
  :right-nodes 30}
 {:score 1.0
  :language "php"
  :left {:file "lib/old.php", :start-line 1, :end-line 3}
  :right {:file "lib/other.php", :start-line 1, :end-line 3}
  :left-nodes 30
  :right-nodes 30}
]}
JEDNEOF
cat >"$JSTUB_DIR/report.json" <<'JJSONEOF'
{"duplicates": [
 {"kind": "exact", "format": "php", "firstFile": {"name": "lib/old.php", "start": 2, "end": 3}, "secondFile": {"name": "./js/cart.php", "start": 2, "end": 3}},
 {"kind": "exact", "format": "coffeescript", "firstFile": {"name": "./js/shop cart.coffee", "start": 1, "end": 4}, "secondFile": {"name": "ui/b.coffee", "start": 5, "end": 8}},
 {"kind": "exact", "format": "javascript", "firstFile": {"name": "js/tests/a.test.js", "start": 1, "end": 2}, "secondFile": {"name": "old/b.spec.js", "start": 1, "end": 2}},
 {"kind": "exact", "format": "javascript", "firstFile": {"name": "js/tests/a.test.js", "start": 1, "end": 2}, "secondFile": {"name": "old/b.js", "start": 1, "end": 2}},
 {"kind": "similar", "format": "javascript", "firstFile": {"name": "js/app.js", "start": 1, "end": 1}, "secondFile": {"name": "old/c.js", "start": 1, "end": 1}}
]}
JJSONEOF
printf 'console.log(2)\n' >"$D/js/app.js"
rm -f "$STUB_LOG"
UNIT=U2 expect RAN 0 -- run_dry
"$PY" - "$LAST_OUT" "$GUARD" <<'JPAIREOF' || fail "jscpd's pairs should be merged, filtered and classified: $LAST_OUT"
import importlib.util, json, sys
def span(f, s, e): return {"file": f, "start": s, "end": e}
leg = json.loads(sys.argv[1].splitlines()[1])
want = [
    {"class": "production", "a": span("js/cart.php", 1, 3), "b": span("lib/old.php", 1, 3), "score": 0.9},
    {"class": "production", "a": span("js/shop cart.coffee", 1, 4), "b": span("ui/b.coffee", 5, 8), "score": 1.0},
    {"class": "test-test", "a": span("js/tests/a.test.js", 1, 2), "b": span("old/b.spec.js", 1, 2), "score": 1.0},
]
assert leg["data"]["pairs"] == want, leg["data"]["pairs"]
assert sorted(leg["excluded"]) == ["js/lib.min.js", "js/vendor/lib.js"], leg["excluded"]
spec = importlib.util.spec_from_file_location("pg", sys.argv[2])
pg = importlib.util.module_from_spec(spec); spec.loader.exec_module(pg)
assert not pg.validate_quality({"legs": [leg]}, require_sha=False)
JPAIREOF
grep -q -- "--similarity=0.82 " "$STUB_LOG" && grep -q -- "--config " "$STUB_LOG" || fail "jscpd should get the threshold and its own config: $(cat "$STUB_LOG")"
[ "$(wc -l <"$STUB_LOG" | tr -d ' ')" = 1 ] || fail "only jscpd should run for this unit: $(cat "$STUB_LOG")"
[ -z "$(git -C "$D" status --porcelain --ignored | grep -E 'jscpd|report')" ] || fail "no report may be left in the worktree"

# both tools on one unit, and a jscpd that fails or writes nothing is an ERROR, never a clean leg
UNIT=U4 expect RAN 0 -- run_dry
"$PY" -c 'import json,sys; p=json.loads(sys.argv[1].splitlines()[1])["data"]["pairs"]; f={x["a"]["file"] for x in p}; assert {"src/new.py","js/cart.php"} <= f, f' "$LAST_OUT" || fail "pairs from both tools should be listed: $LAST_OUT"
JSTUB_EXIT=3 UNIT=U2 expect ERROR 1 -- run_dry
mv "$JSTUB_DIR/report.json" "$JSTUB_DIR/kept.json"; printf '{"nope": 1}\n' >"$JSTUB_DIR/report.json"
UNIT=U2 expect ERROR 1 -- run_dry
mv "$JSTUB_DIR/kept.json" "$JSTUB_DIR/report.json"

mv "$JSTUB_DIR/report.edn" "$JSTUB_DIR/kept.edn"
sed -i.bak 's/^for name in .*/for name in ("json",):/' "$DTOOLS/jscpd/jscpd"
UNIT=U2 expect ERROR 1 -- run_dry
mv "$DTOOLS/jscpd/jscpd.bak" "$DTOOLS/jscpd/jscpd"; mv "$JSTUB_DIR/kept.edn" "$JSTUB_DIR/report.edn"

# more pairs than the cap: the leg is partial and says how many there were
"$PY" - "$JSTUB_DIR/report.json" <<'JCAPEOF'
import json, sys
json.dump({"duplicates": [{"kind": "exact", "firstFile": {"name": "js/app.js", "start": 1, "end": 1},
                           "secondFile": {"name": "old/%d.js" % i, "start": 1, "end": 1}} for i in range(250)]}, open(sys.argv[1], "w"))
JCAPEOF
UNIT=U2 expect PARTIAL 0 -- run_dry
"$PY" -c 'import json,sys; l=json.loads(sys.argv[1].splitlines()[1]); assert len(l["data"]["pairs"])==200 and l["reason"].startswith("251 pairs found"), l["reason"]' "$LAST_OUT" || fail "the cap should be stated: $LAST_OUT"

# the RAN output is a quality-file leg: plan-guard quality accepts it and judges it
export SHIP_LOOP_RUNS_ROOT="$WORK/runs"
reset_stub
printf 'KILLED src/a.py:2 0 -> 1\nSURVIVED src/a.py:2 > -> >=\n' >"$STUB_OUT"
expect RAN 0 -- run_mutation
printf '{"legs":[%s]}\n' "$(printf '%s\n' "$LAST_OUT" | sed -n '2p')" >"$WORK/leg.json"
printf 'REQUIRE_EQUIP=0\n' >"$R/.plan-guard.conf"   # this case is about the leg format, not the equip gate (plan-guard-selftest covers that)
expect LOCKED 0 -- "$PY" "$GUARD" lock --run-id qr-run --plan "$R/plan.md" --repo "$R" --no-plan-check "selftest"
expect RIGOR_RECORDED 0 -- "$PY" "$GUARD" rigor --run-id qr-run --unit U1 --level critical --reason "selftest"
expect QUALITY_FINDINGS 0 -- "$PY" "$GUARD" quality --run-id qr-run --unit U1 --sha abc1234 --file "$WORK/leg.json"
[ "$(jget '["blocking"][0]["severity"]')" = high ] && [ "$(jget '["blocking"].__len__()')" = 1 ] || fail "the survivor should be one high: $LAST_OUT"
expect QUALITY_SKIPPED 0 -- "$PY" "$GUARD" quality --run-id qr-run --unit U1 --sha abc1234 --file "$WORK/uncovered-leg.json"
case "$LAST_OUT" in *"no coverage data"*) ;; *) fail "the skip reason should reach the controller: $LAST_OUT" ;; esac
# a file the unit claimed during the run (an authorized scope expansion) is the unit's code: the legs measure it
# with --run-id, and leave it out until it is claimed
printf 'def w():\n    return 3\n' >"$R/other/w.py"
reset_stub
expect RAN 0 -- run_mutation --run-id qr-run
case "$(jget '["files"]')" in *other/w.py*) fail "an unclaimed file outside the declared set must not be mutated: $LAST_OUT" ;; esac
expect CLAIMED 0 -- "$PY" "$GUARD" claim --run-id qr-run --unit U1 --file other/w.py
reset_stub
expect RAN 0 -- run_mutation --run-id qr-run
case "$(jget '["files"]')" in *other/w.py*) ;; *) fail "a claimed file should be mutated with the declared ones: $LAST_OUT" ;; esac
rm -f "$R/other/w.py"
expect RELEASED 0 -- "$PY" "$GUARD" release --run-id qr-run --repo "$R"
rm -f "$R/.plan-guard.conf"

# ---- acceptance mode: the project's own command, with {unit} replaced, judged by plan-guard
run_acceptance() { "$PY" "$RUNNER" acceptance --repo "$R" --unit "${UNIT:-U1}" --plan "$R/plan.md"; }
leg_get() { printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c "import json,sys;print(json.load(sys.stdin)$1)"; }
rm -f "$R/.plan-guard.conf"
expect SKIPPED 0 -- run_acceptance
[ "$(leg_get '["kind"]')" = acceptance ] && [ "$(leg_get '["status"]')" = skipped ] || fail "acceptance without a command: $LAST_OUT"
[ "$(leg_get '["reason"]')" = "ACCEPTANCE_COMMAND is not set" ] || fail "the reason names the key: $LAST_OUT"
printf 'ACCEPTANCE_COMMAND=echo "ran for {unit}"; echo "tail line" >&2\n' >"$R/.plan-guard.conf"
expect RAN 0 -- run_acceptance
[ "$(leg_get '["status"]')" = pass ] && [ "$(leg_get '["data"]["exit_code"]')" = 0 ] || fail "acceptance pass: $LAST_OUT"
case "$(leg_get '["data"]["output_tail"]')" in *"ran for U1"*"tail line"*) ;; *) fail "stdout and stderr are kept, {unit} replaced: $LAST_OUT" ;; esac
[ "$(leg_get '["data"]["command"]')" = 'echo "ran for U1"; echo "tail line" >&2' ] || fail "the command as run: $LAST_OUT"
UNIT=U7 expect RAN 0 -- run_acceptance
case "$(leg_get '["data"]["output_tail"]')" in *"ran for U7"*) ;; *) fail "the unit id is the one asked for: $LAST_OUT" ;; esac
printf 'ACCEPTANCE_COMMAND=i=0; while [ $i -lt 120 ]; do echo "line $i"; i=$((i+1)); done; echo "budget broken" >&2; exit 3\n' >"$R/.plan-guard.conf"
expect RAN 0 -- run_acceptance
[ "$(leg_get '["status"]')" = fail ] && [ "$(leg_get '["data"]["exit_code"]')" = 3 ] || fail "acceptance fail: $LAST_OUT"
[ "$(leg_get '["data"]["output_tail"].count(chr(10))')" = 79 ] || fail "the tail is the last 80 lines: $LAST_OUT"
case "$(leg_get '["data"]["output_tail"]')" in *"budget broken") ;; *) fail "the tail ends with the last line: $LAST_OUT" ;; esac
printf 'ACCEPTANCE_COMMAND=sleep 30\nACCEPTANCE_TIMEOUT_SECONDS=1\n' >"$R/.plan-guard.conf"
expect RAN 0 -- run_acceptance
[ "$(leg_get '["status"]')" = fail ] && [ "$(leg_get '["reason"]')" = "timed out after 1 s" ] || fail "acceptance timeout: $LAST_OUT"
printf 'ACCEPTANCE_COMMAND=true\nACCEPTANCE_TIMEOUT_SECONDS=soon\n' >"$R/.plan-guard.conf"
expect ERROR 1 -- run_acceptance
rm -f "$R/.plan-guard.conf"

# ---- crap mode: a stub crapper writes recorded .metrics/crap.edn rows, which carry no path
CTOOLS="$WORK/ctools"
mkdir -p "$CTOOLS/venv/bin"
fake_python "$CTOOLS"
cat >"$CTOOLS/venv/bin/crapper" <<'CSTUBEOF'
#!/usr/bin/python3
import os, sys
with open(os.environ["STUB_LOG"], "a") as log:
    log.write(" ".join(sys.argv[1:]) + "\n")
open(os.environ["STUB_LOG"] + ".env", "w").write(os.environ.get("PYTHONDONTWRITEBYTECODE", "unset"))
if os.environ.get("STUB_PYC"):
    import py_compile
    for arg in sys.argv[3:]:
        py_compile.compile(arg, doraise=True)
if os.environ.get("STUB_WRITE"):
    with open(os.environ["STUB_WRITE"], "a") as handle:
        handle.write("\n# written by a test\n")
os.makedirs(".metrics", exist_ok=True)
if os.environ.get("STUB_CRAP_EXIT", "0") == "0":
    open(".metrics/crap.edn", "w").write(open(os.environ["STUB_CRAP"]).read())
sys.stdout.write("CRAP report\n")
sys.exit(int(os.environ.get("STUB_CRAP_EXIT", "0")))
CSTUBEOF
chmod +x "$CTOOLS/venv/bin/crapper"
C="$WORK/craprepo"
mkdir -p "$C/src/x" "$C/src/y" "$C/.venv/bin"
git -C "$C" init -q
git -C "$C" config user.email selftest@example.com
git -C "$C" config user.name selftest
git -C "$C" config commit.gpgsign false
printf '.venv/\n.metrics/\n' >"$C/.gitignore"
printf '#!/bin/sh\nexit 0\n' >"$C/.venv/bin/python"; chmod +x "$C/.venv/bin/python"
printf 'def keep():\n    return 1\n\n\ndef edit():\n    return 2\n' >"$C/src/old.py"
cat >"$C/plan.md" <<'CPLANEOF'
## Implementation Units

### U1. Crap
**Goal** - g
**Dependencies** - none
**Files** - `src/`
**Approach** - x

### U2. Script
**Goal** - g
**Dependencies** - none
**Files** - `js/`
**Approach** - x
CPLANEOF
git -C "$C" add -A && git -C "$C" commit -qm seed
sed -i.bak 's/return 2/return 3/' "$C/src/old.py" && rm "$C/src/old.py.bak"
printf 'def run():\n    return 1\n' >"$C/src/x/dup.py"
printf 'def run():\n    return 2\n' >"$C/src/y/dup.py"
printf 'def twin():\n    return 1\n\n\ndef twin():\n    return 2\n' >"$C/src/dd.py"
{
  printf 'def big(a):\n'
  for i in 1 2 3 4 5 6 7 8; do printf '    if a == %s: return %s\n' "$i" "$i"; done
  printf '\n\ndef small(a):\n'
  for i in 1 2 3 4 5; do printf '    if a == %s: return %s\n' "$i" "$i"; done
  printf '\n\ndef unknown(a):\n    return a\n\n\ndef na(a):\n    return a\n'
} >"$C/src/big.py"
printf 'def t():\n    pass\n' >"$C/src/test_big.py"
cat >"$WORK/crap.edn" <<'CEDNEOF'
{:entries [
  {:name "big", :namespace "src.big", :complexity 9, :coverage 20.0, :crap 45.0}
  {:name "small", :namespace "src.big", :complexity 6, :coverage 30.0, :crap 42.5}
  {:name "na", :namespace "src.big", :complexity 1, :coverage nil, :crap nil}
  {:name "keep", :namespace "src.old", :complexity 1, :coverage 100.0, :crap 99.0}
  {:name "edit", :namespace "src.old", :complexity 1, :coverage 100.0, :crap 2.0}
  {:name "run", :namespace "src.x.dup", :complexity 1, :coverage 100.0, :crap 1.0}
  {:name "run", :namespace "src.y.dup", :complexity 1, :coverage 0.0, :crap 20.0}
  {:name "twin", :namespace "src.dd", :complexity 1, :coverage 100.0, :crap 4.0}
  {:name "twin", :namespace "src.dd", :complexity 1, :coverage 0.0, :crap 9.0}
]}
CEDNEOF
export STUB_CRAP="$WORK/crap.edn"
run_crap() { "$PY" "$RUNNER" crap --repo "$C" --unit "${UNIT:-U1}" --plan "$C/plan.md" --tools-dir "$CTOOLS" "$@"; }
reset_stub
expect RAN 0 -- run_crap --coverage-command "cov {files}"
grep -qE -- "^--root $C --coverage-command cov src/[a-z_/]+\.py" "$STUB_LOG" || fail "crapper should get the coverage command with {files} replaced: $(cat "$STUB_LOG")"
! grep -q '{files}' "$STUB_LOG" || fail "no placeholder should reach crapper: $(cat "$STUB_LOG")"
reset_stub
expect RAN 0 -- run_crap
"$PY" - "$LAST_OUT" <<'CRAPEOF' || fail "changed functions only, joined to their own files, with N/A as null: $LAST_OUT"
import json, sys
leg = json.loads(sys.argv[1].splitlines()[1])
assert leg["kind"] == "crap" and leg["status"] == "ran", leg
want = [
    ("src/big.py", "big", 9, 45.0), ("src/big.py", "na", 1, None), ("src/big.py", "small", 6, 42.5),
    ("src/big.py", "unknown", 1, None), ("src/dd.py", "twin@1", 1, 9.0), ("src/dd.py", "twin@5", 1, 9.0),
    ("src/old.py", "edit", 1, 2.0), ("src/x/dup.py", "run", 1, 1.0), ("src/y/dup.py", "run", 1, 20.0),
]
got = [(f["file"], f["name"], f["complexity"], f["score"]) for f in leg["data"]["functions"]]
assert got == want, got
assert leg["diagnostics"] == {"ambiguous": ["src/dd.py:twin"]}, leg
assert "src/test_big.py" not in leg["files"], leg
CRAPEOF
grep -q -- "^--root $C src/big.py src/dd.py src/old.py src/x/dup.py src/y/dup.py\$" "$STUB_LOG" || fail "crapper should get explicit source paths only: $(cat "$STUB_LOG")"
[ ! -e "$C/.metrics" ] || fail "the runner removes the .metrics it caused"
"$PY" - "$LAST_OUT" "$GUARD" <<'VALEOF' || fail "the crap leg should be a valid quality-file leg"
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("pg", sys.argv[2])
pg = importlib.util.module_from_spec(spec); spec.loader.exec_module(pg)
errors = pg.validate_quality({"legs": [json.loads(sys.argv[1].splitlines()[1])]}, require_sha=False)
assert not errors, errors
VALEOF
# missing coverage tooling is a skip, and crapper never runs
printf '#!/bin/sh\nexit 1\n' >"$C/.venv/bin/python"
rm -f "$STUB_LOG"
expect SKIPPED 0 -- run_crap
case "$(jget '["reason"]')" in "coverage tooling missing"*) ;; *) fail "missing coverage should skip: $LAST_OUT" ;; esac
[ ! -e "$STUB_LOG" ] || fail "crapper must not run without coverage tooling"
printf '#!/bin/sh\nexit 0\n' >"$C/.venv/bin/python"
# a crapper failure is an error, not a clear leg; and tool state is cleaned either way
STUB_CRAP_EXIT=1 expect ERROR 1 -- run_crap
[ ! -e "$C/.metrics" ] || fail ".metrics should be removed after a failed run"
mkdir -p "$C/js"; printf 'true\n' >"$C/js/run.sh"
rm -f "$STUB_LOG"
UNIT=U2 expect SKIPPED 0 -- run_crap
[ "$(jget '["reason"]')" = "unsupported language: .sh" ] && [ ! -e "$STUB_LOG" ] || fail "shell is unsupported: $LAST_OUT"
rm -rf "$C/js"

# ---- crap mode, shared helpers: deletion-only hunks, test caches, copy-and-restore
C2="$WORK/craprepo2"
mkdir -p "$C2/src" "$C2/.venv/bin"
git -C "$C2" init -q
git -C "$C2" config user.email selftest@example.com
git -C "$C2" config user.name selftest
git -C "$C2" config commit.gpgsign false
printf '.venv/\n' >"$C2/.gitignore"
printf '#!/bin/sh\nexit 0\n' >"$C2/.venv/bin/python"; chmod +x "$C2/.venv/bin/python"
printf 'def branchy(a):\n    if a == 1:\n        return 1\n    if a == 2:\n        return 2\n    return 0\n\n\ndef tidy(n):\n    return n + 1\n' >"$C2/src/core.py"
printf 'def a():\n    return 1\n# note\ndef b():\n    return 2\n\n\ndef far():\n    return 3\n' >"$C2/src/gap.py"
printf 'seed\n' >"$C2/seed.txt"
cat >"$C2/plan.md" <<'CPLANEOF'
## Implementation Units

### U1. Crap
**Goal** - g
**Dependencies** - none
**Files** - `src/`
**Approach** - x
CPLANEOF
git -C "$C2" add -A && git -C "$C2" commit -qm seed
cat >"$WORK/crap2.edn" <<'CEDNEOF'
{:entries [
  {:name "branchy", :namespace "src.core", :complexity 2, :coverage 0.0, :crap 45.0}
  {:name "tidy", :namespace "src.core", :complexity 1, :coverage 100.0, :crap 1.0}
  {:name "a", :namespace "src.gap", :complexity 1, :coverage 100.0, :crap 1.0}
  {:name "b", :namespace "src.gap", :complexity 1, :coverage 100.0, :crap 1.0}
  {:name "far", :namespace "src.gap", :complexity 1, :coverage 100.0, :crap 1.0}
]}
CEDNEOF
export STUB_CRAP="$WORK/crap2.edn"
run_crap2() { "$PY" "$RUNNER" crap --repo "$C2" --unit U1 --plan "$C2/plan.md" --tools-dir "$CTOOLS" "$@"; }
crap_names() { jget '["data"]["functions"]' | "$PY" -c "import sys,ast;print(sorted(f['name'] for f in ast.literal_eval(sys.stdin.read())))"; }

# a change that only deletes lines still marks the function it was deleted from
reset_stub
sed -i.bak '4,5d' "$C2/src/core.py" && rm "$C2/src/core.py.bak"
expect RAN 0 -- run_crap2
[ "$(crap_names)" = "['branchy']" ] || fail "deleting a branch should score the function it came from, and only it: $LAST_OUT"
"$PY" - "$LAST_OUT" "$GUARD" <<'DELEOF' || fail "the deletion-only function should be a high over the threshold under critical rigor and low under normal"
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("pg", sys.argv[2])
pg = importlib.util.module_from_spec(spec); spec.loader.exec_module(pg)
status, reason, findings, summary = pg._judge_crap(json.loads(sys.argv[1].splitlines()[1]), 30, 6, "critical")
assert [f["severity"] for f in findings] == ["high"] and summary["breaches"] == 1, (findings, summary)
_, _, soft, _ = pg._judge_crap(json.loads(sys.argv[1].splitlines()[1]), 30, 6, "normal")
assert [f["severity"] for f in soft] == ["low"], soft
DELEOF
git -C "$C2" checkout -q -- src/core.py
# a deletion between two functions marks the functions on either side, and no others
sed -i.bak '3d' "$C2/src/gap.py" && rm "$C2/src/gap.py.bak"
expect RAN 0 -- run_crap2
[ "$(crap_names)" = "['a', 'b']" ] || fail "a deletion between two functions should mark both neighbours only: $LAST_OUT"
git -C "$C2" checkout -q -- src/gap.py

# test caches: bytecode is not written, one written anyway is removed, and a pre-existing cache stays
printf 'def tidy(n):\n    return n + 2\n' >"$C2/src/new.py"
reset_stub
STUB_PYC=1 expect RAN 0 -- run_crap2
[ "$(cat "$STUB_LOG.env")" = 1 ] || fail "tools should run with PYTHONDONTWRITEBYTECODE=1"
[ -z "$(find "$C2" -name __pycache__ -not -path '*/.git/*')" ] || fail "a bytecode cache the run created should be removed: $(find "$C2" -name __pycache__)"
"$PY" - "$C2" "$GUARD" <<'DIRTEOF' || fail "plan-guard should see only the unit's own untracked file as dirt"
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("pg", sys.argv[2])
pg = importlib.util.module_from_spec(spec); spec.loader.exec_module(pg)
dirt = pg.worktree_dirt(Path(sys.argv[1]))
assert dirt == ["?? src/new.py"], dirt
DIRTEOF
mkdir -p "$C2/src/__pycache__"; printf 'old\n' >"$C2/src/__pycache__/keep.pyc"
STUB_PYC=1 expect RAN 0 -- run_crap2
[ "$(cat "$C2/src/__pycache__/keep.pyc")" = old ] && [ "$(ls "$C2/src/__pycache__" | wc -l | tr -d ' ')" = 1 ] || fail "a pre-existing cache keeps its files and loses only what the run added: $(ls "$C2/src/__pycache__")"
rm -rf "$C2/src/__pycache__" "$C2/src/new.py"

# the tool may not leave source changed: a write to a copied file is restored and reported, a write elsewhere is an error
printf '\n# uncommitted candidate work\n' >>"$C2/src/core.py"
cp "$C2/src/core.py" "$WORK/core.before"
STUB_WRITE="$C2/src/core.py" expect RAN 0 -- run_crap2
cmp "$C2/src/core.py" "$WORK/core.before" || fail "a source file the tool wrote should be restored byte-identical"
[ "$(jget '["restored"]')" = "['src/core.py']" ] || fail "the leg should report what it restored: $LAST_OUT"
STUB_WRITE="$C2/seed.txt" expect ERROR 1 -- run_crap2
case "$LAST_OUT" in *"tool-modified-source: seed.txt"*) ;; *) fail "a tracked file outside the copied set is still tool-modified-source: $LAST_OUT" ;; esac
git -C "$C2" checkout -q -- seed.txt
# a call that died mid-run left its copies behind: the next call never writes them back (the file may hold a later
# edit); it stops naming the file, keeps the copies, and leaves the file as it is
"$PY" - "$C2" <<'STATEEOF'
import json, os, subprocess, sys
repo = sys.argv[1]
gitdir = subprocess.check_output(["git", "-C", repo, "rev-parse", "--absolute-git-dir"], universal_newlines=True).strip()
state = os.path.join(gitdir, "quality-run", "U1")
os.makedirs(os.path.join(state, "copies", "src"))
open(os.path.join(state, "copies", "src", "core.py"), "w").write("def survivor():\n    return 0\n")
open(os.path.join(state, "index.json"), "w").write(json.dumps(["src/core.py"]))
STATEEOF
BEFORE_CORE="$(cat "$C2/src/core.py")"
expect ERROR 1 -- run_crap2
case "$LAST_OUT" in *"an earlier run was interrupted"*"src/core.py"*) ;; *) fail "an interrupted call's state should stop the next call, naming the file: $LAST_OUT" ;; esac
[ "$(cat "$C2/src/core.py")" = "$BEFORE_CORE" ] || fail "an interrupted call's copies must never overwrite the file: $LAST_OUT"
GITDIR_C2="$(git -C "$C2" rev-parse --absolute-git-dir)"
ls -d "$GITDIR_C2"/quality-run/U1.kept-* >/dev/null 2>&1 || fail "an interrupted call's copies should be kept aside"
rm -rf "$GITDIR_C2"/quality-run/U1.kept-*
expect RAN 0 -- run_crap2

# ---- a mutation adapter (a test-only fake) takes files mutator has no language for
ADAPTERS="$WORK/adapters"; mkdir -p "$ADAPTERS"
cat >"$ADAPTERS/fakelang.py" <<'ADEOF'
import json, os
NAME = "fakelang"
def language_of(path):
    return "fake" if path.endswith((".fk", ".fkt")) else None
def is_test(path):
    return path.endswith(".fkt")
def problem(tools, repo):
    return os.environ.get("FAKE_ADAPTER_PROBLEM") or None
def command(repo, files, changed_lines, workers, budget_seconds, out_dir, test_command):
    if test_command:
        open(os.environ["FAKE_ADAPTER_LOG"] + ".cmd", "w").write(test_command + "\n")
    script = ('printf "%s %s %s %s\\n" "$SHIP_INNER_WORKERS" "$SHIP_CPU_WIDTH" "$3" "$4" >>"$FAKE_ADAPTER_LOG"; '
              'printf "mutated\\n" >>"$1"; cp "$FAKE_ADAPTER_REPORT" "$2/report.json"; exit ${FAKE_ADAPTER_EXIT:-0}')
    return ["bash", "-c", script, "x", files[0], str(out_dir), str(workers), json.dumps(changed_lines, sort_keys=True)]
def read_report(out_dir, repo):
    return json.load(open(os.path.join(str(out_dir), "report.json")))
ADEOF
export QUALITY_RUN_MUTATION_ADAPTERS="$ADAPTERS" FAKE_ADAPTER_LOG="$WORK/adapter.log" FAKE_ADAPTER_REPORT="$WORK/adapter-report.json"
mkdir -p "$R/fk"; printf 'one\ntwo\nthree\n' >"$R/fk/x.fk"; printf 'test\n' >"$R/fk/x.fkt"
printf '{"killed": 2, "survived": [{"file": "fk/x.fk", "line": 3, "description": "a -> b"}], "uncovered": []}' >"$FAKE_ADAPTER_REPORT"
cp "$R/fk/x.fk" "$WORK/x.fk.before"
STATUS_BEFORE="$(git -C "$R" status --porcelain)"
reset_stub; rm -f "$FAKE_ADAPTER_LOG"
UNIT=U6 expect RAN 0 -- run_mutation --width 4
[ "$(jget '["data"]["killed"]')" = 2 ] && [ "$(jget '["data"]["survived"]')" = "[{'description': 'a -> b', 'file': 'fk/x.fk', 'line': 3}]" ] || fail "the adapter's kills and survivors should come through: $LAST_OUT"
[ "$(jget '["files"]')" = "['fk/x.fk']" ] && [ "$(jget '["adapter_files"]')" = "['fk/x.fk']" ] || fail "the adapter file should be the leg's file set, the test file left out: $LAST_OUT"
[ "$(cat "$FAKE_ADAPTER_LOG")" = '1 4 4 {"fk/x.fk": [1, 2, 3, 4]}' ] || fail "the adapter should get SHIP_INNER_WORKERS=1, its width and its changed lines: $(cat "$FAKE_ADAPTER_LOG")"
[ ! -e "$STUB_LOG" ] || fail "mutator must not run for a file only an adapter claims"
cmp "$R/fk/x.fk" "$WORK/x.fk.before" || fail "the tree must be unchanged after an adapter run: $(cat "$R/fk/x.fk")"
[ "$(git -C "$R" status --porcelain)" = "$STATUS_BEFORE" ] || fail "git status changed after the adapter run"
[ "$(jget '["restored"]')" = "['fk/x.fk']" ] || fail "the file the adapter wrote should be reported as restored: $LAST_OUT"
# the project's settings in .plan-guard.conf stand in for the options; the option wins over them.
# The coverage command runs ONCE for all the files, mutator is then called per file with --reuse-coverage.
reset_stub; rm -f "$WORK/cov.log"
printf 'MUTATION_TEST_COMMAND=conf related {file}\nCOVERAGE_COMMAND=echo cov {files} >>%s/cov.log\n' "$WORK" >"$R/.plan-guard.conf"
expect RAN 0 -- run_mutation
grep -qE -- "--test-command conf related src/a.py --reuse-coverage --lines 2 src/a.py$" "$STUB_LOG" || fail "the conf test command should be bound per file and coverage reused: $(cat "$STUB_LOG")"
grep -qE -- "--test-command conf related src/sub/c.py --reuse-coverage --lines 1,2,3 src/sub/c.py$" "$STUB_LOG" || fail "every file reuses the coverage: $(cat "$STUB_LOG")"
[ "$(wc -l <"$WORK/cov.log")" = 1 ] && grep -qE '^cov src/a.py src/sub/c.py$' "$WORK/cov.log" || fail "the coverage command should run once for all the files: $(cat "$WORK/cov.log")"
! grep -q -- '--coverage-command' "$STUB_LOG" || fail "mutator must not get --coverage-command: $(cat "$STUB_LOG")"
reset_stub; rm -f "$WORK/cov.log"
expect RAN 0 -- run_mutation --test-command "given {file}" --coverage-command "echo given {files} >>$WORK/cov.log"
grep -qE -- "--test-command given src/a.py --reuse-coverage --lines 2 src/a.py$" "$STUB_LOG" || fail "the options should win over the conf: $(cat "$STUB_LOG")"
grep -qE '^given src/a.py src/sub/c.py$' "$WORK/cov.log" || fail "the option's coverage command should run: $(cat "$WORK/cov.log")"
reset_stub
expect ERROR 1 -- run_mutation --coverage-command "exit 1"
grep -q "the coverage command exited 1" <<<"$LAST_OUT" || fail "a failing coverage command should fail the leg: $LAST_OUT"
[ ! -e "$STUB_LOG" ] || fail "mutator must not run after a failed coverage run"
rm -f "$R/.plan-guard.conf"

# an adapter gets {file} replaced by all its files
reset_stub; rm -f "$FAKE_ADAPTER_LOG" "$FAKE_ADAPTER_LOG.cmd"
UNIT=U6 expect RAN 0 -- run_mutation --width 4 --test-command "runner related {file}"
[ "$(cat "$FAKE_ADAPTER_LOG.cmd")" = "runner related fk/x.fk" ] || fail "the adapter's test command should have {file} replaced: $(cat "$FAKE_ADAPTER_LOG.cmd")"
# an adapter that cannot run says why
FAKE_ADAPTER_PROBLEM="fakelang-tool is not installed" UNIT=U6 expect SKIPPED 0 -- run_mutation
case "$(jget '["reason"]')" in *"mutation adapter cannot run: fakelang: fakelang-tool is not installed"*) ;; *) fail "the adapter's problem should be the reason: $LAST_OUT" ;; esac
# an adapter that fails without a single site is an error naming the adapter
printf '{"killed": 0, "survived": [], "uncovered": []}' >"$FAKE_ADAPTER_REPORT"
FAKE_ADAPTER_EXIT=2 UNIT=U6 expect ERROR 1 -- run_mutation
case "$LAST_OUT" in *"fakelang exited 2"*) ;; *) fail "a failed adapter should be named: $LAST_OUT" ;; esac
cmp "$R/fk/x.fk" "$WORK/x.fk.before" || fail "the tree must be restored after a failed adapter run"
# MUTATION_ADAPTERS_FIRST: a named adapter takes the files of a language mutator reads, before mutator does
cat >"$ADAPTERS/fakepy.py" <<'ADEOF'
import json, os
NAME = "fakepy"
def language_of(path):
    return "py" if path.endswith(".py") else None
def is_test(path):
    b = os.path.basename(path)
    return b.startswith("test_") or b.endswith("_test.py")
def problem(tools, repo):
    return None
def command(repo, files, changed_lines, workers, budget_seconds, out_dir, test_command):
    script = ('printf "%s\\n" "$*" >>"$FAKE_ADAPTER_LOG"; printf "mutated\\n" >>"$1"; cp "$FAKE_ADAPTER_REPORT" "$2/report.json"')
    return ["bash", "-c", script, "x"] + [files[0], str(out_dir)] + list(files)
def read_report(out_dir, repo):
    return json.load(open(os.path.join(str(out_dir), "report.json")))
ADEOF
printf '{"killed": 5, "survived": [], "uncovered": []}' >"$FAKE_ADAPTER_REPORT"
reset_stub; rm -f "$FAKE_ADAPTER_LOG"
expect RAN 0 -- run_mutation
[ -s "$STUB_LOG" ] && [ ! -e "$FAKE_ADAPTER_LOG" ] || fail "without MUTATION_ADAPTERS_FIRST a file mutator reads goes to mutator: $(cat "$FAKE_ADAPTER_LOG" 2>/dev/null)"
reset_stub; rm -f "$FAKE_ADAPTER_LOG"
MUTATION_ADAPTERS_FIRST=fakepy expect RAN 0 -- run_mutation
[ ! -e "$STUB_LOG" ] || fail "mutator must not run for a file a first adapter claims: $(cat "$STUB_LOG")"
[ "$(jget '["data"]["killed"]')" = 5 ] && [ "$(jget '["adapter_files"]')" = "['src/a.py', 'src/sub/c.py']" ] || fail "the first adapter should get the files, the test files left out: $LAST_OUT"
grep -q "src/a.py src/sub/c.py" "$FAKE_ADAPTER_LOG" || fail "the first adapter should be given both files: $(cat "$FAKE_ADAPTER_LOG")"
# the setting also stands in .plan-guard.conf; a name no adapter has changes nothing
reset_stub; rm -f "$FAKE_ADAPTER_LOG"
printf 'MUTATION_ADAPTERS_FIRST=fakepy\n' >"$R/.plan-guard.conf"
expect RAN 0 -- run_mutation
[ ! -e "$STUB_LOG" ] && [ -s "$FAKE_ADAPTER_LOG" ] || fail "the conf key should name the first adapter too"
reset_stub; rm -f "$FAKE_ADAPTER_LOG"
printf 'MUTATION_ADAPTERS_FIRST=nobody\n' >"$R/.plan-guard.conf"
expect RAN 0 -- run_mutation
[ -s "$STUB_LOG" ] && [ ! -e "$FAKE_ADAPTER_LOG" ] || fail "a name no adapter has must leave the files to mutator"
rm -f "$R/.plan-guard.conf" "$ADAPTERS/fakepy.py"
rm -rf "$R/fk"; unset QUALITY_RUN_MUTATION_ADAPTERS

# ---- result cache: with --run-id each file's complete result is kept in the run's state folder,
# and a rerun measures only the files whose key changed (file, related tests, settings, tool version)
export SHIP_LOOP_RUNS_ROOT="$WORK/runs"
mkdir -p "$WORK/runs/cache-run"
cache_is() { [ "$(jget "[\"cache\"]$1")" = "$2" ] || fail "cache$1 should be $2: $LAST_OUT"; }
mutator_files() { grep -o -- '--lines [0-9,]* [^ ]*$' "$STUB_LOG" 2>/dev/null | awk '{print $3}' | sort | tr '\n' ' '; }
printf '#!/bin/sh\ncase "$1" in src/a.py) echo tests/test_a.py ;; src/sub/c.py) echo tests/test_c.py ;; esac\n' >"$WORK/rel.sh"
printf 'def tc():\n    pass\n' >"$R/tests/test_c.py"
cache_run() { run_mutation --run-id cache-run --related-tests-command "sh $WORK/rel.sh {file}" "$@"; }
printf 'KILLED    src/a.py:2 0 -> 1\nSURVIVED  src/a.py:2 1 -> 2\nKILLED    src/sub/c.py:2 3 -> 4\n' >"$STUB_OUT"
reset_stub
expect RAN 0 -- cache_run
[ "$(mutator_files)" = "src/a.py src/sub/c.py " ] || fail "a first run measures every file: $(cat "$STUB_LOG")"
cache_is '["measured"]' 2; cache_is '["reused"]' 0; cache_is '["files"]["src/a.py"]["cached"]' False
[ "$(jget '["data"]["killed"]')" = 2 ] || fail "two kills: $LAST_OUT"
FIRST_KEY_A="$(jget '["cache"]["files"]["src/a.py"]["key"]')"; FIRST_KEY_C="$(jget '["cache"]["files"]["src/sub/c.py"]["key"]')"
[ "${#FIRST_KEY_A}" = 64 ] || fail "a key is a sha256: $LAST_OUT"
totals() { jget '["data"]' | "$PY" -c "import ast,sys;d=ast.literal_eval(sys.stdin.read());d.pop('timing',None);print(d)"; }  # the box's own timing is not a total
FIRST_DATA="$(totals)"
case "$(jget '["cache"]["dir"]')" in "$WORK/runs/cache-run/quality-cache/mutation") ;; *) fail "the cache lives in the run's state folder: $LAST_OUT" ;; esac
# an identical rerun measures nothing, reports both files as reused, and keeps the totals
reset_stub
expect RAN 0 -- cache_run
[ ! -e "$STUB_LOG" ] || fail "an identical rerun must not start mutator: $(cat "$STUB_LOG")"
cache_is '["reused"]' 2; cache_is '["measured"]' 0; cache_is '["files"]["src/a.py"]["cached"]' True
[ "$(jget '["cache"]["files"]["src/a.py"]["key"]')" = "$FIRST_KEY_A" ] || fail "an unchanged file keeps its key"
[ "$(totals)" = "$FIRST_DATA" ] || fail "reused results give the same totals: $LAST_OUT"
# a test command that runs a repository script: changing that script (or a script beside it, which it may call)
# invalidates every result it measured, so a fixed test runner never leaves the broken runner's survivors cached
mkdir -p "$R/tools"; printf '#!/bin/sh\nexit 0\n' >"$R/tools/run-tests"; printf 'one\n' >"$R/tools/helper"
reset_stub
expect RAN 0 -- cache_run --test-command "tools/run-tests {file}"
reset_stub
expect RAN 0 -- cache_run --test-command "tools/run-tests {file}"
cache_is '["reused"]' 2
printf 'two\n' >"$R/tools/helper"
reset_stub
expect RAN 0 -- cache_run --test-command "tools/run-tests {file}"
cache_is '["reused"]' 0
rm -rf "$R/tools"
# a changed related test invalidates only the file it is related to; the other is reused and said so
cp "$R/tests/test_c.py" "$WORK/test_c.before"
printf 'def tc2():\n    pass\n' >>"$R/tests/test_c.py"
reset_stub
expect RAN 0 -- cache_run
[ "$(mutator_files)" = "src/sub/c.py " ] || fail "only the file whose related test changed is measured: $(cat "$STUB_LOG" 2>/dev/null)"
cache_is '["files"]["src/a.py"]["cached"]' True; cache_is '["files"]["src/sub/c.py"]["cached"]' False
cache_is '["reused"]' 1; cache_is '["measured"]' 1
[ "$(jget '["cache"]["files"]["src/sub/c.py"]["key"]')" != "$FIRST_KEY_C" ] || fail "a changed related test changes the key"
[ "$(jget '["data"]["killed"]')" = 2 ] && [ "$(jget '["data"]["survived"]')" = "[{'description': '1 -> 2', 'file': 'src/a.py', 'line': 2}]" ] || fail "the totals combine reused and measured files: $LAST_OUT"
cp "$WORK/test_c.before" "$R/tests/test_c.py"
# a test added to a file's related set changes its key as well
printf '#!/bin/sh\ncase "$1" in src/a.py) echo tests/test_a.py ;; src/sub/c.py) echo tests/test_c.py; echo tests/test_a.py ;; esac\n' >"$WORK/rel.sh"
reset_stub
expect RAN 0 -- cache_run
[ "$(mutator_files)" = "src/sub/c.py " ] || fail "a new test in a file's related set invalidates it: $(cat "$STUB_LOG" 2>/dev/null)"
# a changed setting invalidates every file
reset_stub
expect RAN 0 -- cache_run --test-command "other {file}"
[ "$(mutator_files)" = "src/a.py src/sub/c.py " ] || fail "a new test command invalidates every file: $(cat "$STUB_LOG" 2>/dev/null)"
# a changed tool pin invalidates every file
printf 'mutator=aaaa:1111\n' >"$TOOLS/installed.pins"
reset_stub
expect RAN 0 -- cache_run
[ "$(mutator_files)" = "src/a.py src/sub/c.py " ] || fail "a new mutator pin invalidates every file: $(cat "$STUB_LOG" 2>/dev/null)"
reset_stub
expect RAN 0 -- cache_run
[ ! -e "$STUB_LOG" ] || fail "the same pin again reuses: $(cat "$STUB_LOG")"
printf 'mutator=bbbb:2222\n' >"$TOOLS/installed.pins"
reset_stub
expect RAN 0 -- cache_run
[ "$(mutator_files)" = "src/a.py src/sub/c.py " ] || fail "a moved mutator pin invalidates every file: $(cat "$STUB_LOG" 2>/dev/null)"
rm -f "$TOOLS/installed.pins"
# a budget-exhausted file is never stored as complete; the file finished before it is
reset_stub
export STUB_HOOK='case "$*" in *src/sub/c.py) sleep 8 ;; esac'
expect PARTIAL 0 -- cache_run --test-command "partial {file}" --budget-seconds 4
reset_stub
expect RAN 0 -- cache_run --test-command "partial {file}"
[ "$(mutator_files)" = "src/sub/c.py " ] || fail "the file cut by the budget is measured again, the finished one reused: $(cat "$STUB_LOG" 2>/dev/null)"
cache_is '["files"]["src/a.py"]["cached"]' True; cache_is '["files"]["src/sub/c.py"]["cached"]' False
# --no-cache measures every file
reset_stub
expect RAN 0 -- cache_run --no-cache
[ "$(mutator_files)" = "src/a.py src/sub/c.py " ] || fail "--no-cache measures every file: $(cat "$STUB_LOG" 2>/dev/null)"
cache_is '["lookup"]' False; cache_is '["reused"]' 0
# without --run-id there is no cache; an unknown run is an error
reset_stub
expect RAN 0 -- run_mutation
cache_is '["used"]' False
expect ERROR 1 -- run_mutation --run-id no-such-run
case "$LAST_OUT" in *"no run state folder"*) ;; *) fail "an unknown run id should be named: $LAST_OUT" ;; esac
# without a list command the key takes every test file of the language, and says so
reset_stub
expect RAN 0 -- run_mutation --run-id cache-run
case "$(jget '["cache"]["notes"]')" in *"src/a.py: the key takes every python test file"*) ;; *) fail "the fallback should be said: $LAST_OUT" ;; esac
reset_stub
printf 'def tz():\n    pass\n' >"$R/tests/test_z.py"
expect RAN 0 -- run_mutation --run-id cache-run
[ "$(mutator_files)" = "src/a.py src/sub/c.py " ] || fail "a new test file of the language invalidates every file: $(cat "$STUB_LOG" 2>/dev/null)"
rm -f "$R/tests/test_z.py" "$R/tests/test_c.py"

# an adapter's result is reused too; without its own list, a changed test of its language invalidates it
export QUALITY_RUN_MUTATION_ADAPTERS="$ADAPTERS"
mkdir -p "$R/fk"; printf 'one\ntwo\nthree\n' >"$R/fk/x.fk"; printf 'test\n' >"$R/fk/x.fkt"
printf '{"killed": 2, "survived": [{"file": "fk/x.fk", "line": 3, "description": "a -> b"}], "uncovered": []}' >"$FAKE_ADAPTER_REPORT"
reset_stub; rm -f "$FAKE_ADAPTER_LOG"
UNIT=U6 expect RAN 0 -- run_mutation --run-id cache-run
[ -s "$FAKE_ADAPTER_LOG" ] || fail "a first run starts the adapter"
case "$(jget '["cache"]["notes"]')" in *"fakelang names no covering tests"*) ;; *) fail "the adapter fallback should be said: $LAST_OUT" ;; esac
rm -f "$FAKE_ADAPTER_LOG"
UNIT=U6 expect RAN 0 -- run_mutation --run-id cache-run
[ ! -e "$FAKE_ADAPTER_LOG" ] || fail "an identical rerun must not start the adapter"
[ "$(jget '["data"]["killed"]')" = 2 ] && [ "$(jget '["cache"]["files"]["fk/x.fk"]["cached"]')" = True ] || fail "the adapter's result is reused: $LAST_OUT"
printf 'test 2\n' >"$R/fk/x.fkt"
UNIT=U6 expect RAN 0 -- run_mutation --run-id cache-run
[ -s "$FAKE_ADAPTER_LOG" ] || fail "a changed test of the adapter's language invalidates its file"
rm -rf "$R/fk"; unset QUALITY_RUN_MUTATION_ADAPTERS

# crap: a rerun scores only the changed file; the reused files keep their scores
export STUB_CRAP="$WORK/crap.edn"
reset_stub
expect RAN 0 -- run_crap --run-id cache-run
FIRST_FUNCS="$(jget '["data"]["functions"]')"; FIRST_AMBIG="$(jget '["diagnostics"]')"
reset_stub
expect RAN 0 -- run_crap --run-id cache-run
[ ! -e "$STUB_LOG" ] || fail "an identical crap rerun must not start crapper: $(cat "$STUB_LOG")"
[ "$(jget '["data"]["functions"]')" = "$FIRST_FUNCS" ] && [ "$(jget '["diagnostics"]')" = "$FIRST_AMBIG" ] || fail "reused crap results are the same: $LAST_OUT"
cache_is '["reused"]' 5
cp "$C/src/old.py" "$WORK/old.before"
printf '\n\ndef added():\n    return 4\n' >>"$C/src/old.py"
reset_stub
expect RAN 0 -- run_crap --run-id cache-run
grep -q -- "^--root $C src/old.py\$" "$STUB_LOG" || fail "crapper scores only the changed file: $(cat "$STUB_LOG")"
cache_is '["reused"]' 4; cache_is '["files"]["src/old.py"]["cached"]' False
[ "$(jget '["diagnostics"]')" = "$FIRST_AMBIG" ] || fail "the reused files keep their diagnostics: $LAST_OUT"
cp "$WORK/old.before" "$C/src/old.py"
export STUB_CRAP="$WORK/crap2.edn"

# dry: dryer reads the whole project, so it runs again when any file of the language changes
reset_stub
expect RAN 0 -- run_dry --run-id cache-run
FIRST_PAIRS="$(jget '["data"]["pairs"]' | "$PY" -c 'import ast,sys;print(sorted(map(repr,ast.literal_eval(sys.stdin.read()))))')"
reset_stub
expect RAN 0 -- run_dry --run-id cache-run
[ ! -e "$STUB_LOG" ] || fail "an identical dry rerun must not start dryer: $(cat "$STUB_LOG")"
[ "$(jget '["data"]["pairs"]' | "$PY" -c 'import ast,sys;print(sorted(map(repr,ast.literal_eval(sys.stdin.read()))))')" = "$FIRST_PAIRS" ] || fail "reused pairs are the same: $LAST_OUT"
printf '\n# more\n' >>"$D/src/helper.py"
reset_stub
expect RAN 0 -- run_dry --run-id cache-run
[ -s "$STUB_LOG" ] || fail "a changed file of the language (even outside the unit) runs dryer again"
cache_is '["reused"]' 0
git -C "$D" checkout -q -- src/helper.py
unset SHIP_LOOP_RUNS_ROOT

# ---- related-tests defaults, WHOLE_SUITE_REASON, and the `commands` answer
# One repo with a TypeScript unit (U1, vitest at first, jest later) and a Go unit (U2). `npx` and `go` are
# stubs on PATH: the coverage command really runs (sh -c), the stub only logs what it was asked.
J="$WORK/jsrepo"
mkdir -p "$J/src" "$J/gopkg" "$J/node_modules/.bin"
git -C "$J" init -q
git -C "$J" config user.email selftest@example.com
git -C "$J" config user.name selftest
git -C "$J" config commit.gpgsign false
printf 'node_modules/\ntarget/\n.metrics/\n.plan-guard.conf\n' >"$J/.gitignore"
printf '{"scripts":{"coverage":"true","test":"vitest run"},"devDependencies":{"vitest":"5.1.2"}}\n' >"$J/package.json"
printf 'export function a(x: number) {\n  return x > 0 ? 1 : 0;\n}\n' >"$J/src/a.ts"
printf 'export function b(x: number) {\n  return x > 0 ? 1 : 0;\n}\n' >"$J/src/b.ts"
printf 'module gopkg\n\ngo 1.21\n' >"$J/gopkg/go.mod"
printf 'package gopkg\n\nfunc F(x int) int {\n\treturn x\n}\n' >"$J/gopkg/main.go"
cat >"$J/plan.md" <<'JPLAN'
## Implementation Units

### U1. Source
**Goal** - g
**Dependencies** - none
**Files** - `src/`
**Approach** - x

### U2. Go
**Goal** - g
**Dependencies** - none
**Files** - `gopkg/`
**Approach** - x
JPLAN
git -C "$J" add -A; git -C "$J" commit -qm base
printf 'export function a(x: number) {\n  return x > 1 ? 1 : 0;\n}\n' >"$J/src/a.ts"
printf 'export function b(x: number) {\n  return x > 1 ? 1 : 0;\n}\n' >"$J/src/b.ts"
printf 'export function a(x: number) {\n  return x;\n}\n' >"$J/src/a.test.ts"
printf 'package gopkg\n\nfunc F(x int) int {\n\treturn x + 1\n}\n' >"$J/gopkg/main.go"
printf '#!/bin/sh\nprintf "%%s\\n" "$*" >>"%s/npx.log"\n' "$WORK" >"$WORK/bin/npx"
printf '#!/bin/sh\nexit 0\n' >"$WORK/bin/go"
chmod +x "$WORK/bin/npx" "$WORK/bin/go"
VITEST_TEST='npx vitest related --run {file}'
VITEST_COVER='npx vitest related --run --coverage --coverage.reporter=lcov --coverage.reportsDirectory=target/coverage/typescript --coverage.reportOnFailure=true {files}'
JEST_TEST='npx jest --passWithNoTests --findRelatedTests {file}'
JEST_COVER='npx jest --passWithNoTests --coverage --coverageReporters=lcov --coverageDirectory=target/coverage/javascript --findRelatedTests {files}'
run_js() { env PATH="$WORK/bin:$PATH" "$PY" "$RUNNER" mutation --repo "$J" --unit "${UNIT:-U1}" --plan "$J/plan.md" --tools-dir "$TOOLS" "$@"; }
run_commands() { "$PY" "$RUNNER" commands --repo "$J" --plan "$J/plan.md" "$@"; }
reset_js() { reset_stub; rm -f "$WORK/npx.log" "$WORK/cov2.log" "$J/.plan-guard.conf"; printf 'KILLED src/a.ts:2 0 -> 1\nKILLED src/b.ts:2 0 -> 1\n' >"$STUB_OUT"; }
leg_is() {  # <leg field of the last mutation answer> <expected python repr>
  [ "$(jget "$1")" = "$2" ] || fail "$1 should be $2: $LAST_OUT"
}

# vitest in package.json and no setting: each file's tests are the related ones, coverage runs once, for both files
reset_js
expect RAN 0 -- run_js
grep -qE -- "^--root $J --mutate-all --max-workers [0-9]+ --test-command npx vitest related --run src/a.ts --reuse-coverage --lines 2 src/a.ts$" "$STUB_LOG" || fail "vitest default for a.ts: $(cat "$STUB_LOG")"
grep -qE -- "--test-command npx vitest related --run src/b.ts --reuse-coverage --lines 2 src/b.ts$" "$STUB_LOG" || fail "vitest default for b.ts: $(cat "$STUB_LOG")"
[ "$(cat "$WORK/npx.log")" = "vitest related --run --coverage --coverage.reporter=lcov --coverage.reportsDirectory=target/coverage/typescript --coverage.reportOnFailure=true src/a.ts src/b.ts" ] || fail "one related-only coverage run for both files: $(cat "$WORK/npx.log")"
leg_is '["test_command"]' "{'selection': 'related', 'source': 'default:vitest'}"
leg_is '["coverage_command"]' "{'selection': 'related', 'source': 'default:vitest'}"
# jest: the equivalent forms
printf '{"scripts":{"coverage":"true","test":"jest"},"devDependencies":{"jest":"29.0.0"}}\n' >"$J/package.json"
reset_js
expect RAN 0 -- run_js
grep -qE -- "--test-command npx jest --passWithNoTests --findRelatedTests src/a.ts --reuse-coverage --lines 2 src/a.ts$" "$STUB_LOG" || fail "jest default for a.ts: $(cat "$STUB_LOG")"
[ "$(cat "$WORK/npx.log")" = "jest --passWithNoTests --coverage --coverageReporters=lcov --coverageDirectory=target/coverage/javascript --findRelatedTests src/a.ts src/b.ts" ] || fail "jest coverage: $(cat "$WORK/npx.log")"
leg_is '["test_command"]' "{'selection': 'related', 'source': 'default:jest'}"
# a package.json naming neither runner: the tool's own default stays (it runs npm test), reported as the whole suite
printf '{"scripts":{"coverage":"true","test":"node --test"}}\n' >"$J/package.json"
reset_js
expect RAN 0 -- run_js
grep -qE -- "^--root $J --mutate-all --max-workers [0-9]+ --lines 2 src/a.ts$" "$STUB_LOG" || fail "no runner known: mutator keeps its own commands: $(cat "$STUB_LOG")"
[ ! -e "$WORK/npx.log" ] || fail "no coverage command without a known runner: $(cat "$WORK/npx.log")"
leg_is '["test_command"]' "{'selection': 'whole-suite', 'source': 'tool-default'}"
printf '{"scripts":{"coverage":"true","test":"vitest run"},"devDependencies":{"vitest":"5.1.2"}}\n' >"$J/package.json"
# Go keeps the tool's per-package default: no test command, no coverage command, no reused coverage
reset_js; printf 'KILLED gopkg/main.go:4 + -> -\n' >"$STUB_OUT"
UNIT=U2 expect RAN 0 -- run_js
grep -qE -- "^--root $J --mutate-all --max-workers [0-9]+ --lines 4 gopkg/main.go$" "$STUB_LOG" || fail "Go keeps the tool's defaults: $(cat "$STUB_LOG")"
[ ! -e "$WORK/npx.log" ] || fail "Go must not get a vitest coverage command: $(cat "$WORK/npx.log")"
leg_is '["test_command"]' "{'selection': 'package', 'source': 'tool-default'}"
# the conf key stands in for the default; the flag wins over the conf key
reset_js
printf 'MUTATION_TEST_COMMAND=conf run {file}\nCOVERAGE_COMMAND=echo conf {files} >>%s/cov2.log\n' "$WORK" >"$J/.plan-guard.conf"
expect RAN 0 -- run_js
grep -qE -- "--test-command conf run src/a.ts --reuse-coverage --lines 2 src/a.ts$" "$STUB_LOG" || fail "the conf test command beats the default: $(cat "$STUB_LOG")"
[ ! -e "$WORK/npx.log" ] && [ "$(cat "$WORK/cov2.log")" = "conf src/a.ts src/b.ts" ] || fail "the conf coverage command beats the default: $(cat "$WORK/cov2.log" 2>&1) $(cat "$WORK/npx.log" 2>&1)"
leg_is '["test_command"]' "{'selection': 'related', 'source': 'conf'}"
rm -f "$WORK/cov2.log"
expect RAN 0 -- run_js --test-command "given {file}" --coverage-command "echo given {files} >>$WORK/cov2.log"
grep -qE -- "--test-command given src/a.ts --reuse-coverage" "$STUB_LOG" || fail "the flag beats the conf: $(cat "$STUB_LOG")"
[ "$(cat "$WORK/cov2.log")" = "given src/a.ts src/b.ts" ] || fail "the flag's coverage command beats the conf: $(cat "$WORK/cov2.log")"
leg_is '["coverage_command"]' "{'selection': 'related', 'source': 'cli'}"
# WHOLE_SUITE_REASON: the project asks for the whole suite; the tool's own default runs and the leg says why
reset_js
printf 'WHOLE_SUITE_REASON=shared database setup, 12 tests\n' >"$J/.plan-guard.conf"
expect RAN 0 -- run_js
grep -qE -- "^--root $J --mutate-all --max-workers [0-9]+ --lines 2 src/a.ts$" "$STUB_LOG" || fail "the whole suite means the tool's default: $(cat "$STUB_LOG")"
[ ! -e "$WORK/npx.log" ] || fail "no related-tests coverage command with WHOLE_SUITE_REASON: $(cat "$WORK/npx.log")"
leg_is '["whole_suite_reason"]' "shared database setup, 12 tests"
leg_is '["test_command"]' "{'selection': 'whole-suite', 'source': 'tool-default'}"
expect RAN 0 -- run_js --test-command "given {file}"
grep -qE -- "--test-command given src/a.ts --lines 2 src/a.ts$" "$STUB_LOG" || fail "a command given by flag still wins over WHOLE_SUITE_REASON: $(cat "$STUB_LOG")"
# the crap leg takes the same default, with all the changed source files
reset_js
run_js_crap() { env PATH="$WORK/bin:$PATH" "$PY" "$RUNNER" crap --repo "$J" --unit U1 --plan "$J/plan.md" --tools-dir "$CTOOLS" "$@"; }
printf '{:entries []}\n' >"$WORK/crap-js.edn"
STUB_CRAP="$WORK/crap-js.edn" expect RAN 0 -- run_js_crap
grep -qF -- "--coverage-command npx vitest related --run --coverage --coverage.reporter=lcov --coverage.reportsDirectory=target/coverage/typescript --coverage.reportOnFailure=true src/a.ts src/b.ts src/a.ts src/b.ts" "$STUB_LOG" || fail "crapper should get the related-only coverage command: $(cat "$STUB_LOG")"
leg_is '["coverage_command"]' "{'selection': 'related', 'source': 'default:vitest'}"
printf 'WHOLE_SUITE_REASON=all of it\n' >"$J/.plan-guard.conf"; rm -f "$STUB_LOG"
STUB_CRAP="$WORK/crap-js.edn" expect RAN 0 -- run_js_crap
! grep -q -- "--coverage-command" "$STUB_LOG" || fail "crapper keeps its own coverage step under WHOLE_SUITE_REASON: $(cat "$STUB_LOG")"

# `commands`: what the legs would run, one code path with the legs
rm -f "$J/.plan-guard.conf"
cmd_is() {  # <leg index> <key> <expected python repr>
  [ "$(jget "[\"legs\"][$1][\"$2\"]")" = "$3" ] || fail "legs[$1].$2 should be $3: $LAST_OUT"
}
expect COMMANDS 0 -- run_commands --sample src/a.ts --sample src/b.ts
cmd_is 0 leg mutation; cmd_is 1 leg coverage
cmd_is 0 template "npx vitest related --run {file}"
cmd_is 0 command "npx vitest related --run src/a.ts"
cmd_is 0 source default:vitest; cmd_is 0 selection related
case "$(jget '["legs"][1]["command"]')" in *"{files}"*) fail "{files} should be bound: $LAST_OUT" ;; *"reportOnFailure=true src/a.ts src/b.ts") ;; *) fail "coverage is bound to all samples: $LAST_OUT" ;; esac
cmd_is 1 selection related
[ -n "$(jget '["legs"][0]["why"]')" ] || fail "every leg says why: $LAST_OUT"
FIRST_DIGEST="$(jget '["settings_digest"]')"
[ "${#FIRST_DIGEST}" = 64 ] || fail "settings_digest is a sha256 hex: $LAST_OUT"
expect COMMANDS 0 -- run_commands --sample src/a.ts --sample src/b.ts
[ "$(jget '["settings_digest"]')" = "$FIRST_DIGEST" ] || fail "the digest of unchanged settings must not move"
# an added mutation adapter is new tooling: earlier measurements no longer describe it
ADD_ADAPTER="$WORK/digest-adapters"; mkdir -p "$ADD_ADAPTER"
printf 'NAME = "digest-probe"\ndef language_of(path):\n    return None\n' >"$ADD_ADAPTER/probe.py"
QUALITY_RUN_MUTATION_ADAPTERS="$ADD_ADAPTER" expect COMMANDS 0 -- run_commands --sample src/a.ts --sample src/b.ts
[ "$(jget '["settings_digest"]')" != "$FIRST_DIGEST" ] || fail "an added mutation adapter must change the settings digest"
# MUTATION_ADAPTERS_FIRST changes which tool runs a file: it is part of the settings digest
MUTATION_ADAPTERS_FIRST=stryker expect COMMANDS 0 -- run_commands --sample src/a.ts --sample src/b.ts
[ "$(jget '["settings_digest"]')" != "$FIRST_DIGEST" ] || fail "MUTATION_ADAPTERS_FIRST must change the settings digest"
# no --sample: the unit's changed source files are the samples, test files not among them
expect COMMANDS 0 -- run_commands --unit U1
cmd_is 0 command "npx vitest related --run src/a.ts"
case "$(jget '["legs"][1]["command"]')" in *"src/a.ts src/b.ts") ;; *) fail "the unit's source files, not src/a.test.ts: $LAST_OUT" ;; esac
# selection: package, whole-suite, unknown, related by flag
expect COMMANDS 0 -- run_commands --sample gopkg/main.go
cmd_is 0 template None; cmd_is 0 command None; cmd_is 0 source tool-default; cmd_is 0 selection package
expect COMMANDS 0 -- run_commands --sample py/x.py
cmd_is 0 selection whole-suite; cmd_is 0 source tool-default
# samples in two groups: the leg is as broad as its broadest group, whatever the order
for order in "src/a.ts py/x.py" "py/x.py src/a.ts"; do
  set -- $order
  expect COMMANDS 0 -- run_commands --sample "$1" --sample "$2"
  cmd_is 0 selection whole-suite
  cmd_is 1 selection whole-suite
done
set --
expect COMMANDS 0 -- run_commands --sample src/a.ts --test-command "npm test" --coverage-command "make cover"
cmd_is 0 source cli; cmd_is 0 selection whole-suite; cmd_is 0 command "npm test"; cmd_is 1 selection unknown
expect COMMANDS 0 -- run_commands --sample src/a.ts --test-command "pytest -x" --coverage-command "my-cover {files}"
cmd_is 0 selection whole-suite; cmd_is 1 selection related; cmd_is 1 command "my-cover src/a.ts"
expect COMMANDS 0 -- run_commands --sample src/a.ts --test-command "pytest tests/test_a.py"
cmd_is 0 selection unknown
# the conf keys and the digest: each setting that matters moves it, as do the CPU keys
printf 'MUTATION_TEST_COMMAND=conf run {file}\n' >"$J/.plan-guard.conf"
expect COMMANDS 0 -- run_commands --sample src/a.ts
cmd_is 0 source conf; cmd_is 0 command "conf run src/a.ts"; cmd_is 1 source default:vitest
CONF_DIGEST="$(jget '["settings_digest"]')"
[ "$CONF_DIGEST" != "$FIRST_DIGEST" ] || fail "a new test command must change the digest"
printf 'MUTATION_TEST_COMMAND=conf run {file}\nCPU_AFFINITY=0-3\n' >"$J/.plan-guard.conf"
expect COMMANDS 0 -- run_commands --sample src/a.ts
[ "$(jget '["settings_digest"]')" != "$CONF_DIGEST" ] || fail "CPU_AFFINITY must change the digest"
printf 'MUTATION_TEST_COMMAND=conf run {file}\nCPU_BUDGET=3\n' >"$J/.plan-guard.conf"
expect COMMANDS 0 -- run_commands --sample src/a.ts
[ "$(jget '["settings_digest"]')" != "$CONF_DIGEST" ] || fail "CPU_BUDGET must change the digest"
printf 'WHOLE_SUITE_REASON=all of it\n' >"$J/.plan-guard.conf"
expect COMMANDS 0 -- run_commands --sample src/a.ts
cmd_is 0 template None; cmd_is 0 selection whole-suite; cmd_is 0 source tool-default
case "$(jget '["legs"][0]["why"]')" in *"WHOLE_SUITE_REASON: all of it"*) ;; *) fail "the reason is said: $LAST_OUT" ;; esac
[ "$(jget '["settings_digest"]')" != "$FIRST_DIGEST" ] || fail "WHOLE_SUITE_REASON must change the digest"
rm -f "$J/.plan-guard.conf"

# ---- generated files are not the unit's code: GENERATED_PATHS leaves them out of every leg
G="$WORK/genrepo"
mkdir -p "$G/app" "$G/gonly"
git -C "$G" init -q
git -C "$G" config user.email selftest@example.com
git -C "$G" config user.name selftest
git -C "$G" config commit.gpgsign false
printf 'seed\n' >"$G/seed.txt"
cat >"$G/plan.md" <<'GPLANEOF'
## Implementation Units

### U1. Hand-written Go beside a generated client
**Goal** - g
**Dependencies** - none
**Files** - `app/`
**Approach** - x

### U2. Only generated
**Goal** - g
**Dependencies** - none
**Files** - `gonly/`
**Approach** - x
GPLANEOF
git -C "$G" add -A && git -C "$G" commit -qm seed
printf 'module app\n' >"$G/app/go.mod"; printf 'package main\n\nfunc main() {}\n' >"$G/app/main.go"
printf 'export const x = 1;\n' >"$G/app/api.gen.ts"; printf 'export const y = 1;\n' >"$G/gonly/y.gen.ts"
run_gen() { env PATH="$WORK/bin:$PATH" "$PY" "$RUNNER" mutation --repo "$G" --unit "${UNIT:-U1}" --plan "$G/plan.md" --tools-dir "$TOOLS"; }
reset_stub
printf 'KILLED app/main.go:3 a -> b\n' >"$STUB_OUT"
# the planted fault: without GENERATED_PATHS the .ts has no package.json, and the whole leg skips
expect SKIPPED 0 -- run_gen
case "$(jget '["reason"]')" in *"coverage tooling missing"*) ;; *) fail "without GENERATED_PATHS the generated .ts should stop the leg: $LAST_OUT" ;; esac
# with it, the Go leg runs and only the hand-written file is measured
printf 'GENERATED_PATHS=**/*.gen.ts\n' >"$G/.plan-guard.conf"
reset_stub
expect RAN 0 -- run_gen
[ "$(jget '["files"]')" = "['app/main.go']" ] || fail "only the hand-written Go file should be measured: $LAST_OUT"
grep -q "api.gen.ts" "$STUB_LOG" && fail "the mutator must never be given a generated file: $(cat "$STUB_LOG")"
# AUTO_ALLOW_GENERATED is the fallback name
printf 'AUTO_ALLOW_GENERATED=app/*.gen.ts\n' >"$G/.plan-guard.conf"
reset_stub
expect RAN 0 -- run_gen
[ "$(jget '["files"]')" = "['app/main.go']" ] || fail "AUTO_ALLOW_GENERATED should work when GENERATED_PATHS is unset: $LAST_OUT"
# a unit whose changes are all generated has nothing to measure, and says why
printf 'GENERATED_PATHS=**/*.gen.ts\n' >"$G/.plan-guard.conf"
reset_stub
UNIT=U2 expect SKIPPED 0 -- run_gen
case "$(jget '["reason"]')" in "only generated files changed"*) ;; *) fail "an all-generated unit should say so: $LAST_OUT" ;; esac
[ ! -e "$STUB_LOG" ] || fail "the mutator must not start for an all-generated unit"
# generated duplicates make no dry pairs
mkdir -p "$D/gen"
printf '\n### U5. Generated twins\n**Goal** - g\n**Dependencies** - none\n**Files** - `gen/`\n**Approach** - x\n' >>"$D/plan.md"
printf 'def twin():\n    return 1\n\n\ndef twin2():\n    return 2\n' >"$D/gen/a.py"; cp "$D/gen/a.py" "$D/gen/b.py"
cat >"$WORK/dry-gen.edn" <<'DGENEOF'
{:candidates [
 {:score 0.99
  :language "python"
  :left {:file "gen/a.py", :start-line 1, :end-line 6}
  :right {:file "gen/b.py", :start-line 1, :end-line 6}
  :left-nodes 24
  :right-nodes 24}
]}
DGENEOF
reset_stub
STUB_EDN="$WORK/dry-gen.edn" UNIT=U5 expect RAN 0 -- run_dry
[ "$(jget '["data"]["pairs"]' | grep -o "'class'" | wc -l | tr -d ' ')" = 1 ] || fail "the planted generated twins should be a pair without GENERATED_PATHS: $LAST_OUT"
printf 'GENERATED_PATHS=gen/\n' >"$D/.plan-guard.conf"
STUB_EDN="$WORK/dry-gen.edn" UNIT=U5 expect SKIPPED 0 -- run_dry
case "$(jget '["reason"]')" in "only generated files changed"*) ;; *) fail "generated twins should yield no dry pairs: $LAST_OUT" ;; esac
rm -f "$D/.plan-guard.conf"

echo "QUALITY-RUN SELFTEST PASS"
