#!/usr/bin/env bash
# End-to-end dry run of the ship-loop mechanics, on a throwaway Go project.
#
# No real agent is spawned. The script plays the driver's commands in the order
# ship-loop/SKILL.md, ship-unit/SKILL.md and references/run-tooling.md give them,
# and asserts the controller's status word (line 1) and exit code for each one.
# Nine scenarios, one PASS/FAIL/SKIP line each; exit status 1 if any failed. Where the
# skill text and the controller disagree, the script lists it under "FINDINGS".
#
# Usage: dry-run.sh            (set TMPDIR to put the throwaway project elsewhere)
# Needs: bash, git, go, jq, flock, awk, python3; for scenario 4 also `crapper`
# in the tools venv (see ship-unit/SKILL.md, the quality gauntlet). Scenario 8
# (related tests only, on a real vitest project) needs `mutator` in the tools venv
# and vitest with @vitest/coverage-v8: from DRY_RUN_NODE_MODULES (a node_modules
# folder, only read), else installed once into ${XDG_CACHE_HOME:-$HOME/.cache}/ship-loop/;
# it exits 77 (SKIP, not a failure) when neither is there.
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
SKILL="$(cd "$HERE/.." && pwd)"
GUARD="$SKILL/scripts/plan-guard.py"
QRUN="$SKILL/scripts/quality-run.py"
CPU="$SKILL/tools/bin/cpu"
MINE="$SKILL/tools/bin/mine"
PY=python3

WORK="$(mktemp -d "${TMPDIR:-/tmp}/ship-dry-run.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
REPO="$WORK/project"
ERR="$WORK/stderr"
FINDINGS_FILE="$WORK/skill-vs-controller.txt"
: >"$FINDINGS_FILE"
export SHIP_LOOP_RUNS_ROOT="$WORK/runs"
# The CI and design gates are covered by tests/test_plan_guard_gates.py; the runs locked here do without them.
export PLAN_GUARD_GATES=none
export CPU_POOL_DIR="$WORK/cpu-pool"
# quality-run.py finds its tools venv as a sibling of the skills root; a checkout
# outside an installed skills folder has none, so look in the Claude Code location.
if [ -z "${QUALITY_TOOLS_DIR:-}" ] && [ ! -d "$(dirname "$SKILL")/../$(basename "$(dirname "$SKILL")").wonderful-ce-tools" ] \
   && [ -d "$HOME/.claude/skills.wonderful-ce-tools" ]; then
  export QUALITY_TOOLS_DIR="$HOME/.claude/skills.wonderful-ce-tools"
fi
RUN="dry-run"
LAST_OUT=""
T0=$SECONDS

# --------------------------------------------------------------------- helpers
fail() { printf '    %s\n' "$*" >&2; exit 1; }
skip() { printf '%s\n' "$*"; exit 77; }
finding() { printf -- '- %s\n' "$*" >>"$FINDINGS_FILE"; }

# expect <word> <exit> -- <command...>: line 1 of stdout is the word.
expect() {
  local want_word="$1" want_exit="$2" rc word
  shift 3
  prepare "$@"
  set +e
  LAST_OUT="$("$@" 2>"$ERR")"
  rc=$?
  set -e
  keep_key "$@"
  word="$(printf '%s\n' "$LAST_OUT" | sed -n '1p')"
  [ "$rc" = "$want_exit" ] || fail "$* -> exit $rc (wanted $want_exit); word=$word; stderr=$(head -c 400 "$ERR")"
  [ "$word" = "$want_word" ] || fail "$* -> word '$word' (wanted '$want_word'); stderr=$(head -c 400 "$ERR")"
}
# jq over line 2 (the JSON detail) of the last command
# The reviewer's side of the controller's rules. A spawn prints the reviewer's key; the
# reviewer submits its own findings and verdict with it; the driver records that it read the
# diff before a verdict. This script plays the driver and its reviewers, so before a findings
# round it submits the round's file for each spawn that has not, and before a verdict it
# spawns a review, submits the verdict file as that review's and records a read.
guard_parts() {  # guard_parts <guard args...>: sets G_CMD G_RUN G_UNIT G_FILE
  local prev="" a
  G_CMD=""; G_RUN=""; G_UNIT=""; G_FILE=""
  for a in "$@"; do
    [ "$prev" != "$GUARD" ] || G_CMD="$a"
    [ "$prev" != --run-id ] || G_RUN="$a"
    [ "$prev" != --unit ] || G_UNIT="$a"
    [ "$prev" != --file ] || G_FILE="$a"
    prev="$a"
  done
}
keep_key() {
  guard_parts "$@"
  [ "$G_CMD" = spawn ] || return 0
  local key
  key="$(printf '%s\n' "$LAST_OUT" | sed -n '2p' | jq -r '.key // empty' 2>/dev/null)"
  [ -z "$key" ] || printf '%s\n' "$key" >>"$WORK/keys-$G_UNIT"
  return 0
}
prepare() {
  guard_parts "$@"
  [ -n "$G_RUN" ] && [ -n "$G_UNIT" ] && [ -f "$G_FILE" ] || return 0
  local key out
  case "$G_CMD" in
    findings)
      [ -f "$WORK/keys-$G_UNIT" ] || return 0
      while read -r key; do
        "$PY" "$GUARD" submit --run-id "$G_RUN" --unit "$G_UNIT" --key "$key" --kind findings --file "$G_FILE" >/dev/null 2>&1 || true
      done <"$WORK/keys-$G_UNIT" ;;
    verdict)
      out="$("$PY" "$GUARD" spawn --run-id "$G_RUN" --unit "$G_UNIT" --role review --agent "verdict-reviewer" 2>/dev/null || true)"
      if [ "$(printf '%s\n' "$out" | sed -n '1p')" = SPAWNED ]; then
        key="$(printf '%s\n' "$out" | sed -n '2p' | jq -r .key)"
        printf '%s\n' "$key" >>"$WORK/keys-$G_UNIT"
        "$PY" "$GUARD" submit --run-id "$G_RUN" --unit "$G_UNIT" --key "$key" --kind verdict --file "$G_FILE" >/dev/null 2>&1 || true
      fi
      "$PY" "$GUARD" read --run-id "$G_RUN" --unit "$G_UNIT" \
        --note "dry run: read the whole diff of $G_UNIT, the data each statement reads, the states it handles and what would be refused; nothing is left unchecked." >/dev/null 2>&1 || true ;;
  esac
  return 0
}

j() { printf '%s\n' "$LAST_OUT" | sed -n '2p' | jq -rc "$1"; }
pg() { "$PY" "$GUARD" "$@"; }
digest() { pg status --run-id "$RUN" | sed -n '2p' | jq -r .plan_digest; }
git_q() { git -C "$REPO" "$@"; }

