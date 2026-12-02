#!/bin/bash
# End-to-end test for ship-models.py. Never touches the operator's real
# ~/.claude/ship-models.json: SHIP_MODELS_PATH is required and
# must be set before the first invoke.
set -eu

SCRIPT="$(cd "$(dirname "$0")" && pwd)/ship-models.py"
PY=/usr/bin/python3
WORK="$(mktemp -d "${TMPDIR:-/tmp}/ship-models-selftest.XXXXXX")"
ERR="$WORK/stderr"
LAST_OUT=""

cleanup() { rm -rf "$WORK"; }
trap cleanup EXIT

fail() { printf 'SELFTEST FAIL: %s\n' "$*" >&2; exit 1; }

OPERATOR_PATH="$HOME/.claude/ship-models.json"
if [ -z "${SHIP_MODELS_PATH+x}" ] || [ -z "${SHIP_MODELS_PATH}" ]; then
  export SHIP_MODELS_PATH="$WORK/ship-models.json"
fi
case "$SHIP_MODELS_PATH" in
  "$OPERATOR_PATH")
    fail "SHIP_MODELS_PATH points at the operator file; refusing"
    ;;
esac
operator_state()
{
  if [ -f "$OPERATOR_PATH" ]; then cksum "$OPERATOR_PATH"; else printf 'ABSENT\n'; fi
}
OPERATOR_BEFORE="$(operator_state)"

# expect <word> <exit> -- <command...>
expect() {
  want_word="$1"; want_exit="$2"; shift 3
  set +e
  LAST_OUT="$("$@" 2>"$ERR")"
  rc=$?
  set -e
  word="$(printf '%s\n' "$LAST_OUT" | sed -n '1p')"
  if [ "$rc" != "$want_exit" ]; then
    fail "$* -> exit $rc (wanted $want_exit); word=$word; stderr=$(cat "$ERR")"
  fi
  if [ "$word" != "$want_word" ]; then
    fail "$* -> word '$word' (wanted '$want_word'); stderr=$(cat "$ERR")"
  fi
}

jget() { printf '%s\n' "$LAST_OUT" | sed -n '2p' | "$PY" -c "import json,sys;print(json.load(sys.stdin)$1)"; }

invoke() { "$PY" "$SCRIPT" "$@"; }

bytes_of() {
  if [ -f "$SHIP_MODELS_PATH" ]; then
    cksum "$SHIP_MODELS_PATH"
  else
    printf 'ABSENT\n'
  fi
}

# --------------------------------------------------------------- AE1: no file
rm -f "$SHIP_MODELS_PATH"
expect SHOWN 0 -- invoke show
[ "$(jget "['exists']")" = "False" ] || fail "show exists should be False"
[ "$(jget "['harnesses']['claude']['orchestrator']['models']")" = "['opus']" ] || fail "claude orchestrator default"
[ ! -e "$SHIP_MODELS_PATH" ] || fail "show created the file"

expect RESOLVED 0 -- invoke resolve --role builder
[ "$(jget "['harness']")" = "claude" ] || fail "harness defaults to claude"
expect REFUSED 1 -- invoke resolve --harness claude --role exceptional --step 2
expect REFUSED 1 -- invoke resolve --harness claude --role builder --step fast
expect RESOLVED 0 -- invoke resolve --harness claude --role builder
[ "$(jget "['model']")" = "sonnet" ] || fail "claude resolve returns the alias"

# --------------------------------------------------------------- AE2: unknown role
before="$(bytes_of)"
expect UNKNOWN_ROLE 1 -- invoke set --harness claude --role judge --model opus
[ "$(bytes_of)" = "$before" ] || fail "unknown role mutated file"
grep -q '/ship-models' "$ERR" || fail "UNKNOWN_ROLE stderr missing /ship-models"

# --------------------------------------------------------------- FLOOR vs CATALOG
expect FLOOR 1 -- invoke set --harness claude --role reviewer --model haiku
grep -q '/ship-models' "$ERR" || fail "FLOOR stderr missing /ship-models"
[ "$(jget "['recovery']")" = "/ship-models" ] || fail "FLOOR recovery"
expect FLOOR 1 -- invoke set --harness claude --role reviewer --model mini
expect SET 0 -- invoke set --harness claude --role scout --model haiku
expect SET 0 -- invoke set --harness claude --role builder --model haiku
expect SET 0 -- invoke set --harness claude --role scout --model haiku
expect RESET 0 -- invoke reset --harness claude --role scout
expect RESET 0 -- invoke reset --harness claude --role builder
expect RESET 0 -- invoke reset --harness claude --role scout
expect FLOOR 1 -- invoke set --harness claude --role reviewer --model nano
expect FLOOR 1 -- invoke set --harness claude --role reviewer --model flash

