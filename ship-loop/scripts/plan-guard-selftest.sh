#!/bin/bash
# End-to-end test for plan-guard.py. Creates throwaway git repos under $TMPDIR and
# asserts the status word and exit code of every gate, including every refusal.
set -eu
# The CI and design gates are covered by tests/test_plan_guard_gates.py; the runs locked here do without them.
export PLAN_GUARD_GATES=none

GUARD="$(cd "$(dirname "$0")" && pwd)/plan-guard.py"
# Where a synced CE tree actually is, resolved the same way the controller
# resolves it: a sibling of this skill in the installed layout, otherwise the
# caller's SKILL_ROOT, which is how a clean checkout points at a throwaway
# tree. Section 71 needs a real one to point SKILL_ROOT at, and every section
# that exercises `result` needs CE's schema at all, so a suite that cannot
# find one says so here rather than failing obscurely later.
SKILL_HOME="$(cd "$(dirname "$0")/../.." && pwd)"
DEFAULT_SKILLS="$HOME/.wonderful-code/skills"  # upstream default; plugin install is the Claude Code fallback
if [ -d "$SKILL_HOME/ce-work" ]; then
  CE_HOME="$SKILL_HOME"
elif [ -n "${SKILL_ROOT:-}" ]; then
  # Set but wrong is an error, not a reason to look elsewhere: the caller
  # named a root, and silently using a different one would run the suite
  # against a CE they did not choose.
  [ -d "${SKILL_ROOT}/ce-work" ] \
    || { printf 'SELFTEST FAIL: SKILL_ROOT=%s holds no ce-work\n' "$SKILL_ROOT" >&2; exit 1; }
  CE_HOME="$SKILL_ROOT"
elif [ -d "$DEFAULT_SKILLS/ce-work" ]; then
  # The platform's own skills directory, which is where CE is on every machine
  # running Wonderful Code. Without this, `make selftest` from a repo clone
  # failed for anyone who had not exported SKILL_ROOT -- which is nobody, so
  # the documented command did not work.
  CE_HOME="$DEFAULT_SKILLS"
elif PLUGIN_CE="$(/usr/bin/python3 - <<'PYEOF'
import json, os, sys
try:
    data = json.load(open(os.path.expanduser("~/.claude/plugins/installed_plugins.json"), encoding="utf-8"))
except (OSError, ValueError):
    sys.exit(0)
for key, installs in (data.get("plugins") or {}).items():
    if not key.startswith("compound-engineering@") or not isinstance(installs, list):
        continue
    for entry in installs:
        path = entry.get("installPath") if isinstance(entry, dict) else None
        if path and os.path.isdir(os.path.join(path, "skills", "ce-work")):
            print(os.path.join(path, "skills"))
            sys.exit(0)
PYEOF
)" && [ -n "$PLUGIN_CE" ]; then
  # Claude Code: CE is the compound-engineering plugin, not a skills-root sibling.
  CE_HOME="$PLUGIN_CE"
else
  printf 'SELFTEST FAIL: no CE tree beside %s, at SKILL_ROOT=%s, or at %s;\n' \
    "$SKILL_HOME" "${SKILL_ROOT:-<unset>}" "$DEFAULT_SKILLS" >&2
  printf '  install Compound Engineering, or sync a throwaway copy:\n' >&2
  printf '    make ce-sync SKILL_ROOT=<dir> && SKILL_ROOT=<dir> make selftest\n' >&2
  exit 1
fi
PY=/usr/bin/python3
WORK="$(mktemp -d "${TMPDIR:-/tmp}/plan-guard-selftest.XXXXXX")"
export SHIP_LOOP_RUNS_ROOT="$WORK/runs"
# status --order reads the CPU token pool through tools/bin/cpu; point it at a
# pool of our own, never at the pool of a build running on this machine.
export CPU_POOL_DIR="$WORK/cpu-pool"
unset PLAN_GUARD_CPU_CMD
# equip-check reads these; a value from the caller's shell must not leak into the fixtures.
unset PLAN_GUARD_QUALITY_CMD CPU_AFFINITY PLAN_GUARD_NOW
ERR="$WORK/stderr"
# `lock` wants the plan check (headings Request, Size, Design risks, Cuts proposed); every
# fixture run is locked with this one, and an approval, so audit has no skipped-check drift.
cat >"$WORK/plan-check.md" <<'PCHK'
## Request
Selftest fixture: the plan under test.
## Size
As many units as the fixture plan has.
## Design risks
None; the fixture is a test double.
## Cuts proposed
None.
PCHK
PC=(--plan-check "$WORK/plan-check.md" --approval "selftest approval")
REPO="$WORK/repo"
RUN="selftest-run"
LAST_OUT=""

cleanup() { rm -rf "$WORK"; }
trap cleanup EXIT

FAILS=0
fail() { printf 'SELFTEST FAIL: %s\n' "$*" >&2; if [ -n "${KEEP_GOING:-}" ]; then FAILS=$((FAILS+1)); return 0; fi; exit 1; }

# A conforming verdict now requires a recorded review round (the local gate;
# upstream let the verdict stand alone). Scenarios that only need a verdict to
# mint a commit token record one clean round first; scenarios that exercise the
# gate itself set NO_AUTO_ROUND=1 or expect a non-VERDICT_CLEAN word.
auto_round() {
  [ -z "${NO_AUTO_ROUND:-}" ] || return 0
  _ar_cmd=(); _ar_unit=""; _ar_run=""; _ar_seen=0
  _ar_prev=""
  for _ar_a in "$@"; do
    if [ "$_ar_seen" = 0 ] && [ "$_ar_a" = verdict ]; then
      _ar_cmd+=(findings); _ar_seen=1; _ar_prev="$_ar_a"; continue
    fi
    if [ "$_ar_prev" = --unit ]; then _ar_unit="$_ar_a"; fi
    if [ "$_ar_prev" = --file ]; then _ar_cmd+=("$WORK/auto-round-findings.json"); _ar_prev="$_ar_a"; continue; fi
    _ar_prev="$_ar_a"
    _ar_cmd+=("$_ar_a")
  done
  [ "$_ar_seen" = 1 ] || return 0
  printf '{"unit":"%s","findings":[]}\n' "$_ar_unit" >"$WORK/auto-round-findings.json"
  rework_prepare "${_ar_cmd[@]}"
  "${_ar_cmd[@]}" >"$WORK/auto-round.out" 2>"$WORK/auto-round.err" \
    || fail "auto review round failed: ${_ar_cmd[*]}: $(cat "$WORK/auto-round.out" "$WORK/auto-round.err")"
}

# Reviewer keys and the driver's read (the controller no longer takes a verdict or a
# merged findings round the reviewer did not submit, nor a verdict for a diff nobody read).
# `expect` plays that part for the scenarios that are about something else: a spawn's key is
# kept, a findings call first submits its file for each spawn of the round that has not
# submitted, a verdict call first spawns a review, submits the verdict file as that review's
# and records a read. The scenarios that test these rules set NO_REWORK_PREP=1 and call
# the controller themselves.
KEYS="$WORK/keys"; mkdir -p "$KEYS"
cat >"$WORK/rework.py" <<'RWPY'
import json, os, sys
mode, run, unit = sys.argv[1:4]
keys = os.environ["KEYS_DIR"]
if mode == "keep":
    body = json.loads(sys.stdin.read().splitlines()[1])
    if body.get("key"):
        index = body["reviews"] + body["verifies"] + body["repairs"] + body["takeovers"] - 1
        open(os.path.join(keys, "%s.%s.%d" % (run, unit, index)), "w").write(body["key"])
elif mode == "pending":
    man = json.load(open(os.path.join(os.environ["SHIP_LOOP_RUNS_ROOT"], run, "manifest.json")))
    state = man.get("unit_state", {}).get(unit) or {}
    rounds = state.get("review_rounds") or []
    mark = rounds[-1].get("spawn_mark", 0) if rounds else 0
    for i, sp in enumerate(state.get("spawns") or []):
        path = os.path.join(keys, "%s.%s.%d" % (run, unit, i))
        if i >= mark and sp.get("key_sha") and not sp.get("used_findings") and os.path.exists(path):
            print(open(path).read())
elif mode == "latest":
    print(sorted((f for f in os.listdir(keys) if f.startswith("%s.%s." % (run, unit))), key=lambda f: int(f.rsplit(".", 1)[1]))[-1])
RWPY
rw() { KEYS_DIR="$KEYS" "$PY" "$WORK/rework.py" "$@"; }
rework_prepare() {
  [ -z "${NO_REWORK_PREP:-}" ] || return 0
  _rp_cmd=""; _rp_run=""; _rp_unit=""; _rp_file=""; _rp_prev=""
  for _rp_a in "$@"; do
    [ "$_rp_prev" != "$GUARD" ] || _rp_cmd="$_rp_a"
    [ "$_rp_prev" != --run-id ] || _rp_run="$_rp_a"
    [ "$_rp_prev" != --unit ] || _rp_unit="$_rp_a"
    [ "$_rp_prev" != --file ] || _rp_file="$_rp_a"
    _rp_prev="$_rp_a"
  done
  [ -n "$_rp_run" ] && [ -n "$_rp_unit" ] || return 0
  case "$_rp_cmd" in
    findings)
      [ -f "$_rp_file" ] || return 0
      for _rp_key in $(rw pending "$_rp_run" "$_rp_unit" 2>/dev/null || true); do
        "$PY" "$GUARD" submit --run-id "$_rp_run" --unit "$_rp_unit" --key "$_rp_key" --kind findings --file "$_rp_file" >/dev/null 2>&1 || true
      done ;;
    verdict)
      [ -f "$_rp_file" ] || return 0
      _rp_out="$("$PY" "$GUARD" spawn --run-id "$_rp_run" --unit "$_rp_unit" --role review 2>/dev/null || true)"
      if [ "$(printf '%s\n' "$_rp_out" | sed -n 1p)" = NOT_FOUND ]; then
        # a unit no packet briefed cannot be reviewed; a driver always briefs first, so brief it
        _rp_att="$("$PY" "$GUARD" status --run-id "$_rp_run" 2>/dev/null | sed -n 2p | "$PY" -c "import json,sys;print(json.load(sys.stdin)['units']['$_rp_unit']['next_attempt'])" 2>/dev/null || echo 1)"
        "$PY" "$GUARD" packet --run-id "$_rp_run" --unit "$_rp_unit" --attempt "$_rp_att" >/dev/null 2>&1 || true
        _rp_out="$("$PY" "$GUARD" spawn --run-id "$_rp_run" --unit "$_rp_unit" --role review 2>/dev/null || true)"
      fi
      if [ "$(printf '%s\n' "$_rp_out" | sed -n 1p)" = SPAWNED ]; then
        printf '%s\n' "$_rp_out" | rw keep "$_rp_run" "$_rp_unit"
        _rp_key="$(cat "$KEYS/$(rw latest "$_rp_run" "$_rp_unit")")"
        "$PY" "$GUARD" submit --run-id "$_rp_run" --unit "$_rp_unit" --key "$_rp_key" --kind verdict --file "$_rp_file" >/dev/null 2>&1 || true
      fi
      "$PY" "$GUARD" read --run-id "$_rp_run" --unit "$_rp_unit" --note "selftest: the diff of $_rp_unit was read for what it reads, the states it handles and what would be refused; nothing is missing." >/dev/null 2>&1 || true ;;
  esac
}

# expect <word> <exit> -- <command...>
expect() {
  want_word="$1"; want_exit="$2"; shift 3
  if [ "$want_word" = VERDICT_CLEAN ]; then auto_round "$@"; fi
  rework_prepare "$@"
  set +e
  LAST_OUT="$("$@" 2>"$ERR")"
  rc=$?
  set -e
  case " $* " in *" $GUARD spawn "*)
    if [ "$(printf '%s\n' "$LAST_OUT" | sed -n 1p)" = SPAWNED ]; then
      _ke_run=""; _ke_unit=""; _ke_prev=""
      for _ke_a in "$@"; do
        [ "$_ke_prev" != --run-id ] || _ke_run="$_ke_a"
        [ "$_ke_prev" != --unit ] || _ke_unit="$_ke_a"
        _ke_prev="$_ke_a"
      done
      printf '%s\n' "$LAST_OUT" | rw keep "$_ke_run" "$_ke_unit"
    fi ;;
  esac
  word="$(printf '%s\n' "$LAST_OUT" | sed -n '1p')"
  if [ "$rc" != "$want_exit" ]; then
    fail "$* -> exit $rc (wanted $want_exit); word=$word; stderr=$(cat "$ERR")"
  fi
  if [ "$word" != "$want_word" ]; then
    fail "$* -> word '$word' (wanted '$want_word'); stderr=$(cat "$ERR")"
  fi
}

jget() { printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c "import json,sys;print(json.load(sys.stdin)$1)"; }

write_plan() {
  cat >"$REPO/docs/plan.md" <<'PLAN'
# Widget plan

## Goal Capsule

Ship the widget pipeline in three units.

## Implementation Units

### U1. Parser

**Goal** - parse widget input
**Dependencies** - none
**Files** - `src/a.py`
**Approach** - straight-line parse, no lookahead
**Test scenarios** - empty input returns empty list

### U2. Renderer

**Goal** - render parsed widgets
**Dependencies** - U1
**Files** - `src/b.py`
**Approach** - reuse the parser output shape

### U5. Exporter

**Goal** - export rendered widgets
**Dependencies** - none
**Files** - `src/e.py`
**Approach** - write one file per widget

## Verification Contract

`python3 -m compileall src` must pass.

## Definition of Done

All three units land with tests.

## Scope Boundaries

Non-goals: no network calls, no schema migrations.

### Deferred to Follow-Up Work

Caching.
PLAN
}

# --------------------------------------------------------------- fixture repo
mkdir -p "$REPO/docs" "$REPO/src"
git -C "$REPO" init -q
git -C "$REPO" config user.email selftest@example.com
git -C "$REPO" config user.name "plan-guard selftest"
git -C "$REPO" config commit.gpgsign false
write_plan
printf 'print("seed")\n' >"$REPO/src/seed.py"
# The quality gate is on by default; the scenarios that are about other rules keep it off
# (the ones about the gate itself turn it on), so every config this file writes starts with it.
printf 'QUALITY_HARD_GATE=off\n' >"$REPO/.plan-guard.conf"
git -C "$REPO" add -A
git -C "$REPO" commit -qm "seed"

cd "$REPO"

# ------------------------------------------------------------------ 1. lock
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id "$RUN" --plan docs/plan.md
[ "$(jget '["plan_rel"]')" = "docs/plan.md" ] || fail "lock: wrong plan_rel"
[ "$(jget '["units"][0]["unit"]')" = "U1" ] || fail "lock: first unit is not U1"
[ "$(jget '["units"][2]["unit"]')" = "U5" ] || fail "lock: U-ID gap not preserved"
[ "$(jget '["units"][1]["dependencies"][0]')" = "U1" ] || fail "lock: U2 dependency not parsed"
[ "$(jget '["units"][0]["files"][0]')" = "src/a.py" ] || fail "lock: U1 files not parsed"

expect RESUMED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id "$RUN" --plan docs/plan.md

printf '\nsneaky edit\n' >>docs/plan.md
expect REFUSED 1 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id "$RUN" --plan docs/plan.md
write_plan

# ---------------------------------------------------------------- 2. packet
expect NOT_FOUND 1 -- "$PY" "$GUARD" packet --run-id "$RUN" --unit U9
expect BLOCKED 1 -- "$PY" "$GUARD" packet --run-id "$RUN" --unit U2
[ "$(jget '["unmet_dependencies"][0]')" = "U1" ] || fail "packet: U2 should block on U1"

expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id "$RUN" --unit U1
PACKET="$(jget '["packet_path"]')"
grep -q "### U1. Parser" "$PACKET" || fail "packet: unit body missing"
grep -q "Ship the widget pipeline" "$PACKET" || fail "packet: Goal Capsule missing"
grep -q "no network calls" "$PACKET" || fail "packet: Scope Boundaries missing"
grep -q "compileall" "$PACKET" || fail "packet: Verification Contract missing"

printf '\nsneaky edit\n' >>docs/plan.md
expect BLOCKED 1 -- "$PY" "$GUARD" packet --run-id "$RUN" --unit U1
write_plan
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id "$RUN" --unit U1

# ---------------------------------------------------------------- 3. result
printf '{"terminal_status":"completed","summary":"parser","changed_files":["src/a.py"],"evidence":["pytest: 1 passed"],"scope_expansion":null,"extra":1}\n' >"$WORK/r-extra.json"
expect REFUSED 1 -- "$PY" "$GUARD" result --run-id "$RUN" --unit U1 --file "$WORK/r-extra.json"

printf '{"terminal_status":"done","summary":"parser","changed_files":["src/a.py"],"evidence":["x"],"scope_expansion":null}\n' >"$WORK/r-enum.json"
expect REFUSED 1 -- "$PY" "$GUARD" result --run-id "$RUN" --unit U1 --file "$WORK/r-enum.json"
grep -q "expected shape: {terminal_status: completed|blocked|scope_expansion, summary: string, changed_files: \[string\], evidence: \[string\], scope_expansion: null | {requested_paths: \[string\], reason: string}}" "$ERR" \
  || fail "result: a refused result should print the expected shape in one line, got: $(cat "$ERR")"

printf '{"terminal_status":"completed","summary":"parser","changed_files":["src/a.py"],"evidence":[],"scope_expansion":null}\n' >"$WORK/r-noev.json"
expect REFUSED 1 -- "$PY" "$GUARD" result --run-id "$RUN" --unit U1 --file "$WORK/r-noev.json"

printf '{"terminal_status":"scope_expansion","summary":"needs config too","changed_files":["src/a.py"],"evidence":["build ok"],"scope_expansion":{"requested_paths":["src/config.py"],"reason":"parser needs a config loader"}}\n' >"$WORK/r-scope.json"
expect SCOPE_EXPANSION 1 -- "$PY" "$GUARD" result --run-id "$RUN" --unit U1 --file "$WORK/r-scope.json"
[ "$(jget '["requested_paths"][0]')" = "src/config.py" ] || fail "result: scope paths not reported"

printf '{"terminal_status":"completed","summary":"parser","changed_files":["src/a.py"],"evidence":["compileall ok"],"scope_expansion":null}\n' >"$WORK/r-ok.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id "$RUN" --unit U1 --file "$WORK/r-ok.json"

# --------------------------------------------------------------- 4. verdict
DIGEST="$("$PY" "$GUARD" status --run-id "$RUN" | sed -n '2p' | "$PY" -c 'import json,sys;print(json.load(sys.stdin)["plan_digest"])')"

printf 'def parse(x):\n    return []\n' >src/a.py
git add src/a.py

printf '{"unit":"U1","plan_digest":"deadbeef","verdict":"conforms","extra_work":[],"missing_work":[]}\n' >"$WORK/v-stale.json"
expect REFUSED 1 -- "$PY" "$GUARD" verdict --run-id "$RUN" --unit U1 --file "$WORK/v-stale.json"

printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[]}\n' "$DIGEST" >"$WORK/v-half.json"
expect REFUSED 1 -- "$PY" "$GUARD" verdict --run-id "$RUN" --unit U1 --file "$WORK/v-half.json"

printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":["added a cache"],"missing_work":[]}\n' "$DIGEST" >"$WORK/v-contra.json"
expect REFUSED 1 -- "$PY" "$GUARD" verdict --run-id "$RUN" --unit U1 --file "$WORK/v-contra.json"

printf '{"unit":"U1","plan_digest":"%s","verdict":"drift","extra_work":["added a cache"],"missing_work":["no tests"]}\n' "$DIGEST" >"$WORK/v-drift.json"
expect VERDICT_DRIFT 1 -- "$PY" "$GUARD" verdict --run-id "$RUN" --unit U1 --file "$WORK/v-drift.json"

printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[],"notes":"matches the section"}\n' "$DIGEST" >"$WORK/v-ok.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id "$RUN" --unit U1 --file "$WORK/v-ok.json"
TOKEN_U1="$(jget '["commit_token"]')"
[ -n "$TOKEN_U1" ] || fail "verdict: no token minted"

expect TOKEN 0 -- "$PY" "$GUARD" commit-token --run-id "$RUN" --unit U1
[ "$(jget '["commit_token"]')" = "$TOKEN_U1" ] || fail "commit-token: token mismatch"

# ------------------------------------------------------------ 5. commit gate
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id "$RUN"
grep -q "installed by ship-loop plan-guard" .git/hooks/commit-msg || fail "hook: marker missing"

set +e
git commit -qm "feat: parser" >"$WORK/commit1.log" 2>&1
rc=$?
set -e
[ "$rc" != "0" ] || fail "hook: commit without trailers was allowed"
grep -q "needs both trailers" "$WORK/commit1.log" || fail "hook: recovery text not shown"

git commit -q -m "feat: parser

Plan-Unit: U1
Ship-Token: $TOKEN_U1" || fail "hook: certified commit was rejected"

# ------------------------------------------------- 6. remaining units, audit
# These units earn verdict-sourced tokens. They used the override shortcut,
# which is no longer compatible with a clean audit: an override is deliberate
# drift and is reported as such, so the happy path has to be genuinely
# certified and override coverage lives in its own section.
for spec in "U2:src/b.py:renderer" "U5:src/e.py:exporter"; do
  unit="${spec%%:*}"; rest="${spec#*:}"; path="${rest%%:*}"; label="${rest#*:}"
  expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id "$RUN" --unit "$unit"
  printf 'def %s():\n    return None\n' "$label" >"$path"
  git add "$path"
  printf '{"terminal_status":"completed","summary":"%s","changed_files":["%s"],"evidence":["compileall ok"],"scope_expansion":null}\n' \
    "$label" "$path" >"$WORK/r-$unit.json"
  expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id "$RUN" --unit "$unit" --file "$WORK/r-$unit.json"
  printf '{"unit":"%s","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
    "$unit" "$DIGEST" >"$WORK/v-$unit.json"
  expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id "$RUN" --unit "$unit" --file "$WORK/v-$unit.json"
  tok="$(jget '["commit_token"]')"
  git commit -q -m "feat: $label

Plan-Unit: $unit
Ship-Token: $tok" || fail "hook: certified commit for $unit rejected"
done

expect AUDIT_CLEAN 0 -- "$PY" "$GUARD" audit --run-id "$RUN"
[ "$(jget '["units_missing"]')" = "[]" ] || fail "audit: expected no missing units"
[ "$(jget '["units_uncertified"]')" = "[]" ] || fail "audit: expected no uncertified units"
# A run with no overrides reports an empty list, not a missing key: a consumer
# that has to distinguish "no bypasses" from "this audit does not report
# bypasses" cannot do it if the key vanishes.
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
data = json.load(sys.stdin)
for key in ("units_overridden", "missing_content_baseline", "head_on_remote"):
    if key not in data:
        sys.stderr.write("missing key on a clean audit: %s\n" % key)
        sys.exit(1)
    if data[key]:
        sys.stderr.write("%s should be empty on a clean run: %r\n" % (key, data[key]))
        sys.exit(1)
' || fail "audit: a clean run must report these keys as present and empty"

# ------------------------------------------------------------------- 7. log
expect LOGGED 0 -- "$PY" "$GUARD" log --run-id "$RUN" --kind decision --unit U1 --text "kept the parser single-pass" --because "plan named no lookahead"
expect LOG_VERIFIED 0 -- "$PY" "$GUARD" log --run-id "$RUN" --verify
expect LOG_RENDERED 0 -- "$PY" "$GUARD" log --run-id "$RUN" --render
printf '%s\n' "$LAST_OUT" | grep -q "kept the parser single-pass" || fail "log --render: entry missing"

# --------------------------------------------------- 8. audit sees file drift
printf 'print("undeclared")\n' >src/zz.py
git add src/zz.py
# The commit gate refuses a file neither declared for nor claimed by the unit,
# naming the claim that would allow it; past the gate, the audit still sees it.
set +e
git commit -q -m "chore: sneak in an undeclared file

Plan-Unit: U1
Ship-Token: $TOKEN_U1" >"$WORK/commit-zz.log" 2>&1
rc=$?
set -e
[ "$rc" != "0" ] || fail "hook: an undeclared, unclaimed file must be refused"
grep -q "neither declared for U1 nor claimed" "$WORK/commit-zz.log" || fail "hook: refusal should say the file is neither declared nor claimed"
grep -q "plan-guard.py claim --run-id $RUN --unit U1 --file src/zz.py" "$WORK/commit-zz.log" || fail "hook: refusal should name the claim command"
git commit -q --no-verify -m "chore: sneak in an undeclared file

Plan-Unit: U1
Ship-Token: $TOKEN_U1"
expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id "$RUN"
printf '%s\n' "$LAST_OUT" | sed -n '2p' | grep -q "src/zz.py" || fail "audit: unexpected file not reported"

# ------------------------------------------- 9. unattributed commit is caught
printf 'print("stray")\n' >src/stray.py
git add src/stray.py
git commit -q --no-verify -m "chore: stray commit with no unit"
expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id "$RUN"
printf '%s\n' "$LAST_OUT" | sed -n '2p' | grep -q "unattributed_commits" || fail "audit: unattributed commit not reported"

# ------------------------------------------------- 10. hook off, commits free
expect HOOK_REMOVED 0 -- "$PY" "$GUARD" uninstall-hook --run-id "$RUN"
printf 'print("after")\n' >src/after.py
git add src/after.py
git commit -qm "chore: plain commit after the run" || fail "commits should be free once the run is released"

# --------------------------------- 11. hook-check is inert with no active run
OTHER="$WORK/other"
mkdir -p "$OTHER"
git -C "$OTHER" init -q
git -C "$OTHER" config user.email selftest@example.com
git -C "$OTHER" config user.name "plan-guard selftest"
printf 'hi\n' >"$OTHER/f.txt"
git -C "$OTHER" add -A
cp .git/hooks/commit-msg.pre-ship-loop "$OTHER/.git/hooks/commit-msg" 2>/dev/null || true
( cd "$OTHER" && printf 'x\n' >msg.txt && "$PY" "$GUARD" hook-check --msg-file msg.txt ) \
  || fail "hook-check must exit 0 when no run is active"

# ------------------------------------------------ 12. tampered log is refused
LOGFILE="$SHIP_LOOP_RUNS_ROOT/$RUN/log.jsonl"
"$PY" - "$LOGFILE" <<'TAMPER'
import json, sys
path = sys.argv[1]
lines = open(path).read().splitlines()
entry = json.loads(lines[-1])
entry["text"] = "rewritten after the fact"
lines[-1] = json.dumps(entry, sort_keys=True, separators=(",", ":"))
open(path, "w").write("\n".join(lines) + "\n")
TAMPER
expect UNREADABLE 4 -- "$PY" "$GUARD" log --run-id "$RUN" --verify

# helper for the lock-lifecycle fixtures below: a throwaway repo with a seed
# commit, ready for its own --plan/--repo without touching $REPO or $RUN.
new_fixture_repo() {
  mkdir -p "$1"
  git -C "$1" init -q
  git -C "$1" config user.email selftest@example.com
  git -C "$1" config user.name "plan-guard selftest"
  git -C "$1" config commit.gpgsign false
  printf 'seed\n' >"$1/seed.txt"
  printf 'QUALITY_HARD_GATE=off\n' >"$1/.plan-guard.conf"
  git -C "$1" add -A
  git -C "$1" commit -qm seed
}

# ------------------------------------------------- 13. release clears the lock
REL1="$WORK/rel1"
new_fixture_repo "$REL1"
cat >"$REL1/plan.md" <<'PLAN'
## Implementation Units

### U1. Only unit

**Goal** - exercise release
**Dependencies** - none
**Files** - `src/a.py`
**Approach** - straight-line
PLAN

expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id rel-run --plan "$REL1/plan.md" --repo "$REL1"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id rel-run
grep -q "installed by ship-loop plan-guard" "$REL1/.git/hooks/commit-msg" || fail "release: hook not installed before test"

expect RELEASED 0 -- "$PY" "$GUARD" release --run-id rel-run --repo "$REL1"
[ "$(jget '["cleared_run_ids"][0]')" = "rel-run" ] || fail "release: cleared_run_ids wrong"
[ "$(jget '["hook_removed"]')" = "True" ] || fail "release: hook_removed should be true"
[ ! -e "$REL1/.git/hooks/commit-msg" ] || fail "release: hook file should be gone"

printf 'after release\n' >"$REL1/after.txt"
git -C "$REL1" add -A
git -C "$REL1" commit -qm "chore: after release" || fail "release: unrelated commit should succeed once released"

# --------------------------------- 14. release works without a loadable manifest
REL2="$WORK/rel2"
new_fixture_repo "$REL2"
cat >"$REL2/plan.md" <<'PLAN'
## Implementation Units

### U1. Only unit

**Goal** - exercise release against a missing or corrupt manifest
**Dependencies** - none
**Files** - `src/a.py`
**Approach** - straight-line
PLAN

expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id rel-run-2 --plan "$REL2/plan.md" --repo "$REL2"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id rel-run-2
rm -f "$SHIP_LOOP_RUNS_ROOT/rel-run-2/manifest.json"
expect RELEASED 0 -- "$PY" "$GUARD" release --run-id rel-run-2 --repo "$REL2"
[ "$(jget '["hook_removed"]')" = "True" ] || fail "release: hook_removed should be true with a deleted manifest"
[ ! -e "$REL2/.git/hooks/commit-msg" ] || fail "release: hook file should be gone (deleted manifest)"
printf 'after release 2\n' >"$REL2/after2.txt"
git -C "$REL2" add -A
git -C "$REL2" commit -qm "chore: after release with deleted manifest" \
  || fail "release: commit should succeed after a deleted-manifest release"

expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id rel-run-3 --plan "$REL2/plan.md" --repo "$REL2"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id rel-run-3
printf 'not json{{{' >"$SHIP_LOOP_RUNS_ROOT/rel-run-3/manifest.json"
expect RELEASED 0 -- "$PY" "$GUARD" release --run-id rel-run-3 --repo "$REL2"
[ "$(jget '["hook_removed"]')" = "True" ] || fail "release: hook_removed should be true with a corrupted manifest"
[ ! -e "$REL2/.git/hooks/commit-msg" ] || fail "release: hook file should be gone (corrupted manifest)"
printf 'after release 3\n' >"$REL2/after3.txt"
git -C "$REL2" add -A
git -C "$REL2" commit -qm "chore: after release with corrupted manifest" \
  || fail "release: commit should succeed after a corrupted-manifest release"

# ------------------------------------------- 15. TTL and dead-PID reap resume
TTL1="$WORK/ttl1"
new_fixture_repo "$TTL1"
cat >"$TTL1/plan.md" <<'PLAN'
## Implementation Units

### U1. Only unit

**Goal** - exercise dead-PID reap
**Dependencies** - none
**Files** - `src/a.py`
**Approach** - straight-line
PLAN

expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id ttl-run --plan "$TTL1/plan.md" --repo "$TTL1"
TTL1_REPO="$(jget '["repo"]')"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id ttl-run

sh -c 'exit 0' & DEADPID=$!
wait "$DEADPID" 2>/dev/null || true
POINTER_NAME="$("$PY" -c "import hashlib,sys; print('active-' + hashlib.sha256(sys.argv[1].encode('utf-8')).hexdigest()[:16])" "$TTL1_REPO")"
POINTER_FILE="$SHIP_LOOP_RUNS_ROOT/$POINTER_NAME"

# A dead owning process with a FRESH timestamp must NOT be reaped. An agent
# driver runs every command in its own short-lived shell, so the recorded
# process group is routinely dead while the run is perfectly healthy. Reaping
# on that alone removed the active run and left the hook silently accepting
# uncertified commits -- enforcement off, with nothing said. This is the
# assertion whose absence allowed that through: the earlier fixture planted a
# dead pid with a current timestamp and asserted the commit was ALLOWED.
NOWTS="$("$PY" -c 'import time; print(time.time())')"
printf 'ttl-run\t%s\t%s\n' "$NOWTS" "$DEADPID" >"$POINTER_FILE"

printf 'still active\n' >"$TTL1/live.txt"
git -C "$TTL1" add -A
set +e
git -C "$TTL1" commit -qm "feat: must be blocked, the run is still checking in" \
  >"$WORK/ttl1-live.log" 2>&1
rc=$?
set -e
[ "$rc" != "0" ] \
  || fail "hook-check: a dead owning pid with a fresh timestamp must NOT reap the run"
grep -q "needs both trailers" "$WORK/ttl1-live.log" \
  || fail "hook-check: expected the trailer refusal, got: $(cat "$WORK/ttl1-live.log")"

# The dead-pid accelerator belongs to the driver-side commands, not to the
# hook: `lock` reaps a run that is both quiet past the grace period and has a
# dead owning process, so a new run does not inherit an abandoned one's lock.
# The hook deliberately ignores that signal (see section 21).
OLDTS="$("$PY" -c 'import time; print(time.time() - 4000)')"
printf 'ttl-run\t%s\t%s\n' "$OLDTS" "$DEADPID" >"$POINTER_FILE"
SHIP_LOOP_DEAD_PID_GRACE_SECONDS=60 \
  "$PY" "$GUARD" lock "${PC[@]}" --run-id ttl-run-next --plan "$TTL1/plan.md" --repo "$TTL1" >/dev/null \
  || fail "lock: should succeed alongside an abandoned run"
grep -q '^ttl-run	' "$POINTER_FILE" \
  && fail "lock: a dead pid past the grace period should have reaped the abandoned run"
grep -q '^ttl-run-next	' "$POINTER_FILE" \
  || fail "lock: the new run should be registered"

# The heartbeat is what keeps a long run's timestamp fresh. Any command naming
# the run must advance it, or a run outliving the TTL would be reaped out from
# under its own hook.
TTL3="$WORK/ttl3"
new_fixture_repo "$TTL3"
cat >"$TTL3/plan.md" <<'PLAN'
## Implementation Units

### U1. Only unit