scenario() {  # scenario <number> <title> <function>
  local n="$1" title="$2" fn="$3" out rc
  out="$( ( set -e; "$fn" ) 2>&1 )"
  rc=$?
  if [ "$rc" = 0 ]; then
    printf 'PASS  %s. %s\n' "$n" "$title"
  elif [ "$rc" = 77 ]; then
    printf 'SKIP  %s. %s: %s\n' "$n" "$title" "$(printf '%s\n' "$out" | tail -n 1)"
  else
    printf 'FAIL  %s. %s\n' "$n" "$title"
    printf '%s\n' "$out" | tail -n 8 | sed 's/^/      /'
    FAILED=$((FAILED + 1))
  fi
}
FAILED=0

# ---------------------------------------------------------- the throwaway project
write_plan() {
  cat >"$REPO/docs/plan.md" <<'PLAN'
---
artifact_readiness: implementation-ready
execution: code
---

# Dry-run project: five units

## Goal Capsule

A small Go module, built in five units, to prove the loop's mechanics.

## Implementation Units

### U1. Core

**Goal:** `Add` and `Double` exist and are tested.
**Dependencies:** none
**Files:** `core.go`
**Approach:**
1. Write the two functions.
**Test scenarios:** `Add(1,2)` is 3; `Double(4)` is 8.

### U2. Store

**Goal:** a counter store.
**Dependencies:** U1
**Files:** `store.go`
**Approach:**
1. Use `Add` from core.
**Test scenarios:** the store counts up.

### U3. View

**Goal:** a text view of a count.
**Dependencies:** U1
**Files:** `view.go`
**Approach:**
1. Format with `Double`.
**Test scenarios:** the view shows the doubled count.

### U4. Report

**Goal:** a report over the store.
**Dependencies:** U2
**Files:** `report.go`, `report_extra.go`
**Approach:**
1. Read the store.
**Test scenarios:** the report lists the count.

### U5. Grade

**Goal:** a grade for a score.
**Dependencies:** U1
**Files:** `grade.go`
**Approach:**
1. Map a score to a letter.
**Test scenarios:** a score of 95 is an A.

## Verification Contract

`go vet ./... && go test ./...` must pass.

## Definition of Done

All five units are committed, each with a clean verdict.

## Scope Boundaries

Non-goals: no network, no files outside the module.

### Deferred to Follow-Up Work

None.
PLAN
}

setup_project() {
  mkdir -p "$REPO/docs"
  cat >"$WORK/plan-check.md" <<'PCHK'
## Request
The dry-run project: five units on a throwaway Go module.
## Size
Five units, one area.
## Design risks
None; the project is a test double.
## Cuts proposed
None.
PCHK
  git_q init -q
  git_q config user.email dry@example.com
  git_q config user.name "dry run"
  git_q config commit.gpgsign false
  printf 'module dry\n\ngo 1.21\n' >"$REPO/go.mod"
  printf 'package dry\n' >"$REPO/doc.go"
  cat >"$REPO/.plan-guard.conf" <<'CONF'
QUALITY_HARD_GATE=off
MAX_REVIEW_ROUNDS=4
IDLE_ALERT_MINUTES=20
CPU_BUDGET=4
CONF
  write_plan
  git_q add -A
  git_q commit -qm "seed"
}

# --------------------------------------------------------------------- scenarios
s1_lock_and_order() {
  cd "$REPO"
  # a fixed clock: the run starts at 10:00 UTC
  PLAN_GUARD_NOW=2026-03-01T10:00:00Z expect LOCKED 0 -- "$PY" "$GUARD" lock --run-id "$RUN" --plan docs/plan.md --plan-check "$WORK/plan-check.md" --approval "dry run"
  [ "$(j '.units | length')" = 5 ] || fail "lock: expected 5 units, got $(j '.units | length')"
  [ "$(j '.units[3].unit')" = U4 ] || fail "lock: unit index order"
  [ "$(j '.units[1].dependencies | join(",")')" = U1 ] || fail "lock: U2 dependency with the **Files:** format not parsed"
  [ "$(j '.units[3].files | join(",")')" = "report.go,report_extra.go" ] || fail "lock: U4 files: $(j '.units[3].files')"
  expect RESUMED 0 -- "$PY" "$GUARD" lock --run-id "$RUN" --plan docs/plan.md
  expect HOOK_INSTALLED 0 -- "$PY" "$GUARD" install-hook --run-id "$RUN"

  PLAN_GUARD_NOW=2026-03-01T10:05:00Z expect STATUS 0 -- "$PY" "$GUARD" status --run-id "$RUN" --order
  [ "$(j '.order | map(.unit) | .[0]')" = U1 ] || fail "order: U1 is not first: $(j '.order | map(.unit) | join(",")')"
  [ "$(j '.order | map(.fan_out) | join(",")')" = "4,1,0,0,0" ] || fail "order: fan-outs are $(j '.order | map(.fan_out) | join(",")')"
  [ "$(j '.order[1].unit')" = U2 ] || fail "order: U2 is second"
  [ "$(j '.alerts | length')" = 0 ] || fail "order: no alert 5 minutes in"
  [ "$(j '.idle_alert_minutes')" = 20 ] || fail "order: IDLE_ALERT_MINUTES=20 not read: $(j .idle_alert_minutes)"
  [ "$(j '.order[3].waits_on | length')" = 1 ] || fail "order: U4 waits on U2 (row 3 is $(j '.order[3].unit'))"

  PLAN_GUARD_NOW=2026-03-01T10:25:00Z expect STATUS 0 -- "$PY" "$GUARD" status --run-id "$RUN" --order
  [ "$(j '.alerts[0].unit')" = U1 ] || fail "order: an idle top unit raises an alert after 25 minutes: $(j .alerts)"
  [ "$(j '.alerts[0].idle_minutes')" = 25 ] || fail "order: idle minutes are $(j '.alerts[0].idle_minutes')"
  [ "$(j '.alerts | length')" = 1 ] || fail "order: only the ready top unit alerts (the others wait on U1): $(j .alerts)"
}

go_files() {  # go_files <unit>  -- the working-tree code of a unit
  case "$1" in
    U1)
      cat >"$REPO/core.go" <<'GO'
package dry

// Add returns the sum of a and b.
func Add(a, b int) int { return a + b }

// Double returns twice n.
func Double(n int) int { return Add(n, n) }
GO
      cat >"$REPO/core_test.go" <<'GO'
package dry

import "testing"

func TestCore(t *testing.T) {
	if Add(1, 2) != 3 || Double(4) != 8 {
		t.Fatal("core arithmetic is wrong")
	}
}
GO
      ;;
    U2)
      cat >"$REPO/store.go" <<'GO'