expect CATALOG 1 -- invoke set --harness claude --role builder --model sol
[ "$(jget "['recovery']")" = "/ship-models" ] || fail "CATALOG recovery"

expect UNKNOWN_HARNESS 1 -- invoke set --harness grok --role reviewer --model opus
grep -q '/ship-models' "$ERR" || fail "UNKNOWN_HARNESS stderr missing /ship-models"
expect UNKNOWN_HARNESS 1 -- invoke show --harness grok
[ ! -e "$SHIP_MODELS_PATH" ] || fail "refusals created the file"

# --------------------------------------------------------------- SYNTAX
expect SYNTAX 1 -- invoke set --harness claude --role builder --model "son net"
expect SYNTAX 1 -- invoke set --harness claude --role builder --model sonnet-20250921
expect SYNTAX 1 -- invoke set --harness claude --role builder --model ""

# --------------------------------------------------------------- set then show
expect SET 0 -- invoke set --harness claude --role reviewer --model opus
[ -f "$SHIP_MODELS_PATH" ] || fail "set did not write"
[ "$(jget "['source']")" = "file" ] || fail "SET source"
"$PY" -c "import json,sys; d=json.load(open(sys.argv[1])); assert d['version']==1; assert d['harnesses']=={'claude':{'reviewer':['opus']}}" "$SHIP_MODELS_PATH" \
  || fail "v1 overrides-only list shape"

expect SHOWN 0 -- invoke show
[ "$(jget "['exists']")" = "True" ] || fail "show exists after set"
[ "$(jget "['harnesses']['claude']['reviewer']['source']")" = "file" ] || fail "reviewer file-sourced"
[ "$(jget "['harnesses']['claude']['builder']['source']")" = "default" ] || fail "builder still default"
[ "$(jget "['harnesses']['claude']['orchestrator']['source']")" = "default" ] || fail "other harness default"

expect RESOLVED 0 -- invoke resolve --harness claude --role reviewer
[ "$(jget "['source']")" = "file" ] || fail "resolve file source"
[ "$(jget "['alias']")" = "opus" ] || fail "resolve override alias"
[ "$(jget "['model']")" = "opus" ] || fail "resolve returns the alias"

expect SET 0 -- invoke set --harness claude --role exceptional --model fable --model opus
[ "$(jget "['models']")" = "['fable', 'opus']" ] || fail "set stores the ladder"

expect SET 0 -- invoke set --harness claude --role builder --model haiku --model sonnet
expect RESOLVED 0 -- invoke resolve --harness claude --role builder --step 2
[ "$(jget "['alias']")" = "sonnet" ] || fail "builder step 2 alias"
expect RESET 0 -- invoke reset --harness claude --role builder

# AE2 against an existing file: refusals must leave bytes unchanged
before="$(bytes_of)"
expect UNKNOWN_ROLE 1 -- invoke set --harness claude --role judge --model opus
[ "$(bytes_of)" = "$before" ] || fail "unknown role mutated existing file"
expect UNKNOWN_HARNESS 1 -- invoke set --harness grok --role reviewer --model opus
[ "$(bytes_of)" = "$before" ] || fail "unknown harness mutated existing file"
expect FLOOR 1 -- invoke set --harness claude --role reviewer --model haiku
[ "$(bytes_of)" = "$before" ] || fail "FLOOR mutated existing file"
expect CATALOG 1 -- invoke set --harness claude --role builder --model sol
[ "$(bytes_of)" = "$before" ] || fail "CATALOG mutated existing file"
expect SYNTAX 1 -- invoke set --harness claude --role builder --model "son net"
[ "$(bytes_of)" = "$before" ] || fail "SYNTAX mutated existing file"

# --------------------------------------------------------------- reset scoped then unlink
expect RESET 0 -- invoke reset --harness claude --role exceptional
expect RESET 0 -- invoke reset --harness claude --role reviewer
[ "$(jget "['unlinked']")" = "True" ] || fail "last override should unlink"
[ "$(jget "['scope']")" = "role" ] || fail "role scope"
[ ! -e "$SHIP_MODELS_PATH" ] || fail "empty overrides left a file"