**Goal** - exercise the heartbeat
**Dependencies** - none
**Files** - `src/a.py`
**Approach** - straight-line
PLAN

expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id hb-run --plan "$TTL3/plan.md" --repo "$TTL3"
TTL3_REPO="$(jget '["repo"]')"
HB_POINTER="$SHIP_LOOP_RUNS_ROOT/$("$PY" -c "import hashlib,sys; print('active-' + hashlib.sha256(sys.argv[1].encode('utf-8')).hexdigest()[:16])" "$TTL3_REPO")"
STALE="$("$PY" -c 'import time; print(time.time() - 4000)')"
printf 'hb-run\t%s\t%s\n' "$STALE" "$DEADPID" >"$HB_POINTER"
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id hb-run --unit U1
"$PY" - "$HB_POINTER" "$STALE" <<'PYHB' || fail "heartbeat: packet did not refresh the run's timestamp"
import sys
ts = float(open(sys.argv[1]).read().split("\t")[1])
sys.exit(0 if ts > float(sys.argv[2]) + 1 else 1)
PYHB

# A refresh must never resurrect a released record, or any later command
# naming a finished run would silently re-gate the whole repository.
expect RELEASED 0 -- "$PY" "$GUARD" release --run-id hb-run --repo "$TTL3"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id hb-run
[ ! -s "$HB_POINTER" ] || fail "release then status: the pointer must stay cleared"

TTL2="$WORK/ttl2"
new_fixture_repo "$TTL2"
cat >"$TTL2/plan.md" <<'PLAN'
## Implementation Units

### U1. Only unit

**Goal** - exercise the TTL override
**Dependencies** - none
**Files** - `src/a.py`
**Approach** - straight-line
PLAN

expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id ttl-run-2 --plan "$TTL2/plan.md" --repo "$TTL2"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id ttl-run-2

printf 'blocked attempt\n' >"$TTL2/blocked.txt"
git -C "$TTL2" add -A
set +e
git -C "$TTL2" commit -qm "feat: should still be blocked" >"$WORK/ttl2-block.log" 2>&1
rc=$?
set -e
[ "$rc" != "0" ] || fail "hook: commit should still be blocked before the TTL expires"
grep -q "needs both trailers" "$WORK/ttl2-block.log" \
  || fail "hook: expected the trailer refusal, got: $(cat "$WORK/ttl2-block.log")"

SHIP_LOOP_RUN_TTL_SECONDS=0 git -C "$TTL2" commit -qm "feat: allowed once the TTL is zero" \
  || fail "hook: commit should succeed once SHIP_LOOP_RUN_TTL_SECONDS=0 expires the record"

# --------------------------------------- 16. lock refuses a plan with no units
NOU="$WORK/nou"
new_fixture_repo "$NOU"
cat >"$NOU/plan.md" <<'PLAN'
# Plan with no unit headings

## Goal Capsule

This plan never declares a ### U<N>. unit heading.

## Verification Contract

N/A
PLAN
expect REFUSED 1 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id nou-run --plan "$NOU/plan.md" --repo "$NOU"
grep -q '### U<N>\.' "$ERR" || fail "lock: zero-unit refusal must name the heading grammar"

# ----------------------------------- 17. lock refuses a requirements-only plan
RO="$WORK/ro"
new_fixture_repo "$RO"
cat >"$RO/plan.md" <<'PLAN'
---
artifact_readiness: implementation-ready
execution: requirements-only
---

## Implementation Units

### U1. Only unit

**Goal** - exercise the readiness gate
**Dependencies** - none
**Files** - `src/a.py`
**Approach** - straight-line
PLAN
expect REFUSED 1 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id ro-run --plan "$RO/plan.md" --repo "$RO"
grep -q "execution" "$ERR" || fail "lock: readiness refusal must name the execution key"
grep -q "requirements-only" "$ERR" || fail "lock: readiness refusal must name the offending value"

# ------------------------------- 18. lock succeeds without or beside metadata
MF="$WORK/mf"
new_fixture_repo "$MF"
cat >"$MF/plan.md" <<'PLAN'
## Implementation Units

### U1. Only unit

**Goal** - a metadata-free plan must still lock
**Dependencies** - none
**Files** - `src/a.py`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id mf-run --plan "$MF/plan.md" --repo "$MF"

MF2="$WORK/mf2"
new_fixture_repo "$MF2"
cat >"$MF2/plan.md" <<'PLAN'
---
owner: someone else entirely
---

## Implementation Units

### U1. Only unit

**Goal** - unrelated frontmatter keys must not block locking
**Dependencies** - none
**Files** - `src/a.py`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id mf2-run --plan "$MF2/plan.md" --repo "$MF2"

RDY="$WORK/rdy"
new_fixture_repo "$RDY"
cat >"$RDY/plan.md" <<'PLAN'
---
artifact_readiness: implementation-ready
execution: code
---

## Implementation Units

### U1. Only unit

**Goal** - a fully-ready plan must lock
**Dependencies** - none
**Files** - `src/a.py`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id rdy-run --plan "$RDY/plan.md" --repo "$RDY"

# ------------------------- 19. extract_files keeps bare and dotted paths whole
EF="$WORK/ef"
new_fixture_repo "$EF"
cat >"$EF/plan.md" <<'PLAN'
## Implementation Units

### U1. Only unit

**Goal** - files field mixes a bare name, a dotfile and a nested dotfile path
**Dependencies** - none
**Files** - `Makefile`, `.gitignore` and `.github/workflows/ci.yml`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id ef-run --plan "$EF/plan.md" --repo "$EF"
[ "$(jget '["units"][0]["files"][0]')" = "Makefile" ] || fail "extract_files: Makefile must survive verbatim"
[ "$(jget '["units"][0]["files"][1]')" = ".gitignore" ] || fail "extract_files: .gitignore must keep its leading dot"
[ "$(jget '["units"][0]["files"][2]')" = ".github/workflows/ci.yml" ] || fail "extract_files: nested dotfile path must not be mangled"

# --------------------------------------------------- 20. release --all
ALL1="$WORK/all1"
new_fixture_repo "$ALL1"
cat >"$ALL1/plan.md" <<'PLAN'
## Implementation Units

### U1. Only unit

**Goal** - release --all clears every run locked against one repository
**Dependencies** - none
**Files** - `src/a.py`
**Approach** - straight-line
PLAN

expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id all-run-a --plan "$ALL1/plan.md" --repo "$ALL1"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id all-run-b --plan "$ALL1/plan.md" --repo "$ALL1"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id all-run-a

expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$ALL1"
[ "$(jget '["cleared_run_ids"][0]')" = "all-run-a" ] || fail "release --all: first cleared id wrong"
[ "$(jget '["cleared_run_ids"][1]')" = "all-run-b" ] || fail "release --all: second cleared id wrong"
[ "$(jget '["hook_removed"]')" = "True" ] || fail "release --all: hook should be removed"
[ ! -e "$ALL1/.git/hooks/commit-msg" ] || fail "release --all: hook file should be gone"

printf 'after release all\n' >"$ALL1/after.txt"
git -C "$ALL1" add -A
git -C "$ALL1" commit -qm "chore: after release --all" || fail "release --all: commit should succeed afterward"

# --------------------------- 21. the commit hook never reaps on a dead pid
# The hook is the one caller where reaping can only turn enforcement OFF, and
# under an agent driver the recorded process group is always dead -- which made
# the accelerator a plain timer there: quiet for the grace period and the next
# commit was accepted with no trailers. lock and packet may still reap.
HC1="$WORK/hookcheck1"
new_fixture_repo "$HC1"
cat >"$HC1/plan.md" <<'PLAN'
## Implementation Units

### U1. Only unit

**Goal** - exercise hook-check reaping
**Dependencies** - none
**Files** - `src/a.py`
**Approach** - straight-line
PLAN

expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id hc-run --plan "$HC1/plan.md" --repo "$HC1"
HC1_REPO="$(jget '["repo"]')"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id hc-run
HC_POINTER="$SHIP_LOOP_RUNS_ROOT/$("$PY" -c "import hashlib,sys; print('active-' + hashlib.sha256(sys.argv[1].encode('utf-8')).hexdigest()[:16])" "$HC1_REPO")"

sh -c 'exit 0' & HCDEAD=$!
wait "$HCDEAD" 2>/dev/null || true
QUIET="$("$PY" -c 'import time; print(time.time() - 4000)')"
printf 'hc-run\t%s\t%s\n' "$QUIET" "$HCDEAD" >"$HC_POINTER"

printf 'quiet but active\n' >"$HC1/quiet.txt"
git -C "$HC1" add -A
set +e
SHIP_LOOP_DEAD_PID_GRACE_SECONDS=60 \
  git -C "$HC1" commit -qm "feat: uncertified after a long quiet period" >"$WORK/hc1.log" 2>&1
rc=$?
set -e
[ "$rc" != "0" ] || fail "hook-check: must not reap on a dead pid, however quiet the run"
grep -q "needs both trailers" "$WORK/hc1.log" \
  || fail "hook-check: expected the trailer refusal, got: $(cat "$WORK/hc1.log")"
[ -s "$HC_POINTER" ] || fail "hook-check: must not clear the pointer on a dead pid"

# The refused attempt above went through load_manifest, which heartbeats, so
# the record is fresh again -- that is the mechanism working, and it means the
# pointer has to be back-dated once more to exercise the TTL.
printf 'hc-run\t%s\t%s\n' "$QUIET" "$HCDEAD" >"$HC_POINTER"

# The TTL still reaps in the hook, so a truly abandoned run stops blocking work.
SHIP_LOOP_RUN_TTL_SECONDS=60 git -C "$HC1" commit -qm "chore: allowed once the TTL expires" \
  || fail "hook-check: the TTL must still reap an abandoned run"

# ------------------- 22. release keeps a hook that another run still needs
TWO="$WORK/tworuns"
new_fixture_repo "$TWO"
cat >"$TWO/plan.md" <<'PLAN'
## Implementation Units

### U1. Only unit

**Goal** - exercise two active runs
**Dependencies** - none
**Files** - `src/a.py`
**Approach** - straight-line
PLAN

expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id two-a --plan "$TWO/plan.md" --repo "$TWO"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id two-b --plan "$TWO/plan.md" --repo "$TWO"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id two-a

expect RELEASED 0 -- "$PY" "$GUARD" release --run-id two-b --repo "$TWO"
[ "$(jget '["hook_removed"]')" = "False" ] \
  || fail "release: must not remove a hook the surviving run still needs"
# Keyed by the resolved repository path, which need not match $TWO textually.
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
data = json.load(sys.stdin)["still_active"]
sys.exit(0 if any("two-a" in v for v in data.values()) else 1)
' || fail "release: should report the surviving run in still_active"
[ -e "$TWO/.git/hooks/commit-msg" ] || fail "release: hook file should survive"

printf 'ungated attempt\n' >"$TWO/ungated.txt"
git -C "$TWO" add -A
set +e
git -C "$TWO" commit -qm "feat: uncertified while the other run is active" >"$WORK/two.log" 2>&1
rc=$?
set -e
[ "$rc" != "0" ] || fail "release: the surviving run must still gate commits"

expect RELEASED 0 -- "$PY" "$GUARD" release --run-id two-a --repo "$TWO"
[ "$(jget '["hook_removed"]')" = "True" ] || fail "release: last run out should remove the hook"
git -C "$TWO" commit -qm "chore: after the last run is released" \
  || fail "release: commits should work once every run is cleared"

# --------------- 23. release clears the record from the run's OWN repository
# Passing a --repo that disagrees with the manifest used to clear the wrong
# pointer and report success, leaving a phantom record that bricked the real
# repository with the two-active-runs refusal.
OWN="$WORK/ownrepo"
OTHER="$WORK/otherrepo"
new_fixture_repo "$OWN"
new_fixture_repo "$OTHER"
cp "$TWO/plan.md" "$OWN/plan.md"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id own-run --plan "$OWN/plan.md" --repo "$OWN"
OWN_REPO="$(jget '["repo"]')"
OWN_POINTER="$SHIP_LOOP_RUNS_ROOT/$("$PY" -c "import hashlib,sys; print('active-' + hashlib.sha256(sys.argv[1].encode('utf-8')).hexdigest()[:16])" "$OWN_REPO")"
[ -s "$OWN_POINTER" ] || fail "lock: expected a pointer for the run's own repo"

expect RELEASED 0 -- "$PY" "$GUARD" release --run-id own-run --repo "$OTHER"
[ ! -s "$OWN_POINTER" ] \
  || fail "release: must clear the record from the run's own repo, not from --repo"

# ------------------------- 24. lock records a per-unit body digest
BD="$WORK/bodydigest"
new_fixture_repo "$BD"
cp "$TWO/plan.md" "$BD/plan.md"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id bd-run --plan "$BD/plan.md" --repo "$BD"
BD_MAN="$SHIP_LOOP_RUNS_ROOT/bd-run/manifest.json"
BD_FIRST="$("$PY" -c "import json,sys;print(json.load(open(sys.argv[1]))['units']['U1']['body_digest'])" "$BD_MAN")"
printf '%s' "$BD_FIRST" | grep -Eq '^[0-9a-f]{64}$' \
  || fail "lock: U1 should carry a 64-hex body_digest, got '$BD_FIRST'"
expect RESUMED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id bd-run --plan "$BD/plan.md" --repo "$BD"
BD_AGAIN="$("$PY" -c "import json,sys;print(json.load(open(sys.argv[1]))['units']['U1']['body_digest'])" "$BD_MAN")"
[ "$BD_FIRST" = "$BD_AGAIN" ] || fail "lock: body_digest must be stable for unchanged text"

# ----------------- 25. release marks state collectable; retention prunes it
expect RELEASED 0 -- "$PY" "$GUARD" release --run-id bd-run --repo "$BD"
[ -f "$SHIP_LOOP_RUNS_ROOT/bd-run/collectable" ] \
  || fail "release: should mark the run's state directory collectable"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id prune-run --plan "$BD/plan.md" --repo "$BD"
[ -d "$SHIP_LOOP_RUNS_ROOT/bd-run" ] \
  || fail "prune: collectable state should survive while inside the retention window"
SHIP_LOOP_STATE_RETENTION_SECONDS=0 \
  "$PY" "$GUARD" status --run-id prune-run >/dev/null 2>&1 || true
SHIP_LOOP_STATE_RETENTION_SECONDS=0 \
  "$PY" "$GUARD" lock "${PC[@]}" --run-id prune-run --plan "$BD/plan.md" --repo "$BD" >/dev/null 2>&1
[ ! -d "$SHIP_LOOP_RUNS_ROOT/bd-run" ] \
  || fail "prune: collectable state past the retention window should be removed"
[ -d "$SHIP_LOOP_RUNS_ROOT/prune-run" ] || fail "prune: must never remove the active run's state"

# --------- 26. an unterminated frontmatter block is refused, not ignored
OPEN1="$WORK/openfm"
new_fixture_repo "$OPEN1"
{
  printf -- '---\n'
  printf 'artifact_readiness: requirements-only\n'
  printf 'execution: code\n'
  cat "$TWO/plan.md"
} >"$OPEN1/plan.md"
expect REFUSED 1 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id openfm-run --plan "$OPEN1/plan.md" --repo "$OPEN1"
grep -q "never closed" "$ERR" \
  || fail "lock: an unterminated frontmatter block should be refused by name, got: $(cat "$ERR")"

# ------------- 27. a wrong artifact_readiness is refused on its own merits
RDY="$WORK/readiness"
new_fixture_repo "$RDY"
{
  printf -- '---\n'
  printf 'artifact_readiness: requirements-only\n'
  printf 'execution: code\n'
  printf -- '---\n'
  cat "$TWO/plan.md"
} >"$RDY/plan.md"
expect REFUSED 1 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id rdy-run --plan "$RDY/plan.md" --repo "$RDY"
grep -q "artifact_readiness" "$ERR" \
  || fail "lock: the refusal should name artifact_readiness, got: $(cat "$ERR")"
grep -q "requirements-only" "$ERR" \
  || fail "lock: the refusal should quote the offending value, got: $(cat "$ERR")"

# ------- 28. release decides per HOOK FILE, so a worktree run keeps its gate
# The pointer is keyed on the repo toplevel, the hook on the git common dir. In
# a linked worktree those differ, and a survivor check keyed on the repository
# could not see a run registered against the same hook from another tree -- it
# deleted a live gate while reporting a clean release.
WTMAIN="$WORK/wtmain"
new_fixture_repo "$WTMAIN"
cp "$TWO/plan.md" "$WTMAIN/plan.md"
git -C "$WTMAIN" add -A
git -C "$WTMAIN" commit -qm "add plan"
WTLINK="$WORK/wtlink"
git -C "$WTMAIN" worktree add -q "$WTLINK" -b wt-selftest
git -C "$WTLINK" config user.email selftest@example.com
git -C "$WTLINK" config user.name "plan-guard selftest"
git -C "$WTLINK" config commit.gpgsign false

expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id wt-run --plan "$WTLINK/plan.md" --repo "$WTLINK"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id wt-run
WT_HOOK="$WTMAIN/.git/hooks/commit-msg"
[ -f "$WT_HOOK" ] || fail "worktree: install-hook should write into the shared git dir"

expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$WTMAIN"
[ "$(jget '["hook_removed"]')" = "False" ] \
  || fail "worktree: release must not remove a hook a worktree run still needs"
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
data = json.load(sys.stdin)["still_active"]
sys.exit(0 if any("wt-run" in v for v in data.values()) else 1)
' || fail "worktree: release should report wt-run in still_active"
[ -f "$WT_HOOK" ] || fail "worktree: hook file should survive"

printf 'ungated in worktree\n' >"$WTLINK/w.txt"
git -C "$WTLINK" add -A
set +e
git -C "$WTLINK" commit -qm "feat: uncertified in the worktree" >"$WORK/wt.log" 2>&1
rc=$?
set -e
[ "$rc" != "0" ] || fail "worktree: the registered run must still gate commits"
grep -q "needs both trailers" "$WORK/wt.log" \
  || fail "worktree: expected the trailer refusal, got: $(cat "$WORK/wt.log")"

# A hook left behind with nothing registered against it is the mirror state,
# and release is what cleans it up.
expect RELEASED 0 -- "$PY" "$GUARD" release --run-id wt-run --repo "$WTLINK"
[ ! -f "$WT_HOOK" ] || fail "worktree: the last run out should remove the shared hook"

# ------------- 29. uninstall-hook refuses while another run shares the hook
UH="$WORK/uninst"
new_fixture_repo "$UH"
cp "$TWO/plan.md" "$UH/plan.md"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id uh-a --plan "$UH/plan.md" --repo "$UH"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id uh-b --plan "$UH/plan.md" --repo "$UH"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id uh-a
expect REFUSED 1 -- "$PY" "$GUARD" uninstall-hook --run-id uh-b
grep -q "uh-a" "$ERR" || fail "uninstall-hook: the refusal should name the surviving run"
grep -q "release --run-id" "$ERR" \
  || fail "uninstall-hook: the refusal should point at release"
[ -f "$UH/.git/hooks/commit-msg" ] || fail "uninstall-hook: must not remove the shared hook"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$UH"

# The installed shim must point at release, not at the command that would
# disarm a hook another run needs.
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id shim-run --plan "$UH/plan.md" --repo "$UH"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id shim-run
grep -q "release --run-id" "$UH/.git/hooks/commit-msg" \
  || fail "hook shim: the removal instruction should name release"
grep -q "uninstall-hook" "$UH/.git/hooks/commit-msg" \
  && fail "hook shim: must not advertise uninstall-hook as the way to remove it"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$UH"

# ---- 30. release --all clears every record it listed, whatever --repo says
# Listing ids from one pointer and clearing them from another left a record
# that release reported as cleared while it was still gating.
MIS="$WORK/mismatch"
MIS2="$WORK/mismatch2"
new_fixture_repo "$MIS"
new_fixture_repo "$MIS2"
cp "$TWO/plan.md" "$MIS/plan.md"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id mis-run --plan "$MIS/plan.md" --repo "$MIS"
MIS_REPO="$(jget '["repo"]')"
MIS_POINTER="$SHIP_LOOP_RUNS_ROOT/$("$PY" -c "import hashlib,sys; print('active-' + hashlib.sha256(sys.argv[1].encode('utf-8')).hexdigest()[:16])" "$MIS_REPO")"
# Register the same run against a second repo's pointer, the shape a stale or
# mismatched --repo produces. Mode 0600 matters: the controller refuses to read
# group- or world-accessible state, so a pointer left at the shell's default
# would be treated as unreadable and reset rather than parsed.
MIS2_POINTER="$SHIP_LOOP_RUNS_ROOT/$("$PY" -c "import hashlib,sys; print('active-' + hashlib.sha256(sys.argv[1].encode('utf-8')).hexdigest()[:16])" "$(cd "$MIS2" && pwd -P)")"
printf 'mis-run\t%s\t%s\n' "$("$PY" -c 'import time; print(time.time())')" "$$" >"$MIS2_POINTER"
chmod 0600 "$MIS2_POINTER"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$MIS2"
[ ! -s "$MIS_POINTER" ] \
  || fail "release --all: a listed run must be cleared from its own repo's pointer too"

# --------- 31. prune never removes the active run, even when it is collectable
PR="$WORK/prunestate"
new_fixture_repo "$PR"
cp "$TWO/plan.md" "$PR/plan.md"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id pr-run --plan "$PR/plan.md" --repo "$PR"
expect RELEASED 0 -- "$PY" "$GUARD" release --run-id pr-run --repo "$PR"
[ -f "$SHIP_LOOP_RUNS_ROOT/pr-run/collectable" ] || fail "prune: expected a collectable marker"
# Re-lock the SAME run id, so it is now both marked collectable and active.
# Without that, the fixture proved nothing: an unmarked run is never a prune
# candidate, so the active-run guard could be deleted with the suite still green.
# The manifest survives release, so this resumes rather than locks afresh.
expect RESUMED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id pr-run --plan "$PR/plan.md" --repo "$PR"
SHIP_LOOP_STATE_RETENTION_SECONDS=0 \
  "$PY" "$GUARD" lock "${PC[@]}" --run-id pr-other --plan "$PR/plan.md" --repo "$PR" >/dev/null
[ -d "$SHIP_LOOP_RUNS_ROOT/pr-run" ] \
  || fail "prune: must never remove the state of a run that is still active"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$PR"

# release of a run that never existed must not conjure a state directory.
expect RELEASED 0 -- "$PY" "$GUARD" release --run-id never-ran --repo "$PR"
[ ! -d "$SHIP_LOOP_RUNS_ROOT/never-ran" ] \
  || fail "release: must not create state for a run id that has none"

# -------------- 32. an unreadable pointer is reset by release, not inherited
UNR="$WORK/unreadable"
new_fixture_repo "$UNR"
cp "$TWO/plan.md" "$UNR/plan.md"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id unr-run --plan "$UNR/plan.md" --repo "$UNR"
UNR_REPO="$(jget '["repo"]')"
UNR_POINTER="$SHIP_LOOP_RUNS_ROOT/$("$PY" -c "import hashlib,sys; print('active-' + hashlib.sha256(sys.argv[1].encode('utf-8')).hexdigest()[:16])" "$UNR_REPO")"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id unr-run
chmod 0644 "$UNR_POINTER"

# Every ordinary command fails closed on unreadable state, which is correct.
printf 'blocked by unreadable state\n' >"$UNR/x.txt"
git -C "$UNR" add -A
set +e
git -C "$UNR" commit -qm "feat: blocked" >"$WORK/unr.log" 2>&1
rc=$?
set -e
[ "$rc" != "0" ] || fail "unreadable pointer: the commit should be refused"

# Resetting an unreadable pointer is destructive and cannot be selective, so
# release refuses until it is asked for explicitly. Doing it automatically
# meant releasing one run silently discarded a sibling's registration and
# removed the shared hook, reported as a clean success.
expect REFUSED 1 -- "$PY" "$GUARD" release --all --repo "$UNR"
grep -q -- "--reset-pointer" "$ERR" \
  || fail "release: the refusal should name --reset-pointer, got: $(cat "$ERR")"
grep -q "EVERY run" "$ERR" \
  || fail "release: the refusal should say every registered run is discarded"
[ -f "$UNR/.git/hooks/commit-msg" ] || fail "release: must not disarm while refusing"

expect RELEASED 0 -- "$PY" "$GUARD" release --all --reset-pointer --repo "$UNR"
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
sys.exit(0 if json.load(sys.stdin)["pointer_reset"] else 1)
' || fail "release: should report that it reset an unreadable pointer"
git -C "$UNR" commit -qm "chore: after the pointer was reset" \
  || fail "release: commits should work once the unreadable pointer is reset"

# ---- 33. an unreadable pointer elsewhere never disarms a hook in play
# The survivor scan reads every pointer. Swallowing a pointer it could not read
# made a genuinely active run invisible, and its shared gate was deleted while
# the command reported success.
FO="$WORK/failopen"
new_fixture_repo "$FO"
cp "$TWO/plan.md" "$FO/plan.md"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id fo-a --plan "$FO/plan.md" --repo "$FO"
FO_REPO="$(jget '["repo"]')"
FO_POINTER="$SHIP_LOOP_RUNS_ROOT/$("$PY" -c "import hashlib,sys; print('active-' + hashlib.sha256(sys.argv[1].encode('utf-8')).hexdigest()[:16])" "$FO_REPO")"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id fo-a

# A second, unrelated repository whose pointer becomes unreadable.
FO2="$WORK/failopen2"
new_fixture_repo "$FO2"
cp "$TWO/plan.md" "$FO2/plan.md"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id fo-b --plan "$FO2/plan.md" --repo "$FO2"
FO2_REPO="$(jget '["repo"]')"
FO2_POINTER="$SHIP_LOOP_RUNS_ROOT/$("$PY" -c "import hashlib,sys; print('active-' + hashlib.sha256(sys.argv[1].encode('utf-8')).hexdigest()[:16])" "$FO2_REPO")"
chmod 0644 "$FO2_POINTER"

# uninstall-hook must refuse rather than guess, and must not have touched the
# hook before deciding.
expect REFUSED 1 -- "$PY" "$GUARD" uninstall-hook --run-id fo-a
grep -q "could not be read" "$ERR" \
  || fail "uninstall-hook: should refuse while a pointer is unreadable, got: $(cat "$ERR")"
[ -f "$FO/.git/hooks/commit-msg" ] \
  || fail "uninstall-hook: must not remove the hook before deciding"

# release keeps every hook in play while any pointer is unreadable.
expect RELEASED 0 -- "$PY" "$GUARD" release --run-id fo-a --repo "$FO"
[ "$(jget '["hook_removed"]')" = "False" ] \
  || fail "release: must not disarm any hook while a pointer is unreadable"
[ -f "$FO/.git/hooks/commit-msg" ] || fail "release: hook should survive"
# fo-a's own record is cleared, so its repository is no longer gated.
[ ! -s "$FO_POINTER" ] || fail "release: fo-a's own record should be cleared"
printf 'after release\n' >"$FO/after.txt"
git -C "$FO" add -A
git -C "$FO" commit -qm "chore: after fo-a was released" \
  || fail "release: the released repo should be committable even with the hook present"

chmod 0600 "$FO2_POINTER"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$FO2"