package dry

// Store counts things.
type Store struct{ n int }

// Inc adds one.
func (s *Store) Inc() { s.n = Add(s.n, 1) }

// Count returns the count.
func (s *Store) Count() int { return s.n }
GO
      cat >"$REPO/store_test.go" <<'GO'
package dry

import "testing"

func TestStore(t *testing.T) {
	var s Store
	s.Inc()
	if s.Count() != 1 {
		t.Fatal("store did not count")
	}
}
GO
      ;;
  esac
}

finish_unit() {  # finish_unit <unit> <file>...   (result, review, rigor, verdict, commit)
  local u="$1"; shift
  local files_json
  files_json="$(printf '%s\n' "$@" | jq -R . | jq -sc .)"
  printf '{"terminal_status":"completed","summary":"%s built","changed_files":%s,"evidence":["go test ./... ok"],"scope_expansion":null}\n' \
    "$u" "$files_json" >"$WORK/result-$u.json"
  expect RESULT_RECORDED 0 -- "$PY" "$GUARD" result --run-id "$RUN" --unit "$u" --file "$WORK/result-$u.json"
  expect SPAWNED 0 -- "$PY" "$GUARD" spawn --run-id "$RUN" --unit "$u" --role review --agent "rev-$u" --note "full review"
  printf '{"unit":"%s","findings":[]}\n' "$u" >"$WORK/clean-$u.json"
  expect FINDINGS_CLEAR 0 -- "$PY" "$GUARD" findings --run-id "$RUN" --unit "$u" --file "$WORK/clean-$u.json"
  expect RIGOR_RECORDED 0 -- "$PY" "$GUARD" rigor --run-id "$RUN" --unit "$u" --level normal --reason "plain code"
  git_q add "$@"
  printf '{"unit":"%s","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' "$u" "$(digest)" >"$WORK/verdict-$u.json"
  expect VERDICT_CLEAN 0 -- "$PY" "$GUARD" verdict --run-id "$RUN" --unit "$u" --file "$WORK/verdict-$u.json"
  local token
  token="$(j .commit_token)"
  [ -n "$token" ] && [ "$token" != null ] || fail "verdict: no token for $u"
  git_q commit -q -m "feat: $u

Plan-Unit: $u
Ship-Token: $token" || fail "the commit of $u was refused: $(git_q commit 2>&1 | head -3)"
}

s2_critical_path() {
  cd "$REPO"
  expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id "$RUN" --unit U1
  grep -q "### U1. Core" "$(j .packet_path)" || fail "packet: unit text missing"
  expect BLOCKED 1 -- "$PY" "$GUARD" packet --run-id "$RUN" --unit U2
  expect CLAIMED 0 -- "$PY" "$GUARD" claim --run-id "$RUN" --unit U1 --file core.go --file core_test.go
  go_files U1
  ( cd "$REPO" && go test ./... >/dev/null 2>&1 ) || fail "the unit's own go test fails"
  finish_unit U1 core.go core_test.go
  [ "$(git_q log -1 --format=%B | grep -c '^Plan-Unit: U1')" = 1 ] || fail "the commit lacks its trailer"

  expect STATUS 0 -- "$PY" "$GUARD" status --run-id "$RUN" --order
  [ "$(j '.order | map(.unit) | sort | join(",")')" = "U2,U3,U4,U5" ] || fail "order after U1: $(j '.order|map(.unit)|join(",")')"
  [ "$(j '.order[0].unit')" = U2 ] || fail "order after U1: U2 (fan-out 1) is first"
  for u in U2 U3 U5; do
    [ "$(j ".order[] | select(.unit==\"$u\") | .waits_on | length")" = 0 ] || fail "$u should be ready"
  done
  [ "$(j '.order[] | select(.unit=="U4") | .waits_on | join(",")')" = U2 ] || fail "U4 should wait on U2"
}

s3_claim_conflict() {
  cd "$REPO"
  expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id "$RUN" --unit U2
  expect CLAIMED 0 -- "$PY" "$GUARD" claim --run-id "$RUN" --unit U2 --file store.go --file store_test.go --file shared.go
  expect RELEASED 0 -- "$PY" "$GUARD" release-flight --run-id "$RUN" --unit U2
  expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id "$RUN" --unit U3
  expect CLAIM_CONFLICT 1 -- "$PY" "$GUARD" claim --run-id "$RUN" --unit U3 --file shared.go
  [ "$(j '.conflicts[0].unit')" = U2 ] || fail "the conflict does not name U2: $(j .conflicts)"
  grep -q "U2" "$ERR" || fail "the refusal text does not name U2"
  grep -q "claim --run-id $RUN --release --unit U2 --file shared.go" "$ERR" || fail "the conflict names no release command: $(head -c 300 "$ERR")"
  expect CLAIMS 0 -- "$PY" "$GUARD" claims --run-id "$RUN"
  [ "$(j '[.claims[] | select(.path=="shared.go" and .kind=="explicit")] | length')" = 1 ] || fail "claims: shared.go held once: $(j .claims)"

  # the result that reports shared.go is refused and not recorded
  printf '{"terminal_status":"completed","summary":"view","changed_files":["view.go","shared.go"],"evidence":["go test ok"],"scope_expansion":null}\n' >"$WORK/result-U3.json"
  expect CLAIM_CONFLICT 1 -- "$PY" "$GUARD" result --run-id "$RUN" --unit U3 --file "$WORK/result-U3.json"
  expect STATUS 0 -- "$PY" "$GUARD" status --run-id "$RUN"
  [ "$(j '.units.U3.has_result')" = false ] || fail "a refused result must not be recorded"

  # the commit hook: U3 staging shared.go (claimed by U2) is rejected
  expect OVERRIDDEN 0 -- "$PY" "$GUARD" override --run-id "$RUN" --unit U3 --reason "dry run: only the hook is under test"
  local token
  token="$(j .commit_token)"
  printf 'package dry\n\nfunc shared() {}\n' >"$REPO/shared.go"
  printf 'package dry\n\n// View shows a count.\nfunc View(n int) int { return Double(n) }\n' >"$REPO/view.go"
  git_q add shared.go view.go
  set +e
  git_q commit -q -m "feat: U3

Plan-Unit: U3
Ship-Token: $token" >"$WORK/hook.log" 2>&1
  local rc=$?
  set -e
  [ "$rc" != 0 ] || fail "the hook let U3 commit a file U2 claims"
  grep -q "shared.go is staged for U3 but claimed by U2" "$WORK/hook.log" || fail "the hook message: $(head -c 300 "$WORK/hook.log")"
  git_q reset -q shared.go view.go
  rm -f "$REPO/shared.go" "$REPO/view.go"
}

s4_crap_at_build_time() {
  cd "$REPO"
  # U5 is in flight; its code has one branch-heavy function and a test that covers one branch
  expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id "$RUN" --unit U5
  expect CLAIMED 0 -- "$PY" "$GUARD" claim --run-id "$RUN" --unit U5 --file grade.go --file grade_test.go
  {
    printf 'package dry\n\n// Grade maps a score to a letter.\nfunc Grade(score int, bonus bool, late bool) string {\n'
    printf '\tif score < 0 {\n\t\treturn "?"\n\t}\n'
    for lo in 95 90 85 80 75 70 65 60 55 50; do
      printf '\tif score >= %s && !late {\n\t\tif bonus {\n\t\t\treturn "+%s"\n\t\t}\n\t\treturn "%s"\n\t}\n' "$lo" "$lo" "$lo"
    done
    printf '\tif late || bonus {\n\t\treturn "L"\n\t}\n\treturn "F"\n}\n'
  } >"$REPO/grade.go"
  printf 'package dry\n\nimport "testing"\n\nfunc TestGradeNegative(t *testing.T) {\n\tif Grade(-1, false, false) != "?" {\n\t\tt.Fatal("negative score")\n\t}\n}\n' >"$REPO/grade_test.go"
  ( go test ./... >/dev/null 2>&1 ) || fail "U5's own test does not pass"

  local out="$WORK/crap-U5.out"
  set +e
  "$CPU" run --width 1 --label crap-U5 -- "$PY" "$QRUN" crap --repo "$REPO" --unit U5 --plan "$REPO/docs/plan.md" >"$out" 2>"$ERR"
  local rc=$?
  set -e
  [ "$rc" = 0 ] || fail "quality-run crap exit $rc: $(head -c 300 "$ERR") $(head -c 300 "$out")"
  local status
  status="$(sed -n 1p "$out")"
  if [ "$status" != RAN ]; then
    finding "scenario 4: crapper on Go: \`quality-run.py crap\` answered '$status' ($(tail -n 1 "$out" | jq -r '.reason // .status' 2>/dev/null | head -c 200)); the CRAP leg could not run on Go here."
    fail "the crap leg did not run: $status $(tail -n 1 "$out" | head -c 300)"
  fi
  sed -n '$p' "$out" >"$WORK/crap-leg.json"
  [ "$(jq -r '[.data.functions[] | select(.score > 30)] | length' "$WORK/crap-leg.json")" -ge 1 ] \
    || fail "no function scores above the CRAP threshold (30): $(head -c 400 "$WORK/crap-leg.json")"
  local sha
  sha="$(git_q rev-parse HEAD)"
  jq -n --arg sha "$sha" --slurpfile leg "$WORK/crap-leg.json" '{sha:$sha,equivalents:[],legs:$leg}' >"$WORK/quality-U5.json"
  # a review round must exist first? record rigor, then the quality round
  expect RIGOR_RECORDED 0 -- "$PY" "$GUARD" rigor --run-id "$RUN" --unit U5 --level critical --reason "a CRAP breach blocks only critical code"
  # the quality gate wants the real commands of the heavy legs judged first; on Go both are per package
  expect EQUIP_OK 0 -- "$PY" "$GUARD" equip-check --run-id "$RUN" --sample grade.go
  expect QUALITY_FINDINGS 0 -- "$PY" "$GUARD" quality --run-id "$RUN" --unit U5 --sha "$sha" --file "$WORK/quality-U5.json"
  case "$LAST_OUT" in *"CRAP score"*) ;; *) fail "the CRAP breach is a finding under critical rigor: $LAST_OUT" ;; esac
  rm -f "$REPO/grade.go" "$REPO/grade_test.go"
  expect RELEASED 0 -- "$PY" "$GUARD" release-flight --run-id "$RUN" --unit U5
}