expect SET 0 -- invoke set --harness claude --role reviewer --model opus
expect SET 0 -- invoke set --harness claude --role scout --model opus
expect RESET 0 -- invoke reset --harness claude --role reviewer
[ "$(jget "['unlinked']")" = "False" ] || fail "other override should keep file"
[ -f "$SHIP_MODELS_PATH" ] || fail "file vanished with remaining override"

expect RESET 0 -- invoke reset
[ "$(jget "['scope']")" = "all" ] || fail "whole reset scope"
[ "$(jget "['unlinked']")" = "True" ] || fail "whole reset unlink"
[ ! -e "$SHIP_MODELS_PATH" ] || fail "whole reset left a file"

# reset with no file is still success
expect RESET 0 -- invoke reset
[ "$(jget "['unlinked']")" = "True" ] || fail "absent reset unlinked"

# --------------------------------------------------------------- malformed JSON
printf '{not json' >"$SHIP_MODELS_PATH"
expect UNREADABLE 4 -- invoke resolve --harness claude --role builder
expect UNREADABLE 4 -- invoke show
expect REFUSED 1 -- invoke set --harness claude --role builder --model sonnet
grep -qi 'reset' "$ERR" || fail "set-on-malformed should name reset"
before="$(bytes_of)"
expect REFUSED 1 -- invoke reset --harness claude --role builder
grep -qi 'reset' "$ERR" || fail "scoped reset-on-malformed should name whole reset"
[ "$(bytes_of)" = "$before" ] || fail "scoped reset mutated malformed file"
expect RESET 0 -- invoke reset
[ ! -e "$SHIP_MODELS_PATH" ] || fail "whole reset did not unlink malformed"

# missing version is unreadable
printf '{"harnesses":{"claude":{"reviewer":["opus"]}}}\n' >"$SHIP_MODELS_PATH"
expect UNREADABLE 4 -- invoke resolve --harness claude --role reviewer
expect RESET 0 -- invoke reset

# a string cell is the old shape, not a one-element list
printf '{"version":1,"harnesses":{"claude":{"builder":"grok"}}}\n' >"$SHIP_MODELS_PATH"
expect UNREADABLE 4 -- invoke show
expect RESET 0 -- invoke reset

# unknown harness/role/top-level keys are unreadable, not silently dropped
printf '{"version":1,"harnesses":{"grok":{"reviewer":["opus"]}}}\n' >"$SHIP_MODELS_PATH"
expect UNREADABLE 4 -- invoke show
printf '{"version":1,"harnesses":{"claude":{"judge":["opus"]}}}\n' >"$SHIP_MODELS_PATH"
expect UNREADABLE 4 -- invoke show
printf '{"version":1,"harnesses":{"claude":{"reviewer":["opus"]}},"extra":true}\n' >"$SHIP_MODELS_PATH"
expect UNREADABLE 4 -- invoke show
expect RESET 0 -- invoke reset

# --------------------------------------------------------------- failed set leaves no tempfile as config
rm -f "$SHIP_MODELS_PATH" "$SHIP_MODELS_PATH.tmp" "${SHIP_MODELS_PATH}.tmp"
expect FLOOR 1 -- invoke set --harness claude --role reviewer --model flash
[ ! -e "$SHIP_MODELS_PATH" ] || fail "failed set created config path"
[ ! -e "$SHIP_MODELS_PATH.tmp" ] || fail "failed set left .tmp beside config"
[ ! -e "${SHIP_MODELS_PATH}.tmp" ] || fail "failed set left name.tmp"

# --------------------------------------------------------------- parent dirs only on write
NEST="$WORK/a/b/c/ship-models.json"
SHIP_MODELS_PATH="$NEST" expect SHOWN 0 -- invoke show
[ ! -e "$WORK/a" ] || fail "show created parent dirs"
SHIP_MODELS_PATH="$NEST" expect SET 0 -- invoke set --harness claude --role builder --model sonnet
[ -f "$NEST" ] || fail "set did not create nested path"

# --------------------------------------------------------------- grep gates (U3–U5)
SKILLS_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SLUG_RE='gpt-5\.6-|gpt-6-|GLM-|fable|opus|sonnet|astra|luna|terra'
for f in \
  "$SKILLS_ROOT/ship-loop/SKILL.md" \
  "$SKILLS_ROOT/ship-unit/SKILL.md"