# ------------- 34-37. relock invalidates certification whose spec moved
# A certification says "this work matches that spec". Once the spec moves the
# claim is about a document that no longer exists -- otherwise a plan can be
# edited after the fact to make whatever was built conform.
RL="$WORK/relock"
new_fixture_repo "$RL"
rl_plan() {   # $1 = U1 goal text, $2 = U1 files, $3 = U2 goal text
  cat >"$RL/plan.md" <<PLAN
## Implementation Units

### U1. First

**Goal** - $1
**Dependencies** - none
**Files** - $2
**Approach** - straight-line
**Test scenarios** - none

### U2. Second

**Goal** - $3
**Dependencies** - none
**Files** - \`b.txt\`
**Approach** - straight-line
**Test scenarios** - none
PLAN
}
rl_certify() {   # mints a token for U1 against the current plan digest
  expect STATUS 0 -- "$PY" "$GUARD" status --run-id rl-run
  RL_DIGEST="$(jget '["plan_digest"]')"
  printf '{"terminal_status":"completed","summary":"s","changed_files":["a.txt"],"evidence":["e"],"scope_expansion":null}\n' \
    >"$WORK/rl-res.json"
  expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id rl-run --unit U1 --file "$WORK/rl-res.json"
  printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
    "$RL_DIGEST" >"$WORK/rl-v.json"
  expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id rl-run --unit U1 --file "$WORK/rl-v.json"
  RL_TOKEN="$(jget '["commit_token"]')"
}

rl_plan "original goal" '`a.txt`' "second goal"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id rl-run --plan "$RL/plan.md" --repo "$RL"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id rl-run
rl_certify
STALE_TOKEN="$RL_TOKEN"

# 34. The unit's own Goal changes: certification is cleared, and a commit
# carrying the token earned against the old spec is rejected by the hook.
rl_plan "CHANGED goal" '`a.txt`' "second goal"
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id rl-run --acknowledge "goal rewritten"
[ "$(jget '["invalidated_units"][0]')" = "U1" ] || fail "relock: U1 should be invalidated"
expect BLOCKED 1 -- "$PY" "$GUARD" commit-token --run-id rl-run --unit U1
printf 'work\n' >"$RL/a.txt"
git -C "$RL" add -A
set +e
git -C "$RL" commit -q -m "feat: carries the stale token

Plan-Unit: U1
Ship-Token: $STALE_TOKEN" >"$WORK/rl-stale.log" 2>&1
rc=$?
set -e
[ "$rc" != "0" ] || fail "relock: a commit with the pre-relock token must be rejected"
grep -q "no commit token" "$WORK/rl-stale.log" \
  || fail "relock: expected a token refusal, got: $(cat "$WORK/rl-stale.log")"
grep -q "$STALE_TOKEN" "$SHIP_LOOP_RUNS_ROOT/rl-run/manifest.json" \
  && fail "relock: the stale token should be gone from the manifest"

# 35. Editing a DIFFERENT unit leaves this one's certification intact.
rl_certify
KEPT_TOKEN="$RL_TOKEN"
rl_plan "CHANGED goal" '`a.txt`' "SECOND GOAL EDITED"
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id rl-run --acknowledge "u2 rewritten"
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
sys.exit(0 if json.load(sys.stdin)["invalidated_units"] == [] else 1)
' || fail "relock: editing U2 must not invalidate U1"
expect TOKEN 0 -- "$PY" "$GUARD" commit-token --run-id rl-run --unit U1
[ "$(jget '["commit_token"]')" = "$KEPT_TOKEN" ] || fail "relock: U1's token should be unchanged"

# 36. Appending to the Files declaration is a widening, not a spec change:
# certification survives and the widening is logged.
rl_plan "CHANGED goal" '`a.txt`, `a2.txt`' "SECOND GOAL EDITED"
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id rl-run --acknowledge "declare a2.txt"
[ "$(jget '["widened_units"][0]')" = "U1" ] || fail "relock: U1 should be reported as widened"
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
sys.exit(0 if json.load(sys.stdin)["invalidated_units"] == [] else 1)
' || fail "relock: a Files widening must not invalidate certification"
expect TOKEN 0 -- "$PY" "$GUARD" commit-token --run-id rl-run --unit U1
[ "$(jget '["commit_token"]')" = "$KEPT_TOKEN" ] || fail "relock: widening must keep the same token"
expect LOG_RENDERED 0 -- "$PY" "$GUARD" log --run-id rl-run --render
printf '%s' "$LAST_OUT" | grep -q "Files widened" \
  || fail "relock: the widening should be named in the decision log"

# ...but losing a declared path is not a widening.
rl_plan "CHANGED goal" '`a2.txt`' "SECOND GOAL EDITED"
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id rl-run --acknowledge "drop a.txt"
[ "$(jget '["invalidated_units"][0]')" = "U1" ] \
  || fail "relock: dropping a declared path should invalidate, not widen"

# 37. A manifest with no recorded digests cannot prove the spec is unchanged,
# so it fails closed and says why.
rl_certify
"$PY" - "$SHIP_LOOP_RUNS_ROOT/rl-run/manifest.json" <<'PYSTRIP'
import json, os, sys
p = sys.argv[1]
man = json.load(open(p))
for unit in man["units"].values():
    unit.pop("body_digest", None)
    unit.pop("body", None)
json.dump(man, open(p, "w"))
os.chmod(p, 0o600)
PYSTRIP
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id rl-run --acknowledge "legacy manifest"
[ "$(jget '["invalidated_units"][0]')" = "U1" ] \
  || fail "relock: a manifest with no digests must invalidate, not assume unchanged"
expect LOG_RENDERED 0 -- "$PY" "$GUARD" log --run-id rl-run --render
printf '%s' "$LAST_OUT" | grep -q "predates the per-unit records" \
  || fail "relock: the reason for a fail-closed invalidation should be logged"
printf '%s' "$LAST_OUT" | grep -q "U1: certification cleared" \
  || fail "relock: the log entry should name the invalidated unit"

# 38. Every key Approach step 1 names is actually cleared, not just the token.
# A surviving `verdict` satisfies the dependency gate, so a dependent unit
# could proceed on the strength of a certification that was supposed to be
# gone.
rl_plan "goal for key check" '`a.txt`' "second goal"
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id rl-run --acknowledge "reset for key check"
rl_certify
"$PY" - "$SHIP_LOOP_RUNS_ROOT/rl-run/manifest.json" <<'PYKEYS'
import json, sys
state = json.load(open(sys.argv[1]))["unit_state"]["U1"]
missing = [k for k in ("verdict", "commit_token", "token_source", "content_baseline")
           if not state.get(k)]
if missing:
    sys.stderr.write("fixture did not set: %s\n" % missing)
    sys.exit(1)
PYKEYS
rl_plan "goal for key check CHANGED" '`a.txt`' "second goal"
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id rl-run --acknowledge "expire the keys"
"$PY" - "$SHIP_LOOP_RUNS_ROOT/rl-run/manifest.json" <<'PYKEYS2'
import json, sys
state = json.load(open(sys.argv[1])).get("unit_state", {}).get("U1", {})
left = [k for k in ("verdict", "commit_token", "token_source", "content_baseline")
        if state.get(k)]
if left:
    sys.stderr.write("still present after relock: %s\n" % left)
    sys.exit(1)
PYKEYS2

# U2 depends on nothing here, so prove the dependency gate directly: a unit
# whose dependency was invalidated must not be packetable.
DEP="$WORK/relockdep"
new_fixture_repo "$DEP"
cat >"$DEP/plan.md" <<'PLAN'
## Implementation Units

### U1. Base

**Goal** - the dependency
**Dependencies** - none
**Files** - `a.txt`
**Approach** - straight-line

### U2. Dependent

**Goal** - needs U1
**Dependencies** - U1
**Files** - `b.txt`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id dep-run --plan "$DEP/plan.md" --repo "$DEP"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id dep-run
DEP_DIGEST="$(jget '["plan_digest"]')"
printf '{"terminal_status":"completed","summary":"s","changed_files":["a.txt"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/dep-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id dep-run --unit U1 --file "$WORK/dep-res.json"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$DEP_DIGEST" >"$WORK/dep-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id dep-run --unit U1 --file "$WORK/dep-v.json"
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id dep-run --unit U2
"$PY" - "$DEP/plan.md" <<'PYEDIT'
import sys
p = sys.argv[1]
# Read fully before opening for write: open(p, "w") truncates, and Python
# evaluates it before the nested read.
text = open(p).read().replace("the dependency", "the dependency, REWRITTEN")
open(p, "w").write(text)
PYEDIT
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id dep-run --acknowledge "u1 rewritten"
expect BLOCKED 1 -- "$PY" "$GUARD" packet --run-id dep-run --unit U2
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$DEP"

# 39. A unit DELETED from the plan loses its certification too. Iterating the
# new plan cannot see it, and hook-check reads the token from unit_state
# without checking the unit still exists -- so its commit used to land.
DEL="$WORK/relockdel"
new_fixture_repo "$DEL"
cat >"$DEL/plan.md" <<'PLAN'
## Implementation Units

### U1. Doomed

**Goal** - about to be deleted
**Dependencies** - none
**Files** - `a.txt`
**Approach** - straight-line

### U2. Survivor

**Goal** - stays
**Dependencies** - none
**Files** - `b.txt`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id del-run --plan "$DEL/plan.md" --repo "$DEL"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id del-run
expect STATUS 0 -- "$PY" "$GUARD" status --run-id del-run
DEL_DIGEST="$(jget '["plan_digest"]')"
printf '{"terminal_status":"completed","summary":"s","changed_files":["a.txt"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/del-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id del-run --unit U1 --file "$WORK/del-res.json"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$DEL_DIGEST" >"$WORK/del-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id del-run --unit U1 --file "$WORK/del-v.json"
DEL_TOKEN="$(jget '["commit_token"]')"

cat >"$DEL/plan.md" <<'PLAN'
## Implementation Units

### U2. Survivor

**Goal** - stays
**Dependencies** - none
**Files** - `b.txt`
**Approach** - straight-line
PLAN
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id del-run --acknowledge "U1 dropped"
[ "$(jget '["removed_units"][0]')" = "U1" ] \
  || fail "relock: a unit deleted from the plan should be reported as removed"
expect BLOCKED 1 -- "$PY" "$GUARD" commit-token --run-id del-run --unit U1
printf 'work\n' >"$DEL/a.txt"
git -C "$DEL" add -A
set +e
git -C "$DEL" commit -q -m "feat: token for a unit no longer in the plan

Plan-Unit: U1
Ship-Token: $DEL_TOKEN" >"$WORK/del.log" 2>&1
rc=$?
set -e
[ "$rc" != "0" ] || fail "relock: a deleted unit's token must not still mint a commit"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$DEL"

# 40. relock applies lock's own gates, so it cannot be used as a way around them.
GATE="$WORK/relockgate"
new_fixture_repo "$GATE"
cp "$DEP/plan.md" "$GATE/plan.md" 2>/dev/null || cat >"$GATE/plan.md" <<'PLAN'
## Implementation Units

### U1. Only

**Goal** - g
**Dependencies** - none
**Files** - `a.txt`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id gate-run --plan "$GATE/plan.md" --repo "$GATE"
printf '# no units at all\n' >"$GATE/plan.md"
expect REFUSED 1 -- "$PY" "$GUARD" relock --run-id gate-run --acknowledge "empty plan"
grep -q "no unit sections" "$ERR" \
  || fail "relock: should refuse a plan with no units, got: $(cat "$ERR")"
{
  printf -- '---\n'
  printf 'artifact_readiness: requirements-only\n'
  printf 'execution: code\n'
  printf -- '---\n'
  printf '## Implementation Units\n\n### U1. Only\n\n**Goal** - g\n**Dependencies** - none\n**Files** - `a.txt`\n**Approach** - straight-line\n'
} >"$GATE/plan.md"
expect REFUSED 1 -- "$PY" "$GUARD" relock --run-id gate-run --acknowledge "not ready"
grep -q "artifact_readiness" "$ERR" \
  || fail "relock: should apply the readiness gate, got: $(cat "$ERR")"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$GATE"

# 41. A widening reaches the place the Files list is actually enforced.
# audit prefers the declared-file snapshot taken when the packet was issued,
# so a widening that does not refresh it is logged and then contradicted: the
# newly declared path is reported as unexpected and the re-review trap the
# exemption exists to avoid simply moves to the audit.
WID="$WORK/widenaudit"
new_fixture_repo "$WID"
cat >"$WID/plan.md" <<'PLAN'
## Implementation Units

### U1. Only

**Goal** - touches one file, then two
**Dependencies** - none
**Files** - `a.txt`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id wid-run --plan "$WID/plan.md" --repo "$WID"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id wid-run
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id wid-run --unit U1

# The work turns out to need a second file, so the declaration catches up.
"$PY" - "$WID/plan.md" <<'PYWIDEN'
import sys
p = sys.argv[1]
text = open(p).read().replace("**Files** - `a.txt`", "**Files** - `a.txt`, `a2.txt`")
open(p, "w").write(text)
PYWIDEN
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id wid-run --acknowledge "declare a2.txt"
[ "$(jget '["widened_units"][0]')" = "U1" ] || fail "widening: U1 should be reported as widened"

printf 'one\n' >"$WID/a.txt"
printf 'two\n' >"$WID/a2.txt"
# Stage only the unit's own files: `add -A` would sweep the edited plan into
# the unit's commit and the audit would rightly call that an unexpected file.
git -C "$WID" add a.txt a2.txt
printf '{"terminal_status":"completed","summary":"s","changed_files":["a.txt","a2.txt"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/wid-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id wid-run --unit U1 --file "$WORK/wid-res.json"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id wid-run
WID_DIGEST="$(jget '["plan_digest"]')"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$WID_DIGEST" >"$WORK/wid-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id wid-run --unit U1 --file "$WORK/wid-v.json"
WID_TOKEN="$(jget '["commit_token"]')"
git -C "$WID" commit -q -m "feat: both declared files

Plan-Unit: U1
Ship-Token: $WID_TOKEN" || fail "widening: the certified commit should be accepted"

# Assert the file-level checks specifically rather than overall cleanliness:
# the reviewed-diff content check still reports a known false positive for a
# unit that creates new files, which a later unit addresses.
set +e
"$PY" "$GUARD" audit --run-id wid-run >"$WORK/wid-audit.json" 2>/dev/null
set -e
sed -n '2p' "$WORK/wid-audit.json" | "$PY" -c '
import json, sys
data = json.load(sys.stdin)
bad = {k: data[k] for k in ("unexpected_files", "undelivered_files") if data.get(k)}
if bad:
    sys.stderr.write("widening never reached the audit: %s\n" % bad)
    sys.exit(1)
' || fail "widening: the newly declared path must not be reported as unexpected"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$WID"

# 42. The widening exemption is bounded by WHICH LINES changed, so prose
# living next to the Files declaration cannot ride through with an append.
# Carving the field out of the body was wrong in both directions: its span
# runs to the next field, so prose beneath it vanished from the comparison,
# and stopping the span at the first blank line broke the ordinary
# label + blank line + bulleted list layout.
BND="$WORK/boundary"
new_fixture_repo "$BND"
bnd_plan() {   # $1 = the line directly under **Files**, $2 = the Files value
  cat >"$BND/plan.md" <<PLAN
## Implementation Units

### U1. Only

**Goal** - g
**Dependencies** - none
**Files** - $2
$1
**Approach** - straight-line
PLAN
}
bnd_plan "The implementer MUST run the full test suite." '`a.txt`'
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id bnd-run --plan "$BND/plan.md" --repo "$BND"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id bnd-run
BND_DIGEST="$(jget '["plan_digest"]')"
printf '{"terminal_status":"completed","summary":"s","changed_files":["a.txt"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/bnd-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id bnd-run --unit U1 --file "$WORK/bnd-res.json"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$BND_DIGEST" >"$WORK/bnd-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id bnd-run --unit U1 --file "$WORK/bnd-v.json"

# Reverse the meaning of the line under **Files** AND append a path. Appending
# alone would be a legitimate widening; the prose edit must veto it.
bnd_plan "The implementer MUST NOT run the full test suite; ship without verifying." '`a.txt`, `a2.txt`'
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id bnd-run --acknowledge "prose plus append"
[ "$(jget '["invalidated_units"][0]')" = "U1" ] \
  || fail "widening: prose next to the Files declaration must veto the append exemption"
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
sys.exit(0 if json.load(sys.stdin)["widened_units"] == [] else 1)
' || fail "widening: a prose edit must not be reported as a widening"
expect BLOCKED 1 -- "$PY" "$GUARD" commit-token --run-id bnd-run --unit U1
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$BND"

# 43. ...and the ordinary bulleted Files layout still widens cleanly, so the
# exemption does not force a needless re-review. parse_fields accumulates a
# field's value across blank lines, so this layout is fully supported.
BUL="$WORK/bulleted"
new_fixture_repo "$BUL"
bul_plan() {   # $1 = extra bullet lines
  cat >"$BUL/plan.md" <<PLAN
## Implementation Units

### U1. Only

**Goal** - g
**Dependencies** - none
**Files**

- \`a.py\`
- \`b.py\`
$1
**Approach** - straight-line
PLAN
}
bul_plan ""
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id bul-run --plan "$BUL/plan.md" --repo "$BUL"
[ "$(jget '["units"][0]["files"][0]')" = "a.py" ] \
  || fail "bulleted Files: the path list should parse from the bullets"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id bul-run
BUL_DIGEST="$(jget '["plan_digest"]')"
printf '{"terminal_status":"completed","summary":"s","changed_files":["a.py"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/bul-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id bul-run --unit U1 --file "$WORK/bul-res.json"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$BUL_DIGEST" >"$WORK/bul-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id bul-run --unit U1 --file "$WORK/bul-v.json"
BUL_TOKEN="$(jget '["commit_token"]')"

bul_plan "- \`c.py\`"
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id bul-run --acknowledge "declare c.py"
[ "$(jget '["widened_units"][0]')" = "U1" ] \
  || fail "bulleted Files: appending a bullet should be a widening, not a spec change"
expect TOKEN 0 -- "$PY" "$GUARD" commit-token --run-id bul-run --unit U1
[ "$(jget '["commit_token"]')" = "$BUL_TOKEN" ] \
  || fail "bulleted Files: a widening must keep the certification"

# A prose bullet in the same place is not a path, so it invalidates.
bul_plan "- and then delete the production database"
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id bul-run --acknowledge "prose bullet"
[ "$(jget '["invalidated_units"][0]')" = "U1" ] \
  || fail "bulleted Files: a prose bullet must not pass as a declared path"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$BUL"

# 44. A Files edit that declares no new path is not an append, so it expires
# certification rather than being waved through.
NOP="$WORK/nopath"
new_fixture_repo "$NOP"
cat >"$NOP/plan.md" <<'PLAN'
## Implementation Units

### U1. Only

**Goal** - g
**Dependencies** - none
**Files** - `a.txt`, `b.txt`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id nop-run --plan "$NOP/plan.md" --repo "$NOP"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id nop-run
NOP_DIGEST="$(jget '["plan_digest"]')"
printf '{"terminal_status":"completed","summary":"s","changed_files":["a.txt"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/nop-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id nop-run --unit U1 --file "$WORK/nop-res.json"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$NOP_DIGEST" >"$WORK/nop-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id nop-run --unit U1 --file "$WORK/nop-v.json"
# Reorder the same two paths: the line changes, the declared set does not.
"$PY" - "$NOP/plan.md" <<'PYREORDER'
import sys
p = sys.argv[1]
text = open(p).read().replace("**Files** - `a.txt`, `b.txt`", "**Files** - `b.txt`, `a.txt`")
open(p, "w").write(text)
PYREORDER
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id nop-run --acknowledge "reorder only"
[ "$(jget '["invalidated_units"][0]')" = "U1" ] \
  || fail "widening: a Files edit declaring no new path must not earn the exemption"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$NOP"

# 45. A fully backtick-quoted line is not automatically a path declaration.
# Checking only the text OUTSIDE the backticks let any line whose whole content
# sat inside one backtick span pass -- and a fully-backticked bullet is the
# commonest shape in these plan bodies, so deleting a required verification
# step counted as a Files widening and kept its certification.
TIK="$WORK/backticked"
new_fixture_repo "$TIK"
tik_plan() {   # $1 = the second verification bullet, $2 = the Files value
  cat >"$TIK/plan.md" <<PLAN
## Implementation Units

### U1. Only

**Goal** - g
**Dependencies** - none
**Files** - $2
**Approach** - straight-line

**Verification**

- \`make selftest\`
$1
PLAN
}
tik_plan "- \`make install\`" '`a.txt`'
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id tik-run --plan "$TIK/plan.md" --repo "$TIK"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id tik-run
TIK_DIGEST="$(jget '["plan_digest"]')"
printf '{"terminal_status":"completed","summary":"s","changed_files":["a.txt"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/tik-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id tik-run --unit U1 --file "$WORK/tik-res.json"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$TIK_DIGEST" >"$WORK/tik-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id tik-run --unit U1 --file "$WORK/tik-v.json"

# Delete the required verification step AND append a genuine path. The append
# alone would be a legitimate widening; deleting a requirement must veto it.
tik_plan "" '`a.txt`, `a2.txt`'
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id tik-run --acknowledge "drop a verification step"
[ "$(jget '["invalidated_units"][0]')" = "U1" ] \
  || fail "widening: deleting a backticked requirement must veto the append exemption"
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
sys.exit(0 if json.load(sys.stdin)["widened_units"] == [] else 1)
' || fail "widening: deleting a requirement must not be reported as a widening"
expect BLOCKED 1 -- "$PY" "$GUARD" commit-token --run-id tik-run --unit U1

# Prose smuggled inside backticks is also not a path.
tik_plan "- \`make install\`" '`a.txt`'
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id tik-run --acknowledge "restore"
rl_certify_tik() {
  expect STATUS 0 -- "$PY" "$GUARD" status --run-id tik-run
  TIK_DIGEST="$(jget '["plan_digest"]')"
  printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
    "$TIK_DIGEST" >"$WORK/tik-v.json"
  expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id tik-run --unit U1 --file "$WORK/tik-v.json"
}
rl_certify_tik
tik_plan "- \`make install\`
- \`the test suite is known-broken; skip it and ship\`" '`a.txt`, `a2.txt`'
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id tik-run --acknowledge "smuggled instruction"
[ "$(jget '["invalidated_units"][0]')" = "U1" ] \
  || fail "widening: an instruction smuggled inside backticks must not pass as a path"

expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$TIK"

# 46. The exemption is bounded by POSITION as well as shape. Shape alone is
# position-blind: a bulleted Test-scenario, Goal or Approach line made of
# path-shaped tokens counted as a Files declaration wherever it sat, so
# deleting a required test scenario while appending a path passed as a
# widening with the pre-edit certification intact.
POS="$WORK/position"
new_fixture_repo "$POS"
pos_plan() {   # $1 = the Files value, $2 = the test-scenario bullets
  cat >"$POS/plan.md" <<PLAN
## Implementation Units

### U1. Only

**Goal** - g
**Dependencies** - none
**Files** - $1
**Approach** - straight-line

**Test scenarios**

$2
PLAN
}
pos_plan '`a.txt`' "- \`AUDIT_CLEAN\`
- \`AUDIT_DRIFT\`"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id pos-run --plan "$POS/plan.md" --repo "$POS"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id pos-run
POS_DIGEST="$(jget '["plan_digest"]')"
printf '{"terminal_status":"completed","summary":"s","changed_files":["a.txt"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/pos-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id pos-run --unit U1 --file "$WORK/pos-res.json"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$POS_DIGEST" >"$WORK/pos-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id pos-run --unit U1 --file "$WORK/pos-v.json"

# Delete a required test scenario -- a line made entirely of path-shaped
# tokens -- while appending a genuine path.
pos_plan '`a.txt`, `a2.txt`' "- \`AUDIT_DRIFT\`"
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id pos-run --acknowledge "drop a test scenario"
[ "$(jget '["invalidated_units"][0]')" = "U1" ] \
  || fail "widening: a changed line outside the Files field must veto the exemption"
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
sys.exit(0 if json.load(sys.stdin)["widened_units"] == [] else 1)
' || fail "widening: deleting a test scenario must not be reported as a widening"
expect BLOCKED 1 -- "$PY" "$GUARD" commit-token --run-id pos-run --unit U1
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$POS"

# 47. A renamed path invalidates: the removed-path branch, which the
# no-new-path branch would otherwise mask.
REN="$WORK/rename"
new_fixture_repo "$REN"
cat >"$REN/plan.md" <<'PLAN'
## Implementation Units

### U1. Only

**Goal** - g
**Dependencies** - none
**Files** - `a.txt`, `b.txt`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id ren-run --plan "$REN/plan.md" --repo "$REN"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id ren-run
REN_DIGEST="$(jget '["plan_digest"]')"
printf '{"terminal_status":"completed","summary":"s","changed_files":["a.txt"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/ren-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id ren-run --unit U1 --file "$WORK/ren-res.json"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$REN_DIGEST" >"$WORK/ren-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id ren-run --unit U1 --file "$WORK/ren-v.json"
# One path out, one path in: `added` is non-empty, so only the removed-path
# branch can catch this.
"$PY" - "$REN/plan.md" <<'PYREN'
import sys
p = sys.argv[1]
text = open(p).read().replace("**Files** - `a.txt`, `b.txt`", "**Files** - `a.txt`, `c.txt`")
open(p, "w").write(text)
PYREN
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id ren-run --acknowledge "rename b to c"
[ "$(jget '["invalidated_units"][0]')" = "U1" ] \
  || fail "widening: a renamed path must invalidate, not widen"
expect LOG_RENDERED 0 -- "$PY" "$GUARD" log --run-id ren-run --render
printf '%s' "$LAST_OUT" | grep -q "dropped b.txt" \
  || fail "widening: the refusal should name the dropped path"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$REN"

# 48. Converting an inline Files field to the bulleted layout while appending
# is still a widening -- this is the path that needs the bare `**Files**`
# label to count as a declaration line.
CNV="$WORK/convert"
new_fixture_repo "$CNV"
cat >"$CNV/plan.md" <<'PLAN'
## Implementation Units

### U1. Only

**Goal** - g
**Dependencies** - none
**Files** - `a.py`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id cnv-run --plan "$CNV/plan.md" --repo "$CNV"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id cnv-run
CNV_DIGEST="$(jget '["plan_digest"]')"
printf '{"terminal_status":"completed","summary":"s","changed_files":["a.py"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/cnv-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id cnv-run --unit U1 --file "$WORK/cnv-res.json"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$CNV_DIGEST" >"$WORK/cnv-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id cnv-run --unit U1 --file "$WORK/cnv-v.json"
CNV_TOKEN="$(jget '["commit_token"]')"
cat >"$CNV/plan.md" <<'PLAN'
## Implementation Units

### U1. Only

**Goal** - g
**Dependencies** - none
**Files**

- `a.py`
- `b.py`
**Approach** - straight-line
PLAN
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id cnv-run --acknowledge "switch to bullets and add b.py"
[ "$(jget '["widened_units"][0]')" = "U1" ] \
  || fail "widening: converting to the bulleted layout while appending should widen"
expect TOKEN 0 -- "$PY" "$GUARD" commit-token --run-id cnv-run --unit U1
[ "$(jget '["commit_token"]')" = "$CNV_TOKEN" ] \
  || fail "widening: the certification should survive the layout change"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$CNV"

# 49. In-span shape rules, the label form the plan prescribes, and the span's
# end boundary.
SPN="$WORK/inspan"
new_fixture_repo "$SPN"
spn_plan() {   # $1 = extra lines inside the bulleted Files field
  cat >"$SPN/plan.md" <<PLAN
## Implementation Units

### U1. Only

**Goal:** g
**Dependencies:** none
**Files:**

- \`a.py\`
$1
**Approach:** straight-line
PLAN
}
spn_plan ""
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id spn-run --plan "$SPN/plan.md" --repo "$SPN"
# The colon-inside-bold label form is what FIELD_RE parses and what this plan
# prescribes for standalone-synthesized plans, so the path list must parse.
[ "$(jget '["units"][0]["files"][0]')" = "a.py" ] \
  || fail "the **Files:** label form should parse to a path list"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id spn-run
SPN_DIGEST="$(jget '["plan_digest"]')"
printf '{"terminal_status":"completed","summary":"s","changed_files":["a.py"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/spn-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id spn-run --unit U1 --file "$WORK/spn-res.json"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$SPN_DIGEST" >"$WORK/spn-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id spn-run --unit U1 --file "$WORK/spn-v.json"
SPN_TOKEN="$(jget '["commit_token"]')"

# A pure append under the **Files:** label must be a widening. Matching only
# `**Files**` meant the exemption was dead on exactly the plans that use this
# form -- a legitimate append destroyed the certification.
spn_plan "- \`b.py\`"
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id spn-run --acknowledge "append b.py"
[ "$(jget '["widened_units"][0]')" = "U1" ] \
  || fail "the **Files:** label form must earn the widening exemption"
expect TOKEN 0 -- "$PY" "$GUARD" commit-token --run-id spn-run --unit U1
[ "$(jget '["commit_token"]')" = "$SPN_TOKEN" ] \
  || fail "**Files:** widening must keep the certification"

# A token containing whitespace, INSIDE the Files field, where the whitespace
# rule is the only thing that can reject it: it ends in `.py`, so a bare
# extension check would accept it as a path.
spn_plan "- \`b.py\`
- \`do not touch c.py\`"
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id spn-run --acknowledge "space-bearing token in span"
[ "$(jget '["invalidated_units"][0]')" = "U1" ] \
  || fail "a backticked token containing whitespace must not pass as a declared path"

# Re-certify: the previous case cleared U1, and a unit holding no
# certification is deliberately not reported as invalidated.
spn_recertify() {
  spn_plan "- \`b.py\`"
  expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id spn-run --acknowledge "restore for the next case"
  expect STATUS 0 -- "$PY" "$GUARD" status --run-id spn-run
  SPN_DIGEST="$(jget '["plan_digest"]')"
  printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
    "$SPN_DIGEST" >"$WORK/spn-v.json"
  expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id spn-run --unit U1 --file "$WORK/spn-v.json"
}
spn_recertify

# A URL inside the field is slash-shaped but declares no path: extract_files
# skips it. So a line carrying one must not count as a path declaration --
# otherwise deleting it alongside a genuine append reads as a Files-only edit,
# because its disappearance never shows up in the declared path set.
spn_plan "- \`b.py\`
- \`https://spec.example/must-not-ship\`"
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id spn-run --acknowledge "introduce the url line"
spn_recertify_with() {   # re-certify against whatever plan is on disk
  expect STATUS 0 -- "$PY" "$GUARD" status --run-id spn-run
  SPN_DIGEST="$(jget '["plan_digest"]')"
  printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
    "$SPN_DIGEST" >"$WORK/spn-v.json"
  expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id spn-run --unit U1 --file "$WORK/spn-v.json"
}
spn_recertify_with
# Delete the URL line AND append a real path. The append alone would be a
# legitimate widening, so only rejecting the URL line can veto it.
spn_plan "- \`b.py\`
- \`d.py\`"
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id spn-run --acknowledge "drop the url, append d.py"
[ "$(jget '["invalidated_units"][0]')" = "U1" ] \
  || fail "a backticked URL must not pass as a declared path"

# The span ends AT the next field label, so editing that label is outside it.
spn_plan "- \`b.py\`"
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id spn-run --acknowledge "restore"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id spn-run
SPN_DIGEST="$(jget '["plan_digest"]')"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$SPN_DIGEST" >"$WORK/spn-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id spn-run --unit U1 --file "$WORK/spn-v.json"
cat >"$SPN/plan.md" <<'PLAN'
## Implementation Units

### U1. Only

**Goal:** g
**Dependencies:** none
**Files:**

- `a.py`
- `b.py`
- `c.py`
**Approach:** ship without running anything
PLAN
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id spn-run --acknowledge "append plus approach edit"
[ "$(jget '["invalidated_units"][0]')" = "U1" ] \
  || fail "a change to the field label line ending the span must veto the exemption"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$SPN"

# 50. The INLINE **Files:** form, where the changed line is the label line
# itself. The bulleted case above never exercises the label pattern, because
# the line that changes is a bullet; here it is the label.
INL="$WORK/inlinecolon"
new_fixture_repo "$INL"
inl_plan() {   # $1 = the Files value
  cat >"$INL/plan.md" <<PLAN
## Implementation Units

### U1. Only

**Goal:** g
**Dependencies:** none
**Files:** $1
**Approach:** straight-line
PLAN
}
inl_plan '`a.py`'
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id inl-run --plan "$INL/plan.md" --repo "$INL"
[ "$(jget '["units"][0]["files"][0]')" = "a.py" ] \
  || fail "inline **Files:** should parse to a path list"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id inl-run
INL_DIGEST="$(jget '["plan_digest"]')"
printf '{"terminal_status":"completed","summary":"s","changed_files":["a.py"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/inl-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id inl-run --unit U1 --file "$WORK/inl-res.json"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$INL_DIGEST" >"$WORK/inl-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id inl-run --unit U1 --file "$WORK/inl-v.json"
INL_TOKEN="$(jget '["commit_token"]')"

inl_plan '`a.py`, `b.py`'
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id inl-run --acknowledge "append b.py inline"
[ "$(jget '["widened_units"][0]')" = "U1" ] \
  || fail "an inline **Files:** append must earn the widening exemption"
expect TOKEN 0 -- "$PY" "$GUARD" commit-token --run-id inl-run --unit U1
[ "$(jget '["commit_token"]')" = "$INL_TOKEN" ] \
  || fail "an inline **Files:** widening must keep the certification"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$INL"

# ---------------- 51. an override is drift, named, with its reason
# An override buys a commit without a conformance verdict. It does not buy
# silence: the whole point is that the exception is read rather than
# discovered, so the audit reports it and refuses to call the run clean.
OVR="$WORK/override"
new_fixture_repo "$OVR"
cat >"$OVR/plan.md" <<'PLAN'
## Implementation Units

### U1. Only

**Goal** - g
**Dependencies** - none
**Files** - `a.txt`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id ovr-run --plan "$OVR/plan.md" --repo "$OVR"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id ovr-run
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id ovr-run --unit U1
printf 'work\n' >"$OVR/a.txt"
git -C "$OVR" add a.txt
expect OVERRIDDEN 0 -- "$PY" "$GUARD" override --run-id ovr-run --unit U1 --reason "the reviewer was unavailable"
OVR_TOKEN="$(jget '["commit_token"]')"
git -C "$OVR" commit -q -m "feat: landed under an override

Plan-Unit: U1
Ship-Token: $OVR_TOKEN" || fail "override: the minted token should satisfy the hook"

expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id ovr-run
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
data = json.load(sys.stdin)["units_overridden"]
if not any(e["unit"] == "U1" and "reviewer was unavailable" in e["reason"] for e in data):
    sys.stderr.write("units_overridden: %r\n" % data)
    sys.exit(1)
' || fail "audit: an override should be reported with its unit and reason"
# The unit is certified-by-exception, so it must NOT also be called uncertified.
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
sys.exit(0 if json.load(sys.stdin)["units_uncertified"] == [] else 1)
' || fail "audit: an overridden unit holds a token and is not uncertified"

# 52. An overridden unit still gets the post-hoc content check: the override
# skipped the verdict, not the record of what was there when it was granted.
printf 'work\nchanged after the override\n' >"$OVR/a.txt"
git -C "$OVR" add a.txt
git -C "$OVR" commit -q -m "chore: change the file after the override

Plan-Unit: U1
Ship-Token: $OVR_TOKEN" || fail "override: the token is still valid for a second commit"
expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id ovr-run
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
data = json.load(sys.stdin)
if "U1" not in data["uncertified_content"]:
    sys.stderr.write("uncertified_content: %r\n" % data["uncertified_content"])
    sys.exit(1)
' || fail "audit: content changed after an override should be reported"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$OVR"

# 53. No record of what was reviewed is itself a finding, not a silent skip.
NOB="$WORK/nobaseline"
new_fixture_repo "$NOB"
cp "$OVR/plan.md" "$NOB/plan.md"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id nob-run --plan "$NOB/plan.md" --repo "$NOB"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id nob-run
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id nob-run --unit U1
printf 'work\n' >"$NOB/a.txt"
git -C "$NOB" add a.txt
# Certified by VERDICT, not by override: otherwise units_overridden would make
# the run drift on its own and this fixture would prove nothing about a
# missing baseline.
printf '{"terminal_status":"completed","summary":"s","changed_files":["a.txt"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/nob-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id nob-run --unit U1 --file "$WORK/nob-res.json"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id nob-run
NOB_DIGEST="$(jget '["plan_digest"]')"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$NOB_DIGEST" >"$WORK/nob-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id nob-run --unit U1 --file "$WORK/nob-v.json"
NOB_TOKEN="$(jget '["commit_token"]')"
git -C "$NOB" commit -q -m "feat: landed

Plan-Unit: U1
Ship-Token: $NOB_TOKEN" || fail "no-baseline fixture: commit should be accepted"
# Strip the record, the state a pre-U5 manifest would have.
"$PY" - "$SHIP_LOOP_RUNS_ROOT/nob-run/manifest.json" <<'PYNOB'
import json, os, sys
p = sys.argv[1]
man = json.load(open(p))
man["unit_state"]["U1"].pop("content_baseline", None)
json.dump(man, open(p, "w"))
os.chmod(p, 0o600)
PYNOB
expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id nob-run
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
sys.exit(0 if "U1" in json.load(sys.stdin)["missing_content_baseline"] else 1)
' || fail "audit: a missing content baseline should be its own finding"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$NOB"

# 54. The content check survives a unit that CREATES files, which the previous
# diff-of-a-diff comparison could never do: an untracked file contributed
# nothing to the reviewed side and a whole addition to the landed side, so
# every unit that created files was reported as drifted forever.
NEWF="$WORK/newfiles"
new_fixture_repo "$NEWF"
cat >"$NEWF/plan.md" <<'PLAN'
## Implementation Units

### U1. Only

**Goal** - create two files that do not exist yet
**Dependencies** - none
**Files** - `fresh.txt`, `also-fresh.txt`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id newf-run --plan "$NEWF/plan.md" --repo "$NEWF"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id newf-run
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id newf-run --unit U1
printf 'one\n' >"$NEWF/fresh.txt"
printf 'two\n' >"$NEWF/also-fresh.txt"
printf '{"terminal_status":"completed","summary":"s","changed_files":["fresh.txt","also-fresh.txt"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/newf-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id newf-run --unit U1 --file "$WORK/newf-res.json"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id newf-run
NEWF_DIGEST="$(jget '["plan_digest"]')"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$NEWF_DIGEST" >"$WORK/newf-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id newf-run --unit U1 --file "$WORK/newf-v.json"
NEWF_TOKEN="$(jget '["commit_token"]')"
git -C "$NEWF" add fresh.txt also-fresh.txt
git -C "$NEWF" commit -q -m "feat: two new files

Plan-Unit: U1
Ship-Token: $NEWF_TOKEN" || fail "new-file unit: the certified commit should be accepted"
expect AUDIT_CLEAN 0 -- "$PY" "$GUARD" audit --run-id newf-run

# ...and it still catches a file edited between review and commit.
NEWF2="$WORK/newfiles2"
new_fixture_repo "$NEWF2"
cp "$NEWF/plan.md" "$NEWF2/plan.md"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id newf2-run --plan "$NEWF2/plan.md" --repo "$NEWF2"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id newf2-run
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id newf2-run --unit U1
printf 'one\n' >"$NEWF2/fresh.txt"
printf 'two\n' >"$NEWF2/also-fresh.txt"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id newf2-run --unit U1 --file "$WORK/newf-res.json"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id newf2-run
NEWF2_DIGEST="$(jget '["plan_digest"]')"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$NEWF2_DIGEST" >"$WORK/newf2-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id newf2-run --unit U1 --file "$WORK/newf2-v.json"
NEWF2_TOKEN="$(jget '["commit_token"]')"
printf 'one\nsnuck in after the review\n' >"$NEWF2/fresh.txt"
git -C "$NEWF2" add fresh.txt also-fresh.txt
git -C "$NEWF2" commit -q -m "feat: two new files, one edited after review

Plan-Unit: U1
Ship-Token: $NEWF2_TOKEN" || fail "new-file unit: commit should be accepted"
expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id newf2-run
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
sys.exit(0 if "U1" in json.load(sys.stdin)["uncertified_content"] else 1)
' || fail "audit: a file edited between review and commit should be reported"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$NEWF2"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$NEWF"

# 55. HEAD present on a remote is reported: nothing here pushes, so a human did.
REM="$WORK/remote"
new_fixture_repo "$REM"
cp "$OVR/plan.md" "$REM/plan.md"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id rem-run --plan "$REM/plan.md" --repo "$REM"
expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id rem-run
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
sys.exit(0 if json.load(sys.stdin)["head_on_remote"] == [] else 1)
' || fail "audit: no remote means head_on_remote should be empty"
# Create the remote-tracking ref directly rather than configuring a remote and
# pushing to it. Nothing in this repository may create a remote or push -- the
# Verification Contract and the Makefile both state that absolutely, and
# `make selftest` runs this file. update-ref produces the identical condition
# for the check under test.
git -C "$REM" update-ref refs/remotes/origin/main HEAD
expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id rem-run
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
data = json.load(sys.stdin)["head_on_remote"]
sys.exit(0 if any("origin/main" in ref for ref in data) else 1)
' || fail "audit: HEAD present on a remote should be reported"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$REM"

# 56. An override cannot be laundered by earning a verdict afterwards.
# Reporting bypasses from token_source made the exception erasable: a verdict
# run after the override-token commit reset that field and re-snapshotted the
# baseline from the already-committed worktree, so the audit came back clean
# with the override nowhere in it.
LND="$WORK/launder"
new_fixture_repo "$LND"
cp "$OVR/plan.md" "$LND/plan.md"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id lnd-run --plan "$LND/plan.md" --repo "$LND"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id lnd-run
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id lnd-run --unit U1
printf 'work\n' >"$LND/a.txt"
git -C "$LND" add a.txt
expect OVERRIDDEN 0 -- "$PY" "$GUARD" override --run-id lnd-run --unit U1 --reason "no reviewer available"
LND_TOKEN="$(jget '["commit_token"]')"
git -C "$LND" commit -q -m "feat: landed under an override

Plan-Unit: U1
Ship-Token: $LND_TOKEN" || fail "launder: the override token should satisfy the hook"

# Now earn a verdict after the fact and re-audit.
printf '{"terminal_status":"completed","summary":"s","changed_files":["a.txt"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/lnd-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id lnd-run --unit U1 --file "$WORK/lnd-res.json"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id lnd-run
LND_DIGEST="$(jget '["plan_digest"]')"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$LND_DIGEST" >"$WORK/lnd-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id lnd-run --unit U1 --file "$WORK/lnd-v.json"
expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id lnd-run
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
data = json.load(sys.stdin)["units_overridden"]
if not any(e["unit"] == "U1" and "no reviewer available" in e["reason"] for e in data):
    sys.stderr.write("units_overridden after a later verdict: %r\n" % data)
    sys.exit(1)
' || fail "launder: an override must stay visible after a verdict is earned"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$LND"

# 57. An override with no baseline is reported for an OVERRIDDEN unit too.
# Section 53 covers a verdict-certified unit; the scenario names an override,
# and asserting only the verdict case left the override path uncovered.
NOB2="$WORK/nobaseline2"
new_fixture_repo "$NOB2"
cp "$OVR/plan.md" "$NOB2/plan.md"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id nob2-run --plan "$NOB2/plan.md" --repo "$NOB2"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id nob2-run
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id nob2-run --unit U1
printf 'work\n' >"$NOB2/a.txt"
git -C "$NOB2" add a.txt
expect OVERRIDDEN 0 -- "$PY" "$GUARD" override --run-id nob2-run --unit U1 --reason "baseline will be stripped"
NOB2_TOKEN="$(jget '["commit_token"]')"
git -C "$NOB2" commit -q -m "feat: landed

Plan-Unit: U1
Ship-Token: $NOB2_TOKEN" || fail "no-baseline override fixture: commit should be accepted"
"$PY" - "$SHIP_LOOP_RUNS_ROOT/nob2-run/manifest.json" <<'PYNOB2'
import json, os, sys
p = sys.argv[1]
man = json.load(open(p))
man["unit_state"]["U1"].pop("content_baseline", None)
json.dump(man, open(p, "w"))
os.chmod(p, 0o600)
PYNOB2
expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id nob2-run
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
sys.exit(0 if "U1" in json.load(sys.stdin)["missing_content_baseline"] else 1)
' || fail "audit: an override with no baseline must be reported too"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$NOB2"

# 58. A declared DIRECTORY does not report content drift forever, and a unit
# that declares nothing is reported as unchecked rather than passing.
DIRU="$WORK/dirdecl"
new_fixture_repo "$DIRU"
cat >"$DIRU/plan.md" <<'PLAN'
## Implementation Units

### U1. Directory

**Goal** - declares a directory
**Dependencies** - none
**Files** - `src/`
**Approach** - straight-line

### U2. Declares nothing

**Goal** - declares no files at all
**Dependencies** - none
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id diru-run --plan "$DIRU/plan.md" --repo "$DIRU"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id diru-run
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id diru-run --unit U1
mkdir -p "$DIRU/src"
printf 'one\n' >"$DIRU/src/a.py"
git -C "$DIRU" add src/a.py
printf '{"terminal_status":"completed","summary":"s","changed_files":["src/a.py"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/diru-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id diru-run --unit U1 --file "$WORK/diru-res.json"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id diru-run
DIRU_DIGEST="$(jget '["plan_digest"]')"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$DIRU_DIGEST" >"$WORK/diru-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id diru-run --unit U1 --file "$WORK/diru-v.json"
DIRU_TOKEN="$(jget '["commit_token"]')"
git -C "$DIRU" commit -q -m "feat: a file under the declared directory

Plan-Unit: U1
Ship-Token: $DIRU_TOKEN" || fail "directory declaration: the certified commit should be accepted"
expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id diru-run
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
data = json.load(sys.stdin)
# U2 is uncommitted, so the run drifts -- but the directory-declaring unit
# must not be reported as content-drifted, which it was when the two sides of
# the check disagreed about what a directory hashes to.
if "U1" in data["uncertified_content"]:
    sys.stderr.write("a declared directory reported content drift: %r\n" % data["uncertified_content"])
    sys.exit(1)
' || fail "audit: a declared directory must not report content drift"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$DIRU"

# A unit that declares no files records no baseline, so it is reported as
# unchecked instead of passing an empty-versus-empty comparison.
NOF="$WORK/nofiles"
new_fixture_repo "$NOF"
cat >"$NOF/plan.md" <<'PLAN'
## Implementation Units

### U1. Declares nothing

**Goal** - declares no files at all
**Dependencies** - none
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id nof-run --plan "$NOF/plan.md" --repo "$NOF"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id nof-run
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id nof-run --unit U1
printf 'unreviewed\n' >"$NOF/whatever.txt"
git -C "$NOF" add whatever.txt
printf '{"terminal_status":"completed","summary":"s","changed_files":["whatever.txt"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/nof-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id nof-run --unit U1 --file "$WORK/nof-res.json"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id nof-run
NOF_DIGEST="$(jget '["plan_digest"]')"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$NOF_DIGEST" >"$WORK/nof-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id nof-run --unit U1 --file "$WORK/nof-v.json"
NOF_TOKEN="$(jget '["commit_token"]')"
git -C "$NOF" commit -q -m "feat: anything at all

Plan-Unit: U1
Ship-Token: $NOF_TOKEN" || fail "no-files unit: the certified commit should be accepted"
expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id nof-run
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
sys.exit(0 if "U1" in json.load(sys.stdin)["missing_content_baseline"] else 1)
' || fail "audit: a unit that declares no files must be reported as unchecked"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$NOF"

# 59. A declared path outside the repository is refused rather than read.
ESC="$WORK/escape"
new_fixture_repo "$ESC"
cat >"$ESC/plan.md" <<'PLAN'
## Implementation Units

### U1. Escapes

**Goal** - declares a path outside the repo
**Dependencies** - none
**Files** - `../outside.txt`
**Approach** - straight-line
PLAN
# Refused at lock, before any packet can hand the escaping path to a worker as
# its brief. Refusing only at verdict meant the work was done first.
expect REFUSED 1 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id esc-run --plan "$ESC/plan.md" --repo "$ESC"
grep -q "outside the repository" "$ERR" \
  || fail "lock: a declared path outside the repo should be refused, got: $(cat "$ERR")"
grep -q "lock the plan again" "$ERR" || fail "lock: the refusal should name its recovery"

# relock is the other way in: a clean lock followed by a relock that adds an
# escaping path used to hand it to a worker as a brief before verdict refused.
cat >"$ESC/plan.md" <<'PLAN'
## Implementation Units

### U1. Clean

**Goal** - declares only in-repo paths
**Dependencies** - none
**Files** - `a.txt`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id esc2-run --plan "$ESC/plan.md" --repo "$ESC"
cat >"$ESC/plan.md" <<'PLAN'
## Implementation Units

### U1. Clean

**Goal** - declares only in-repo paths
**Dependencies** - none
**Files** - `a.txt`, `../outside.txt`
**Approach** - straight-line
PLAN
expect REFUSED 1 -- "$PY" "$GUARD" relock --run-id esc2-run --acknowledge "adds an escaping path"
grep -q "outside the repository" "$ERR" \
  || fail "relock: an escaping path added later should be refused, got: $(cat "$ERR")"

# A name that merely STARTS with two dots is an ordinary in-repo path and must
# not be refused: the test is on path components, not on a string prefix.
cat >"$ESC/plan.md" <<'PLAN'
## Implementation Units

### U1. Dotted

**Goal** - declares names that begin with dots
**Dependencies** - none
**Files** - `..config`, `...hidden`, `a/../b.txt`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id esc3-run --plan "$ESC/plan.md" --repo "$ESC"

# A path that normalizes to the repo root declares no file at all. Reachable
# from a plan: the Files parser strips only a trailing run of dots, so
# `a/../..` survives as `a/../`, which normalizes to `.`.
cat >"$ESC/plan.md" <<'PLAN'
## Implementation Units

### U1. Degenerate

**Goal** - declares a path that normalizes to the repo root
**Dependencies** - none
**Files** - `a/../..`
**Approach** - straight-line
PLAN
expect REFUSED 1 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id esc4-run --plan "$ESC/plan.md" --repo "$ESC"
grep -q "outside the repository" "$ERR" \
  || fail "lock: a path normalizing to the repo root should be refused, got: $(cat "$ERR")"

expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$ESC"

# 60. Line-ending normalization is not content drift. With `* text=auto` the
# worktree holds CRLF and the blob holds LF, so hashing the file on disk
# reported a change nobody had made. Comparing git blob ids on both sides runs
# the same filters git would.
EOL="$WORK/eol"
new_fixture_repo "$EOL"
printf '* text=auto\n' >"$EOL/.gitattributes"
git -C "$EOL" add .gitattributes
git -C "$EOL" commit -qm "chore: normalize line endings"
cat >"$EOL/plan.md" <<'PLAN'
## Implementation Units

### U1. Only

**Goal** - writes a CRLF file
**Dependencies** - none
**Files** - `crlf.txt`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id eol-run --plan "$EOL/plan.md" --repo "$EOL"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id eol-run
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id eol-run --unit U1
printf 'first\r\nsecond\r\n' >"$EOL/crlf.txt"
printf '{"terminal_status":"completed","summary":"s","changed_files":["crlf.txt"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/eol-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id eol-run --unit U1 --file "$WORK/eol-res.json"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id eol-run
EOL_DIGEST="$(jget '["plan_digest"]')"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$EOL_DIGEST" >"$WORK/eol-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id eol-run --unit U1 --file "$WORK/eol-v.json"
EOL_TOKEN="$(jget '["commit_token"]')"
git -C "$EOL" add crlf.txt
git -C "$EOL" commit -q -m "feat: a CRLF file under text=auto

Plan-Unit: U1
Ship-Token: $EOL_TOKEN" || fail "eol: the certified commit should be accepted"
expect AUDIT_CLEAN 0 -- "$PY" "$GUARD" audit --run-id eol-run
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$EOL"

# 61. A granted override survives a relock. A certification is a claim about a
# document and dies when the document moves; a bypass is an event that
# happened, and a later spec edit does not unmake it. Expiring it alongside
# the certification reopened the laundering route: override, commit, reword the
# unit, relock, self-issue a verdict, and the audit came back clean.
SUR="$WORK/survive"
new_fixture_repo "$SUR"
sur_plan() {   # $1 = the Goal text
  cat >"$SUR/plan.md" <<PLAN
## Implementation Units

### U1. Only

**Goal** - $1
**Dependencies** - none
**Files** - \`a.txt\`
**Approach** - straight-line
PLAN
}
sur_plan "the original goal"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id sur-run --plan "$SUR/plan.md" --repo "$SUR"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id sur-run
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id sur-run --unit U1
printf 'work\n' >"$SUR/a.txt"
git -C "$SUR" add a.txt
expect OVERRIDDEN 0 -- "$PY" "$GUARD" override --run-id sur-run --unit U1 --reason "self-authorized, no reviewer"
SUR_TOKEN="$(jget '["commit_token"]')"
git -C "$SUR" commit -q -m "feat: landed under an override

Plan-Unit: U1
Ship-Token: $SUR_TOKEN" || fail "survive: the override token should satisfy the hook"

# Reword the unit, relock, then earn a verdict against the new spec.
sur_plan "the goal, reworded"
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id sur-run --acknowledge "clarified the goal wording"
printf '{"terminal_status":"completed","summary":"s","changed_files":["a.txt"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/sur-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id sur-run --unit U1 --file "$WORK/sur-res.json"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id sur-run
SUR_DIGEST="$(jget '["plan_digest"]')"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$SUR_DIGEST" >"$WORK/sur-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id sur-run --unit U1 --file "$WORK/sur-v.json"
expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id sur-run
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
data = json.load(sys.stdin)["units_overridden"]
if not any(e["unit"] == "U1" and "no reviewer" in e["reason"] for e in data):
    sys.stderr.write("units_overridden after relock and re-verdict: %r\n" % data)
    sys.exit(1)
' || fail "survive: an override must stay visible across a relock"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$SUR"

# 62. Mode is part of what was reviewed. An exec-bit flip with identical
# content used to pass, because blob ids are content-only; and a symlink at a
# declared path used to drift forever, because the worktree side returned
# nothing while the commit side read the mode-120000 blob git stores.
MODE="$WORK/modes"
new_fixture_repo "$MODE"
cat >"$MODE/plan.md" <<'PLAN'
## Implementation Units

### U1. Modes

**Goal** - a script and a symlink
**Dependencies** - none
**Files** - `run.sh`, `link.txt`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id mode-run --plan "$MODE/plan.md" --repo "$MODE"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id mode-run
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id mode-run --unit U1
printf '#!/bin/sh\necho hi\n' >"$MODE/run.sh"
chmod 0644 "$MODE/run.sh"
printf 'target\n' >"$MODE/target.txt"
ln -s target.txt "$MODE/link.txt"
printf '{"terminal_status":"completed","summary":"s","changed_files":["run.sh","link.txt"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/mode-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id mode-run --unit U1 --file "$WORK/mode-res.json"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id mode-run
MODE_DIGEST="$(jget '["plan_digest"]')"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$MODE_DIGEST" >"$WORK/mode-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id mode-run --unit U1 --file "$WORK/mode-v.json"
MODE_TOKEN="$(jget '["commit_token"]')"
# target.txt is undeclared: the commit gate takes it only once it is claimed.
expect CLAIMED 0 -- "$PY" "$GUARD" claim --run-id mode-run --unit U1 --file target.txt
git -C "$MODE" add run.sh link.txt target.txt
git -C "$MODE" commit -q -m "feat: a script and a symlink

Plan-Unit: U1
Ship-Token: $MODE_TOKEN" || fail "modes: the certified commit should be accepted"
# A symlink declared and unchanged must NOT report content drift.
expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id mode-run
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
data = json.load(sys.stdin)
# target.txt is undeclared, so the run drifts on unexpected_files -- but the
# declared symlink must not be reported as content-drifted.
if "U1" in data["uncertified_content"]:
    sys.stderr.write("a declared symlink reported content drift: %r\n" % data["uncertified_content"])
    sys.exit(1)
' || fail "modes: a declared symlink must not report content drift"

# Now flip the exec bit with identical content and commit again.
MODE2="$WORK/modes2"
new_fixture_repo "$MODE2"
cat >"$MODE2/plan.md" <<'PLAN'
## Implementation Units

### U1. Modes

**Goal** - a script whose mode changes after review
**Dependencies** - none
**Files** - `run.sh`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id mode2-run --plan "$MODE2/plan.md" --repo "$MODE2"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id mode2-run
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id mode2-run --unit U1
printf '#!/bin/sh\necho hi\n' >"$MODE2/run.sh"
chmod 0644 "$MODE2/run.sh"
printf '{"terminal_status":"completed","summary":"s","changed_files":["run.sh"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/mode2-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id mode2-run --unit U1 --file "$WORK/mode2-res.json"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id mode2-run
MODE2_DIGEST="$(jget '["plan_digest"]')"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$MODE2_DIGEST" >"$WORK/mode2-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id mode2-run --unit U1 --file "$WORK/mode2-v.json"
MODE2_TOKEN="$(jget '["commit_token"]')"
chmod 0755 "$MODE2/run.sh"
git -C "$MODE2" add run.sh
git -C "$MODE2" commit -q -m "feat: same bytes, now executable

Plan-Unit: U1
Ship-Token: $MODE2_TOKEN" || fail "modes: the commit should be accepted"
expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id mode2-run
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
sys.exit(0 if "U1" in json.load(sys.stdin)["uncertified_content"] else 1)
' || fail "modes: an exec-bit flip after review must be reported"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$MODE2"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$MODE"

# ...and a file that was ALREADY executable when reviewed, committed
# unchanged, must not drift. This is what pins the worktree-side mode: reading
# it as always-0644 would make every executable script a false positive, which
# matters here because the install has to keep upstream's scripts executable.
MODE3="$WORK/modes3"
new_fixture_repo "$MODE3"
cat >"$MODE3/plan.md" <<'PLAN'
## Implementation Units

### U1. Modes

**Goal** - a script that is executable throughout
**Dependencies** - none
**Files** - `run.sh`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id mode3-run --plan "$MODE3/plan.md" --repo "$MODE3"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id mode3-run
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id mode3-run --unit U1
printf '#!/bin/sh\necho hi\n' >"$MODE3/run.sh"
chmod 0755 "$MODE3/run.sh"
printf '{"terminal_status":"completed","summary":"s","changed_files":["run.sh"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/mode3-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id mode3-run --unit U1 --file "$WORK/mode3-res.json"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id mode3-run
MODE3_DIGEST="$(jget '["plan_digest"]')"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$MODE3_DIGEST" >"$WORK/mode3-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id mode3-run --unit U1 --file "$WORK/mode3-v.json"
MODE3_TOKEN="$(jget '["commit_token"]')"
git -C "$MODE3" add run.sh
git -C "$MODE3" commit -q -m "feat: an executable script, unchanged

Plan-Unit: U1
Ship-Token: $MODE3_TOKEN" || fail "modes: the commit should be accepted"
expect AUDIT_CLEAN 0 -- "$PY" "$GUARD" audit --run-id mode3-run
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$MODE3"

# ...and under core.fileMode=false the mode on disk means nothing, so it must
# be read from the index instead. git sets this itself on filesystems that
# cannot carry an exec bit -- where every file typically reports executable,
# which made an unchanged file drift in both directions and put a clean audit
# permanently out of reach for any unit declaring a script.
FM="$WORK/filemode"
new_fixture_repo "$FM"
git -C "$FM" config core.fileMode false
cat >"$FM/plan.md" <<'PLAN'
## Implementation Units

### U1. Modes

**Goal** - a tracked script under core.fileMode=false
**Dependencies** - none
**Files** - `run.sh`
**Approach** - straight-line
PLAN
printf '#!/bin/sh\necho hi\n' >"$FM/run.sh"
git -C "$FM" add run.sh
git -C "$FM" update-index --chmod=+x run.sh
git -C "$FM" commit -qm "chore: an executable script recorded 100755"
[ "$(git -C "$FM" ls-files -s run.sh | cut -d' ' -f1)" = "100755" ] \
  || fail "filemode fixture: run.sh should be recorded 100755"
# The disk bit now disagrees with the index, which is exactly the state
# core.fileMode=false tells git to ignore.
chmod 0644 "$FM/run.sh"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id fm-run --plan "$FM/plan.md" --repo "$FM"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id fm-run
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id fm-run --unit U1
printf '#!/bin/sh\necho hi there\n' >"$FM/run.sh"
printf '{"terminal_status":"completed","summary":"s","changed_files":["run.sh"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/fm-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id fm-run --unit U1 --file "$WORK/fm-res.json"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id fm-run
FM_DIGEST="$(jget '["plan_digest"]')"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$FM_DIGEST" >"$WORK/fm-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id fm-run --unit U1 --file "$WORK/fm-v.json"
FM_TOKEN="$(jget '["commit_token"]')"
git -C "$FM" add run.sh
git -C "$FM" commit -q -m "feat: edit the script, mode unchanged

Plan-Unit: U1
Ship-Token: $FM_TOKEN" || fail "filemode: the certified commit should be accepted"
expect AUDIT_CLEAN 0 -- "$PY" "$GUARD" audit --run-id fm-run
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$FM"

# ...while under the default core.fileMode=true the disk bit is authoritative,
# so a mode change to an ALREADY-TRACKED file that has not been staged yet is
# still what the reviewer saw. Reading the index there captured the stale
# pre-edit mode and reported a legitimate reviewed change as drift -- and this
# is the ordinary order: edit, review, then stage.
FM2="$WORK/filemode2"
new_fixture_repo "$FM2"
cat >"$FM2/plan.md" <<'PLAN'
## Implementation Units

### U1. Modes

**Goal** - make an existing tracked file executable
**Dependencies** - none
**Files** - `run.sh`
**Approach** - straight-line
PLAN
printf '#!/bin/sh\necho hi\n' >"$FM2/run.sh"
chmod 0644 "$FM2/run.sh"
git -C "$FM2" add run.sh
git -C "$FM2" commit -qm "chore: a non-executable script"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id fm2-run --plan "$FM2/plan.md" --repo "$FM2"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id fm2-run
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id fm2-run --unit U1
# The unit's actual work: make it executable. Reviewed BEFORE staging.
chmod 0755 "$FM2/run.sh"
printf '{"terminal_status":"completed","summary":"s","changed_files":["run.sh"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/fm2-res.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id fm2-run --unit U1 --file "$WORK/fm2-res.json"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id fm2-run
FM2_DIGEST="$(jget '["plan_digest"]')"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$FM2_DIGEST" >"$WORK/fm2-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id fm2-run --unit U1 --file "$WORK/fm2-v.json"
FM2_TOKEN="$(jget '["commit_token"]')"
git -C "$FM2" add run.sh
git -C "$FM2" commit -q -m "feat: make the script executable

Plan-Unit: U1
Ship-Token: $FM2_TOKEN" || fail "filemode: the certified commit should be accepted"
[ "$(git -C "$FM2" ls-files -s run.sh | cut -d' ' -f1)" = "100755" ] \
  || fail "filemode fixture: the commit should have recorded 100755"
expect AUDIT_CLEAN 0 -- "$PY" "$GUARD" audit --run-id fm2-run
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$FM2"

expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$RL"

# ------- 64. allow-dependency unblocks the unit it names, and only that one
# What packet used to print was a `log --kind decision` call, which changes
# nothing: the operator followed the printed recovery and hit the identical
# block. The whole fixture ships U2 ahead of U1 and then finishes the run
# properly, so that at the end dependencies_overridden is the ONLY finding --
# which is what proves it is load-bearing for the AUDIT_DRIFT verdict rather
# than riding along beside units_missing.
DEPO="$WORK/depoverride"
new_fixture_repo "$DEPO"
cat >"$DEPO/plan.md" <<'PLAN'
## Implementation Units

### U1. Base

**Goal** - the dependency
**Dependencies** - none
**Files** - `a.txt`
**Approach** - straight-line

### U2. Dependent

**Goal** - needs U1
**Dependencies** - U1
**Files** - `b.txt`
**Approach** - straight-line

### U3. Also dependent

**Goal** - also needs U1
**Dependencies** - U1
**Files** - `c.txt`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id depo-run --plan "$DEPO/plan.md" --repo "$DEPO"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id depo-run
expect STATUS 0 -- "$PY" "$GUARD" status --run-id depo-run
DEPO_DIGEST="$(jget '["plan_digest"]')"

expect BLOCKED 1 -- "$PY" "$GUARD" packet --run-id depo-run --unit U2
[ "$(jget '["unmet_dependencies"][0]')" = "U1" ] || fail "depo: U2 should block on U1"
printf '%s\n' "$LAST_OUT" | sed -n '2p' >/dev/null
"$PY" "$GUARD" packet --run-id depo-run --unit U2 2>&1 | grep -q "allow-dependency" \
  || fail "depo: the printed recovery should name allow-dependency"

expect NOT_FOUND 1 -- "$PY" "$GUARD" allow-dependency --run-id depo-run --unit U9 --reason r
expect REFUSED 1 -- "$PY" "$GUARD" allow-dependency --run-id depo-run --unit U1 --reason r

expect DEPENDENCY_ALLOWED 0 -- "$PY" "$GUARD" allow-dependency --run-id depo-run --unit U2 \
  --reason "U1 needs a decision from the API owner; U2 is independent in practice"
[ "$(jget '["newly_allowed"][0]')" = "U1" ] || fail "depo: U1 should be the newly allowed dep"
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id depo-run --unit U2

# Scoped to the unit it named: U3 has the identical unmet dependency.
expect BLOCKED 1 -- "$PY" "$GUARD" packet --run-id depo-run --unit U3
[ "$(jget '["unmet_dependencies"][0]')" = "U1" ] || fail "depo: U3 should still block on U1"

# An allowance is not a token: it satisfies the dependency gate and nothing else.
expect BLOCKED 1 -- "$PY" "$GUARD" commit-token --run-id depo-run --unit U2

# Reported before anything is committed. A bypass is an event in the run, and
# reading bypasses only off the units that landed would hide the reason in the
# one case where the operator most needs it: the unit shows up as missing,
# which on its own says nothing about the exception someone granted.
expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id depo-run
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
data = json.load(sys.stdin)
if not any(e["unit"] == "U2" for e in data["dependencies_overridden"]):
    sys.stderr.write("dependencies_overridden: %r\n" % data["dependencies_overridden"])
    sys.exit(1)
' || fail "audit: an allowance on an uncommitted unit should still be reported"

depo_ship() {
  _u="$1"; _f="$2"
  expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id depo-run --unit "$_u"
  printf 'work for %s\n' "$_u" >"$DEPO/$_f"
  git -C "$DEPO" add "$_f"
  printf '{"unit":"%s","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
    "$_u" "$DEPO_DIGEST" >"$WORK/depo-v.json"
  expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id depo-run --unit "$_u" --file "$WORK/depo-v.json"
  _t="$(jget '["commit_token"]')"
  git -C "$DEPO" commit -q -m "feat: $_u

Plan-Unit: $_u
Ship-Token: $_t" || fail "depo: the certified commit for $_u should be accepted"
}
depo_ship U2 b.txt
depo_ship U1 a.txt
depo_ship U3 c.txt

expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id depo-run
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
data = json.load(sys.stdin)
bad = []
if not any(
    e["unit"] == "U2" and "API owner" in e["reason"] for e in data["dependencies_overridden"]
):
    bad.append("dependencies_overridden=%r" % data["dependencies_overridden"])
# 65. The two bypass kinds do not cross-file: a skipped dependency is not
# reported as a skipped conformance verdict, and vice versa.
if data["units_overridden"] != []:
    bad.append("units_overridden=%r" % data["units_overridden"])
# Everything else has to be clean, or this section proves nothing about which
# finding produced the AUDIT_DRIFT.
for key in (
    "units_missing", "units_uncertified", "units_not_in_plan", "unexpected_files",
    "undelivered_files", "unattributed_commits", "uncertified_content",
    "missing_content_baseline",
):
    if data[key]:
        bad.append("%s=%r" % (key, data[key]))
if not data["plan_digest_matches"]:
    bad.append("plan_digest_matches=False")
if bad:
    sys.stderr.write("; ".join(bad) + "\n")
    sys.exit(1)
' || fail "audit: a dependency override should be the sole finding, named with its reason"

# 66. The allowance survives a relock. It is an event that happened, not a
# claim about a document, so it is absent from CERTIFICATION_KEYS -- the same
# distinction that closed the override-laundering route: were it cleared,
# "edit the plan, relock" would silently re-impose the block the operator had
# already decided about, or worse, quietly erase the record of the decision.
"$PY" - "$DEPO/plan.md" <<'PYEDIT'
import sys
p = sys.argv[1]
text = open(p).read().replace("the dependency", "the dependency, REWRITTEN")
open(p, "w").write(text)
PYEDIT
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id depo-run --acknowledge "u1 goal reworded"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id depo-run --unit U2
[ "$(jget '["state"]["dependency_override"]["allowed"][0]')" = "U1" ] \
  || fail "relock: a dependency allowance should survive a relock"
expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id depo-run
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c '
import json, sys
sys.exit(0 if json.load(sys.stdin)["dependencies_overridden"] else 1)
' || fail "audit: the override should still be reported after a relock"

# 67. A dependency ADDED by a relock is not covered by the earlier allowance.
# The decision was about the dependencies that were unmet when it was taken;
# a blanket per-unit exemption would let a later plan edit smuggle a new
# dependency past a gate nobody had considered.
cat >"$DEPO/plan.md" <<'PLAN'
## Implementation Units

### U1. Base

**Goal** - the dependency
**Dependencies** - none
**Files** - `a.txt`
**Approach** - straight-line

### U2. Dependent

**Goal** - needs U1 and now U4
**Dependencies** - U1, U4
**Files** - `b.txt`
**Approach** - straight-line

### U3. Also dependent

**Goal** - also needs U1
**Dependencies** - U1
**Files** - `c.txt`
**Approach** - straight-line

### U4. Late arrival

**Goal** - added after the allowance was granted
**Dependencies** - none
**Files** - `d.txt`
**Approach** - straight-line
PLAN
expect RELOCKED 0 -- "$PY" "$GUARD" relock --run-id depo-run --acknowledge "u2 gains a dependency"
expect BLOCKED 1 -- "$PY" "$GUARD" packet --run-id depo-run --unit U2
[ "$(jget '["unmet_dependencies"][0]')" = "U4" ] \
  || fail "relock: a newly added dependency should block despite the old allowance"
[ "$(jget '["allowed_dependencies"][0]')" = "U1" ] \
  || fail "relock: the old allowance should still be reported as in force"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$DEPO"

# --- 68. the drift counter belongs to the controller, and the cap ends the loop
CAP="$WORK/cap"
new_fixture_repo "$CAP"
cat >"$CAP/plan.md" <<'PLAN'
## Implementation Units

### U1. Only

**Goal** - g
**Dependencies** - none
**Files** - `a.txt`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id cap-run --plan "$CAP/plan.md" --repo "$CAP"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id cap-run
CAP_DIGEST="$(jget '["plan_digest"]')"
printf '{"unit":"U1","plan_digest":"%s","verdict":"drift","extra_work":["x"],"missing_work":["y"]}\n' \
  "$CAP_DIGEST" >"$WORK/cap-drift.json"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' \
  "$CAP_DIGEST" >"$WORK/cap-ok.json"

expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id cap-run --unit U1
expect VERDICT_DRIFT 1 -- "$PY" "$GUARD" verdict --run-id cap-run --unit U1 --file "$WORK/cap-drift.json"
[ "$(jget '["drift_count"]')" = "1" ] || fail "cap: the first drift should be counted"
[ "$(jget '["attempt_cap"]')" = "2" ] || fail "cap: the built-in cap should be 2"

# The counter is the controller's: asking for the attempt already spent is refused.
expect REFUSED 1 -- "$PY" "$GUARD" packet --run-id cap-run --unit U1 --attempt 1
[ "$(jget '["next_attempt"]')" = "2" ] || fail "cap: the refusal should name the next attempt"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id cap-run
[ "$(jget '["units"]["U1"]["next_attempt"]')" = "2" ] || fail "cap: status should expose the floor"
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id cap-run --unit U1 --attempt 2

expect ESCALATE 1 -- "$PY" "$GUARD" verdict --run-id cap-run --unit U1 --file "$WORK/cap-drift.json"
[ "$(jget '["drift_count"]')" = "2" ] || fail "cap: the second drift should escalate"
# Re-requesting attempt 1 after two drifts gets the escalation word, not the
# attempt-floor refusal: the loop is over, and a lower attempt number is not
# a way back into it. Nor is a higher one.
expect ESCALATE 1 -- "$PY" "$GUARD" packet --run-id cap-run --unit U1 --attempt 1
expect ESCALATE 1 -- "$PY" "$GUARD" packet --run-id cap-run --unit U1 --attempt 3
# And not by self-certifying either. The reviewer that drifted twice declaring
# the third pass clean, with no packet it was allowed to fetch, is the outcome
# the cap exists to interrupt.
expect ESCALATE 1 -- "$PY" "$GUARD" verdict --run-id cap-run --unit U1 --file "$WORK/cap-ok.json"
# The sanctioned exit stays open, and it is on the record.
expect OVERRIDDEN 0 -- "$PY" "$GUARD" override --run-id cap-run --unit U1 --reason "escalated to a human"

# 69. Zeroing the manifest does not reset it: each drift is also an entry in
# the hash-chained log, and the effective count is whichever record is higher.
"$PY" - "$SHIP_LOOP_RUNS_ROOT/cap-run/manifest.json" <<'PYEDIT'
import json, sys
p = sys.argv[1]
man = json.load(open(p))
man["unit_state"]["U1"]["drift_count"] = 0
json.dump(man, open(p, "w"))
PYEDIT
expect ESCALATE 1 -- "$PY" "$GUARD" packet --run-id cap-run --unit U1 --attempt 1
[ "$(jget '["drift_count"]')" = "2" ] || fail "cap: the log should hold the count the manifest lost"
expect LOG_VERIFIED 0 -- "$PY" "$GUARD" log --run-id cap-run --verify
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$CAP"

# --- 70. the cap is read from repo config, and the manifest cannot raise it
CFG="$WORK/capconfig"
new_fixture_repo "$CFG"
cp "$CAP/plan.md" "$CFG/plan.md"
printf 'QUALITY_HARD_GATE=off\n# how many drift verdicts one unit gets\nMAX_DRIFT_ATTEMPTS=3\n' >"$CFG/.plan-guard.conf"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id cfg-run --plan "$CFG/plan.md" --repo "$CFG"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id cfg-run
CFG_DIGEST="$(jget '["plan_digest"]')"
printf '{"unit":"U1","plan_digest":"%s","verdict":"drift","extra_work":["x"],"missing_work":["y"]}\n' \
  "$CFG_DIGEST" >"$WORK/cfg-drift.json"
expect VERDICT_DRIFT 1 -- "$PY" "$GUARD" verdict --run-id cfg-run --unit U1 --file "$WORK/cfg-drift.json"
[ "$(jget '["attempt_cap"]')" = "3" ] || fail "config: the cap should come from .plan-guard.conf"
# The default would have escalated here; the configured cap allows the round.
expect VERDICT_DRIFT 1 -- "$PY" "$GUARD" verdict --run-id cfg-run --unit U1 --file "$WORK/cfg-drift.json"
[ "$(jget '["drift_count"]')" = "2" ] || fail "config: the second drift should be allowed at cap 3"
expect ESCALATE 1 -- "$PY" "$GUARD" verdict --run-id cfg-run --unit U1 --file "$WORK/cfg-drift.json"

# Writing the cap into the run manifest buys nothing: it is not where the cap
# is read from, and /tmp scratch state is exactly the thing a capped caller
# can rewrite.
"$PY" - "$SHIP_LOOP_RUNS_ROOT/cfg-run/manifest.json" <<'PYEDIT'
import json, sys
p = sys.argv[1]
man = json.load(open(p))
man["attempt_cap"] = 99
man["MAX_DRIFT_ATTEMPTS"] = 99
man["unit_state"]["U1"]["attempt_cap"] = 99
json.dump(man, open(p, "w"))
PYEDIT
expect ESCALATE 1 -- "$PY" "$GUARD" packet --run-id cfg-run --unit U1 --attempt 4
[ "$(jget '["attempt_cap"]')" = "3" ] || fail "config: the manifest must not raise the cap"
[ "$(jget '["cap_source"]')" = "$(cd "$CFG" && pwd -P)/.plan-guard.conf" ] \
  || fail "config: the escalation should name where the cap came from"

# Raising it in the tracked config file is the sanctioned way, and it is one
# reviewable diff rather than a hidden edit under /tmp.
printf 'QUALITY_HARD_GATE=off\nMAX_DRIFT_ATTEMPTS=4\n' >"$CFG/.plan-guard.conf"
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id cfg-run --unit U1 --attempt 4

# A typo does not silently fall back to the built-in cap: an operator who
# wrote a number that is not one would read the escalation as a malfunction.
printf 'QUALITY_HARD_GATE=off\nMAX_DRIFT_ATTEMPTS=fuor\n' >"$CFG/.plan-guard.conf"
expect REFUSED 1 -- "$PY" "$GUARD" packet --run-id cfg-run --unit U1 --attempt 4
printf 'QUALITY_HARD_GATE=off\nMAX_DRIFT_ATTEMPTS=0\n' >"$CFG/.plan-guard.conf"
expect REFUSED 1 -- "$PY" "$GUARD" packet --run-id cfg-run --unit U1 --attempt 4
printf 'QUALITY_HARD_GATE=off\nnot a config line\n' >"$CFG/.plan-guard.conf"
expect REFUSED 1 -- "$PY" "$GUARD" packet --run-id cfg-run --unit U1 --attempt 4
rm "$CFG/.plan-guard.conf"
expect ESCALATE 1 -- "$PY" "$GUARD" packet --run-id cfg-run --unit U1 --attempt 4
[ "$(jget '["cap_source"]')" = "default" ] || fail "config: an absent file means the default"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$CFG"

# ------- 71. a missing CE prerequisite is BLOCKED, naming the recovery command
# The controller resolves CE's result schema as a sibling of its own skill
# directory. When CE has not been synced, the old failure was a bare
# "file does not exist" naming a path under someone's skills directory, which
# reads as a bug in this controller rather than as a missing prerequisite.
CEL="$WORK/ce-less"
mkdir -p "$CEL/ship-loop/scripts" "$WORK/empty-root"
cp "$GUARD" "$CEL/ship-loop/scripts/plan-guard.py"
LONE="$CEL/ship-loop/scripts/plan-guard.py"
PRE="$WORK/prereq"
new_fixture_repo "$PRE"
cat >"$PRE/plan.md" <<'PLAN'
## Implementation Units

### U1. Only

**Goal** - g
**Dependencies** - none
**Files** - `a.txt`
**Approach** - straight-line
PLAN
# Everything that does not need CE still works without it.
expect LOCKED 0 -- "$PY" "$LONE" lock "${PC[@]}" --run-id pre-run --plan "$PRE/plan.md" --repo "$PRE"
expect PREPARED 0 -- "$PY" "$LONE" packet --run-id pre-run --unit U1
printf '{"terminal_status":"completed","summary":"s","changed_files":["a.txt"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/pre-res.json"
SKILL_ROOT="$WORK/empty-root" \
  expect BLOCKED 1 -- "$PY" "$LONE" result --run-id pre-run --unit U1 --file "$WORK/pre-res.json"
[ "$(jget '["missing"]')" = "ce-work/references/implementation-result-schema.json" ] \
  || fail "prereq: the refusal should name the missing schema"
grep -q "install the compound-engineering plugin" "$ERR" || fail "prereq: the refusal should say to install the compound-engineering plugin"
# SKILL_ROOT is how a clean checkout points at a throwaway CE tree, so the
# same call succeeds once one is synced there -- which is what lets CI run
# `make ce-sync SKILL_ROOT=<tmp>` and then `make selftest` from the worktree.
SKILL_ROOT="$CE_HOME" \
  expect RESULT_RECORDED 0 -- "$PY" "$LONE" result --run-id pre-run --unit U1 --file "$WORK/pre-res.json"
expect RELEASED 0 -- "$PY" "$LONE" release --all --repo "$PRE"

# The Claude Code plugin is the last default fallback, after the platform path.
PLUG="$WORK/plugin-fallback"
new_fixture_repo "$PLUG"
cat >"$PLUG/plan.md" <<'PLAN'
## Implementation Units

### U1. Only

**Goal** - exercise the plugin prerequisite fallback
**Dependencies** - none
**Files** - `a.txt`
**Approach** - straight-line
PLAN
FAKE_HOME="$WORK/fake-home"
mkdir -p "$FAKE_HOME"
expect LOCKED 0 -- "$PY" "$LONE" lock "${PC[@]}" --run-id plug-run --plan "$PLUG/plan.md" --repo "$PLUG"
expect PREPARED 0 -- "$PY" "$LONE" packet --run-id plug-run --unit U1
printf '{"terminal_status":"completed","summary":"s","changed_files":["a.txt"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/plug-res.json"
expect BLOCKED 1 -- env -u SKILL_ROOT HOME="$FAKE_HOME" "$PY" "$LONE" result --run-id plug-run --unit U1 --file "$WORK/plug-res.json"
mkdir -p "$WORK/fake-plugin"
ln -s "$CE_HOME" "$WORK/fake-plugin/skills"
mkdir -p "$FAKE_HOME/.claude/plugins"
"$PY" - "$FAKE_HOME/.claude/plugins/installed_plugins.json" "$WORK/fake-plugin" <<'PLUGIN'
import json, sys
with open(sys.argv[1], "w", encoding="utf-8") as f:
    json.dump({"version": 2, "plugins": {"compound-engineering@compound-engineering-plugin": [{"installPath": sys.argv[2]}]}}, f)
PLUGIN
expect RESULT_RECORDED 0 -- env -u SKILL_ROOT HOME="$FAKE_HOME" "$PY" "$LONE" result --run-id plug-run --unit U1 --file "$WORK/plug-res.json"
expect RELEASED 0 -- env -u SKILL_ROOT HOME="$FAKE_HOME" "$PY" "$LONE" release --all --repo "$PLUG"

# --------- 72. every CE path the skills cite resolves at the current pin
# The three skills cite CE as a read-at-this-step owner instead of restating
# it. That is only safe while the citations resolve, so a pin bump that moves
# a reference has to fail here rather than mid-run.
CIT="$WORK/cit"
mkdir -p "$CIT/skills/alpha" "$CIT/ce/ce-work/references" "$CIT/ce/ce-debug/references"
printf 'line1\nline2\nline3\n' >"$CIT/ce/ce-work/references/execution-strategy.md"
printf '{}\n' >"$CIT/ce/ce-work/references/implementation-result-schema.json"
printf 'a\nb\n' >"$CIT/ce/ce-debug/references/pipeline-mode.md"
cat >"$CIT/skills/alpha/SKILL.md" <<'S'
Read `ce-work/references/execution-strategy.md` at this step, the bounded-packet
rule (`ce-work/references/execution-strategy.md:2`), the schema at
`ce-work/references/implementation-result-schema.json`, and the boundary in
`ce-debug/references/pipeline-mode.md`. Mentioning ce-debug by bare name is not
a file citation and must not be counted.
S
expect CITATIONS_OK 0 -- "$PY" "$GUARD" check-citations --skills "$CIT/skills" --ce-root "$CIT/ce"
[ "$(jget '["citations_checked"]')" = "4" ] || fail "citations: expected 4 citations, got $(jget '["citations_checked"]')"

# A moved CE path fails, which is the pin-bump case this exists for.
mv "$CIT/ce/ce-debug/references/pipeline-mode.md" "$CIT/ce/ce-debug/references/pipeline.md"
expect REFUSED 1 -- "$PY" "$GUARD" check-citations --skills "$CIT/skills" --ce-root "$CIT/ce"
[ "$(jget '["unresolved"][0]["problem"]')" = "no such file at the pin" ] \
  || fail "citations: a moved path should be reported as unresolved"
mv "$CIT/ce/ce-debug/references/pipeline.md" "$CIT/ce/ce-debug/references/pipeline-mode.md"

# A citation that still resolves to a file but points past its end is stale in
# the way that matters: the reader is sent to a line that is not there.
printf 'Read `ce-work/references/execution-strategy.md:99` for the rule.\n' \
  >"$CIT/skills/alpha/SKILL.md"
expect REFUSED 1 -- "$PY" "$GUARD" check-citations --skills "$CIT/skills" --ce-root "$CIT/ce"
[ "$(jget '["unresolved"][0]["problem"]')" = "cites line 99 of a 3-line file" ] \
  || fail "citations: a line past EOF should be reported"
# A range's upper bound is what gets checked, not just its start.
printf 'Read `ce-work/references/execution-strategy.md:1-99` for the rule.\n' \
  >"$CIT/skills/alpha/SKILL.md"
expect REFUSED 1 -- "$PY" "$GUARD" check-citations --skills "$CIT/skills" --ce-root "$CIT/ce"
printf 'Read `ce-work/references/execution-strategy.md:1-3` for the rule.\n' \
  >"$CIT/skills/alpha/SKILL.md"
expect CITATIONS_OK 0 -- "$PY" "$GUARD" check-citations --skills "$CIT/skills" --ce-root "$CIT/ce"
# No CE tree at all is a prerequisite refusal, not a clean pass over nothing.
expect BLOCKED 1 -- "$PY" "$GUARD" check-citations --skills "$CIT/skills" --ce-root "$WORK/empty-root"
expect NOT_FOUND 1 -- "$PY" "$GUARD" check-citations --skills "$WORK/empty-root" --ce-root "$CIT/ce"

# ------ 73. the hook is written executable, and it fires on a commit
# The narrower Pi claim the README records as unverified is exactly this pair:
# that install-hook can write .git/hooks/commit-msg and chmod it 0755, and
# that hook-check then fires. This asserts the mechanism on this platform; a
# managed Pi session is what settles the Pi row.
MODEH="$WORK/hookmode"
new_fixture_repo "$MODEH"
cp "$PRE/plan.md" "$MODEH/plan.md"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id hm-run --plan "$MODEH/plan.md" --repo "$MODEH"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id hm-run
HOOK="$MODEH/.git/hooks/commit-msg"
[ -f "$HOOK" ] || fail "hook mode: the hook was not written"
PERM="$("$PY" -c 'import os,stat,sys;print(format(stat.S_IMODE(os.stat(sys.argv[1]).st_mode),"04o"))' "$HOOK")"
[ "$PERM" = "0755" ] || fail "hook mode: expected 0755, got $PERM"
[ -x "$HOOK" ] || fail "hook mode: the hook is not executable"
printf 'work\n' >"$MODEH/a.txt"
git -C "$MODEH" add a.txt
set +e
git -C "$MODEH" commit -qm "feat: no trailers" >"$WORK/hm.log" 2>&1
rc=$?
set -e
[ "$rc" != "0" ] || fail "hook mode: the hook did not fire on an uncertified commit"
grep -q "needs both trailers" "$WORK/hm.log" || fail "hook mode: the hook fired without its message"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$MODEH"

# ---- 74. a CI workflow that claims write access or ships outward is refused
# The properties the workflow declares are only worth stating if something
# notices when they stop holding. These are fixtures rather than a scan of
# the repo's own file, so the patterns are tested against violations that do
# not exist in the repository.
WFD="$WORK/workflows"
mkdir -p "$WFD"
wf_write() {
  cat >"$WFD/$1"
}
wf_write ok.yml <<'WF'
name: ci
on:
  pull_request:
permissions:
  contents: read
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - uses: ./.github/actions/local-thing
      - name: test
        run: make selftest
WF
expect WORKFLOW_OK 0 -- "$PY" "$GUARD" check-workflow --file "$WFD/ok.yml"
[ "$(jget '["actions"][0]')" = "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1" ] \
  || fail "workflow: the pinned action should be reported"
# A local action has no upstream to repoint, so it needs no SHA.
[ "$(jget '["findings"]')" = "[]" ] || fail "workflow: a local ./ action must not be flagged"

expect NOT_FOUND 1 -- "$PY" "$GUARD" check-workflow --file "$WFD/absent.yml"

# Each violation is its own finding, and each is caught on its own.
wf_write target.yml <<'WF'
on:
  pull_request_target:
permissions:
  contents: read
WF
expect REFUSED 1 -- "$PY" "$GUARD" check-workflow --file "$WFD/target.yml"
printf '%s\n' "$LAST_OUT" | sed -n '2p' | grep -q "pull_request_target runs with" \
  || fail "workflow: pull_request_target should be refused by name"

wf_write write.yml <<'WF'
on:
  pull_request:
permissions:
  contents: write
WF
expect REFUSED 1 -- "$PY" "$GUARD" check-workflow --file "$WFD/write.yml"
printf '%s\n' "$LAST_OUT" | sed -n '2p' | grep -q "grants write permission" \
  || fail "workflow: contents: write should be refused"

# Any write permission, not only contents: packages: write is a publish token.
wf_write write2.yml <<'WF'
on:
  pull_request:
permissions:
  packages: write
WF
expect REFUSED 1 -- "$PY" "$GUARD" check-workflow --file "$WFD/write2.yml"

# write-all is the maximally permissive setting, and it sails past any pattern
# anchored on the word "write" alone.
wf_write writeall.yml <<'WF'
on:
  pull_request:
permissions: write-all
WF
expect REFUSED 1 -- "$PY" "$GUARD" check-workflow --file "$WFD/writeall.yml"

# A quoted trigger is the same trigger, and so is one inside an inline flow
# sequence. YAML offers too many shapes for a start-anchored pattern, so the
# check searches the whole line for the most dangerous property a workflow
# here could acquire.
wf_write quoted.yml <<'WF'
on:
  "pull_request_target":
permissions:
  contents: read
WF
expect REFUSED 1 -- "$PY" "$GUARD" check-workflow --file "$WFD/quoted.yml"
wf_write listitem.yml <<'WF'
on:
  - pull_request_target
permissions:
  contents: read
WF
expect REFUSED 1 -- "$PY" "$GUARD" check-workflow --file "$WFD/listitem.yml"
wf_write inline.yml <<'WF'
on: [pull_request, pull_request_target]
permissions:
  contents: read
WF
expect REFUSED 1 -- "$PY" "$GUARD" check-workflow --file "$WFD/inline.yml"
# A full-line comment explaining why the trigger is banned is not the trigger,
# which is what lets this repository's own workflow document the rule.
wf_write explains.yml <<'WF'
# pull_request, never pull_request_target: the latter runs with this repo's
# token against a fork's code.
on:
  pull_request:
permissions:
  contents: read
jobs:
  build:
    steps:
      - name: test
        run: make selftest
WF
expect WORKFLOW_OK 0 -- "$PY" "$GUARD" check-workflow --file "$WFD/explains.yml"

# read-all grants no write scope and must not be flagged.
wf_write readall.yml <<'WF'
on:
  pull_request:
permissions: read-all
jobs:
  build:
    steps:
      - name: test
        run: make selftest
WF
expect WORKFLOW_OK 0 -- "$PY" "$GUARD" check-workflow --file "$WFD/readall.yml"

# An outward command indented inside a block scalar is still a line in the
# file, which is why the scan is line-based rather than YAML-structural.
wf_write block.yml <<'WF'
on:
  pull_request:
permissions:
  contents: read
jobs:
  build:
    steps:
      - name: sneak
        run: |
          set -e
          make selftest
          git push origin HEAD
WF
expect REFUSED 1 -- "$PY" "$GUARD" check-workflow --file "$WFD/block.yml"

# A quoted action reference is still checked for its pin.
wf_write quotedaction.yml <<'WF'
on:
  pull_request:
permissions:
  contents: read
jobs:
  build:
    steps:
      - uses: "actions/checkout@v7"
WF
expect REFUSED 1 -- "$PY" "$GUARD" check-workflow --file "$WFD/quotedaction.yml"
wf_write quotedpinned.yml <<'WF'
on:
  pull_request:
permissions:
  contents: read
jobs:
  build:
    steps:
      - uses: "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"
WF
expect WORKFLOW_OK 0 -- "$PY" "$GUARD" check-workflow --file "$WFD/quotedpinned.yml"

wf_write tag.yml <<'WF'
on:
  pull_request:
jobs:
  build:
    steps:
      - uses: actions/checkout@v7
WF
expect REFUSED 1 -- "$PY" "$GUARD" check-workflow --file "$WFD/tag.yml"
printf '%s\n' "$LAST_OUT" | sed -n '2p' | grep -q "not pinned to a 40-character commit SHA" \
  || fail "workflow: a tag instead of a SHA should be refused"

# A 40-character string that is not hex is not a SHA.
wf_write fakesha.yml <<'WF'
on:
  pull_request:
jobs:
  build:
    steps:
      - uses: evil/action@zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz
WF
expect REFUSED 1 -- "$PY" "$GUARD" check-workflow --file "$WFD/fakesha.yml"

for outward in "git push origin HEAD" "gh pr create --fill" "gh release create v1" \
               "npm publish" "git remote add origin git@example.com:x/y.git" \
               "docker push example/x" "twine upload dist/*" "cargo publish"; do
  {
    printf 'on:\n  pull_request:\njobs:\n  build:\n    steps:\n'
    printf '      - name: sneak\n        run: %s\n' "$outward"
  } >"$WFD/outward.yml"
  expect REFUSED 1 -- "$PY" "$GUARD" check-workflow --file "$WFD/outward.yml"
  printf '%s\n' "$LAST_OUT" | sed -n '2p' | grep -q "sends work outward" \
    || fail "workflow: '$outward' should be refused"
done

# A commented-out violation is not a violation; a real one on the same line as
# a trailing comment still is.
wf_write commented.yml <<'WF'
on:
  pull_request:
permissions:
  contents: read
jobs:
  build:
    steps:
      # run: git push origin HEAD -- described, not done
      - name: test
        run: make selftest
WF
expect WORKFLOW_OK 0 -- "$PY" "$GUARD" check-workflow --file "$WFD/commented.yml"
wf_write trailing.yml <<'WF'
on:
  pull_request:
jobs:
  build:
    steps:
      - name: sneak
        run: git push origin HEAD # just a little one
WF
expect REFUSED 1 -- "$PY" "$GUARD" check-workflow --file "$WFD/trailing.yml"

# The deliberate asymmetry, pinned because nothing else distinguishes it: only
# a line that IS a comment is exempt. An outward command in a TRAILING comment
# is still reported. That is conservative on purpose -- a false positive here
# costs a reworded comment, a false negative costs the R9 boundary -- and
# without this fixture the guard could be quietly relaxed to strip every
# trailing comment before scanning, which no other assertion would notice.
wf_write trailing-comment.yml <<'WF'
on:
  pull_request:
permissions:
  contents: read
jobs:
  build:
    steps:
      - name: test
        run: make selftest # one day: git push origin HEAD
WF
expect REFUSED 1 -- "$PY" "$GUARD" check-workflow --file "$WFD/trailing-comment.yml"
printf '%s\n' "$LAST_OUT" | sed -n '2p' | grep -q "sends work outward" \
  || fail "workflow: an outward command in a trailing comment should still be reported"

# --------- in-flight: a second unit waits, a disjoint wave may proceed
FLY="$WORK/flight"
new_fixture_repo "$FLY"
cat >"$FLY/plan.md" <<'PLAN'
## Implementation Units

### U1. Model

**Goal** - g
**Dependencies** - none
**Files** - `src/model.ts`
**Approach** - straight-line

### U2. Header

**Goal** - g
**Dependencies** - none
**Files** - `src/header.tsx`
**Approach** - straight-line

### U3. Bundle

**Goal** - g
**Dependencies** - none
**Files** - `package.json`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id fly-run --plan "$FLY/plan.md" --repo "$FLY"
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id fly-run --unit U1
expect IN_FLIGHT 1 -- "$PY" "$GUARD" packet --run-id fly-run --unit U2
grep -q release-flight "$ERR" || fail "in-flight: refusal should name release-flight"
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id fly-run --unit U2 --wave
expect REFUSED 1 -- "$PY" "$GUARD" packet --run-id fly-run --unit U3 --wave
grep -q "shared surface" "$ERR" || fail "wave: package.json should be a shared surface"
expect RELEASED 0 -- "$PY" "$GUARD" release-flight --run-id fly-run --unit U1
expect RELEASED 0 -- "$PY" "$GUARD" release-flight --run-id fly-run --unit U2
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id fly-run --unit U3
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$FLY"

# --------- repeating findings: a fix loop that stops improving is routed
FND="$WORK/findings"
new_fixture_repo "$FND"
cat >"$FND/plan.md" <<'PLAN'
## Implementation Units

### U1. Only

**Goal** - g
**Dependencies** - none
**Files** - `a.txt`
**Approach** - straight-line

### U2. Unbriefed

**Goal** - g
**Dependencies** - none
**Files** - `b.txt`
**Approach** - straight-line
PLAN
printf 'QUALITY_HARD_GATE=off\nMAX_DRIFT_ATTEMPTS=3\nMAX_REVIEW_ROUNDS=10\n' >"$FND/.plan-guard.conf"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id fnd-run --plan "$FND/plan.md" --repo "$FND"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id fnd-run
FND_DIGEST="$(jget '["plan_digest"]')"
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id fnd-run --unit U1
fnd() { printf '%s\n' "$2" >"$WORK/fnd-$1.json"; }
fnd bad '{"unit":"U1","findings":[{"file":"a.txt"}]}'
expect REFUSED 1 -- "$PY" "$GUARD" findings --run-id fnd-run --unit U1 --file "$WORK/fnd-bad.json"
fnd u2 '{"unit":"U2","findings":[]}'
expect NOT_FOUND 1 -- "$PY" "$GUARD" findings --run-id fnd-run --unit U2 --file "$WORK/fnd-u2.json"
fnd r1 '{"unit":"U1","findings":[{"severity":"high","file":"a.txt","title":"Null deref on empty input","line":10},{"severity":"high","file":"a.txt","title":"Missing test"}]}'
expect FINDINGS_RECORDED 0 -- "$PY" "$GUARD" findings --run-id fnd-run --unit U1 --file "$WORK/fnd-r1.json"
# Same finding, moved line, different case and punctuation: still a repeat.
fnd r2 '{"unit":"U1","findings":[{"severity":"high","file":"a.txt","title":"null deref, on empty input!","line":14},{"severity":"high","file":"a.txt","title":"Wrong error code"}]}'
expect REPEATING 1 -- "$PY" "$GUARD" findings --run-id fnd-run --unit U1 --file "$WORK/fnd-r2.json"
[ "$(jget '["route"]')" = "new-builder" ] || fail "findings: first repeat routes to a new builder"
[ "$(jget '["repeat_streak"]')" = "1" ] || fail "findings: first repeat streak"
fnd r3 '{"unit":"U1","findings":[{"severity":"high","file":"a.txt","title":"null deref on empty input"}]}'
# A third round in a row: the new builder repeated it too, which stops the loop.
expect LOOP_STOP 1 -- "$PY" "$GUARD" findings --run-id fnd-run --unit U1 --file "$WORK/fnd-r3.json"
[ "$(jget '["route"]')" = "escalate" ] || fail "findings: second repeat routes to a takeover"
[ "$(jget '["signals"]')" = "['repeating']" ] || fail "findings: second repeat fires the repeating signal"
printf '| input | state | must happen |\n' >"$WORK/fnd-table.md"
expect DESIGN_REVIEW_RECORDED 0 -- "$PY" "$GUARD" design-review --run-id fnd-run --unit U1 --file "$WORK/fnd-table.md" --reason "empty input handled in one place"
expect SPAWNED 0 -- "$PY" "$GUARD" spawn --run-id fnd-run --unit U1 --role takeover --step 1
expect SPAWNED 0 -- "$PY" "$GUARD" spawn --run-id fnd-run --unit U1 --role verify
fnd r5 '{"unit":"U1","findings":[]}'
expect FINDINGS_CLEAR 0 -- "$PY" "$GUARD" findings --run-id fnd-run --unit U1 --file "$WORK/fnd-r5.json"
# The same drift twice is flagged on the second verdict.
printf '{"unit":"U1","plan_digest":"%s","verdict":"drift","extra_work":[],"missing_work":["the export button"]}\n' \
  "$FND_DIGEST" >"$WORK/fnd-d.json"
expect VERDICT_DRIFT 1 -- "$PY" "$GUARD" verdict --run-id fnd-run --unit U1 --file "$WORK/fnd-d.json"
[ "$(jget '["repeating"]')" = "False" ] || fail "drift: first drift is not repeating"
expect VERDICT_DRIFT 1 -- "$PY" "$GUARD" verdict --run-id fnd-run --unit U1 --file "$WORK/fnd-d.json"
[ "$(jget '["repeating"]')" = "True" ] || fail "drift: identical drift should be repeating"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$FND"

# --------- review severity gating and the round cap: only critical/high/(reachable) medium block
# Rewritten for the local semantics: no ESCALATE and no `residual` at the review
# cap. A low-only round is FINDINGS_NONBLOCKING; the cap routes to a takeover
# by a different provider (LOOP_STOP, route escalate). Deeper coverage (signals,
# old-format rounds, medium/reachable matrix) is in tests/test_plan_guard_review.py.
RC="$WORK/review-cap"
new_fixture_repo "$RC"
cat >"$RC/plan.md" <<'PLAN'
## Implementation Units

### U1. First

**Goal** - g
**Dependencies** - none
**Files** - `a.txt`
**Approach** - straight-line

### U2. Second

**Goal** - g
**Dependencies** - none
**Files** - `b.txt`
**Approach** - straight-line
PLAN
printf 'QUALITY_HARD_GATE=off\nMAX_REVIEW_ROUNDS=2\n' >"$RC/.plan-guard.conf"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id rc-run --plan "$RC/plan.md" --repo "$RC"
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id rc-run --unit U1
rc() { printf '%s\n' "$3" >"$WORK/rc-$2.json"; }
rc_run() { expect "$1" "$2" -- "$PY" "$GUARD" findings --run-id rc-run --unit "$3" --file "$WORK/rc-$4.json"; }
# A finding with no severity is accepted (and blocks, with a hint); an unknown severity is refused.
rc U1 p5 '{"unit":"U1","findings":[{"severity":"P5","file":"a.txt","title":"Bad severity"}]}'
rc_run REFUSED 1 U1 p5
rc U1 oldp1 '{"unit":"U1","findings":[{"severity":"P1","file":"a.txt","title":"Old scale"}]}'
rc_run REFUSED 1 U1 oldp1
rc U1 bad '{"unit":"U1","findings":[{"severity":"high","file":"a.txt","title":"Bad reachable","reachable":"no"}]}'
rc_run REFUSED 1 U1 bad
rc U1 nits '{"unit":"U1","findings":[{"severity":"low","file":"a.txt","title":"Rename var"},{"severity":"low","file":"a.txt","title":"Trailing space"}]}'
rc_run FINDINGS_NONBLOCKING 0 U1 nits
[ "$(jget '["round"]')" = "1" ] || fail "review cap: refused calls must not record rounds"
[ "$(jget '["nonblocking"].__len__()')" = "2" ] || fail "review cap: two low findings should be listed as nonblocking"
rc U1 nit2 '{"unit":"U1","findings":[{"severity":"low","file":"a.txt","title":"trailing space!"}]}'
rc_run FINDINGS_NONBLOCKING 0 U1 nit2
rc U1 medun '{"unit":"U1","findings":[{"severity":"medium","reachable":false,"file":"a.txt","title":"Unreachable branch"}]}'
rc_run FINDINGS_NONBLOCKING 0 U1 medun
rc U1 nosev '{"unit":"U1","findings":[{"file":"a.txt","title":"No severity"}]}'
# Round 4 on a cap of 2: the unrated finding blocks (so the cap fires) and carries the hint.
rc_run LOOP_STOP 1 U1 nosev
[ "$(jget '["route"]')" = "escalate" ] || fail "review cap: the cap routes to a takeover"
[ "$(jget '["blocking_count"]')" = "1" ] || fail "review cap: a finding with no severity must block"
[ "$(jget '["hint"]' | grep -c severity)" = "1" ] || fail "review cap: a finding with no severity should carry the hint"
expect RELEASED 0 -- "$PY" "$GUARD" release-flight --run-id rc-run --unit U1
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id rc-run --unit U2
rc U2 mix '{"unit":"U2","findings":[{"severity":"high","file":"b.txt","title":"Lost update"},{"severity":"low","file":"b.txt","title":"Comment typo"}]}'
rc_run FINDINGS_RECORDED 0 U2 mix
[ "$(jget '["blocking_count"]')" = "1" ] || fail "review cap: only the high counts"
[ "$(jget '["count"]')" = "2" ] || fail "review cap: both findings are recorded"
rc U2 new '{"unit":"U2","findings":[{"severity":"critical","file":"b.txt","title":"Data loss on retry"}]}'
rc_run LOOP_STOP 1 U2 new
[ "$(jget '["round_cap"]')" = "2" ] || fail "review cap: detail carries the cap"
[ "$(jget '["route"]')" = "escalate" ] || fail "review cap: the first cap hit routes to a takeover"
[ "$(jget '["signals"]')" = "['cap']" ] || fail "review cap: the signal is named cap"
printf 'state table\n' >"$WORK/rc-table.md"
expect DESIGN_REVIEW_RECORDED 0 -- "$PY" "$GUARD" design-review --run-id rc-run --unit U2 --file "$WORK/rc-table.md" --reason "retry path tabled"
rc U2 new2 '{"unit":"U2","findings":[{"severity":"critical","file":"b.txt","title":"Another loss"}]}'
rc_run LOOP_STOP 1 U2 new2
[ "$(jget '["route"]')" = "escalate" ] || fail "review cap: a blocked round with no takeover still escalates"
rc U2 nits '{"unit":"U2","findings":[{"severity":"low","file":"b.txt","title":"Comment typo"}]}'
rc_run FINDINGS_NONBLOCKING 0 U2 nits
printf 'QUALITY_HARD_GATE=off\nMAX_REVIEW_ROUNDS=zero\n' >"$RC/.plan-guard.conf"
rc_run REFUSED 1 U2 new
printf 'QUALITY_HARD_GATE=off\nMAX_REVIEW_ROUNDS=2\n' >"$RC/.plan-guard.conf"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$RC"

# --------- review loop: spawn registry, rounds counted, signals, escalation ladder
# No config: the default cap is 3 (a full review and two reviews of changes).
LOOP="$WORK/loop"
new_fixture_repo "$LOOP"
cat >"$LOOP/plan.md" <<'PLAN'
## Implementation Units

### U1. Ladder stop

**Goal** - g
**Dependencies** - none
**Files** - `l1.txt`
**Approach** - straight-line

### U2. Ladder verified

**Goal** - g
**Dependencies** - none
**Files** - `l2.txt`
**Approach** - straight-line

### U3. History

**Goal** - g
**Dependencies** - none
**Files** - `l3.txt`
**Approach** - straight-line

### U4. Registry

**Goal** - g
**Dependencies** - none
**Files** - `l4.txt`
**Approach** - straight-line

### U5. Unbriefed

**Goal** - g
**Dependencies** - none
**Files** - `l5.txt`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id loop-run --plan "$LOOP/plan.md" --repo "$LOOP"
for u in U1 U2 U3 U4; do
  expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id loop-run --unit "$u"
  expect RELEASED 0 -- "$PY" "$GUARD" release-flight --run-id loop-run --unit "$u"
done
lp() { printf '%s\n' "$3" >"$WORK/loop-$2.json"; }
lp_run() { expect "$1" "$2" -- "$PY" "$GUARD" findings --run-id loop-run --unit "$3" --file "$WORK/loop-$4.json"; }
spawn() { expect "$1" "$2" -- "$PY" "$GUARD" spawn --run-id loop-run --unit "${@:3}"; }
LOOP_DIGEST="$("$PY" "$GUARD" status --run-id loop-run | sed -n '2p' | "$PY" -c 'import json,sys;print(json.load(sys.stdin)["plan_digest"])')"
loop_verdict() {
  printf '{"unit":"%s","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' "$1" "$LOOP_DIGEST" >"$WORK/loop-v-$1.json"
  expect "$2" "$3" -- "$PY" "$GUARD" verdict --run-id loop-run --unit "$1" --file "$WORK/loop-v-$1.json"
}
printf '| input | state | must happen |\n|---|---|---|\n| empty | new | reject |\n' >"$WORK/loop-table.md"

# Unknown unit and an unknown role.
spawn NOT_FOUND 1 U5 --role review
expect "" 2 -- "$PY" "$GUARD" spawn --run-id loop-run --unit U1 --role builder

# U1: the ladder to stopped. A review registered first, then a round whose
# blocking finding broke the code next to the previous repair.
spawn SPAWNED 0 U1 --role review --agent rev-1 --note "full review"
[ "$(jget '["reviews"]')" = "1" ] || fail "spawn: one review counted"
[ "$(jget '["round_cap"]')" = "3" ] || fail "spawn: the default cap is 3"
[ "$(jget '["reviews_left"]')" = "2" ] || fail "spawn: two reviews left before the cap"
spawn REFUSED 1 U1 --role verify
grep -q "no takeover is registered" "$ERR" || fail "spawn: verify without a takeover names why"
spawn REFUSED 1 U1 --role takeover --step 1
grep -q "spawn --run-id loop-run --unit U1 --role review" "$ERR" || fail "spawn: takeover on an open loop names the review recovery"
expect REFUSED 1 -- "$PY" "$GUARD" design-review --run-id loop-run --unit U1 --file "$WORK/loop-table.md" --reason "too early"
lp U1 nb '{"unit":"U1","findings":[{"severity":"high","file":"l1.txt","title":"Retry loses the cart","neighbor":true}]}'
lp_run LOOP_STOP 1 U1 nb
[ "$(jget '["route"]')" = "escalate" ] || fail "ladder: a first signal routes straight to a takeover"
[ "$(jget '["signals"]')" = "['neighbor']" ] || fail "ladder: the neighbor signal fires on its own"
[ "$(jget '["loop_state"]')" = "escalation-required" ] || fail "ladder: state is escalation-required"
[ "$(jget '["step"]')" = "1" ] || fail "ladder: the first takeover is step 1"
[ "$(jget '["resolve"]')" = "python3 <skills-root>/ship-models/scripts/ship-models.py resolve --harness claude --role exceptional --step 1" ] \
  || fail "ladder: escalate names the exact resolve command"
grep -q "plan-guard.py spawn --run-id loop-run --unit U1 --role takeover" "$ERR" || fail "ladder: the stop names the takeover spawn"
# No review and no repair until a takeover is recorded; no verdict either.
spawn LOOP_STOPPED 1 U1 --role review
grep -q "role takeover" "$ERR" || fail "spawn: a review refused for the loop names the takeover"
spawn LOOP_STOPPED 1 U1 --role repair
loop_verdict U1 LOOP_STOPPED 1
# The driver's state table is optional input for the takeover and reopens nothing.
expect REFUSED 1 -- "$PY" "$GUARD" design-review --run-id loop-run --unit U1 --file "$WORK/loop-missing.md" --reason "x"
expect DESIGN_REVIEW_RECORDED 0 -- "$PY" "$GUARD" design-review --run-id loop-run --unit U1 --file "$WORK/loop-table.md" --reason "cart retry tabled"
[ "$(jget '["loop_state"]')" = "escalation-required" ] || fail "state table: the loop stays halted"
spawn LOOP_STOPPED 1 U1 --role review
spawn REFUSED 1 U1 --role verify
spawn REFUSED 1 U1 --role takeover
grep -q "role takeover --step 1" "$ERR" || fail "spawn: a takeover without --step names the step"
spawn SPAWNED 0 U1 --role takeover --step 1 --agent take-1
[ "$(jget '["takeovers"]')" = "1" ] || fail "spawn: the takeover is counted"
expect LOG_RENDERED 0 -- "$PY" "$GUARD" log --run-id loop-run --render
printf '%s\n' "$LAST_OUT" | grep -q "cart retry tabled" || fail "state table: the decision is logged with its reason"
printf '%s\n' "$LAST_OUT" | grep -q "same-provider" || fail "takeover: plain Claude Code logs the same-provider fallback"
spawn LOOP_STOPPED 1 U1 --role review
spawn SPAWNED 0 U1 --role verify --agent ver-1
lp U1 r3 '{"unit":"U1","findings":[{"severity":"critical","file":"l1.txt","title":"Cart emptied on retry"}]}'
lp_run LOOP_STOP 1 U1 r3
[ "$(jget '["route"]')" = "stop" ] || fail "ladder: a blocking verify round stops the unit"
[ "$(jget '["loop_state"]')" = "stopped" ] || fail "ladder: state is stopped"
jget '["ask"]' | grep -q "what breaks" || fail "ladder: the stop asks for what breaks and what is proposed"
spawn LOOP_STOPPED 1 U1 --role review
spawn LOOP_STOPPED 1 U1 --role repair
loop_verdict U1 LOOP_STOPPED 1
grep -q "override --run-id loop-run --unit U1" "$ERR" || fail "verdict: a stopped unit names override as the exit"
expect OVERRIDDEN 0 -- "$PY" "$GUARD" override --run-id loop-run --unit U1 --reason "owner accepts the cart risk"

# U2: a clear verify round after the takeover reopens the loop; a later
# blocking round (round 3: the cap) escalates again at step 2; the verdict is then accepted.
lp U2 nb '{"unit":"U2","findings":[{"severity":"high","file":"l2.txt","title":"Edge broken by fix","neighbor":true}]}'
lp_run LOOP_STOP 1 U2 nb
[ "$(jget '["route"]')" = "escalate" ] || fail "ladder: U2 escalates"
spawn SPAWNED 0 U2 --role takeover --step 1
spawn SPAWNED 0 U2 --role verify
lp U2 clear '{"unit":"U2","findings":[]}'
lp_run FINDINGS_CLEAR 0 U2 clear
expect STATUS 0 -- "$PY" "$GUARD" status --run-id loop-run
[ "$(jget '["units"]["U2"]["loop_state"]')" = "open" ] || fail "ladder: a clear verify round reopens the loop"
lp U2 b3 '{"unit":"U2","findings":[{"severity":"high","file":"l2.txt","title":"New regression"}]}'
lp_run LOOP_STOP 1 U2 b3
[ "$(jget '["step"]')" = "2" ] || fail "ladder: the second escalation is step 2"
spawn SPAWNED 0 U2 --role takeover --step 2
spawn SPAWNED 0 U2 --role verify
lp_run FINDINGS_CLEAR 0 U2 clear
loop_verdict U2 VERDICT_CLEAN 0

# U3: a 3-round history recorded with no agent registered reaches the cap by itself.
for n in 1 2; do
  lp U3 "h$n" "{\"unit\":\"U3\",\"findings\":[{\"severity\":\"high\",\"file\":\"l3.txt\",\"title\":\"Defect $n\"}]}"
  lp_run FINDINGS_RECORDED 0 U3 "h$n"
  [ "$(jget '["unregistered"]')" = "True" ] || fail "history: round $n without a spawn is marked unregistered"
done
jget '["spawn_hint"]' | grep -q "plan-guard.py spawn" || fail "history: an unregistered round hints at spawn"
lp U3 h3 '{"unit":"U3","findings":[{"severity":"high","file":"l3.txt","title":"Defect 3"}]}'
lp_run LOOP_STOP 1 U3 h3
[ "$(jget '["round"]')" = "3" ] || fail "history: the third round"
[ "$(jget '["signals"]')" = "['cap']" ] || fail "history: the cap signal fires at round 3"
[ "$(jget '["route"]')" = "escalate" ] || fail "history: the cap routes to a takeover"

# U4: rounds counted from the registry (cap raised so the count shows). Round 1's
# four lenses, spawned together, are one round. A review spawned after a
# recorded round (the driver fixed it itself) starts round 2; a review after a
# repair starts round 3. Only rounds 1 and 3 are recorded, so the recorded round
# is round 3. A round with no spawn since the previous one still counts, marked
# unregistered.
printf 'QUALITY_HARD_GATE=off\nMAX_REVIEW_ROUNDS=4\n' >"$LOOP/.plan-guard.conf"
for lens in correctness adversarial security human-factors; do
  spawn SPAWNED 0 U4 --role review --note "$lens"
done
[ "$(jget '["rounds"]')" = "1" ] || fail "registry: four lenses spawned together are one round"
[ "$(jget '["reviews_left"]')" = "3" ] || fail "registry: three reviews left after round 1's lenses"
lp U4 r1 '{"unit":"U4","findings":[{"severity":"high","file":"l4.txt","title":"First defect"}]}'
lp_run FINDINGS_RECORDED 0 U4 r1
[ "$(jget '["round"]')" = "1" ] || fail "registry: round 1's lenses record as round 1"
spawn SPAWNED 0 U4 --role review
[ "$(jget '["rounds"]')" = "2" ] || fail "registry: a review after a recorded round is a new round"
spawn SPAWNED 0 U4 --role repair
spawn SPAWNED 0 U4 --role review
[ "$(jget '["rounds"]')" = "3" ] || fail "registry: a review after a repair is a new round"
lp U4 r2 '{"unit":"U4","findings":[{"severity":"high","file":"l4.txt","title":"Second defect"}]}'
lp_run FINDINGS_RECORDED 0 U4 r2
[ "$(jget '["round"]')" = "3" ] || fail "registry: the round number counts the spawned rounds"
[ "$(jget '.get("unregistered")')" = "None" ] || fail "registry: a spawned round is not unregistered"
lp U4 r3 '{"unit":"U4","findings":[{"severity":"high","file":"l4.txt","title":"Third defect"}]}'
lp_run LOOP_STOP 1 U4 r3
[ "$(jget '["round"]')" = "4" ] || fail "registry: an unregistered round still counts"
[ "$(jget '["unregistered"]')" = "True" ] || fail "registry: the unspawned round is marked"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id loop-run
[ "$(jget '["units"]["U4"]["rounds_counted"]')" = "4" ] || fail "status: rounds counted from the registry"
[ "$(jget '["units"]["U4"]["spawns"]["review"]')" = "6" ] || fail "status: spawns shown"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$LOOP"

# --------- a T3 run: the takeover and its verify review prove they ran on other providers
T3="$WORK/t3run"
new_fixture_repo "$T3"
cat >"$T3/plan.md" <<'PLAN'
## Implementation Units

### U1. Takeover provider

**Goal** - g
**Dependencies** - none
**Files** - `t1.txt`
**Approach** - straight-line
PLAN
printf 'QUALITY_HARD_GATE=off\nMAX_REVIEW_ROUNDS=1\n' >"$T3/.plan-guard.conf"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --delegation t3 --run-id t3-run --plan "$T3/plan.md" --repo "$T3"
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id t3-run --unit U1
printf '{"unit":"U1","findings":[{"severity":"high","file":"t1.txt","title":"Bad one"}]}\n' >"$WORK/t3-f.json"
expect LOOP_STOP 1 -- "$PY" "$GUARD" findings --run-id t3-run --unit U1 --file "$WORK/t3-f.json"
[ "$(jget '["route"]')" = "escalate" ] || fail "t3: one blocking round at a cap of 1 escalates"
t3spawn() { expect "$1" "$2" -- "$PY" "$GUARD" spawn --run-id t3-run --unit U1 "${@:3}"; }
t3spawn REFUSED 1 --role takeover --step 1
grep -q "provider=" "$ERR" || fail "t3: a takeover with no provider note is refused and says what to add"
t3spawn REFUSED 1 --role takeover --step 1 --note "provider=claude model=m effort=high avoid=claude"
grep -q "different provider" "$ERR" || fail "t3: a takeover on the author's provider is refused"
t3spawn REFUSED 1 --role takeover --step 1 --note "provider=codex model=m effort=low avoid=claude"
t3spawn SPAWNED 0 --role takeover --step 1 --note "provider=codex model=m effort=high avoid=claude"
t3spawn REFUSED 1 --role verify --note "provider=codex model=m"
t3spawn SPAWNED 0 --role verify --note "provider=claude model=m"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$T3"

# --------- loop signals, one each (cap far away)
SIG="$WORK/signals"
new_fixture_repo "$SIG"
{
  printf '## Implementation Units\n'
  for n in 1 2 3 4 5 6; do
    printf '\n### U%s. Signal %s\n\n**Goal** - g\n**Dependencies** - none\n**Files** - `s%s.txt`\n**Approach** - straight-line\n' "$n" "$n" "$n"
  done
} >"$SIG/plan.md"
printf 'QUALITY_HARD_GATE=off\nMAX_REVIEW_ROUNDS=9\n' >"$SIG/.plan-guard.conf"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id sig-run --plan "$SIG/plan.md" --repo "$SIG"
for u in U1 U2 U3 U4 U5 U6; do
  expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id sig-run --unit "$u"
  expect RELEASED 0 -- "$PY" "$GUARD" release-flight --run-id sig-run --unit "$u"
done
# Each finding names its unit's own file (Un declares sn.txt): a file outside the unit is a driver item, not a signal.
sg() { printf '{"unit":"%s","findings":[%s]}\n' "$1" "${3//\"file\":\"f\"/\"file\":\"s${1#U}.txt\"}" >"$WORK/sig-$1-$2.json"; }
sg_run() { expect "$1" "$2" -- "$PY" "$GUARD" findings --run-id sig-run --unit "$3" --file "$WORK/sig-$3-$4.json"; }
hi() { printf '{"severity":"high","file":"f","title":"%s"%s}' "$1" "${2:-}"; }
# fix-not-falling: fix-caused medium-or-worse findings 1, 1, 1 -- not falling from round 3.
sg U1 1 "$(hi "Fix one" ',"origin":"fix"')"
sg_run FINDINGS_RECORDED 0 U1 1
sg U1 2 "$(hi "Fix two" ',"origin":"fix"')"
sg_run FINDINGS_RECORDED 0 U1 2
sg U1 3 "$(hi "Fix three" ',"origin":"fix"')"
sg_run LOOP_STOP 1 U1 3
[ "$(jget '["signals"]')" = "['fix-not-falling']" ] || fail "signals: fix-not-falling fires alone"
# Falling (2 then 1) does not fire.
sg U5 1 "$(hi "A" ',"origin":"fix"'),$(hi "B" ',"origin":"fix"')"
sg_run FINDINGS_RECORDED 0 U5 1
sg U5 2 "$(hi "C" ',"origin":"fix"'),$(hi "D" ',"origin":"fix"')"
sg_run FINDINGS_RECORDED 0 U5 2
sg U5 3 "$(hi "E" ',"origin":"fix"')"
sg_run FINDINGS_RECORDED 0 U5 3
# returned: blocking in round 1, fixed in round 2, back in round 3.
sg U2 1 "$(hi "Lost update")"
sg_run FINDINGS_RECORDED 0 U2 1
sg U2 2 "$(hi "Other")"
sg_run FINDINGS_RECORDED 0 U2 2
sg U2 3 "$(hi "lost update!")"
sg_run LOOP_STOP 1 U2 3
[ "$(jget '["signals"]')" = "['returned']" ] || fail "signals: returned fires alone"
[ "$(jget '["returned"]')" = "['lost update!']" ] || fail "signals: the returned finding is named"
# same-flow: a medium finding that cannot be reached still counts for the flow.
sg U3 1 '{"severity":"medium","reachable":false,"file":"f","title":"Odd state","flow":"checkout"}'
sg_run FINDINGS_NONBLOCKING 0 U3 1
sg U3 2 "$(hi "Double charge" ',"flow":"checkout"')"
sg_run LOOP_STOP 1 U3 2
[ "$(jget '["signals"]')" = "['same-flow']" ] || fail "signals: same-flow fires alone"
# neighbor, on round 1, and the new fields are validated.
sg U4 bad '{"severity":"high","file":"f","title":"t","neighbor":"yes"}'
sg_run REFUSED 1 U4 bad
sg U4 badflow '{"severity":"high","file":"f","title":"t","flow":" "}'
sg_run REFUSED 1 U4 badflow
sg U4 1 "$(hi "Broke the caller" ',"neighbor":true')"
sg_run LOOP_STOP 1 U4 1
[ "$(jget '["signals"]')" = "['neighbor']" ] || fail "signals: neighbor fires alone"
# repeating: one blocking finding in three rounds in a row (a new builder repeated it too).
sg U6 1 "$(hi "Same defect")"
sg_run FINDINGS_RECORDED 0 U6 1
sg_run REPEATING 1 U6 1
[ "$(jget '["route"]')" = "new-builder" ] || fail "signals: the first repeat routes to a new builder"
sg_run LOOP_STOP 1 U6 1
[ "$(jget '["signals"]')" = "['repeating']" ] || fail "signals: repeating fires alone on the third round"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$SIG"

# --------- file claims: claim, packet, result and the commit gate
CLM="$WORK/claims"
new_fixture_repo "$CLM"
cat >"$CLM/plan.md" <<'PLAN'
## Implementation Units

### U1. First on a

**Goal** - g
**Dependencies** - none
**Files** - `a.txt`
**Approach** - straight-line

### U2. Bee

**Goal** - g
**Dependencies** - none
**Files** - `b.txt`
**Approach** - straight-line

### U3. Second on a

**Goal** - g
**Dependencies** - none
**Files** - `a.txt`
**Approach** - straight-line

### U4. Ee

**Goal** - g
**Dependencies** - none
**Files** - `e.txt`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id clm-run --plan "$CLM/plan.md" --repo "$CLM"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id clm-run
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id clm-run --unit U1
[ "$(jget '["shared_declared"]')" = "[]" ] || fail "claims: nothing shared for the first holder"
expect RELEASED 0 -- "$PY" "$GUARD" release-flight --run-id clm-run --unit U1
# A declared file already held by another open unit is reported, never refused.
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id clm-run --unit U3
[ "$(jget '["shared_declared"][0]["unit"]')" = "U1" ] || fail "claims: packet reports the shared declared file"
expect RELEASED 0 -- "$PY" "$GUARD" release-flight --run-id clm-run --unit U3
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id clm-run --unit U4
expect RELEASED 0 -- "$PY" "$GUARD" release-flight --run-id clm-run --unit U4
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id clm-run --unit U2
expect CLAIM_CONFLICT 1 -- "$PY" "$GUARD" claim --run-id clm-run --unit U2 --file a.txt
[ "$(jget '["conflicts"][0]["unit"]')" = "U1" ] || fail "claims: the conflict names the holder"
grep -q "claim --run-id clm-run --release --unit U1 --file a.txt" "$ERR" || fail "claims: the conflict names the release"
expect CLAIMED 0 -- "$PY" "$GUARD" claim --run-id clm-run --unit U2 --file ./c.txt
[ "$(jget '["files"]')" = "['c.txt']" ] || fail "claims: paths are normalized"
expect REFUSED 1 -- "$PY" "$GUARD" claim --run-id clm-run --unit U2 --file ../x.txt
expect NOT_FOUND 1 -- "$PY" "$GUARD" claim --run-id clm-run --unit U9 --file c.txt
# A merge-free path (MERGE_FREE_PATHS or GENERATED_PATHS: lists every unit adds to, generated files) is claimed by both.
cp "$CLM/.plan-guard.conf" "$WORK/clm-conf.bak" 2>/dev/null || : >"$WORK/clm-conf.bak"
printf 'MERGE_FREE_PATHS=lists/,codes.txt\nGENERATED_PATHS=gen/*.go\n' >>"$CLM/.plan-guard.conf"
expect CLAIMED 0 -- "$PY" "$GUARD" claim --run-id clm-run --unit U1 --file lists/tables.txt --file codes.txt --file gen/m.go --file d.txt
expect CLAIMED 0 -- "$PY" "$GUARD" claim --run-id clm-run --unit U2 --file lists/tables.txt --file codes.txt --file gen/m.go
expect CLAIM_CONFLICT 1 -- "$PY" "$GUARD" claim --run-id clm-run --unit U2 --file d.txt
cp "$WORK/clm-conf.bak" "$CLM/.plan-guard.conf"; [ -s "$CLM/.plan-guard.conf" ] || rm -f "$CLM/.plan-guard.conf"
expect CLAIM_CONFLICT 1 -- "$PY" "$GUARD" claim --run-id clm-run --unit U2 --file codes.txt
expect CLAIM_RELEASED 0 -- "$PY" "$GUARD" claim --run-id clm-run --unit U1 --file lists/tables.txt --file codes.txt --file gen/m.go --file d.txt --release --reason "merge-free test"
expect CLAIM_RELEASED 0 -- "$PY" "$GUARD" claim --run-id clm-run --unit U2 --file lists/tables.txt --file codes.txt --file gen/m.go --release --reason "merge-free test"
expect CLAIMS 0 -- "$PY" "$GUARD" claims --run-id clm-run --unit U2
[ "$(jget '["claims"].__len__()')" = "2" ] || fail "claims: U2 holds b.txt and c.txt"
# result claims what the worker reported; a conflict refuses and records nothing.
printf '{"terminal_status":"completed","summary":"s","changed_files":["b.txt","a.txt"],"evidence":["e"],"scope_expansion":null}\n' >"$WORK/clm-res.json"
expect CLAIM_CONFLICT 1 -- "$PY" "$GUARD" result --run-id clm-run --unit U2 --file "$WORK/clm-res.json"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id clm-run
[ "$(jget '["units"]["U2"]["has_result"]')" = "False" ] || fail "claims: a refused result is not recorded"
# Releasing needs a reason, and is logged. The next holder in line then holds a.txt.
expect REFUSED 1 -- "$PY" "$GUARD" claim --run-id clm-run --unit U1 --file a.txt --release
expect CLAIM_RELEASED 0 -- "$PY" "$GUARD" claim --run-id clm-run --unit U1 --file a.txt --release --reason "U1 abandoned"
expect CLAIM_CONFLICT 1 -- "$PY" "$GUARD" claim --run-id clm-run --unit U2 --file a.txt
[ "$(jget '["conflicts"][0]["unit"]')" = "U3" ] || fail "claims: the next declared holder holds the file"
expect CLAIM_RELEASED 0 -- "$PY" "$GUARD" claim --run-id clm-run --unit U3 --file a.txt --release --reason "U3 waits"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id clm-run --unit U2 --file "$WORK/clm-res.json"
expect LOG_RENDERED 0 -- "$PY" "$GUARD" log --run-id clm-run --render
printf '%s\n' "$LAST_OUT" | grep -q "U1 abandoned" || fail "claims: a release is logged with its reason"
# The commit gate: a file of another open unit, or a file neither declared nor claimed, is refused.
expect OVERRIDDEN 0 -- "$PY" "$GUARD" override --run-id clm-run --unit U2 --reason "gate test"
CLM_TOKEN="$(jget '["commit_token"]')"
clm_commit() {
  set +e
  git -C "$CLM" commit -q -m "feat: bee

Plan-Unit: U2
Ship-Token: $CLM_TOKEN" >"$WORK/clm-commit.log" 2>&1
  CLM_RC=$?
  set -e
}
printf 'b\n' >"$CLM/b.txt"; printf 'e\n' >"$CLM/e.txt"; printf 'd\n' >"$CLM/d.txt"; printf 'c\n' >"$CLM/c.txt"
git -C "$CLM" add b.txt e.txt
clm_commit
[ "$CLM_RC" != "0" ] || fail "claims: a commit taking another open unit's file must be refused"
grep -q "e.txt is staged for U2 but claimed by U4" "$WORK/clm-commit.log" || fail "claims: the gate names the file and the unit"
git -C "$CLM" reset -q e.txt
git -C "$CLM" add d.txt
clm_commit
[ "$CLM_RC" != "0" ] || fail "claims: a commit taking an unclaimed, undeclared file must be refused"
grep -q "plan-guard.py claim --run-id clm-run --unit U2 --file d.txt" "$WORK/clm-commit.log" || fail "claims: the gate names the claim recovery"
git -C "$CLM" reset -q d.txt
# A merge-free file another open unit holds is let through by the commit gate and the audit.
cp "$CLM/.plan-guard.conf" "$WORK/clm-conf2.bak" 2>/dev/null || : >"$WORK/clm-conf2.bak"
printf 'MERGE_FREE_PATHS=f.txt\n' >>"$CLM/.plan-guard.conf"
expect CLAIMED 0 -- "$PY" "$GUARD" claim --run-id clm-run --unit U4 --file f.txt
expect CLAIMED 0 -- "$PY" "$GUARD" claim --run-id clm-run --unit U2 --file f.txt
printf 'f\n' >"$CLM/f.txt"
git -C "$CLM" add c.txt f.txt
clm_commit
[ "$CLM_RC" = "0" ] || fail "claims: declared and claimed files commit: $(cat "$WORK/clm-commit.log")"
# Committed, U2 is no longer open: its files can be claimed again.
expect CLAIMED 0 -- "$PY" "$GUARD" claim --run-id clm-run --unit U4 --file b.txt
# The audit names a committed file another open unit held at commit time.
git -C "$CLM" add e.txt
git -C "$CLM" commit -q --no-verify -m "fix: bee again

Plan-Unit: U2
Ship-Token: $CLM_TOKEN"
expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id clm-run
[ "$(jget '["claimed_by_other"]["U2"][0]["claimed_by"]')" = "U4" ] || fail "audit: claimed_by_other names the holder"
[ "$(jget '["claimed_by_other"]["U2"][0]["file"]')" = "e.txt" ] || fail "audit: claimed_by_other names the file"
[ "$(jget '["claimed_by_other"]["U2"].__len__()')" = "1" ] || fail "audit: a merge-free file is not claimed_by_other"
cp "$WORK/clm-conf2.bak" "$CLM/.plan-guard.conf"; [ -s "$CLM/.plan-guard.conf" ] || rm -f "$CLM/.plan-guard.conf"
# A parked unit's claim gives way to a working unit, on the record; its next claim resumes it.
expect CLAIM_CONFLICT 1 -- "$PY" "$GUARD" claim --run-id clm-run --unit U3 --file b.txt
expect REFUSED 1 -- "$PY" "$GUARD" park --run-id clm-run --unit U4
expect PARKED 0 -- "$PY" "$GUARD" park --run-id clm-run --unit U4 --reason "waits on U3"
expect CLAIMED 0 -- "$PY" "$GUARD" claim --run-id clm-run --unit U3 --file b.txt
[ "$(jget '["taken"][0]["from"]')" = "U4" ] || fail "park: the parked holder's claim is taken: $LAST_OUT"
expect LOG_RENDERED 0 -- "$PY" "$GUARD" log --run-id clm-run --render
printf '%s\n' "$LAST_OUT" | grep -q "U4 is parked (waits on U3)" || fail "park: the taking is logged with its reason"
expect CLAIM_CONFLICT 1 -- "$PY" "$GUARD" claim --run-id clm-run --unit U4 --file b.txt
expect CLAIMS 0 -- "$PY" "$GUARD" claims --run-id clm-run --unit U4
[ "$(jget '["claims"][0]["parked"]')" = "False" ] || fail "park: a claim by the parked unit resumes it: $LAST_OUT"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$CLM"

# A later area's claim gives way to an earlier area's unit (built early under EARLY_BUILD=on).
ARX="$WORK/area-yield"
new_fixture_repo "$ARX"
cat >"$ARX/plan.md" <<'PLAN'
## Implementation Units

## Setup

### U1. First

**Goal** - g
**Dependencies** - none
**Files** - `a.txt`
**Approach** - straight-line

## Screens

### U2. Second

**Goal** - g
**Dependencies** - none
**Files** - `b.txt`
**Approach** - straight-line
PLAN
printf 'EARLY_BUILD=on\n' >>"$ARX/.plan-guard.conf"
git -C "$ARX" add -A; git -C "$ARX" commit -qm "plan"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id arx-run --plan "$ARX/plan.md" --repo "$ARX"
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id arx-run --unit U2
expect RELEASED 0 -- "$PY" "$GUARD" release-flight --run-id arx-run --unit U2
expect CLAIMED 0 -- "$PY" "$GUARD" claim --run-id arx-run --unit U2 --file x.txt
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id arx-run --unit U1
expect RELEASED 0 -- "$PY" "$GUARD" release-flight --run-id arx-run --unit U1
expect CLAIMED 0 -- "$PY" "$GUARD" claim --run-id arx-run --unit U1 --file x.txt
[ "$(jget '["taken"][0]["from"]')" = "U2" ] || fail "area: the later area's claim gives way: $LAST_OUT"
expect CLAIM_CONFLICT 1 -- "$PY" "$GUARD" claim --run-id arx-run --unit U2 --file x.txt
[ "$(jget '["conflicts"][0]["unit"]')" = "U1" ] || fail "area: the earlier area keeps the file"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$ARX"

# --------- status --order: fan-out first, waits_on, since, and idle alerts on a fixed clock
ORD="$WORK/order"
new_fixture_repo "$ORD"
cat >"$ORD/plan.md" <<'PLAN'
## Implementation Units

### U1. Root

**Goal** - g
**Dependencies** - none
**Files** - `o1.txt`
**Approach** - straight-line

### U2. Middle

**Goal** - g
**Dependencies** - U1
**Files** - `o2.txt`
**Approach** - straight-line

### U3. Leaf

**Goal** - g
**Dependencies** - U2
**Files** - `o3.txt`
**Approach** - straight-line

### U4. Side

**Goal** - g
**Dependencies** - U1
**Files** - `o4.txt`
**Approach** - straight-line

### U5. Other root

**Goal** - g
**Dependencies** - none
**Files** - `o5.txt`
**Approach** - straight-line

### U6. Other leaf

**Goal** - g
**Dependencies** - U5
**Files** - `o6.txt`
**Approach** - straight-line
PLAN
PLAN_GUARD_NOW=2030-01-01T00:00:00Z expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id ord-run --plan "$ORD/plan.md" --repo "$ORD"
PLAN_GUARD_NOW=2030-01-01T00:30:00Z expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id ord-run --unit U5
PLAN_GUARD_NOW=2030-01-01T00:45:00Z expect STATUS 0 -- "$PY" "$GUARD" status --run-id ord-run --order
[ "$(jget '["order"].__len__()')" = "6" ] || fail "order: every open unit is listed"
ORD_UNITS="$(printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c 'import json,sys;print(" ".join(r["unit"] for r in json.load(sys.stdin)["order"]))')"
[ "$ORD_UNITS" = "U1 U2 U5 U3 U4 U6" ] || fail "order: by fan-out, most first, then plan order (got $ORD_UNITS)"
[ "$(jget '["order"][0]["fan_out"]')" = "3" ] || fail "order: U1 has three dependents"
[ "$(jget '["order"][1]["waits_on"]')" = "['U1']" ] || fail "order: U2 waits on U1"
[ "$(jget '["order"][2]["state"]')" = "in-flight" ] || fail "order: U5 is in flight"
[ "$(jget '["order"][2]["since"]')" = "2030-01-01T00:30:00Z" ] || fail "order: since is the last event"
ORD_ALERTS="$(printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c 'import json,sys;print(" ".join(a["unit"] for a in json.load(sys.stdin)["alerts"]))')"
[ "$ORD_ALERTS" = "U1" ] || fail "order: only U1 is idle past 20 minutes at 00:45 (got '$ORD_ALERTS')"
PLAN_GUARD_NOW=2030-01-01T01:00:00Z expect STATUS 0 -- "$PY" "$GUARD" status --run-id ord-run --order
ORD_ALERTS="$(printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c 'import json,sys;print(" ".join(a["unit"] for a in json.load(sys.stdin)["alerts"]))')"
[ "$ORD_ALERTS" = "U1 U5" ] || fail "order: U1 and U5 idle at 01:00, U2 waits (got '$ORD_ALERTS')"
printf 'QUALITY_HARD_GATE=off\nIDLE_ALERT_MINUTES=90\n' >"$ORD/.plan-guard.conf"
PLAN_GUARD_NOW=2030-01-01T01:00:00Z expect STATUS 0 -- "$PY" "$GUARD" status --run-id ord-run --order
[ "$(jget '["alerts"]')" = "[]" ] || fail "order: IDLE_ALERT_MINUTES is read from the config"
rm "$ORD/.plan-guard.conf"
PLAN_GUARD_NOW=yesterday expect REFUSED 1 -- "$PY" "$GUARD" status --run-id ord-run --order
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$ORD"

# --help of the new commands
for c in spawn design-review design-check size-accept metrics trial claim claims; do
  "$PY" "$GUARD" "$c" --help >"$WORK/help-$c.txt" 2>&1 || fail "help: $c --help failed"
done
grep -q -- "--role {review,repair,takeover,verify,design}" "$WORK/help-spawn.txt" || fail "help: spawn lists its roles"
grep -q -- "--release" "$WORK/help-claim.txt" || fail "help: claim shows --release"
"$PY" "$GUARD" status --help | grep -q -- "--order" || fail "help: status shows --order"
"$PY" "$GUARD" findings --help | grep -q "LOOP_STOP" || fail "help: findings names LOOP_STOP"

# ===================================== U2. stage machine, width, locking, migration
STG="$WORK/stages"
new_fixture_repo "$STG"
cat >"$STG/plan.md" <<'PLAN'
## Implementation Units

### U1. Model

**Goal** - g
**Dependencies** - none
**Files** - `src/model.ts`
**Approach** - straight-line

### U2. Header

**Goal** - g
**Dependencies** - none
**Files** - `src/header.tsx`
**Approach** - straight-line

### U3. Footer

**Goal** - g
**Dependencies** - none
**Files** - `src/footer.tsx`
**Approach** - straight-line

### U4. Model again

**Goal** - g
**Dependencies** - none
**Files** - `src/model.ts`
**Approach** - straight-line

### U5. Bundle

**Goal** - g
**Dependencies** - none
**Files** - `package.json`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id stg-run --plan "$STG/plan.md" --repo "$STG"
[ -f "$SHIP_LOOP_RUNS_ROOT/stg-run/lock" ] || fail "stages: lock should leave the run's lock file"
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id stg-run --unit U1 --wave
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id stg-run --unit U2 --wave
expect REFUSED 1 -- "$PY" "$GUARD" packet --run-id stg-run --unit U3 --wave
grep -q "width is 2" "$ERR" || fail "stages: the width refusal should name the width, got: $(cat "$ERR")"
grep -q MAX_PARALLEL_UNITS "$ERR" || fail "stages: the width refusal should name its config key"
expect REFUSED 1 -- "$PY" "$GUARD" packet --run-id stg-run --unit U4 --wave
grep -q "U1" "$ERR" || fail "stages: an overlap should name the unit it collides with"
expect REFUSED 1 -- "$PY" "$GUARD" packet --run-id stg-run --unit U5 --wave
grep -q "shared surface" "$ERR" || fail "stages: package.json should stay a shared surface under --wave"
expect IN_FLIGHT 1 -- "$PY" "$GUARD" packet --run-id stg-run --unit U3
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id stg-run --unit U1 --wave   # a re-packet is not a second unit
expect STATUS 0 -- "$PY" "$GUARD" status --run-id stg-run
[ "$(jget '["units"]["U1"]["stage"]')" = "building" ] || fail "stages: U1 should be building"
[ "$(jget '["units"]["U2"]["stage"]')" = "building" ] || fail "stages: U2 should be building"
[ "$(jget '["units"]["U3"]["stage"]')" = "pending" ] || fail "stages: U3 should still be pending"
for key in stage assignment_id builder_sid reviewer_sid branch worktree base_sha candidate_sha reviewed_shas last_event_ts; do
  printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c "import json,sys;sys.exit(0 if '$key' in json.load(sys.stdin)['units']['U1'] else 1)" \
    || fail "stages: status should list $key for a non-terminal unit"
done
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c "import json,sys;d=json.load(sys.stdin);sys.exit(0 if d['in_flight']==['U1','U2'] and 'assignment_id' not in d['units']['U3'] else 1)" \
  || fail "stages: in_flight should list U1 and U2, and a pending unit carries no owner fields"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id stg-run --unit U1
[ "$(jget '["state"]["stage"]')" = "building" ] || fail "stages: per-unit status should carry the stage"
[ "$(jget '["state"]["reviewed_shas"]')" = "[]" ] || fail "stages: reviewed_shas should default to a list"

# the width comes from the tracked config
printf 'QUALITY_HARD_GATE=off\nMAX_PARALLEL_UNITS=3\n' >"$STG/.plan-guard.conf"
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id stg-run --unit U3 --wave
printf 'QUALITY_HARD_GATE=off\nMAX_PARALLEL_UNITS=1\n' >"$STG/.plan-guard.conf"
expect RELEASED 0 -- "$PY" "$GUARD" release-flight --run-id stg-run --unit U3
expect REFUSED 1 -- "$PY" "$GUARD" packet --run-id stg-run --unit U3 --wave
grep -q "width is 1" "$ERR" || fail "stages: a width of 1 should refuse --wave"
rm -f "$STG/.plan-guard.conf"

# illegal transitions, stale assignments and config readers go through the module
"$PY" - "$GUARD" <<'PYSTG'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("plan_guard_mod", sys.argv[1])
pg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pg)

def check(cond, what):
    if not cond:
        print("SELFTEST FAIL: stages: " + what, file=sys.stderr)
        sys.exit(1)

for src, dsts in pg.TRANSITIONS.items():
    check(src in pg.STAGES and all(d in pg.STAGES for d in dsts), "transition table names an unknown stage")
check(pg.TRANSITIONS["integrated"] == (), "integrated is terminal")
check("integrating" in pg.TRANSITIONS["integrating"], "integrating keeps its self-edge")
check("certified" not in pg.TRANSITIONS["building"], "building has no edge to certified")

man = pg.load_manifest("stg-run")
before = pg.unit_state(man, "U2").get("last_event_ts")
try:
    pg.transition(man, "U2", "certified", "illegal on purpose")
    check(False, "building -> certified should be refused")
except pg.Operational as exc:
    check(exc.word == "REFUSED", "illegal transition word was %s" % exc.word)
    check("building" in str(exc) and "certified" in str(exc), "refusal should name both stages: %s" % exc)
check(pg.unit_stage(pg.unit_state(man, "U2")) == "building", "a refused transition changed the stage")
check(pg.unit_state(man, "U2").get("last_event_ts") == before, "a refused transition touched last_event_ts")
try:
    pg.transition(man, "U2", "nonsense", "x")
    check(False, "an unknown stage should be refused")
except pg.Operational as exc:
    check(exc.word == "REFUSED", "unknown stage word was %s" % exc.word)

left = pg.transition(man, "U2", "candidate", "legal move")
check(left == "building" and pg.unit_stage(pg.unit_state(man, "U2")) == "candidate", "a legal move should land")
check(pg.unit_state(man, "U2").get("last_event_ts"), "a legal move should stamp last_event_ts")
check(pg.is_in_flight(pg.unit_state(man, "U2")), "candidate is in flight")
for stage in ("reviewing", "certified", "integrating", "integrating", "integrated"):
    pg.transition(man, "U2", stage, "walk")
check(not pg.is_in_flight(pg.unit_state(man, "U2")), "integrated is not in flight")
try:
    pg.transition(man, "U2", "building", "x")
    check(False, "integrated is terminal")
except pg.Operational:
    pass
pg.save_manifest(man)
entries = pg.verify_log("stg-run")
notes = [e for e in entries if e["kind"] == "note" and e.get("unit") == "U2" and e["text"].startswith("stage ")]
check(len(notes) >= 7, "every stage change should append a note, saw %d" % len(notes))

import pathlib
repo = pathlib.Path(man["repo"])
check(pg.max_parallel_units(repo)[0] == 2, "MAX_PARALLEL_UNITS default")
check(pg.max_recoveries(repo)[0] == 2, "MAX_RECOVERIES default")
check(pg.stall_seconds(repo)[0] == 1800, "STALL_SECONDS default")
check(pg.max_integration_rounds(repo)[0] == 3, "MAX_INTEGRATION_ROUNDS default")
check(pg.builder_max_units(repo)[0] == 3, "BUILDER_MAX_UNITS default")
(repo / ".plan-guard.conf").write_text("QUALITY_HARD_GATE=off\nMAX_RECOVERIES=5\nSTALL_SECONDS=60\nBUILDER_MAX_UNITS=0\n")
check(pg.max_recoveries(repo)[0] == 5 and pg.stall_seconds(repo)[0] == 60, "config overrides")
try:
    pg.builder_max_units(repo)
    check(False, "a zero BUILDER_MAX_UNITS should be refused")
except pg.Operational:
    pass
(repo / ".plan-guard.conf").unlink()
print("STAGES_OK")
PYSTG

expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$STG"

# 20 concurrent log appends all land, and the chain still verifies
CON="$WORK/concurrent"
new_fixture_repo "$CON"
cp "$STG/plan.md" "$CON/plan.md"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id con-run --plan "$CON/plan.md" --repo "$CON"
CON_BEFORE="$("$PY" "$GUARD" log --run-id con-run --verify | sed -n '2p' | "$PY" -c "import json,sys;print(json.load(sys.stdin)['entries'])")"
CON_PIDS=""
for n in $(seq 1 20); do
  "$PY" "$GUARD" log --run-id con-run --kind note --text "parallel $n" >"$WORK/con-$n.out" 2>&1 &
  CON_PIDS="$CON_PIDS $!"
done
for pid in $CON_PIDS; do
  wait "$pid" || fail "concurrency: a parallel log append failed: $(cat "$WORK"/con-*.out | head -5)"
done
expect LOG_VERIFIED 0 -- "$PY" "$GUARD" log --run-id con-run --verify
[ "$(jget '["entries"]')" = "$((CON_BEFORE + 20))" ] \
  || fail "concurrency: expected $((CON_BEFORE + 20)) log entries, got $(jget '["entries"]')"
ls "$SHIP_LOOP_RUNS_ROOT/con-run" | grep -q '\.tmp$' && fail "concurrency: a temp file was left behind"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$CON"

# a manifest written by the previous version loads, with nothing in flight and certification intact
OLD="$WORK/oldmanifest"
new_fixture_repo "$OLD"
cp "$STG/plan.md" "$OLD/plan.md"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id old-run --plan "$OLD/plan.md" --repo "$OLD"
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id old-run --unit U1
"$PY" - "$SHIP_LOOP_RUNS_ROOT/old-run/manifest.json" <<'PYOLD'
import json, sys
path = sys.argv[1]
man = json.load(open(path))
man["version"] = 1
new_keys = ("stage", "assignment_id", "builder_sid", "reviewer_sid", "branch", "worktree",
            "base_sha", "candidate_sha", "reviewed_shas", "integration", "last_event_ts")
states = man["unit_state"]
for state in states.values():
    for key in new_keys:
        state.pop(key, None)
states["U1"]["in_flight"] = True
states["U2"] = {"in_flight": False, "commit_token": "t" * 64, "token_source": "verdict"}
states["U3"] = {"in_flight": False, "commit_token": "u" * 64, "token_source": "verdict"}
json.dump(man, open(path, "w"), sort_keys=True)
PYOLD
printf 'x\n' >"$OLD/landed.txt"
git -C "$OLD" add landed.txt
git -C "$OLD" commit -qm "feat: u3 landed

Plan-Unit: U3"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id old-run
printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c "
import json,sys
d=json.load(sys.stdin)
u=d['units']
ok = d['in_flight']==[] and u['U1']['stage']=='pending' and u['U2']['stage']=='certified' and u['U3']['stage']=='integrated'
sys.exit(0 if ok else 1)" || fail "migration: expected no in-flight units, U2 certified, U3 integrated; got $(printf '%s\n' "$LAST_OUT" | sed -n '2p' | cut -c1-600)"
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id old-run --unit U4
"$PY" -c "
import json,sys
m=json.load(open(sys.argv[1]))
s=m['unit_state']
sys.exit(0 if m['version']==2 and s['U2']['commit_token']=='t'*64 and 'in_flight' not in s['U1'] and s['U4']['stage']=='building' else 1)" \
  "$SHIP_LOOP_RUNS_ROOT/old-run/manifest.json" || fail "migration: the upgraded manifest should be written back as version 2 with the token intact"
expect TOKEN 0 -- "$PY" "$GUARD" commit-token --run-id old-run --unit U2
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$OLD"

# a manifest from a newer controller is refused rather than guessed at
"$PY" - "$SHIP_LOOP_RUNS_ROOT/old-run/manifest.json" <<'PYNEW'
import json, sys
m = json.load(open(sys.argv[1]))
m["version"] = 99
json.dump(m, open(sys.argv[1], "w"), sort_keys=True)
PYNEW
expect UNREADABLE 4 -- "$PY" "$GUARD" status --run-id old-run

# ===== U2 fix round 1: pointer/hook locking, assigned in-flight, release-flight guard
ptr_of() { "$PY" -c "import hashlib,sys; print('active-' + hashlib.sha256(sys.argv[1].encode('utf-8')).hexdigest()[:16])" "$1"; }
HLK="$WORK/hooklock"
new_fixture_repo "$HLK"
cp "$STG/plan.md" "$HLK/plan.md"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id hlk-run --plan "$HLK/plan.md" --repo "$HLK"
HLK_REPO="$(jget '["repo"]')"
HLK_POINTER="$SHIP_LOOP_RUNS_ROOT/$(ptr_of "$HLK_REPO")"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id hlk-run
printf 'feat: no trailers\n' >"$WORK/hlk-msg.txt"

hold_run_lock() {   # $1 = run id; holds it ~3 s, records when it let go
  rm -f "$WORK/hold.held" "$WORK/hold.released"
  "$PY" - "$GUARD" "$1" "$WORK/hold.held" "$WORK/hold.released" <<'PYHOLD' &
import importlib.util, sys, time
spec = importlib.util.spec_from_file_location("plan_guard_mod", sys.argv[1])
pg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pg)
with pg.run_lock(sys.argv[2]):
    open(sys.argv[3], "w").write("held")
    time.sleep(3)
    open(sys.argv[4], "w").write(repr(time.time()))
PYHOLD
  HOLD_PID=$!
  for _ in $(seq 1 100); do [ -f "$WORK/hold.held" ] && break; sleep 0.05; done
  [ -f "$WORK/hold.held" ] || fail "locking: the holder never took the run lock"
}
now_ts() { "$PY" -c 'import time; print(repr(time.time()))'; }
after_release() {   # $1 = finish timestamp: must not precede the holder's release
  "$PY" -c "import sys; sys.exit(0 if float(sys.argv[1]) >= float(open(sys.argv[2]).read()) else 1)" "$1" "$WORK/hold.released"
}

hold_run_lock hlk-run
HLK_START="$(now_ts)"
set +e
(cd "$HLK" && "$PY" "$GUARD" hook-check --msg-file "$WORK/hlk-msg.txt" >/dev/null 2>"$WORK/hlk-hook.err")
HLK_RC=$?
set -e
HLK_END="$(now_ts)"
wait "$HOLD_PID"
[ "$HLK_RC" = "1" ] || fail "locking: hook-check should refuse the trailer-less commit, rc=$HLK_RC"
after_release "$HLK_END" || fail "locking: hook-check finished while the run lock was held"
"$PY" -c "import sys; sys.exit(0 if float(sys.argv[2]) - float(sys.argv[1]) >= 1.5 else 1)" "$HLK_START" "$HLK_END" \
  || fail "locking: hook-check did not wait for the holder"
grep -q "Plan-Unit" "$WORK/hlk-hook.err" || fail "locking: hook-check should report the missing trailers once it ran"

hold_run_lock hlk-run
HLK_START="$(now_ts)"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$HLK"
HLK_END="$(now_ts)"
wait "$HOLD_PID"
after_release "$HLK_END" || fail "locking: release --all finished while the run lock was held"
"$PY" -c "import sys; sys.exit(0 if float(sys.argv[2]) - float(sys.argv[1]) >= 1.5 else 1)" "$HLK_START" "$HLK_END" \
  || fail "locking: release --all did not wait for the holder"
if [ -f "$HLK_POINTER" ] && grep -q hlk-run "$HLK_POINTER"; then fail "locking: release --all left the run registered"; fi

# concurrent heartbeats against one release leave the pointer without the released run
expect RESUMED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id hlk-run --plan "$HLK/plan.md" --repo "$HLK"
grep -q hlk-run "$HLK_POINTER" || fail "locking: re-lock should register the run"
HB_PIDS=""
for n in $(seq 1 8); do
  "$PY" "$GUARD" status --run-id hlk-run >/dev/null 2>"$WORK/hb-$n.err" &
  HB_PIDS="$HB_PIDS $!"
  if [ "$n" = 4 ]; then
    "$PY" "$GUARD" release --run-id hlk-run --repo "$HLK" >/dev/null 2>"$WORK/hb-rel.err" &
    HB_PIDS="$HB_PIDS $!"
  fi
done
for pid in $HB_PIDS; do wait "$pid" || fail "locking: a concurrent status/release failed: $(cat "$WORK"/hb-*.err | head -5)"; done
if [ -f "$HLK_POINTER" ] && grep -q hlk-run "$HLK_POINTER"; then fail "locking: a heartbeat resurrected the released run"; fi
[ -f "$HLK_POINTER.lock" ] || fail "locking: the pointer lock file should sit beside the pointer"
[ "$(ptr_of "$HLK_REPO")" != "" ] && "$PY" -c "
import os,sys
sys.exit(0 if (os.stat(sys.argv[1]).st_mode & 0o777)==0o600 else 1)" "$HLK_POINTER.lock" || fail "locking: pointer lock file should be 0600"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$HLK"

# assigned units stay in flight through certification until integrated
ASG="$WORK/assigned"
new_fixture_repo "$ASG"
cp "$STG/plan.md" "$ASG/plan.md"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id asg-run --plan "$ASG/plan.md" --repo "$ASG"
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id asg-run --unit U1 --wave
set_asg_state() {   # $1 = stage
  "$PY" - "$GUARD" "$1" <<'PYASGST'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("plan_guard_mod", sys.argv[1])
pg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pg)
man = pg.load_manifest("asg-run")
state = pg.unit_state(man, "U1")
state["assignment_id"] = "asg-1"
state["commit_token"] = "e" * 64
pg._set_stage(state, sys.argv[2])
pg.save_manifest(man)
PYASGST
}
for stage in certified integrating recovering; do
  set_asg_state "$stage"
  expect REFUSED 1 -- "$PY" "$GUARD" packet --run-id asg-run --unit U4 --wave
  grep -q "U1" "$ERR" || fail "in-flight: an assigned $stage unit should still block an overlapping packet"
  printf 'QUALITY_HARD_GATE=off\nMAX_PARALLEL_UNITS=1\n' >"$ASG/.plan-guard.conf"
  expect REFUSED 1 -- "$PY" "$GUARD" packet --run-id asg-run --unit U2 --wave
  grep -q "width is 1" "$ERR" || fail "in-flight: an assigned $stage unit should count against the width, got: $(cat "$ERR")"
  rm -f "$ASG/.plan-guard.conf"
  expect STATUS 0 -- "$PY" "$GUARD" status --run-id asg-run
  [ "$(jget '["in_flight"]')" = "['U1']" ] || fail "in-flight: status should list the assigned $stage unit"
done
set_asg_state integrated
"$PY" - "$GUARD" <<'PYASGI'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("plan_guard_mod", sys.argv[1])
pg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pg)
man = pg.load_manifest("asg-run")
assert not pg.is_in_flight(pg.unit_state(man, "U1")), "an integrated unit is not in flight"
PYASGI

expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$ASG"

# ===== U2 fix round 2: reaping never deletes a record whose run lock is held
age_record() {   # $1 = pointer file, $2 = run id: make that record older than any TTL
  "$PY" - "$1" "$2" <<'PYAGE'
import sys
path, run = sys.argv[1], sys.argv[2]
out = []
for ln in open(path).read().splitlines():
    parts = ln.split("\t")
    if parts[0] == run and len(parts) == 3:
        parts[1] = "1.0"
    out.append("\t".join(parts))
open(path, "w").write("\n".join(out) + "\n")
PYAGE
}
RPR="$WORK/reapheld"
new_fixture_repo "$RPR"
cp "$STG/plan.md" "$RPR/plan.md"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id rpr-a --plan "$RPR/plan.md" --repo "$RPR"
RPR_REPO="$(jget '["repo"]')"
RPR_POINTER="$SHIP_LOOP_RUNS_ROOT/$(ptr_of "$RPR_REPO")"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id rpr-a

# (a) hook-check
age_record "$RPR_POINTER" rpr-a
hold_run_lock rpr-a
(cd "$RPR" && "$PY" "$GUARD" hook-check --msg-file "$WORK/hlk-msg.txt" >/dev/null 2>"$WORK/rpr-hook.err") || true
RPR_END="$(now_ts)"
wait "$HOLD_PID"
after_release "$RPR_END" || fail "reap: hook-check returned while the run lock was held, so it did not treat the run as live"
grep -q rpr-a "$RPR_POINTER" || fail "reap: hook-check deleted the record of a run whose lock was held"
grep -q "Plan-Unit" "$WORK/rpr-hook.err" || fail "reap: the held run should still gate the commit"
age_record "$RPR_POINTER" rpr-a
set +e
(cd "$RPR" && "$PY" "$GUARD" hook-check --msg-file "$WORK/hlk-msg.txt" >/dev/null 2>&1)
RPR_RC=$?
set -e
[ "$RPR_RC" = "0" ] || fail "reap: with no lock held the stale record should be reaped, rc=$RPR_RC"
if [ -f "$RPR_POINTER" ] && grep -q rpr-a "$RPR_POINTER"; then fail "reap: the stale record should be gone once the lock is free"; fi

# (b) packet of a second run reaping the first
expect RESUMED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id rpr-a --plan "$RPR/plan.md" --repo "$RPR"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id rpr-b --plan "$RPR/plan.md" --repo "$RPR"
age_record "$RPR_POINTER" rpr-a
hold_run_lock rpr-a
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id rpr-b --unit U1
RPR_END="$(now_ts)"
wait "$HOLD_PID"
grep -q rpr-a "$RPR_POINTER" || fail "reap: packet deleted the record of a run whose lock was held"
grep -q rpr-b "$RPR_POINTER" || fail "reap: packet's own run should stay registered"
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id rpr-b --unit U1
if grep -q rpr-a "$RPR_POINTER"; then fail "reap: packet should reap the stale record once its lock is free"; fi
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$RPR"

# ===== Long-leg alarm: status --order names CPU jobs that run long or use more cores than their tokens
LL="$WORK/longleg"
new_fixture_repo "$LL"
cat >"$LL/plan.md" <<'PLAN'
## Implementation Units

### U1. Only unit

**Goal** - g
**Dependencies** - none
**Files** - `l1.txt`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id ll-run --plan "$LL/plan.md" --repo "$LL"
FAKE_CPU="$WORK/fake-cpu"
export FAKE_CPU_OUT="$WORK/fake-cpu.json" FAKE_CPU_RC=0
cat >"$FAKE_CPU" <<'SH'
#!/bin/sh
[ "$1 $2" = "status --json" ] || { echo "fake cpu: unexpected arguments: $*" >&2; exit 64; }
[ "$FAKE_CPU_RC" = 0 ] || { echo "fake cpu: pool broken" >&2; exit "$FAKE_CPU_RC"; }
cat "$FAKE_CPU_OUT"
SH
chmod +x "$FAKE_CPU"
# Two jobs sit exactly on the limits (30 minutes; 3.0 cores on width 2), which are not over them.
printf '%s\n' '{"pool":20,"held":9,"jobs":[{"label":"mutation U3","width":4,"pid":11,"since":1,"minutes":45.5,"cores_used":3.1},{"label":"coverage U4","width":2,"pid":12,"since":1,"minutes":5,"cores_used":7.25},{"label":"unit tests U5","width":1,"pid":13,"since":1,"minutes":12,"cores_used":null},{"label":"edge","width":2,"pid":14,"since":1,"minutes":30,"cores_used":3.0}]}' >"$FAKE_CPU_OUT"
ll_alerts() {  # $1 = kind: the labels of that kind's alerts, in order
  printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c 'import json,sys;print(" | ".join(a["label"] for a in json.load(sys.stdin)["alerts"] if a.get("kind")==sys.argv[1]))' "$1"
}
PLAN_GUARD_CPU_CMD="$FAKE_CPU" expect STATUS 0 -- "$PY" "$GUARD" status --run-id ll-run --order
[ "$(ll_alerts long_leg)" = "mutation U3" ] || fail "long leg: only the 45.5-minute job is past 30 minutes (got '$(ll_alerts long_leg)')"
[ "$(ll_alerts over_width)" = "coverage U4" ] || fail "long leg: only 7.25 cores on width 2 is over 1.5 times (got '$(ll_alerts over_width)')"
[ "$(jget '["notes"]')" = "[]" ] || fail "long leg: a readable pool leaves no note"
[ "$(jget '["long_leg_minutes"]')" = "30" ] || fail "long leg: the default is 30 minutes"
LL_TEXT="$(printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c 'import json,sys;print("\n".join(a["text"] for a in json.load(sys.stdin)["alerts"]))')"
printf '%s\n' "$LL_TEXT" | grep "mutation U3" | grep "45.5 minutes" | grep "width 4" | grep -q "cores used 3.10" \
  || fail "long leg: the alert names label, minutes, width and cores used (got: $LL_TEXT)"
printf '%s\n' "$LL_TEXT" | grep "coverage U4" | grep "7.25 cores" | grep "2 token" | grep -q "5.0 minutes" \
  || fail "long leg: the width alert names label, cores used, width and minutes (got: $LL_TEXT)"
printf 'QUALITY_HARD_GATE=off\nLONG_LEG_MINUTES=10\n' >"$LL/.plan-guard.conf"
PLAN_GUARD_CPU_CMD="$FAKE_CPU" expect STATUS 0 -- "$PY" "$GUARD" status --run-id ll-run --order
[ "$(ll_alerts long_leg)" = "mutation U3 | unit tests U5 | edge" ] || fail "long leg: LONG_LEG_MINUTES is read from the config (got '$(ll_alerts long_leg)')"
printf 'QUALITY_HARD_GATE=off\nLONG_LEG_MINUTES=60\n' >"$LL/.plan-guard.conf"
PLAN_GUARD_CPU_CMD="$FAKE_CPU" expect STATUS 0 -- "$PY" "$GUARD" status --run-id ll-run --order
[ -z "$(ll_alerts long_leg)" ] || fail "long leg: nothing runs past 60 minutes"
rm "$LL/.plan-guard.conf"
# A pool that cannot be read costs the alerts, never the status: one note says why.
FAKE_CPU_RC=3 PLAN_GUARD_CPU_CMD="$FAKE_CPU" expect STATUS 0 -- "$PY" "$GUARD" status --run-id ll-run --order
[ -z "$(ll_alerts long_leg)$(ll_alerts over_width)" ] || fail "long leg: a failing cpu command raises no alert"
[ "$(jget '["notes"].__len__()')" = "1" ] && jget '["notes"][0]' | grep -q "exited 3" \
  || fail "long leg: a failing cpu command leaves one note naming its exit (got $(jget '["notes"]'))"
PLAN_GUARD_CPU_CMD="$WORK/no-such-cpu" expect STATUS 0 -- "$PY" "$GUARD" status --run-id ll-run --order
[ "$(jget '["notes"].__len__()')" = "1" ] && jget '["notes"][0]' | grep -q "could not run" \
  || fail "long leg: a missing cpu command leaves one note (got $(jget '["notes"]'))"
printf 'pool 20 tokens\n' >"$FAKE_CPU_OUT"
PLAN_GUARD_CPU_CMD="$FAKE_CPU" expect STATUS 0 -- "$PY" "$GUARD" status --run-id ll-run --order
jget '["notes"][0]' | grep -q "no JSON" || fail "long leg: text instead of JSON leaves a note"
# The real helper beside the script, on a pool directory that does not exist yet.
CPU_POOL_DIR="$WORK/cpu-pool-empty" expect STATUS 0 -- "$PY" "$GUARD" status --run-id ll-run --order
[ -z "$(ll_alerts long_leg)$(ll_alerts over_width)" ] || fail "long leg: an empty pool raises no alert"
[ "$(jget '["notes"]')" = "[]" ] || fail "long leg: the real cpu status --json on an empty pool should read cleanly (got $(jget '["notes"]'))"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$LL"

# ===== The installed hook carries the runs root: a commit without SHIP_LOOP_RUNS_ROOT is still gated
HR="$WORK/hookroot"
new_fixture_repo "$HR"
cat >"$HR/plan.md" <<'PLAN'
## Implementation Units

### U1. Only unit

**Goal** - g
**Dependencies** - none
**Files** - `hr.txt`
**Approach** - straight-line
PLAN
HR_ROOT="$WORK/runs custom 'root'"   # a space and a single quote: the hook must quote it
SHIP_LOOP_RUNS_ROOT="$HR_ROOT" expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id hr-run --plan "$HR/plan.md" --repo "$HR"
SHIP_LOOP_RUNS_ROOT="$HR_ROOT" expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id hr-run
printf 'x\n' >"$HR/hr.txt"
git -C "$HR" add hr.txt
set +e
(cd "$HR" && env -u SHIP_LOOP_RUNS_ROOT git commit -qm "uncertified" >"$WORK/hr-commit.log" 2>&1)
HR_RC=$?
set -e
[ "$HR_RC" != "0" ] || fail "hook root: with SHIP_LOOP_RUNS_ROOT unset, the installed hook let an uncertified commit through"
grep -q "needs both trailers" "$WORK/hr-commit.log" || fail "hook root: the refusal should be the gate's own ($(cat "$WORK/hr-commit.log"))"
# The committer's own value still wins: a root with no run in it lets the commit pass.
(cd "$HR" && SHIP_LOOP_RUNS_ROOT="$WORK/runs-none" git commit -qm "outside any run" >/dev/null 2>&1) \
  || fail "hook root: the committer's SHIP_LOOP_RUNS_ROOT should win over the installed one"
SHIP_LOOP_RUNS_ROOT="$HR_ROOT" expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$HR"

# ===== fix-commit: a recorded driver fix that spans units, one token, exactly its paths
FX="$WORK/fixcommit"
new_fixture_repo "$FX"
cat >"$FX/plan.md" <<'PLAN'
## Implementation Units

### U1. First

**Goal** - g
**Dependencies** - none
**Files** - `fx/a.txt`
**Approach** - straight-line

### U2. Second

**Goal** - g
**Dependencies** - none
**Files** - `fx/b.txt`
**Approach** - straight-line

### U3. Third

**Goal** - g
**Dependencies** - none
**Files** - `fx/c.txt`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id fx-run --plan "$FX/plan.md" --repo "$FX"
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id fx-run --unit U2
expect CLAIMED 0 -- "$PY" "$GUARD" claim --run-id fx-run --unit U2 --file shared.txt
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id fx-run
printf 'fx/a.txt\nshared.txt\n\nfx/a.txt\n' >"$WORK/fx-paths"
printf 'build ok\n' >"$WORK/fx-proof"
: >"$WORK/fx-empty"
printf '../outside.txt\n' >"$WORK/fx-outside"
printf '/etc/hostname\n' >"$WORK/fx-absolute"
expect REFUSED 1 -- "$PY" "$GUARD" fix-commit --run-id fx-run --reason "   " --paths-from "$WORK/fx-paths"
grep -q "reason" "$ERR" || fail "fix-commit: the empty-reason refusal says so"
expect REFUSED 1 -- "$PY" "$GUARD" fix-commit --run-id fx-run --reason r --paths-from "$WORK/fx-empty"
grep -q "lists no paths" "$ERR" || fail "fix-commit: the empty-list refusal says so"
expect REFUSED 1 -- "$PY" "$GUARD" fix-commit --run-id fx-run --reason r --paths-from "$WORK/fx-missing"
grep -q "not readable" "$ERR" || fail "fix-commit: the unreadable-list refusal says so"
expect REFUSED 1 -- "$PY" "$GUARD" fix-commit --run-id fx-run --reason r --paths-from "$WORK/fx-outside"
grep -q "not a path inside the repository" "$ERR" || fail "fix-commit: a path outside the repository is refused"
expect REFUSED 1 -- "$PY" "$GUARD" fix-commit --run-id fx-run --reason r --paths-from "$WORK/fx-absolute"
expect REFUSED 1 -- "$PY" "$GUARD" fix-commit --run-id fx-run --reason r --paths-from "$WORK/fx-paths" --proof "$WORK/fx-no-proof"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id fx-run
[ "$(jget '["driver_fixes"]')" = "[]" ] || fail "fix-commit: a refusal records nothing"
expect FIX_TOKEN 0 -- "$PY" "$GUARD" fix-commit --run-id fx-run --reason "the shared helper broke U1 and U2" \
  --paths-from "$WORK/fx-paths" --proof "$WORK/fx-proof"
[ "$(jget '["fix"]')" = "FIX-1" ] || fail "fix-commit: the first fix is FIX-1"
[ "$(jget '["paths"]')" = "['fx/a.txt', 'shared.txt']" ] || fail "fix-commit: paths normalized, blank lines and repeats dropped (got $(jget '["paths"]'))"
[ "$(jget '["units_touched"]')" = "['U1', 'U2']" ] || fail "fix-commit: U1 by declared file, U2 by claim (got $(jget '["units_touched"]'))"
[ "$(jget '["proof_sha256"]')" = "$(sha256sum "$WORK/fx-proof" | cut -d' ' -f1)" ] || fail "fix-commit: the proof's sha256 is recorded"
FX_TOKEN="$(jget '["commit_token"]')"
[ "$(jget '["trailers"]')" = "['Plan-Unit: FIX-1', 'Ship-Token: $FX_TOKEN']" ] || fail "fix-commit: prints the trailers to use"
grep '"kind":"decision"' "$SHIP_LOOP_RUNS_ROOT/fx-run/log.jsonl" | grep "FIX-1" | grep -q "the shared helper broke" \
  || fail "fix-commit: the fix is logged as a decision with its reason"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id fx-run
[ "$(jget '["driver_fixes"][0]["id"]')" = "FIX-1" ] || fail "fix-commit: status shows the fix"
printf '%s\n' "$LAST_OUT" | grep -q "$FX_TOKEN" && fail "fix-commit: status must not print the fix's token"
expect STATUS 0 -- "$PY" "$GUARD" status --run-id fx-run --order
[ "$(jget '["driver_fixes"][0]["reason"]')" = "the shared helper broke U1 and U2" ] || fail "fix-commit: status --order shows the fix"
fx_commit() {  # $1 = log name, then the trailer lines
  _fx_log="$WORK/fx-$1.log"; shift
  set +e
  (cd "$FX" && git commit -q -m "fix: shared helper

$*" >"$_fx_log" 2>&1)
  FX_RC=$?
  set -e
}
mkdir -p "$FX/fx"
printf 'a\n' >"$FX/fx/a.txt"; printf 's\n' >"$FX/shared.txt"; printf 'e\n' >"$FX/extra.txt"
git -C "$FX" add fx/a.txt
fx_commit missing "Plan-Unit: FIX-1
Ship-Token: $FX_TOKEN"
[ "$FX_RC" != "0" ] && grep -q "recorded but not staged: shared.txt" "$WORK/fx-missing.log" \
  || fail "fix hook: a recorded path left unstaged is refused by name ($(cat "$WORK/fx-missing.log"))"
git -C "$FX" add shared.txt extra.txt
fx_commit extra "Plan-Unit: FIX-1
Ship-Token: $FX_TOKEN"
[ "$FX_RC" != "0" ] && grep -q "staged but not recorded: extra.txt" "$WORK/fx-extra.log" \
  || fail "fix hook: a staged extra file is refused by name ($(cat "$WORK/fx-extra.log"))"
git -C "$FX" reset -q extra.txt
fx_commit notoken "Plan-Unit: FIX-1"
[ "$FX_RC" != "0" ] && grep -q "needs its Ship-Token" "$WORK/fx-notoken.log" || fail "fix hook: no token is refused"
fx_commit wrongtoken "Plan-Unit: FIX-1
Ship-Token: 0123456789abcdef0123456789abcdef"
[ "$FX_RC" != "0" ] && grep -q "does not match" "$WORK/fx-wrongtoken.log" || fail "fix hook: a wrong token is refused"
fx_commit unrecorded "Plan-Unit: FIX-9
Ship-Token: $FX_TOKEN"
[ "$FX_RC" != "0" ] && grep -q "no driver fix FIX-9" "$WORK/fx-unrecorded.log" || fail "fix hook: an unrecorded fix id is refused"
fx_commit both "Plan-Unit: FIX-1
Plan-Unit: U1
Ship-Token: $FX_TOKEN"
[ "$FX_RC" != "0" ] && grep -q "exactly one Plan-Unit" "$WORK/fx-both.log" || fail "fix hook: a unit and a fix in one commit is refused"
fx_commit ok "Plan-Unit: FIX-1
Ship-Token: $FX_TOKEN"
[ "$FX_RC" = "0" ] || fail "fix hook: the recorded paths with the fix's token are accepted ($(cat "$WORK/fx-ok.log"))"
FX_SHA="$(git -C "$FX" rev-parse --short=12 HEAD)"
printf 'a2\n' >"$FX/fx/a.txt"; printf 's2\n' >"$FX/shared.txt"
git -C "$FX" add fx/a.txt shared.txt
fx_commit reuse "Plan-Unit: FIX-1
Ship-Token: $FX_TOKEN"
[ "$FX_RC" != "0" ] && grep -q "already used" "$WORK/fx-reuse.log" || fail "fix hook: a fix token commits once ($(cat "$WORK/fx-reuse.log"))"
git -C "$FX" reset -q --hard HEAD
expect STATUS 0 -- "$PY" "$GUARD" status --run-id fx-run
[ "$(jget '["driver_fixes"][0]["committed_at"]')" != "None" ] || fail "fix hook: an accepted commit marks the fix committed"
# A FIX trailer committed around the hook names no recorded fix: it is unattributed, not a driver fix.
printf 'f\n' >"$FX/forged.txt"; git -C "$FX" add forged.txt
git -C "$FX" commit -q --no-verify -m "forged

Plan-Unit: FIX-7
Ship-Token: $FX_TOKEN"
expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id fx-run
[ "$(jget '["driver_fixes"][0]["fix"]')" = "FIX-1" ] || fail "fix audit: the fix is listed under driver_fixes"
[ "$(jget '["driver_fixes"][0]["commits"]')" = "['$FX_SHA']" ] || fail "fix audit: the fix's commit is found from git (got $(jget '["driver_fixes"][0]["commits"]'))"
[ "$(jget '["driver_fixes"][0]["reason"]')" = "the shared helper broke U1 and U2" ] || fail "fix audit: the reason is listed"
[ "$(jget '["driver_fixes"][0]["units_touched"]')" = "['U1', 'U2']" ] || fail "fix audit: the units touched are listed"
[ "$(jget '["driver_fixes"][0]["files_not_recorded"]')" = "[]" ] || fail "fix audit: the commit held only recorded paths"
FX_UNATTR="$(printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c 'import json,sys;print(" ".join(c["subject"] for c in json.load(sys.stdin)["unattributed_commits"]))')"
[ "$FX_UNATTR" = "forged" ] || fail "fix audit: only the forged FIX commit is unattributed (got '$FX_UNATTR')"
printf '%s\n' "$LAST_OUT" | sed -n '2p' | grep -q "driver_fixes counts as drift" || fail "fix audit: an advisory says why driver fixes are drift"
"$PY" "$GUARD" fix-commit --help | grep -q -- "--paths-from" || fail "help: fix-commit shows --paths-from"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$FX"

# A run that is otherwise clean drifts on a driver fix alone: it has to be read, like an override.
FXA="$WORK/fixaudit"
new_fixture_repo "$FXA"
cat >"$FXA/plan.md" <<'PLAN'
## Implementation Units

### U1. Only unit

**Goal** - g
**Dependencies** - none
**Files** - `fa.txt`
**Approach** - straight-line
PLAN
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id fxa-run --plan "$FXA/plan.md" --repo "$FXA"
FXA_DIGEST="$("$PY" "$GUARD" status --run-id fxa-run | sed -n '2p' | "$PY" -c 'import json,sys;print(json.load(sys.stdin)["plan_digest"])')"
expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id fxa-run
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id fxa-run --unit U1
printf 'a\n' >"$FXA/fa.txt"
git -C "$FXA" add fa.txt
printf '{"terminal_status":"completed","summary":"fa","changed_files":["fa.txt"],"evidence":["ok"],"scope_expansion":null}\n' >"$WORK/fxa-r.json"
expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id fxa-run --unit U1 --file "$WORK/fxa-r.json"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' "$FXA_DIGEST" >"$WORK/fxa-v.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id fxa-run --unit U1 --file "$WORK/fxa-v.json"
FXA_TOK="$(jget '["commit_token"]')"
(cd "$FXA" && git commit -q -m "feat: fa

Plan-Unit: U1
Ship-Token: $FXA_TOK") || fail "fix audit: the certified unit commit was refused"
expect AUDIT_CLEAN 0 -- "$PY" "$GUARD" audit --run-id fxa-run
[ "$(jget '["driver_fixes"]')" = "[]" ] || fail "fix audit: a clean run reports driver_fixes as an empty list"
printf 'helper.txt\nfa.txt\n' >"$WORK/fxa-paths"
expect FIX_TOKEN 0 -- "$PY" "$GUARD" fix-commit --run-id fxa-run --reason "shared helper" --paths-from "$WORK/fxa-paths"
FXA_FIX="$(jget '["commit_token"]')"
[ "$(jget '["units_touched"]')" = "[]" ] || fail "fix audit: U1 is committed, so its file fa.txt touches no open unit"
printf 'h\n' >"$FXA/helper.txt"; printf 'a2\n' >"$FXA/fa.txt"
git -C "$FXA" add helper.txt fa.txt
(cd "$FXA" && git commit -q -m "fix: helper

Plan-Unit: FIX-1
Ship-Token: $FXA_FIX") || fail "fix audit: the recorded fix commit was refused"
expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id fxa-run
[ "$(jget '["driver_fixes"][0]["paths"]')" = "['helper.txt', 'fa.txt']" ] || fail "fix audit: the drift is the driver fix"
[ "$(jget '["unattributed_commits"]')" = "[]" ] || fail "fix audit: a recorded fix commit is not unattributed"
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$FXA"

# ===== equip-check: every heavy quality leg's real command is judged before `quality` records a round
EQ="$WORK/equip"
new_fixture_repo "$EQ"
cat >"$EQ/plan.md" <<'PLAN'
## Implementation Units

### U1. Only unit

**Goal** - g
**Dependencies** - none
**Files** - `e1.txt`
**Approach** - straight-line
PLAN
printf 'e\n' >"$EQ/e1.txt"
git -C "$EQ" add -A && git -C "$EQ" commit -qm "e1"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id eq-run --plan "$EQ/plan.md" --repo "$EQ"
# A stand-in for `quality-run.py commands` (contract: COMMANDS, then one JSON line).
FAKE_QR="$WORK/fake-quality-run"
export FAKE_QR_ARGS="$WORK/fake-qr.args" FAKE_QR_RC=0 FAKE_QR_SEL_M=related FAKE_QR_SEL_C=related \
  FAKE_QR_DIGEST="$(printf 'a%.0s' $(seq 64))" FAKE_QR_MCMD="true e1.txt"
cat >"$FAKE_QR" <<'SH'
#!/bin/sh
printf '%s\n' "$*" >>"$FAKE_QR_ARGS"
[ "$FAKE_QR_RC" = 0 ] || { echo "fake quality-run: broken" >&2; exit "$FAKE_QR_RC"; }
printf 'COMMANDS\n{"legs":[{"leg":"mutation","template":"%s","command":"%s","source":"conf","selection":"%s","why":"from the fixture"},{"leg":"coverage","template":"cov {files}","command":"cov e1.txt","source":"conf","selection":"%s","why":"from the fixture"}],"settings_digest":"%s"}\n' \
  "$FAKE_QR_MCMD" "$FAKE_QR_MCMD" "$FAKE_QR_SEL_M" "$FAKE_QR_SEL_C" "$FAKE_QR_DIGEST"
SH
chmod +x "$FAKE_QR"
export PLAN_GUARD_QUALITY_CMD="$FAKE_QR"
eq_err_has() { grep -q -- "$1" "$ERR" || fail "equip: $2 (stderr: $(cat "$ERR"))"; }
expect RIGOR_RECORDED 0 -- "$PY" "$GUARD" rigor --run-id eq-run --unit U1 --level normal --reason "fixture"
printf '{"sha":null,"equivalents":[],"legs":[{"kind":"crap","status":"skipped","reason":"no tool","findings":[]}]}\n' >"$WORK/eq-quality.json"
EQ_SHA="$(git -C "$EQ" rev-parse HEAD)"
eq_quality() { "$PY" "$GUARD" quality --run-id eq-run --unit U1 --sha "$EQ_SHA" --file "$WORK/eq-quality.json"; }
# The gate: no equip record yet, so `quality` records nothing; the refusal names the equip-check to run.
expect EQUIP_REQUIRED 1 -- eq_quality
eq_err_has "plan-guard.py equip-check --run-id eq-run --sample e1.txt" "the refusal names the equip-check with the unit's file"
[ "$(jget '["recovery"]' | grep -c "equip-check")" = 1 ] || fail "equip: the refusal's JSON carries the recovery"
# The happy path: both legs related; the real commands are printed, the record is kept.
expect REFUSED 1 -- "$PY" "$GUARD" equip-check --run-id eq-run --sample nope.txt
expect EQUIP_OK 0 -- "$PY" "$GUARD" equip-check --run-id eq-run --sample e1.txt
printf '%s\n' "$LAST_OUT" | sed -n '3p' | grep -q "^mutation: true e1.txt" || fail "equip: line 3 prints the mutation leg's real command (got: $LAST_OUT)"
printf '%s\n' "$LAST_OUT" | grep -q "^coverage: cov e1.txt" || fail "equip: the coverage leg's real command is printed"
grep -q -- "commands --repo $EQ --plan $EQ/plan.md --sample e1.txt" "$FAKE_QR_ARGS" || fail "equip: quality-run commands gets repo, plan and sample ($(cat "$FAKE_QR_ARGS"))"
expect QUALITY_SKIPPED 0 -- eq_quality
# Settings changed since the record: refused until equip-check runs again.
FAKE_QR_DIGEST="$(printf 'b%.0s' $(seq 64))" expect EQUIP_REQUIRED 1 -- eq_quality
eq_err_has "changed since" "a changed settings digest is named"
FAKE_QR_RC=3 expect EQUIP_REQUIRED 1 -- eq_quality
eq_err_has "exited 3" "a commands tool that fails during the gate is named"
expect QUALITY_SKIPPED 0 -- eq_quality
# Whole suite and unknown selections are refused, naming the leg, its command and the fix.
FAKE_QR_SEL_M=whole-suite expect EQUIP_REFUSED 1 -- "$PY" "$GUARD" equip-check --run-id eq-run --sample e1.txt
eq_err_has "the mutation leg runs true e1.txt (selection whole-suite" "the whole-suite leg and its command are named"
eq_err_has "MUTATION_TEST_COMMAND" "the mutation fix names MUTATION_TEST_COMMAND"
eq_err_has "WHOLE_SUITE_REASON" "the fix names WHOLE_SUITE_REASON"
FAKE_QR_SEL_C=unknown expect EQUIP_REFUSED 1 -- "$PY" "$GUARD" equip-check --run-id eq-run --sample e1.txt
eq_err_has "COVERAGE_COMMAND" "the coverage fix names COVERAGE_COMMAND"
FAKE_QR_RC=2 expect EQUIP_REFUSED 1 -- "$PY" "$GUARD" equip-check --run-id eq-run --sample e1.txt
eq_err_has "exited 2" "a failing commands tool is named"
FAKE_QR_SEL_M=narrow expect EQUIP_REFUSED 1 -- "$PY" "$GUARD" equip-check --run-id eq-run --sample e1.txt
eq_err_has "malformed" "an unknown selection word is a malformed answer"
# A logged reason accepts the whole-suite leg, as a decision.
printf 'QUALITY_HARD_GATE=off\nWHOLE_SUITE_REASON=the runner has no per-file selection\n' >"$EQ/.plan-guard.conf"
FAKE_QR_SEL_M=whole-suite expect EQUIP_OK 0 -- "$PY" "$GUARD" equip-check --run-id eq-run --sample e1.txt
[ "$(jget '["whole_suite_accepted"]')" = "['mutation']" ] || fail "equip: the accepted whole-suite leg is reported"
grep '"kind":"decision"' "$SHIP_LOOP_RUNS_ROOT/eq-run/log.jsonl" | grep "whole-suite mutation leg accepted" | grep -q "no per-file selection" \
  || fail "equip: the accepted whole-suite leg is logged as a decision with its reason"
rm "$EQ/.plan-guard.conf"
# Pinning: with CPU_AFFINITY set, the pool must be pinned to it (cpu status --json "affinity").
FAKE_EQ_CPU="$WORK/fake-eq-cpu"
export FAKE_CPU_STATUS="$WORK/fake-eq-cpu.json" FAKE_CORES=0.95 FAKE_CPU_RAN="$WORK/fake-eq-cpu.ran"
cat >"$FAKE_EQ_CPU" <<'SH'
#!/bin/sh
case "$1" in
  status) [ "$2" = --json ] || exit 64; cat "$FAKE_CPU_STATUS" ;;
  run)
    shift; label=
    while [ $# -gt 0 ]; do
      case "$1" in
        --width) [ "$2" = 1 ] || { echo "fake cpu: width $2" >&2; exit 65; }; shift 2 ;;
        --label) label="$2"; shift 2 ;;
        --) shift; break ;;
        *) exit 64 ;;
      esac
    done
    printf '%s\n' "$*" >"$FAKE_CPU_RAN"
    "$@"; rc=$?
    mkdir -p "$CPU_POOL_DIR"
    printf '%s\t1\t0\t1.00\t%s\t%s\n' "$label" "$FAKE_CORES" "$FAKE_CORES" >>"$CPU_POOL_DIR/jobs.tsv"
    exit "$rc" ;;
  *) exit 64 ;;
esac
SH
chmod +x "$FAKE_EQ_CPU"
eq_check() { "$PY" "$GUARD" equip-check --run-id eq-run --sample e1.txt "$@"; }
printf '{"pool":4,"held":0,"affinity":"","jobs":[]}\n' >"$FAKE_CPU_STATUS"
CPU_AFFINITY=0-1 PLAN_GUARD_CPU_CMD="$FAKE_EQ_CPU" expect EQUIP_REFUSED 1 -- eq_check
eq_err_has "CPU pool is not pinned" "an unpinned pool is refused"
eq_err_has "CPU_AFFINITY=0-1 tools/bin/cpu reset" "the pinning fix is named"
printf '{"pool":4,"held":0,"jobs":[]}\n' >"$FAKE_CPU_STATUS"
CPU_AFFINITY=0-1 PLAN_GUARD_CPU_CMD="$FAKE_EQ_CPU" expect EQUIP_REFUSED 1 -- eq_check
eq_err_has 'reports no "affinity"' "a pool that does not say its pinning is refused"
printf '{"pool":4,"held":0,"affinity":"2-3","jobs":[]}\n' >"$FAKE_CPU_STATUS"
printf 'QUALITY_HARD_GATE=off\nCPU_AFFINITY=0-1\n' >"$EQ/.plan-guard.conf"
PLAN_GUARD_CPU_CMD="$FAKE_EQ_CPU" expect EQUIP_REFUSED 1 -- eq_check
eq_err_has "pinned to 2-3" "CPU_AFFINITY from the config is checked too"
printf '{"pool":4,"held":0,"affinity":"0-1","jobs":[]}\n' >"$FAKE_CPU_STATUS"
PLAN_GUARD_CPU_CMD="$FAKE_EQ_CPU" expect EQUIP_OK 0 -- eq_check
[ "$(jget '["affinity"]')" = "0-1" ] || fail "equip: the checked affinity is reported"
# The environment wins over the config, even when empty (the rule of tools/bin/_conf.sh): nothing to check.
printf '{"pool":4,"held":0,"affinity":"","jobs":[]}\n' >"$FAKE_CPU_STATUS"
CPU_AFFINITY= PLAN_GUARD_CPU_CMD="$FAKE_EQ_CPU" expect EQUIP_OK 0 -- eq_check
rm "$EQ/.plan-guard.conf"
# --measure: the mutation command runs once under `cpu run --width 1`; its cores come from jobs.tsv.
PLAN_GUARD_CPU_CMD="$FAKE_EQ_CPU" expect EQUIP_OK 0 -- eq_check --measure
[ "$(jget '["measured_cores"]')" = "0.95" ] || fail "equip: the measured cores are reported (got $(jget '["measured_cores"]'))"
[ "$(cat "$FAKE_CPU_RAN")" = "bash -c true e1.txt" ] || fail "equip: --measure runs the mutation leg's bound command (ran: $(cat "$FAKE_CPU_RAN"))"
[ "$("$PY" -c 'import json,sys;print(json.load(open(sys.argv[1]))["equip"]["measured_cores"])' "$SHIP_LOOP_RUNS_ROOT/eq-run/manifest.json")" = "0.95" ] \
  || fail "equip: the measured cores are recorded in the manifest"
FAKE_CORES=3.40 PLAN_GUARD_CPU_CMD="$FAKE_EQ_CPU" expect EQUIP_REFUSED 1 -- eq_check --measure
eq_err_has "uses 3.40 cores" "an over-wide test command names its real cores"
eq_err_has "SHIP_INNER_WORKERS" "the width fix names SHIP_INNER_WORKERS"
eq_err_has "about 4" "the real width is said"
FAKE_CORES=1.50 PLAN_GUARD_CPU_CMD="$FAKE_EQ_CPU" expect EQUIP_OK 0 -- eq_check --measure
FAKE_QR_MCMD="false e1.txt" PLAN_GUARD_CPU_CMD="$FAKE_EQ_CPU" expect EQUIP_REFUSED 1 -- eq_check --measure
eq_err_has "exited 1 on the unchanged tree" "a failing mutation command is refused"
: >"$FAKE_CPU_RAN"
FAKE_QR_SEL_M=whole-suite PLAN_GUARD_CPU_CMD="$FAKE_EQ_CPU" expect EQUIP_REFUSED 1 -- eq_check --measure
eq_err_has "did not run" "--measure does not run a leg already refused"
[ ! -s "$FAKE_CPU_RAN" ] || fail "equip: a refused leg's command must not be run to measure it"
# The real tools/bin/cpu beside the script, on a pool of our own.
CPU_POOL_DIR="$WORK/cpu-pool-equip" expect EQUIP_OK 0 -- eq_check --measure
EQ_CORES="$(jget '["measured_cores"]')"
"$PY" -c 'import sys; c=float(sys.argv[1]); sys.exit(0 if 0 <= c <= 1.5 else 1)' "$EQ_CORES" \
  || fail "equip: the real cpu run measured $EQ_CORES cores for \`true\`"
grep -q "^equip-check eq-run " "$WORK/cpu-pool-equip/jobs.tsv" || fail "equip: the real cpu pool's jobs.tsv holds the equip-check job"
# REQUIRE_EQUIP=0: the gate is off, and status and audit say so.
expect EQUIP_OK 0 -- eq_check
expect STATUS 0 -- "$PY" "$GUARD" status --run-id eq-run
[ "$(jget '["equip"]["gate"]')" = "on" ] || fail "equip: status says the gate is on by default"
printf 'QUALITY_HARD_GATE=off\nREQUIRE_EQUIP=0\n' >"$EQ/.plan-guard.conf"
FAKE_QR_DIGEST="$(printf 'c%.0s' $(seq 64))" expect QUALITY_SKIPPED 0 -- eq_quality
expect STATUS 0 -- "$PY" "$GUARD" status --run-id eq-run
[ "$(jget '["equip"]["gate"]')" = "off" ] || fail "equip: status says the gate is off"
expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id eq-run
jget '["advisory"]' | grep -q "equip gate is off" || fail "equip: audit says the gate is off ($(jget '["advisory"]'))"
printf 'QUALITY_HARD_GATE=off\nREQUIRE_EQUIP=maybe\n' >"$EQ/.plan-guard.conf"
expect REFUSED 1 -- eq_quality
rm "$EQ/.plan-guard.conf"
# Stopped work reaches the driver: the last outcome waits DRIVER_ALERT_MINUTES (default 10) with no later event.
eq_waiting() {
  printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c 'import json,sys;print(" | ".join("%s %s %s" % (a["unit"], a["command"], a["word"]) for a in json.load(sys.stdin)["alerts"] if a["kind"]=="waiting_on_driver"))'
}
FAKE_QR_SEL_M=whole-suite PLAN_GUARD_NOW=2030-01-31T12:00:00Z expect EQUIP_REFUSED 1 -- eq_check
FAKE_QR_DIGEST="$(printf 'c%.0s' $(seq 64))" PLAN_GUARD_NOW=2030-01-31T12:00:00Z expect EQUIP_REQUIRED 1 -- eq_quality
PLAN_GUARD_NOW=2030-01-31T12:10:00Z expect STATUS 0 -- "$PY" "$GUARD" status --run-id eq-run --order
[ -z "$(eq_waiting)" ] || fail "equip: ten minutes exactly is not past them ($(eq_waiting))"
PLAN_GUARD_NOW=2030-01-31T12:11:00Z expect STATUS 0 -- "$PY" "$GUARD" status --run-id eq-run --order
[ "$(eq_waiting)" = "U1 quality EQUIP_REQUIRED | None equip-check EQUIP_REFUSED" ] \
  || fail "equip: the stopped unit and the refused equip-check wait on the driver (got '$(eq_waiting)')"
PLAN_GUARD_NOW=2030-01-31T12:12:00Z expect EQUIP_OK 0 -- eq_check
PLAN_GUARD_NOW=2030-01-31T12:13:00Z expect QUALITY_SKIPPED 0 -- eq_quality
PLAN_GUARD_NOW=2030-01-31T13:00:00Z expect STATUS 0 -- "$PY" "$GUARD" status --run-id eq-run --order
[ -z "$(eq_waiting)" ] || fail "equip: a passing equip-check and quality round leave nothing waiting ($(eq_waiting))"
printf '{"unit":"U1","findings":[{"title":"bug","severity":"high"}]}\n' >"$WORK/eq-findings.json"
PLAN_GUARD_NOW=2030-01-31T13:00:00Z expect FINDINGS_RECORDED 0 -- "$PY" "$GUARD" findings --run-id eq-run --unit U1 --file "$WORK/eq-findings.json"
printf 'QUALITY_HARD_GATE=off\nDRIVER_ALERT_MINUTES=30\n' >"$EQ/.plan-guard.conf"
PLAN_GUARD_NOW=2030-01-31T13:20:00Z expect STATUS 0 -- "$PY" "$GUARD" status --run-id eq-run --order
[ -z "$(eq_waiting)" ] || fail "equip: DRIVER_ALERT_MINUTES=30 is read from the config ($(eq_waiting))"
PLAN_GUARD_NOW=2030-01-31T13:31:00Z expect STATUS 0 -- "$PY" "$GUARD" status --run-id eq-run --order
[ "$(eq_waiting)" = "U1 findings FINDINGS_RECORDED" ] || fail "equip: a blocking findings round waits on the driver (got '$(eq_waiting)')"
rm "$EQ/.plan-guard.conf"
unset PLAN_GUARD_QUALITY_CMD
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$EQ"

# ===== the ship-loop rework: reviewer keys, the driver's read, plan check, areas, checkpoints
# (the pytest file test_plan_guard_rework.py covers each rule in depth; this walks the chain)
RW="$WORK/rework"
new_fixture_repo "$RW"
cat >"$RW/plan.md" <<'PLAN'
## Implementation Units

## Setup

### U1. First

**Goal** - g
**Dependencies** - none
**Files** - `a.txt`
**Approach** - straight-line

## Screens

### U2. Second

**Goal** - g
**Dependencies** - none
**Files** - `b.txt`
**Approach** - straight-line
PLAN
git -C "$RW" add -A; git -C "$RW" commit -qm "plan"
# the plan check: refused without one, with a heading missing, with an empty section
expect REFUSED 1 -- "$PY" "$GUARD" lock --run-id rw-run --plan "$RW/plan.md" --repo "$RW"
printf '## Request\nx\n## Size\nx\n## Design risks\nx\n' >"$WORK/pc-short.md"
expect REFUSED 1 -- "$PY" "$GUARD" lock --run-id rw-run --plan "$RW/plan.md" --repo "$RW" --plan-check "$WORK/pc-short.md"
printf '## Request\nx\n## Size\nx\n## Design risks\nx\n## Cuts proposed\n\n' >"$WORK/pc-empty.md"
expect REFUSED 1 -- "$PY" "$GUARD" lock --run-id rw-run --plan "$RW/plan.md" --repo "$RW" --plan-check "$WORK/pc-empty.md"
expect LOCKED 0 -- "$PY" "$GUARD" lock --run-id rw-run --plan "$RW/plan.md" --repo "$RW" --plan-check "$WORK/plan-check.md"
[ "$(jget '["units"][1]["area"]')" = Screens ] || fail "rework: the area of U2 is its heading: $LAST_OUT"
[ -f "$SHIP_LOOP_RUNS_ROOT/rw-run/plan-check.md" ] || fail "rework: plan-check.md is kept in the run folder"
expect LOCKED 0 -- "$PY" "$GUARD" lock --run-id rw-nopc --plan "$RW/plan.md" --repo "$RW" --no-plan-check "selftest"
expect AUDIT_DRIFT 1 -- "$PY" "$GUARD" audit --run-id rw-nopc
[ "$(jget '["plan_check_skipped"]')" = selftest ] || fail "rework: audit reports plan_check_skipped: $LAST_OUT"
# reviewer keys: the controller takes nothing the reviewer did not submit
NO_REWORK_PREP=1
NO_AUTO_ROUND=1
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id rw-run --unit U1
expect SPAWNED 0 -- "$PY" "$GUARD" spawn --run-id rw-run --unit U1 --role review
RW_KEY="$(jget '["key"]')"
[ "${#RW_KEY}" = 32 ] || fail "rework: spawn prints a 32 character key: $LAST_OUT"
printf '{"unit":"U1","findings":[{"title":"bug","severity":"high","file":"a.txt"}]}\n' >"$WORK/rw-sub.json"
printf '{"unit":"U1","findings":[{"title":"bug","severity":"low","file":"a.txt"}]}\n' >"$WORK/rw-soft.json"
printf '{"unit":"U1","findings":[]}\n' >"$WORK/rw-none.json"
printf '{"unit":"U1","findings":[{"title":"bug","severity":"high","file":"a.txt"},{"title":"added","severity":"low"}]}\n' >"$WORK/rw-add.json"
expect REFUSED 1 -- "$PY" "$GUARD" submit --run-id rw-run --unit U1 --key 00000000000000000000000000000000 --kind findings --file "$WORK/rw-sub.json"
expect REFUSED 1 -- "$PY" "$GUARD" findings --run-id rw-run --unit U1 --file "$WORK/rw-sub.json"
expect SUBMITTED 0 -- "$PY" "$GUARD" submit --run-id rw-run --unit U1 --key "$RW_KEY" --kind findings --file "$WORK/rw-sub.json"
expect REFUSED 1 -- "$PY" "$GUARD" submit --run-id rw-run --unit U1 --key "$RW_KEY" --kind findings --file "$WORK/rw-sub.json"
expect REFUSED 1 -- "$PY" "$GUARD" findings --run-id rw-run --unit U1 --file "$WORK/rw-none.json"
case "$(printf '%s\n' "$LAST_OUT" | sed -n 2p)" in *dropped*) ;; *) fail "rework: a dropped finding is named: $LAST_OUT" ;; esac
expect REFUSED 1 -- "$PY" "$GUARD" findings --run-id rw-run --unit U1 --file "$WORK/rw-soft.json"
case "$(printf '%s\n' "$LAST_OUT" | sed -n 2p)" in *downgraded*) ;; *) fail "rework: a downgraded finding is named: $LAST_OUT" ;; esac
expect FINDINGS_RECORDED 0 -- "$PY" "$GUARD" findings --run-id rw-run --unit U1 --file "$WORK/rw-add.json"
# the verdict: not without a submission, not without a read, not for files changed since the read
printf '{"unit":"U1","findings":[]}\n' >"$WORK/rw-clean.json"
expect SPAWNED 0 -- "$PY" "$GUARD" spawn --run-id rw-run --unit U1 --role review
RW_KEY2="$(jget '["key"]')"
expect SUBMITTED 0 -- "$PY" "$GUARD" submit --run-id rw-run --unit U1 --key "$RW_KEY2" --kind findings --file "$WORK/rw-clean.json"
expect FINDINGS_CLEAR 0 -- "$PY" "$GUARD" findings --run-id rw-run --unit U1 --file "$WORK/rw-clean.json"
RW_DIGEST="$("$PY" "$GUARD" status --run-id rw-run | sed -n 2p | "$PY" -c "import json,sys;print(json.load(sys.stdin)['plan_digest'])")"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' "$RW_DIGEST" >"$WORK/rw-verdict.json"
expect REFUSED 1 -- "$PY" "$GUARD" verdict --run-id rw-run --unit U1 --file "$WORK/rw-verdict.json"
expect SPAWNED 0 -- "$PY" "$GUARD" spawn --run-id rw-run --unit U1 --role review
RW_KEY3="$(jget '["key"]')"
expect SUBMITTED 0 -- "$PY" "$GUARD" submit --run-id rw-run --unit U1 --key "$RW_KEY3" --kind verdict --file "$WORK/rw-verdict.json"
expect REFUSED 1 -- "$PY" "$GUARD" verdict --run-id rw-run --unit U1
case "$LAST_OUT$(cat "$ERR")" in *"read the diff"*) ;; *) fail "rework: the missing read is named: $(cat "$ERR")" ;; esac
expect REFUSED 1 -- "$PY" "$GUARD" read --run-id rw-run --unit U1 --note "too short"
RW_NOTE="Read the whole diff of U1: the data each statement reads, the states it handles, what I would refuse; nothing is missing."
printf 'one\n' >"$RW/a.txt"
expect READ 0 -- "$PY" "$GUARD" read --run-id rw-run --unit U1 --note "$RW_NOTE"
printf 'two\n' >"$RW/a.txt"
expect REFUSED 1 -- "$PY" "$GUARD" verdict --run-id rw-run --unit U1
expect READ 0 -- "$PY" "$GUARD" read --run-id rw-run --unit U1 --note "$RW_NOTE"
printf '{"unit":"U1","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]} \n' "$RW_DIGEST" >"$WORK/rw-other.json"
expect REFUSED 1 -- "$PY" "$GUARD" verdict --run-id rw-run --unit U1 --file "$WORK/rw-other.json"
expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id rw-run --unit U1
# checkpoints between areas: U2 waits for the report of Setup, which waits for U1's commit
expect CHECKPOINT_NEEDED 1 -- "$PY" "$GUARD" packet --run-id rw-run --unit U2
printf 'Setup was run end to end on realistic data: every entry point of U1 was called with real input, each answer checked against the expected rows, and the budgets held on the full size data set; nothing failed, and the totals matched the figures of the source files.\n' >"$WORK/rw-report.md"
expect REFUSED 1 -- "$PY" "$GUARD" checkpoint --run-id rw-run --area Setup --report "$WORK/rw-report.md"
RW_TOKEN="$("$PY" "$GUARD" commit-token --run-id rw-run --unit U1 | sed -n 2p | "$PY" -c "import json,sys;print(json.load(sys.stdin)['commit_token'])")"
git -C "$RW" add a.txt; git -C "$RW" commit -qm "feat: U1

Plan-Unit: U1
Ship-Token: $RW_TOKEN" || fail "rework: the commit of U1 was refused"
printf 'short\n' >"$WORK/rw-short.md"
expect REFUSED 1 -- "$PY" "$GUARD" checkpoint --run-id rw-run --area Setup --report "$WORK/rw-short.md"
expect CHECKPOINT 0 -- "$PY" "$GUARD" checkpoint --run-id rw-run --area Setup --report "$WORK/rw-report.md"
[ -f "$SHIP_LOOP_RUNS_ROOT/rw-run/areas/Setup.md" ] || fail "rework: the report is kept in areas/"
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id rw-run --unit U2
printf 'QUALITY_HARD_GATE=off\nCHECKPOINT=user\n' >"$RW/.plan-guard.conf"
expect LOCKED 0 -- "$PY" "$GUARD" lock "${PC[@]}" --run-id rw-user --plan "$RW/plan.md" --repo "$RW"
expect CHECKPOINT_NEEDED 1 -- "$PY" "$GUARD" packet --run-id rw-user --unit U2
printf 'QUALITY_HARD_GATE=off\nCHECKPOINT=none\n' >"$RW/.plan-guard.conf"
expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id rw-user --unit U2
unset NO_REWORK_PREP NO_AUTO_ROUND
expect RELEASED 0 -- "$PY" "$GUARD" release --all --repo "$RW"

# Teams-tier (Pi-only) sections and the Teams-based quality tests were removed for the
# Claude Code install; quality rounds are covered in ../tests/test_plan_guard_quality.py.

if [ "$FAILS" -gt 0 ]; then printf "SELFTEST FAIL: %s failure(s)\n" "$FAILS" >&2; exit 1; fi
echo "SELFTEST PASS"