loop_round() {  # loop_round <n> <flow> <title> <origin>  -> writes the findings file, prints its path
  local f="$WORK/u4-round-$1.json"
  jq -n --arg flow "$2" --arg title "$3" --arg origin "$4" \
    '{unit:"U4",findings:[{file:"report.go",title:$title,severity:"high",reachable:true,flow:$flow}
       + (if $origin == "" then {} else {origin:$origin} end)]}' >"$f"
  printf '%s' "$f"
}

s5_loop_ladder() {
  cd "$REPO"
  # U4 needs U2 shipped: do U2 for real (its claim on shared.go is not used, so the commit leaves it out)
  expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id "$RUN" --unit U2
  go_files U2
  finish_unit U2 store.go store_test.go
  expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id "$RUN" --unit U4
  expect RELEASED 0 -- "$PY" "$GUARD" release-flight --run-id "$RUN" --unit U4
  printf '| input | state | must happen |\n|---|---|---|\n| empty report | new | refuse, say why |\n' >"$WORK/u4-table.md"

  # the cap alone, on U5: four blocking rounds, each in its own flow with its own title (no
  # same-flow, returned or fix-caused signal), so only MAX_REVIEW_ROUNDS=4 can stop the loop
  expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id "$RUN" --unit U5
  expect RELEASED 0 -- "$PY" "$GUARD" release-flight --run-id "$RUN" --unit U5
  local k
  for k in 1 2 3 4; do
    expect SPAWNED 0 -- "$PY" "$GUARD" spawn --run-id "$RUN" --unit U5 --role review --agent "cap-rev-$k"
    [ "$(j .round_cap)" = 4 ] || fail "the round cap is $(j .round_cap), not MAX_REVIEW_ROUNDS=4"
    jq -n --arg t "Defect $k" --arg f "flow-$k" '{unit:"U5",findings:[{file:"grade.go",title:$t,severity:"high",reachable:true,flow:$f}]}' >"$WORK/u5-cap-$k.json"
    if [ "$k" -lt 4 ]; then
      expect FINDINGS_RECORDED 0 -- "$PY" "$GUARD" findings --run-id "$RUN" --unit U5 --file "$WORK/u5-cap-$k.json"
      expect SPAWNED 0 -- "$PY" "$GUARD" spawn --run-id "$RUN" --unit U5 --role repair --agent "cap-fix-$k"
    else
      expect LOOP_STOP 1 -- "$PY" "$GUARD" findings --run-id "$RUN" --unit U5 --file "$WORK/u5-cap-$k.json"
      [ "$(j '.signals | join(",")')" = cap ] || fail "round 4: signals '$(j '.signals | join(",")')', wanted cap"
      [ "$(j .route)" = escalate ] || fail "the cap routes to '$(j .route)', not escalate"
    fi
  done
  expect LOOP_STOPPED 1 -- "$PY" "$GUARD" spawn --run-id "$RUN" --unit U5 --role review
  printf '      (U5: cap alone stops at round 4 and refuses the 5th review)\n' >>"$WORK/s5.notes"

  # rounds 1-4: a review, then (when the loop goes on) a repair. Round 1 is a plain defect in
  # flow "report-totals"; rounds 2-4 are fix-caused, alternating two titles in that flow.
  local n word stopped=0 titles=("Totals drop the last row" "Totals double count a row" "Totals drop the last row" "Totals double count a row")
  for n in 1 2 3 4; do
    expect SPAWNED 0 -- "$PY" "$GUARD" spawn --run-id "$RUN" --unit U4 --role review --agent "rev-$n"
    local origin=""; [ "$n" -gt 1 ] && origin=fix
    set +e
    prepare "$PY" "$GUARD" findings --run-id "$RUN" --unit U4 --file "$(loop_round "$n" report-totals "${titles[$((n-1))]}" "$origin")"
    LAST_OUT="$(pg findings --run-id "$RUN" --unit U4 --file "$(loop_round "$n" report-totals "${titles[$((n-1))]}" "$origin")" 2>"$ERR")"
    local rc=$?
    set -e
    word="$(printf '%s\n' "$LAST_OUT" | sed -n 1p)"
    if [ "$word" = LOOP_STOP ]; then
      [ "$rc" = 1 ] || fail "LOOP_STOP exit $rc"
      stopped=$n
      break
    fi
    [ "$word" = FINDINGS_RECORDED ] && [ "$rc" = 0 ] || fail "round $n: word '$word' exit $rc: $(head -c 300 "$ERR")"
    expect SPAWNED 0 -- "$PY" "$GUARD" spawn --run-id "$RUN" --unit U4 --role repair --agent "fix-$n"
  done
  [ "$stopped" -ge 1 ] || fail "four blocking rounds in one flow never gave LOOP_STOP"
  [ "$(j .route)" = escalate ] || fail "first stop routes to '$(j .route)', not escalate"
  [ "$(j '.signals | length')" -ge 1 ] || fail "LOOP_STOP names no signal"
  local sig; sig="$(j '.signals | join(",")')"
  case "$sig" in *same-flow*|*cap*) ;; *) fail "signal '$sig' is neither same-flow nor cap";; esac
  echo "      (stop at round $stopped, signals: $sig)" >>"$WORK/s5.notes"

  # no review and no repair until a takeover is recorded
  [ "$(j .step)" = 1 ] || fail "first escalation step is $(j .step)"
  case "$(j .resolve)" in
    *"ship-models.py resolve"*"--role exceptional --step 1"*) ;;
    *) fail "the escalate detail does not name the resolve command: $(j .resolve)";;
  esac
  expect LOOP_STOPPED 1 -- "$PY" "$GUARD" spawn --run-id "$RUN" --unit U4 --role review
  grep -q "role takeover" "$ERR" || fail "the refused review does not name the takeover"
  expect LOOP_STOPPED 1 -- "$PY" "$GUARD" spawn --run-id "$RUN" --unit U4 --role repair
  # the driver's state table is optional input for the takeover and reopens nothing
  expect DESIGN_REVIEW_RECORDED 0 -- "$PY" "$GUARD" design-review --run-id "$RUN" --unit U4 --file "$WORK/u4-table.md" --reason "report totals tabled"
  [ "$(j .loop_state)" = escalation-required ] || fail "the state table reopened the loop"
  expect REFUSED 1 -- "$PY" "$GUARD" spawn --run-id "$RUN" --unit U4 --role takeover
  grep -q "role takeover --step 1" "$ERR" || fail "a takeover without --step does not name the step"
  expect SPAWNED 0 -- "$PY" "$GUARD" spawn --run-id "$RUN" --unit U4 --role takeover --step 1 --agent take-1
  expect SPAWNED 0 -- "$PY" "$GUARD" spawn --run-id "$RUN" --unit U4 --role verify --agent ver-1
  expect LOOP_STOP 1 -- "$PY" "$GUARD" findings --run-id "$RUN" --unit U4 --file "$(loop_round 6 report-totals "Totals still wrong" fix)"
  [ "$(j .route)" = stop ] || fail "a blocking verify round routes '$(j .route)', not stop"
  [ "$(j .loop_state)" = stopped ] || fail "loop state is '$(j .loop_state)'"

  printf '{"unit":"U4","plan_digest":"%s","verdict":"conforms","extra_work":[],"missing_work":[]}\n' "$(digest)" >"$WORK/verdict-U4.json"
  expect LOOP_STOPPED 1 -- "$PY" "$GUARD" verdict --run-id "$RUN" --unit U4 --file "$WORK/verdict-U4.json"
  grep -q "override --run-id $RUN --unit U4" "$ERR" || fail "the stopped verdict names no override exit"
  expect STATUS 0 -- "$PY" "$GUARD" status --run-id "$RUN" --order
  [ "$(j '.order[] | select(.unit=="U4") | .state')" = "looping:stopped" ] || fail "status --order state of U4: $(j '.order[] | select(.unit=="U4") | .state')"
}