do
  [ -f "$f" ] || fail "missing $f"
  if grep -E "$SLUG_RE" "$f" >/dev/null; then
    fail "model slug in $f"
  fi
done
if grep -n 'AGENTS.md' "$SKILLS_ROOT/ship-loop/SKILL.md" \
     "$SKILLS_ROOT/ship-unit/SKILL.md" >/dev/null; then
  fail "consumer still cites AGENTS.md"
fi
spawn_pin_ok() {
  grep -q 'set the spawn model argument to that return' "$1"

}
for f in ship-loop ship-unit; do
  path="$SKILLS_ROOT/$f/SKILL.md"
  grep -q 'ship-models.py' "$path" || fail "$f missing ship-models.py"
  grep -q 'resolve' "$path" || fail "$f missing resolve"
  spawn_pin_ok "$path" || fail "$f missing spawn-pin phrase"
done
grep -q 'Do not delegate correctness- or security-critical code' \
  "$SKILLS_ROOT/ship-unit/SKILL.md" || fail "ship-unit missing critical-code rule"
grep -q 'fall back \*\*up\*\*' "$SKILLS_ROOT/ship-unit/SKILL.md" \
  || fail "ship-unit missing missing-tier fail-closed"
grep -q 'Independent review in Claude Code' "$SKILLS_ROOT/ship-unit/SKILL.md" \
  || fail "ship-unit missing independent (alternate-reviewer) review"
grep -q 'ship-unit' "$SKILLS_ROOT/ship-loop/SKILL.md" \
  || fail "ship-loop does not cite ship-unit"
grep -q 'ship-models.py' "$SKILLS_ROOT/ship-models/SKILL.md" \
  || fail "ship-models skill missing script name"
if grep -E "$SLUG_RE" "$SKILLS_ROOT/ship-models/SKILL.md" >/dev/null; then
  fail "compiled slugs in ship-models SKILL.md"
fi

# --------------------------------------------------------------- spawn-wording gate
rm -f "$SHIP_MODELS_PATH"
for f in ship-loop ship-unit; do
  spawn_pin_ok "$SKILLS_ROOT/$f/SKILL.md" || fail "$f spawn wording gate"
  sed -e 's/set the spawn model argument to that return/pick a model/' \
    "$SKILLS_ROOT/$f/SKILL.md" >"$WORK/$f-stripped.md"
  if spawn_pin_ok "$WORK/$f-stripped.md"; then fail "$f gate accepted text without the spawn wording"; fi
done
# Claude Code install: spawning is the Agent tool.
grep -q '`Agent` tool' "$SKILLS_ROOT/ship-unit/SKILL.md" || fail "ship-unit SKILL.md should name the Agent tool"
if grep -q 'sessions.models' "$SKILLS_ROOT/ship-unit/SKILL.md"; then fail "ship-unit SKILL.md still names sessions.models"; fi
for f in ship-models ship-unit ship-loop; do
  if grep -q 'list_agent_models' "$SKILLS_ROOT/$f/SKILL.md"; then fail "$f SKILL.md still names list_agent_models"; fi
done

# (install non-touch section removed: skills are installed by copy into ~/.claude/skills, no install.sh)
OPERATOR_MID="$(operator_state)"
[ "$OPERATOR_MID" = "$OPERATOR_BEFORE" ] || fail "operator file mutated"

# Unset env must not write the operator file (show is read-only).
# Isolate HOME so this case cannot fail red from the operator's real file.
FAKE_HOME="$WORK/fake-home"
mkdir -p "$FAKE_HOME"
set +e
unset SHIP_MODELS_PATH
LAST_OUT="$(HOME="$FAKE_HOME" invoke show 2>"$ERR")"
rc=$?
set -e
[ "$rc" = 0 ] || fail "unset-path show exit $rc; stderr=$(cat "$ERR")"
word="$(printf '%s\n' "$LAST_OUT" | sed -n '1p')"
[ "$word" = SHOWN ] || fail "unset-path show word $word"
[ ! -e "$FAKE_HOME/.claude/ship-models.json" ] || fail "unset-path show wrote under HOME"
[ "$(operator_state)" = "$OPERATOR_BEFORE" ] || fail "operator file mutated"

printf 'ship-models-selftest: PASS\n'