s6_cpu_budget() {
  cd "$REPO"
  [ "$("$CPU" cores)" -le 4 ] || fail "cpu cores is $("$CPU" cores): CPU_BUDGET=4 not applied"
  local stamps="$WORK/stamps" i
  : >"$stamps"
  local pids=()
  for i in 1 2 3; do
    "$CPU" run --width 2 --label "job$i" -- bash -c '
      printf "S %s 2\n" "$(date +%s%N)" >>"$1"; sleep 1; printf "E %s 2\n" "$(date +%s%N)" >>"$1"' _ "$stamps" &
    pids+=($!)
  done
  local p
  for p in "${pids[@]}"; do wait "$p" || fail "a cpu run job failed"; done
  [ "$(grep -c '^S' "$stamps")" = 3 ] && [ "$(grep -c '^E' "$stamps")" = 3 ] || fail "stamps incomplete: $(tr '\n' ' ' <"$stamps")"
  # the most tokens held at once: ends sort before starts at the same instant
  local peak
  peak="$(awk '{ print $2, ($1=="E"?0:1), ($1=="S"?$3:-$3) }' "$stamps" | sort -n -k1,1 -k2,2 \
    | awk '{ held += $3; if (held > m) m = held } END { print m + 0 }')"
  [ "$peak" -le 4 ] || fail "$peak tokens were held at one moment (budget 4)"
  [ "$peak" -ge 4 ] || fail "two jobs never ran side by side (peak $peak): the pool serialized everything"
}

s7_mine() {
  cd "$REPO"
  local dir="$WORK/transcripts" a n
  mkdir -p "$dir"
  for a in one two; do
    : >"$dir/$a.jsonl"
    for n in 1 2 3 4 5 6; do
      local sec; sec=$(printf '%02d' $((n * 5)))
      jq -nc --arg ts "2026-03-01T10:$sec:00.000Z" --arg id "t$n" --arg mid "m$n" \
        '{type:"assistant",timestamp:$ts,message:{id:$mid,content:[{type:"tool_use",id:$id,name:"Bash",input:{command:"sleep 30; cat build.log"}}],usage:{input_tokens:1000,output_tokens:50}}}' >>"$dir/$a.jsonl"
      jq -nc --arg ts "2026-03-01T10:$sec:40.000Z" --arg id "t$n" \
        '{type:"user",timestamp:$ts,message:{content:[{type:"tool_result",tool_use_id:$id,content:"done",is_error:false}]}}' >>"$dir/$a.jsonl"
    done
    jq -nc '{type:"assistant",timestamp:"2026-03-01T10:40:00.000Z",message:{id:"mx",content:[{type:"tool_use",id:"tx",name:"Bash",input:{command:"git commit --no-verify"}}],usage:{input_tokens:1000,output_tokens:50}}}' >>"$dir/$a.jsonl"
    jq -nc '{type:"user",timestamp:"2026-03-01T10:40:05.000Z",message:{content:[{type:"tool_result",tool_use_id:"tx",content:"blocked by hook: do not use no-verify",is_error:true}]}}' >>"$dir/$a.jsonl"
  done
  "$MINE" --out "$WORK/mine-r1" --min-agents 2 --min-minutes 1 "$dir" >"$WORK/mine.out" 2>"$ERR" || fail "mine failed: $(head -c 300 "$ERR")"
  [ -s "$WORK/mine-r1/report.md" ] || fail "mine wrote no report.md"
  grep -q '^#* *Proposals' "$WORK/mine-r1/report.md" || fail "report.md has no Proposals section"
  grep -q 'sleep' "$WORK/mine-r1/patterns.tsv" || fail "the repeated sleep pattern is not in patterns.tsv"
  "$MINE" --out "$WORK/mine-r2" --min-agents 2 --min-minutes 1 --compare "$WORK/mine-r1" "$dir" >/dev/null 2>"$ERR" \
    || fail "mine --compare failed: $(head -c 300 "$ERR")"
  grep -q '^#* *Proposals' "$WORK/mine-r2/report.md" || fail "the compared report has no Proposals section"
}

# Scenario 8: the quality runner runs only the tests related to the mutated file, on a real vitest project.
VITEST_PIN=5.1.2
vitest_modules() {  # print a node_modules folder holding vitest and @vitest/coverage-v8; print nothing when there is none
  local cache="${XDG_CACHE_HOME:-$HOME/.cache}/ship-loop/vitest-$VITEST_PIN"
  has_vitest() { [ -d "$1/vitest" ] && [ -d "$1/@vitest/coverage-v8" ]; }
  if [ -n "${DRY_RUN_NODE_MODULES:-}" ] && has_vitest "$DRY_RUN_NODE_MODULES"; then echo "$DRY_RUN_NODE_MODULES"; return; fi
  if ! has_vitest "$cache/node_modules" && command -v npm >/dev/null 2>&1; then
    mkdir -p "$cache" \
      && ( cd "$cache" && printf '{"private":true}\n' >package.json \
           && nice -n 19 npm install --no-save --no-audit --no-fund "vitest@$VITEST_PIN" "@vitest/coverage-v8@$VITEST_PIN" >/dev/null 2>&1 ) || true
  fi
  if has_vitest "$cache/node_modules"; then echo "$cache/node_modules"; fi
}

vt_project() {  # <dir> <node_modules>: 20 test files, 2 of which import src/grade.ts; every test file logs its name when loaded
  local vt="$1" i name
  mkdir -p "$vt/src" "$vt/tests"
  git -C "$vt" init -q
  git -C "$vt" config user.email dry@example.com
  git -C "$vt" config user.name "dry run"
  git -C "$vt" config commit.gpgsign false
  ln -s "$2" "$vt/node_modules"
  printf 'node_modules\ntarget\ncoverage\n.metrics\n.plan-guard.conf\n' >"$vt/.gitignore"
  printf '{"name":"vt","private":true,"type":"module","scripts":{"test":"vitest run"},"devDependencies":{"vitest":"%s","@vitest/coverage-v8":"%s"}}\n' "$VITEST_PIN" "$VITEST_PIN" >"$vt/package.json"
  for i in $(seq 1 18); do
    name="other$i.test.ts"
    printf 'import { appendFileSync } from "node:fs";\nimport { expect, test } from "vitest";\nappendFileSync(process.env.LOADED_LOG ?? "/dev/null", "%s\\n");\ntest("other %s", () => { expect(%s + 1).toBe(%s); });\n' "$name" "$i" "$i" "$((i + 1))" >"$vt/tests/$name"
  done
  # the two related tests; neither checks grade(90, ...) exactly, so ">= -> >" survives; untested() has no test at all
  printf 'import { appendFileSync } from "node:fs";\nimport { expect, test } from "vitest";\nimport { grade } from "../src/grade";\nappendFileSync(process.env.LOADED_LOG ?? "/dev/null", "grade.test.ts\\n");\ntest("grade", () => { expect(grade(-1, false)).toBe("?"); expect(grade(95, false)).toBe("A"); expect(grade(5, false)).toBe("F"); expect(grade(0, false)).toBe("F"); });\n' >"$vt/tests/grade.test.ts"
  printf 'import { appendFileSync } from "node:fs";\nimport { expect, test } from "vitest";\nimport { grade } from "../src/grade";\nappendFileSync(process.env.LOADED_LOG ?? "/dev/null", "grade2.test.ts\\n");\ntest("grade2", () => { expect(grade(99, true)).toBe("A+"); });\n' >"$vt/tests/grade2.test.ts"
  cat >"$vt/plan.md" <<'VTPLAN'
## Implementation Units

### U1. Grade
**Goal** - grade a score
**Dependencies** - none
**Files** - `src/`
**Approach** - x
VTPLAN
  git -C "$vt" add -A
  git -C "$vt" commit -qm seed
  cat >"$vt/src/grade.ts" <<'GRADE'
export function grade(score: number, bonus: boolean): string {
  if (score < 0) {
    return "?";
  }
  if (score >= 90) {
    return bonus ? "A+" : "A";
  }
  return "F";
}

export function untested(n: number): number {
  if (n > 10) {
    return n * 2;
  }
  return n;
}
GRADE
}

vt_run() {  # <scripts folder> <log file> <conf text> <leg out>: the mutation leg of the project; its answer's JSON line goes to <leg out>
  local scripts="$1" log="$2" conf="$3" leg="$4" word
  rm -f "$log"
  printf '%s' "$conf" >"$VT/.plan-guard.conf"
  set +e
  LOADED_LOG="$log" SHIP_CPU_WIDTH=2 nice -n 19 "$PY" "$scripts/quality-run.py" mutation --repo "$VT" --unit U1 --plan "$VT/plan.md" \
    --tools-dir "$VT_TOOLS" --budget-seconds 600 >"$WORK/vt-out" 2>"$ERR"
  set -e
  word="$(sed -n 1p "$WORK/vt-out")"
  [ "$word" = RAN ] || fail "the mutation leg answered '$word': $(sed -n 2p "$WORK/vt-out" | head -c 400) $(head -c 300 "$ERR")"
  sed -n 2p "$WORK/vt-out" >"$leg"
}
only_related() {  # <log>: every test file that was loaded is one of the two that import the module, and some were
  [ -s "$1" ] && ! grep -qvx -e 'grade.test.ts' -e 'grade2.test.ts' "$1"
}
survivors() { jq -r '[.data.survived[] | "\(.file):\(.line) \(.description)"] | sort | .[]' "$1"; }

s8_related_tests_only() {
  VT_TOOLS="${QUALITY_TOOLS_DIR:-$(dirname "$SKILL").wonderful-ce-tools}"
  [ -x "$VT_TOOLS/venv/bin/mutator" ] || skip "mutator is not installed at $VT_TOOLS; run the tools sync"
  local modules; modules="$(vitest_modules)"
  [ -n "$modules" ] || skip "no vitest with @vitest/coverage-v8: set DRY_RUN_NODE_MODULES, or allow npm to install vitest@$VITEST_PIN into the cache"
  VT="$WORK/vt"
  vt_project "$VT" "$modules"
  local default_leg="$WORK/vt-default.json" suite_leg="$WORK/vt-suite.json" broken_leg="$WORK/vt-broken.json"

  # the coverage command `commands` prints, run as it stands, loads only the two related test files and writes LCOV
  "$PY" "$QRUN" commands --repo "$VT" --plan "$VT/plan.md" --sample src/grade.ts >"$WORK/vt-commands" 2>"$ERR" || fail "commands failed: $(head -c 300 "$ERR")"
  [ "$(jq -r '.legs[0].source + " " + .legs[0].selection' <(sed -n 2p "$WORK/vt-commands"))" = "default:vitest related" ] \
    || fail "commands should report the vitest default: $(sed -n 2p "$WORK/vt-commands" | head -c 400)"
  local cover; cover="$(jq -r '.legs[1].command' <(sed -n 2p "$WORK/vt-commands"))"
  rm -f "$WORK/vt-cover.log"
  ( cd "$VT" && LOADED_LOG="$WORK/vt-cover.log" nice -n 19 sh -c "$cover" >/dev/null 2>&1 ) || fail "the coverage command failed: $cover"
  only_related "$WORK/vt-cover.log" || fail "the coverage command loaded other tests: $(sort -u "$WORK/vt-cover.log" | tr '\n' ' ')"
  grep -q '^SF:src/grade.ts$' "$VT/target/coverage/typescript/lcov.info" || fail "the coverage command wrote no LCOV for src/grade.ts"
  rm -rf "$VT/target" "$VT/coverage"

  # no settings: the default. Every baseline and mutant run, and the coverage run, loads only the related tests.
  vt_run "$SKILL/scripts" "$WORK/vt-default.log" "" "$default_leg"
  [ "$(jq -r '.test_command.source + " " + .test_command.selection' "$default_leg")" = "default:vitest related" ] || fail "the leg should report the vitest default: $(head -c 300 "$default_leg")"
  only_related "$WORK/vt-default.log" || fail "the default run loaded unrelated tests: $(sort -u "$WORK/vt-default.log" | tr '\n' ' ')"
  [ "$(sort -u "$WORK/vt-default.log" | wc -l)" = 2 ] || fail "both related test files should have run: $(sort -u "$WORK/vt-default.log" | tr '\n' ' ')"
  local killed survived runs
  killed="$(jq -r '.data.killed' "$default_leg")"; survived="$(survivors "$default_leg" | wc -l)"
  [ "$survived" -ge 1 ] && [ "$killed" -ge 1 ] || fail "the module should have a survivor and a kill: killed=$killed survivors=$survived: $(head -c 700 "$default_leg")"
  runs="$(wc -l <"$WORK/vt-default.log")"
  [ "$runs" -ge $(( 2 * (killed + survived) )) ] || fail "every mutant run should have loaded the 2 related tests: $runs loads for $((killed + survived)) mutants"

  # the same leg on the whole suite (the project says so): same kills, same survivors, and 20 test files load
  vt_run "$SKILL/scripts" "$WORK/vt-suite.log" $'WHOLE_SUITE_REASON=dry-run equivalence check\n' "$suite_leg"
  [ "$(jq -r '.whole_suite_reason' "$suite_leg")" = "dry-run equivalence check" ] || fail "the leg should carry the reason: $(head -c 300 "$suite_leg")"
  [ "$(sort -u "$WORK/vt-suite.log" | wc -l)" = 20 ] || fail "the whole suite is 20 test files: $(sort -u "$WORK/vt-suite.log" | wc -l) loaded"
  [ "$(jq -r '.data.killed' "$suite_leg")" = "$killed" ] || fail "killed differs: related=$killed whole suite=$(jq -r '.data.killed' "$suite_leg")"
  [ "$(survivors "$suite_leg")" = "$(survivors "$default_leg")" ] || fail "survivors differ: related=[$(survivors "$default_leg" | tr '\n' ';')] whole suite=[$(survivors "$suite_leg" | tr '\n' ';')]"

  # shown failing: a copy of the runner whose default is switched off runs the whole suite, and only_related goes red
  rm -rf "$WORK/vt-broken"; mkdir -p "$WORK/vt-broken"; cp -r "$SKILL/scripts" "$WORK/vt-broken/scripts"
  sed -i 's/return chosen(RELATED_DEFAULTS\[runner\]\[leg\], "default:" + runner, "related", /return chosen(None, "tool-default", "whole-suite", /' "$WORK/vt-broken/scripts/quality-run.py"
  ! cmp -s "$SKILL/scripts/quality-run.py" "$WORK/vt-broken/scripts/quality-run.py" || fail "the broken copy is identical: the sed no longer matches quality-run.py"
  vt_run "$WORK/vt-broken/scripts" "$WORK/vt-broken.log" "" "$broken_leg"
  ! only_related "$WORK/vt-broken.log" || fail "with the default switched off the related-only check should fail, and it passed"
}

# A unit orchestrator works from its brief alone: the top level fills the brief, the unit's
# whole review ladder runs in the unit's own context, and the top level sees one summary row.
s9_unit_orchestrator() {
  local O="$WORK/orch" R=dry-orch rd brief
  mkdir -p "$O" && cd "$O"
  git init -q && git config user.email dry@example.com && git config user.name "dry run" && git config commit.gpgsign false
  printf 'QUALITY_HARD_GATE=off\nMAX_REVIEW_ROUNDS=3\n' >.plan-guard.conf
  printf 'package orch\n' >o.go
  cat >plan.md <<'PLAN'
## Implementation Units

### U1. One unit

**Goal** - g
**Dependencies** - none
**Files** - `o.go`
**Approach** - straight-line
PLAN
  git add -A && git commit -qm seed
  # the top level: lock (T3 delegation), fill the unit orchestrator's brief, start it
  expect LOCKED 0 -- "$PY" "$GUARD" lock --run-id "$R" --plan "$O/plan.md" --repo "$O" --no-plan-check "dry run" --delegation t3
  rd="$SHIP_LOOP_RUNS_ROOT/$R"; mkdir -p "$rd/briefs"
  brief="$("$SKILL/tools/bin/brief-fill" unit-orchestrator-brief --out "$rd/briefs/U1-orchestrator.md" \
    --set RUN_ID="$R" --set UNIT=U1 --set REPO="$O" --set RUN_DIR="$rd" \
    --set SHIP_UNIT="$SKILL/../ship-unit/SKILL.md" --set SHIP_LOOP="$SKILL")"
  grep -q "run $R" "$brief" && grep -q "ship-unit/SKILL.md" "$brief" || fail "the brief lacks the run id or ship-unit's path"
  [ "$(tail -n 5 "$brief" | grep -c 'at most 15 lines')" = 1 ] || fail "the brief does not end with the 15-line return"
  # the unit orchestrator: finds its unit with status --order, packets it, reviews it three times
  expect STATUS 0 -- "$PY" "$GUARD" status --run-id "$R" --order
  [ "$(j '.order[0].unit')" = U1 ] || fail "status --order does not list U1 first"
  expect PREPARED 0 -- "$PY" "$GUARD" packet --run-id "$R" --unit U1
  local k
  for k in 1 2 3; do
    expect SPAWNED 0 -- "$PY" "$GUARD" spawn --run-id "$R" --unit U1 --role review --agent "r$k"
    jq -n --arg t "Defect $k" --arg f "flow-$k" '{unit:"U1",findings:[{file:"o.go",title:$t,severity:"high",reachable:true,flow:$f}]}' >"$WORK/orch-$k.json"
    if [ "$k" -lt 3 ]; then
      expect FINDINGS_RECORDED 0 -- "$PY" "$GUARD" findings --run-id "$R" --unit U1 --file "$WORK/orch-$k.json"
      expect SPAWNED 0 -- "$PY" "$GUARD" spawn --run-id "$R" --unit U1 --role repair --agent "fix$k"
    else
      expect LOOP_STOP 1 -- "$PY" "$GUARD" findings --run-id "$R" --unit U1 --file "$WORK/orch-$k.json"
      [ "$(j .route)" = escalate ] || fail "the third blocking round routes '$(j .route)', not escalate"
    fi
  done
  # no fourth review or repair; the takeover needs its provider note in T3
  expect LOOP_STOPPED 1 -- "$PY" "$GUARD" spawn --run-id "$R" --unit U1 --role review
  expect LOOP_STOPPED 1 -- "$PY" "$GUARD" spawn --run-id "$R" --unit U1 --role repair
  expect REFUSED 1 -- "$PY" "$GUARD" spawn --run-id "$R" --unit U1 --role takeover --step 1
  expect REFUSED 1 -- "$PY" "$GUARD" spawn --run-id "$R" --unit U1 --role takeover --step 1 --note "provider=claude model=m effort=high avoid=claude"
  expect SPAWNED 0 -- "$PY" "$GUARD" spawn --run-id "$R" --unit U1 --role takeover --step 1 --note "provider=codex model=m effort=high avoid=claude"
  # its brief is filled from what is on disk (reviews, results), then the verify review
  "$SKILL/tools/bin/brief-fill" takeover-brief --out "$rd/briefs/U1-takeover.md" --set UNIT=U1 --set RUN_ID="$R" --set RUN_DIR="$rd" \
    --set REPO="$O" --set PACKET="$rd/packets/U1-attempt-1.md" --set NOTE="$rd/notes/U1.md" --set GUARD="$GUARD" --set CHECKLIST=none \
    --list "HISTORY=$WORK/orch-*.json" >/dev/null || fail "the takeover brief did not fill"
  expect SPAWNED 0 -- "$PY" "$GUARD" spawn --run-id "$R" --unit U1 --role verify --note "provider=claude model=m"
  printf '{"unit":"U1","findings":[]}\n' >"$WORK/orch-clear.json"
  expect FINDINGS_CLEAR 0 -- "$PY" "$GUARD" findings --run-id "$R" --unit U1 --file "$WORK/orch-clear.json"
  # the top level reads one row, not the unit's files
  expect STATUS 0 -- "$PY" "$GUARD" status --run-id "$R" --order
  [ "$(j '.order[] | select(.unit=="U1") | .state')" != "looping:escalation-required" ] || fail "U1 is still looping after a clean verify"
  expect RELEASED 0 -- "$PY" "$GUARD" release --run-id "$R"
  cd "$REPO"
}

# ------------------------------------------------------------------------- run
setup_project
scenario 1 "lock and order (idle alert on a fixed clock)" s1_lock_and_order
scenario 2 "critical path: U1 through every gate to a commit" s2_critical_path
scenario 3 "a file claimed by two units" s3_claim_conflict
scenario 4 "a too-complex function bounced at build time" s4_crap_at_build_time
scenario 5 "a loop sent up the ladder by itself" s5_loop_ladder
scenario 6 "the CPU budget" s6_cpu_budget
scenario 7 "mine on the run" s7_mine
scenario 8 "mutation runs only the related tests (real vitest)" s8_related_tests_only
scenario 9 "a unit orchestrator ships its unit from its brief alone" s9_unit_orchestrator

[ -s "$WORK/s5.notes" ] && { printf '\nNOTES (scenario 5):\n'; cat "$WORK/s5.notes"; }
printf '\nFINDINGS (skill text vs controller):\n'
if [ -s "$FINDINGS_FILE" ]; then cat "$FINDINGS_FILE"; else echo "- none"; fi
printf 'total %ss, %s failed\n' "$((SECONDS - T0))" "$FAILED"
[ "$FAILED" = 0 ]
