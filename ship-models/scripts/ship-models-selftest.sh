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

ROSTER="$WORK/roster.txt"
cat >"$ROSTER" <<'EOF'
wonderful-ai/claude-opus-4-8
wonderful-ai/claude-opus-5
wonderful-ai/claude-opus-5-5
wonderful-ai/claude-sonnet-5
wonderful-ai/claude-fable-5-1
wonderful-ai/grok-4.6
wonderful-ai/grok-4.7
wonderful-ai/zai-org/GLM-5.2
wonderful-ai/zai-org/GLM-5.3
wonderful-ai/zai-org/GLM-5.3-Flash
wonderful-ai/gpt-5.6-sol
wonderful-ai/gpt-6-sol
wonderful-ai/gpt-5.6-luna
wonderful-ai/gpt-6-luna
wonderful-ai/gpt-5.6-terra
wonderful-ai/gpt-6-astra
EOF
pi_resolve() { invoke resolve --roster-file "$ROSTER" "$@"; }

# ---------------------------------------------- T3: a provider other than the author's
expect RESOLVED 0 -- invoke resolve --harness claude --role exceptional --t3
[ "$(jget "['provider_rule']")" = "other-than-author" ] || fail "t3 exceptional: provider rule"
expect RESOLVED 0 -- invoke resolve --harness claude --role alternate-reviewer --t3
[ "$(jget "['provider_rule']")" = "other-than-author" ] || fail "t3 alternate-reviewer: provider rule"
expect RESOLVED 0 -- invoke resolve --harness claude --role builder --t3
[ "$(jget ".get('provider_rule')")" = "None" ] || fail "t3 builder: no provider rule"
expect RESOLVED 0 -- invoke resolve --harness claude --role exceptional
[ "$(jget ".get('provider_rule')")" = "None" ] || fail "no --t3: no provider rule, one-provider harnesses keep their default"

# --------------------------------------------------------------- AE1: no file
rm -f "$SHIP_MODELS_PATH"
expect SHOWN 0 -- invoke show
[ "$(jget "['exists']")" = "False" ] || fail "show exists should be False"
[ "$(jget "['harnesses']['pi']['builder']['source']")" = "default" ] || fail "pi builder source"
[ "$(jget "['harnesses']['pi']['builder']['models']")" = "['grok']" ] || fail "pi builder default"
[ "$(jget "['harnesses']['claude']['orchestrator']['models']")" = "['opus']" ] || fail "claude orchestrator default"
[ "$(jget "['harnesses']['openai']['scout']['models']")" = "['luna']" ] || fail "openai scout default"
[ "$(jget "['harnesses']['pi']['exceptional']['models']")" = "['astra', 'fable']" ] || fail "pi exceptional ladder"
[ ! -e "$SHIP_MODELS_PATH" ] || fail "show created the file"

expect ROSTER 1 -- invoke resolve --harness pi --role builder
expect RESOLVED 0 -- pi_resolve --harness pi --role builder
[ "$(jget "['alias']")" = "grok" ] || fail "builder alias"
[ "$(jget "['model']")" = "wonderful-ai/grok-4.7" ] || fail "latest grok, not 4.6"
[ "$(jget "['step']")" = "1" ] || fail "default step"
[ "$(jget "['source']")" = "default" ] || fail "resolve source default"
[ ! -e "$SHIP_MODELS_PATH" ] || fail "resolve created the file"

expect RESOLVED 0 -- pi_resolve --harness pi --role orchestrator
[ "$(jget "['model']")" = "wonderful-ai/claude-opus-5-5" ] || fail "latest opus"
expect RESOLVED 0 -- pi_resolve --harness pi --role alternate-reviewer
[ "$(jget "['model']")" = "wonderful-ai/gpt-6-sol" ] || fail "latest sol, not 5.6"
expect RESOLVED 0 -- pi_resolve --harness pi --role scout
[ "$(jget "['model']")" = "wonderful-ai/gpt-6-luna" ] || fail "latest luna"
expect RESOLVED 0 -- pi_resolve --harness pi --role exceptional --step 1
[ "$(jget "['alias']")" = "astra" ] || fail "exceptional step 1 alias"
[ "$(jget "['model']")" = "wonderful-ai/gpt-6-astra" ] || fail "exceptional step 1 slug"
expect RESOLVED 0 -- pi_resolve --harness pi --role exceptional --step 2
[ "$(jget "['alias']")" = "fable" ] || fail "exceptional step 2 alias"
[ "$(jget "['model']")" = "wonderful-ai/claude-fable-5-1" ] || fail "exceptional step 2 slug"
expect REFUSED 1 -- pi_resolve --harness pi --role exceptional --step 3
expect REFUSED 1 -- pi_resolve --harness pi --role builder --step fast
expect RESOLVED 0 -- invoke resolve --harness claude --role builder
[ "$(jget "['model']")" = "sonnet" ] || fail "claude resolve returns the alias"

# --------------------------------------------------------------- AE2: unknown role
before="$(bytes_of)"
expect UNKNOWN_ROLE 1 -- invoke set --harness pi --role judge --model sol
[ "$(bytes_of)" = "$before" ] || fail "unknown role mutated file"
grep -q '/ship-models' "$ERR" || fail "UNKNOWN_ROLE stderr missing /ship-models"

# --------------------------------------------------------------- FLOOR vs CATALOG
expect FLOOR 1 -- invoke set --harness claude --role reviewer --model haiku
grep -q '/ship-models' "$ERR" || fail "FLOOR stderr missing /ship-models"
[ "$(jget "['recovery']")" = "/ship-models" ] || fail "FLOOR recovery"
expect FLOOR 1 -- invoke set --harness claude --role reviewer --model mini
expect SET 0 -- invoke set --harness claude --role scout --model haiku
expect SET 0 -- invoke set --harness claude --role builder --model haiku
expect SET 0 -- invoke set --harness pi --role scout --model haiku
expect RESET 0 -- invoke reset --harness claude --role scout
expect RESET 0 -- invoke reset --harness claude --role builder
expect RESET 0 -- invoke reset --harness pi --role scout
expect FLOOR 1 -- invoke set --harness openai --role reviewer --model nano
expect FLOOR 1 -- invoke set --harness pi --role reviewer --model flash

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
expect SET 0 -- invoke set --harness pi --role reviewer --model sol
[ -f "$SHIP_MODELS_PATH" ] || fail "set did not write"
[ "$(jget "['source']")" = "file" ] || fail "SET source"
"$PY" -c "import json,sys; d=json.load(open(sys.argv[1])); assert d['version']==1; assert d['harnesses']=={'pi':{'reviewer':['sol']}}" "$SHIP_MODELS_PATH" \
  || fail "v1 overrides-only list shape"

expect SHOWN 0 -- invoke show
[ "$(jget "['exists']")" = "True" ] || fail "show exists after set"
[ "$(jget "['harnesses']['pi']['reviewer']['source']")" = "file" ] || fail "reviewer file-sourced"
[ "$(jget "['harnesses']['pi']['builder']['source']")" = "default" ] || fail "builder still default"
[ "$(jget "['harnesses']['claude']['orchestrator']['source']")" = "default" ] || fail "other harness default"

expect RESOLVED 0 -- pi_resolve --harness pi --role reviewer
[ "$(jget "['source']")" = "file" ] || fail "resolve file source"
[ "$(jget "['alias']")" = "sol" ] || fail "resolve override alias"
[ "$(jget "['model']")" = "wonderful-ai/gpt-6-sol" ] || fail "resolve expands file alias"

expect SET 0 -- invoke set --harness pi --role exceptional --model astra --model fable
[ "$(jget "['models']")" = "['astra', 'fable']" ] || fail "set stores the ladder"

expect SET 0 -- invoke set --harness pi --role builder --model luna --model glm --model sonnet
expect RESOLVED 0 -- pi_resolve --harness pi --role builder --step 2
[ "$(jget "['alias']")" = "glm" ] || fail "builder step 2 alias"
[ "$(jget "['model']")" = "wonderful-ai/zai-org/GLM-5.3" ] || fail "latest glm, not 5.2 or Flash"
FLASH_ROSTER="$WORK/roster-flash.txt"
printf 'wonderful-ai/zai-org/GLM-5.3-Flash\n' >"$FLASH_ROSTER"
expect ROSTER 1 -- invoke resolve --harness pi --role builder --step 2 --roster-file "$FLASH_ROSTER"
expect RESET 0 -- invoke reset --harness pi --role builder

# AE2 against an existing file: refusals must leave bytes unchanged
before="$(bytes_of)"
expect UNKNOWN_ROLE 1 -- invoke set --harness pi --role judge --model sol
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
expect RESET 0 -- invoke reset --harness pi --role exceptional
expect RESET 0 -- invoke reset --harness pi --role reviewer
[ "$(jget "['unlinked']")" = "True" ] || fail "last override should unlink"
[ "$(jget "['scope']")" = "role" ] || fail "role scope"
[ ! -e "$SHIP_MODELS_PATH" ] || fail "empty overrides left a file"

expect SET 0 -- invoke set --harness pi --role reviewer --model sol
expect SET 0 -- invoke set --harness claude --role scout --model opus
expect RESET 0 -- invoke reset --harness pi --role reviewer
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
expect UNREADABLE 4 -- invoke resolve --harness pi --role builder
expect UNREADABLE 4 -- invoke show
expect REFUSED 1 -- invoke set --harness pi --role builder --model grok
grep -qi 'reset' "$ERR" || fail "set-on-malformed should name reset"
before="$(bytes_of)"
expect REFUSED 1 -- invoke reset --harness pi --role builder
grep -qi 'reset' "$ERR" || fail "scoped reset-on-malformed should name whole reset"
[ "$(bytes_of)" = "$before" ] || fail "scoped reset mutated malformed file"
expect RESET 0 -- invoke reset
[ ! -e "$SHIP_MODELS_PATH" ] || fail "whole reset did not unlink malformed"

# missing version is unreadable
printf '{"harnesses":{"pi":{"reviewer":["sol"]}}}\n' >"$SHIP_MODELS_PATH"
expect UNREADABLE 4 -- invoke resolve --harness pi --role reviewer
expect RESET 0 -- invoke reset

# a string cell is the old shape, not a one-element list
printf '{"version":1,"harnesses":{"pi":{"builder":"grok"}}}\n' >"$SHIP_MODELS_PATH"
expect UNREADABLE 4 -- invoke show
expect RESET 0 -- invoke reset

# unknown harness/role/top-level keys are unreadable, not silently dropped
printf '{"version":1,"harnesses":{"grok":{"reviewer":["opus"]}}}\n' >"$SHIP_MODELS_PATH"
expect UNREADABLE 4 -- invoke show
printf '{"version":1,"harnesses":{"pi":{"judge":["sol"]}}}\n' >"$SHIP_MODELS_PATH"
expect UNREADABLE 4 -- invoke show
printf '{"version":1,"harnesses":{"pi":{"reviewer":["sol"]}},"extra":true}\n' >"$SHIP_MODELS_PATH"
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
SHIP_MODELS_PATH="$NEST" expect SET 0 -- invoke set --harness openai --role builder --model terra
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
  grep -q 'returned alias as the `Agent`' "$1" \
    || grep -q 'set the `model` argument of `sessions.create` to that return' "$1"
}
for f in ship-loop ship-unit; do
  path="$SKILLS_ROOT/$f/SKILL.md"
  grep -q 'ship-models.py' "$path" || fail "$f missing ship-models.py"
  grep -q 'resolve' "$path" || fail "$f missing resolve"
  spawn_pin_ok "$path" || fail "$f missing spawn-pin phrase"
done
grep -q '^\*\*Critical code\*\*' \
  "$SKILLS_ROOT/ship-unit/SKILL.md" || fail "ship-unit missing critical-code rule"
grep -q 'A missing or exhausted role fails closed' "$SKILLS_ROOT/ship-unit/SKILL.md" \
  || fail "ship-unit missing missing-tier fail-closed"
grep -q '`alternate-reviewer`, \*\*adversarial\*\*' "$SKILLS_ROOT/ship-unit/SKILL.md" \
  || fail "ship-unit missing independent (alternate-reviewer) review"
grep -q 'ship-unit' "$SKILLS_ROOT/ship-loop/SKILL.md" \
  || fail "ship-loop does not cite ship-unit"
grep -q 'ship-models.py' "$SKILLS_ROOT/ship-models/SKILL.md" \
  || fail "ship-models skill missing script name"
if grep -E "$SLUG_RE" "$SKILLS_ROOT/ship-models/SKILL.md" >/dev/null; then
  fail "compiled slugs in ship-models SKILL.md"
fi

# --------------------------------------------------------------- U6: sessions.models roster, family, spawn-wording gate
SESSIONS="$WORK/sessions-models.json"
cat >"$SESSIONS" <<'JSONEOF'
{"instanceId":"wonderful-pi","driver":"pi","models":[
{"slug":"wonderful-ai/auto","name":"Router","supportedThinking":[]},
{"slug":"wonderful-ai/auto","name":"Router - automatic","supportedThinking":[]},
{"slug":"wonderful-ai/claude-fable-5","name":"Claude Fable 5","supportedThinking":[],"disabledReason":"Disabled by your administrator"},
{"slug":"wonderful-ai/claude-fable-5-1","name":"Claude Fable 5.1","supportedThinking":[]},
{"slug":"wonderful-ai/claude-opus-5-5","name":"Claude Opus 5.5","supportedThinking":[]},
{"slug":"wonderful-ai/claude-sonnet-5-5","name":"Claude Sonnet 5.5","supportedThinking":[]},
{"slug":"wonderful-ai/gpt-6-sol","name":"GPT 6 Sol","supportedThinking":[]},
{"slug":"wonderful-ai/gpt-6.1-sol","name":"GPT 6.1 Sol","supportedThinking":[]},
{"slug":"wonderful-ai/gpt-6-astra","name":"GPT 6 Astra","supportedThinking":[]},
{"slug":"wonderful-ai/grok-4.6","name":"Grok 4.6","supportedThinking":[]},
{"slug":"wonderful-ai/grok-4.7","name":"Grok 4.7","supportedThinking":[]},
{"slug":"wonderful-ai/grok-4.7-fast","name":"Grok 4.7 Fast","supportedThinking":[],"disabledReason":"Disabled by your administrator"},
{"slug":"wonderful-ai/zai-org/GLM-5.3","name":"GLM 5.3","supportedThinking":[]},
{"slug":"wonderful-ai/zai-org/GLM-5.3-Flash","name":"GLM 5.3 Flash","supportedThinking":[]}
]}
JSONEOF
rm -f "$SHIP_MODELS_PATH"
sessions_resolve() { invoke resolve --roster-file "$SESSIONS" "$@"; }
expect RESOLVED 0 -- sessions_resolve --harness pi --role builder
[ "$(jget "['model']")" = "wonderful-ai/grok-4.7" ] || fail "builder grok should be the newest enabled grok slug, got $(jget "['model']")"
[ "$(jget "['family']")" = "xai" ] || fail "builder family"
expect RESOLVED 0 -- sessions_resolve --harness pi --role reviewer
[ "$(jget "['model']")" = "wonderful-ai/claude-opus-5-5" ] || fail "reviewer slug: $(jget "['model']")"
expect RESOLVED 0 -- sessions_resolve --harness pi --role alternate-reviewer
[ "$(jget "['model']")" = "wonderful-ai/gpt-6.1-sol" ] || fail "alternate-reviewer slug: $(jget "['model']")"
expect RESOLVED 0 -- sessions_resolve --harness pi --role exceptional --step 2
[ "$(jget "['model']")" = "wonderful-ai/claude-fable-5-1" ] || fail "fable should resolve to the enabled slug: $(jget "['model']")"
BARE="$WORK/bare.txt"
printf 'grok-4.6\ngrok-4.7\nclaude-opus-5-5\ngpt-6.1-sol\n' >"$BARE"
expect RESOLVED 0 -- invoke resolve --harness pi --role builder --roster-file "$BARE"
[ "$(jget "['model']")" = "grok-4.7" ] || fail "bare grok ids should resolve, got $(jget "['model']")"
NOGROK="$WORK/nogrok.json"
printf '{"models":[{"slug":"wonderful-ai/claude-sonnet-5-5"},{"slug":"wonderful-ai/gpt-6.1-sol"}]}\n' >"$NOGROK"
expect ROSTER 1 -- invoke resolve --harness pi --role builder --roster-file "$NOGROK"
expect SET 0 -- invoke set --harness pi --role builder --model grok --model sonnet
expect ROSTER 1 -- invoke resolve --harness pi --role builder --step 1 --roster-file "$NOGROK"
expect RESOLVED 0 -- invoke resolve --harness pi --role builder --step 2 --roster-file "$NOGROK"
[ "$(jget "['model']")" = "wonderful-ai/claude-sonnet-5-5" ] || fail "step 2 should fall back to sonnet"
expect REFUSED 1 -- invoke resolve --harness pi --role builder --step 3 --roster-file "$NOGROK"
expect RESET 0 -- invoke reset
printf '{"models":[{"slug":"wonderful-ai/grok-4.7","disabledReason":"off"}]}\n' >"$WORK/alloff.json"
expect ROSTER 1 -- invoke resolve --harness pi --role builder --roster-file "$WORK/alloff.json"
printf '{"models":[]}\n' >"$WORK/emptyjson.json"
expect ROSTER 1 -- invoke resolve --harness pi --role builder --roster-file "$WORK/emptyjson.json"
expect FAMILY 0 -- invoke family --model wonderful-ai/claude-opus-5-5
FAM_A="$(jget "['family']")"
expect FAMILY 0 -- invoke family --model claude-sonnet-5-5
[ "$FAM_A" = "claude" ] && [ "$(jget "['family']")" = "claude" ] || fail "two Claude ids should share a family"
expect FAMILY 0 -- invoke family --model wonderful-ai/gpt-6.1-sol
[ "$(jget "['family']")" = "openai" ] || fail "gpt family"
for pair in "wonderful-ai/zai-org/GLM-5.3:zai" "grok-4.7:xai" "wonderful-ai/deepseek-v4-pro:deepseek" "wonderful-ai/moonshotai/Kimi-K3:moonshot" "mystery-1:unknown"; do
  expect FAMILY 0 -- invoke family --model "${pair%%:*}"
  [ "$(jget "['family']")" = "${pair##*:}" ] || fail "family of ${pair%%:*}: $(jget "['family']")"
done
expect SYNTAX 1 -- invoke family --model "has space"
expect RESOLVED 0 -- invoke resolve --harness claude --role builder
[ "$(jget "['family']")" = "claude" ] || fail "alias family on claude"
for f in ship-loop ship-unit; do
  spawn_pin_ok "$SKILLS_ROOT/$f/SKILL.md" || fail "$f spawn wording gate"
  sed -e 's/returned alias as the `Agent`/a model for the/' -e 's/set the `model` argument of `sessions.create` to that return/pick a model/' \
    "$SKILLS_ROOT/$f/SKILL.md" >"$WORK/$f-stripped.md"
  if spawn_pin_ok "$WORK/$f-stripped.md"; then fail "$f gate accepted text without the spawn wording"; fi
done
printf 'x set the `model` argument of `sessions.create` to that return y\n' >"$WORK/newwording.md"
spawn_pin_ok "$WORK/newwording.md" || fail "the sessions.create wording should pass the gate"
# Claude Code install: spawning is the Agent tool; the Pi roster step (sessions.models) is not documented.
grep -q '`Agent` tool' "$SKILLS_ROOT/ship-unit/SKILL.md" || fail "ship-unit SKILL.md should name the Agent tool"
if grep -q 'sessions.models' "$SKILLS_ROOT/ship-unit/SKILL.md"; then fail "ship-unit SKILL.md still names sessions.models"; fi
for f in ship-models ship-unit ship-loop; do
  if grep -q 'list_agent_models' "$SKILLS_ROOT/$f/SKILL.md"; then fail "$f SKILL.md still names list_agent_models"; fi
done

# --- t3 harness: <driver>:<alias>[@<effort>], model ids from the live catalog ---
T3CAPS="$WORK/caps.json"
cat >"$T3CAPS" <<'EOF'
{"structuredContent":{"inheritedProviderInstanceId":"claudeAgent","providers":[
 {"providerInstanceId":"claudeAgent","driverKind":"claudeAgent","canRunChildTask":true,"canRunCrossProviderChildTask":true,"models":[]},
 {"providerInstanceId":"codex","driverKind":"codex","canRunChildTask":true,"canRunCrossProviderChildTask":true,
  "models":[{"id":"gpt-6.3-astra","options":[{"id":"reasoningEffort","values":["low","medium","high","xhigh","max"]}]},{"id":"gpt-6.3-luna"}]},
 {"providerInstanceId":"antigravity","driverKind":"antigravity","canRunChildTask":true,"canRunCrossProviderChildTask":true,
  "models":[{"id":"gemini-pro-orchestrator-neon"},{"id":"gemini-5-pro-orchestrator-neon"},
   {"id":"gemini-4-neon","options":[{"id":"thought_level","values":["low","medium","high","xhigh"]}]}]}]}}
EOF
t3_resolve() { invoke resolve --harness t3 --roster "$T3CAPS" "$@"; }
expect SHOWN 0 -- invoke show --harness t3
[ "$(jget "['harnesses']['t3']['alternate-reviewer']['models']")" = "['codex:astra@high']" ] || fail "t3 default alternate-reviewer"
# set: accept / refuse
expect SET 0 -- invoke set --harness t3 --role reviewer --model antigravity:neon@high
expect SET 0 -- invoke set --harness t3 --role scout --model claudeAgent:haiku --model codex:luna
expect FLOOR 1 -- invoke set --harness t3 --role reviewer --model claudeAgent:haiku
expect FLOOR 1 -- invoke set --harness t3 --role orchestrator --model codex:luna
expect SYNTAX 1 -- invoke set --harness t3 --role reviewer --model neon
expect SYNTAX 1 -- invoke set --harness t3 --role reviewer --model antigravity:neon@ultra
expect CATALOG 1 -- invoke set --harness t3 --role reviewer --model gemini:neon
expect CATALOG 1 -- invoke set --harness t3 --role reviewer --model antigravity:opus
# resolve against the fixture catalog
expect RESOLVED 0 -- t3_resolve --role reviewer
[ "$(jget "['target']['providerInstanceId']")" = antigravity ] || fail "t3 reviewer provider"
[ "$(jget "['target']['model']")" = gemini-4-neon ] || fail "t3 reviewer must be gemini-4-neon, never the orchestrator-neon model: $(jget "['target']")"
[ "$(jget "['target']['options']")" = "{'thought_level': 'high'}" ] || fail "t3 reviewer options"
[ "$(jget "['family']")" = google ] || fail "t3 neon family"
expect RESOLVED 0 -- t3_resolve --role alternate-reviewer
[ "$(jget "['target']['model']")" = gpt-6.3-astra ] || fail "t3 alternate-reviewer model"
[ "$(jget "['provider_rule']")" = other-than-author ] || fail "t3 alternate-reviewer provider_rule"
expect SET 0 -- invoke set --harness t3 --role builder --model codex:astra
expect RESOLVED 0 -- t3_resolve --role builder
[ "$(jget "['target']['options']")" = "{}" ] || fail "t3 effort-less entry carries no options"
# refusals
expect SET 0 -- invoke set --harness t3 --role scout --model codex:luna@high
expect NO_MATCH 1 -- t3_resolve --role scout   # luna lists no options: a requested effort is refused, never dropped
expect ROSTER 1 -- invoke resolve --harness t3 --role reviewer
expect ROSTER 1 -- invoke resolve --harness t3 --role reviewer --roster "$WORK/does-not-exist.json"
expect NO_MATCH 1 -- t3_resolve --role orchestrator   # claudeAgent lists no models: ask for a search call
[ "$(jget "['search']")" = opus ] || fail "NO_MATCH should name search=opus"
expect SET 0 -- invoke set --harness t3 --role reviewer --model antigravity:neon@max
expect NO_MATCH 1 -- t3_resolve --role reviewer   # neon lists thought_level low..xhigh only
expect RESET 0 -- invoke reset
# A stale first account must not hide a newer eligible release. Keep ties stable.
cat >"$WORK/versions.json" <<'EOF'
{"inheritedProviderInstanceId":"lead","providers":[
 {"providerInstanceId":"first","driverKind":"claudeAgent","canRunChildTask":true,"canRunCrossProviderChildTask":true,"models":[{"id":"claude-opus-5-9"},{"id":"claude-sonnet-5-10"}]},
 {"providerInstanceId":"second","driverKind":"claudeAgent","canRunChildTask":true,"canRunCrossProviderChildTask":true,"models":[{"id":"claude-opus-5-10"},{"id":"claude-sonnet-5-10"},{"id":"claude-opus-6","disabledReason":"unavailable"}]},
 {"providerInstanceId":"excluded","driverKind":"claudeAgent","canRunChildTask":true,"canRunCrossProviderChildTask":false,"models":[{"id":"claude-opus-7"}]}]}
EOF
expect RESOLVED 0 -- invoke resolve --harness t3 --role orchestrator --roster "$WORK/versions.json"
[ "$(jget "['target']['model']")" = claude-opus-5-10 ] || fail "newest eligible version across accounts"
[ "$(jget "['target']['providerInstanceId']")" = second ] || fail "wrong account for newest version"
expect RESOLVED 0 -- invoke resolve --harness t3 --role builder --roster "$WORK/versions.json"
[ "$(jget "['target']['providerInstanceId']")" = first ] || fail "preserve eligible account order on ties"
# The owner's account order decides between equal versions, and only between those.
expect ACCOUNTS 0 -- invoke accounts
[ "$(jget "['accounts']")" = "[]" ] || fail "no account order by default"
expect ACCOUNTS 0 -- invoke accounts second first elsewhere
[ ! -e "$SHIP_MODELS_PATH" ] || fail "the account order must not be in the mapping: older versions refuse a key they do not know"
versions_resolve() { invoke resolve --harness t3 --roster "$WORK/versions.json" "$@"; }
expect RESOLVED 0 -- versions_resolve --role builder
[ "$(jget "['target']['providerInstanceId']")" = second ] || fail "the owner's order should decide a tie"
[ "$(jget "['accounts_not_in_catalog']")" = "['elsewhere']" ] || fail "an account the catalog lacks should be named"
expect RESOLVED 0 -- versions_resolve --role builder --without second
[ "$(jget "['target']['providerInstanceId']")" = first ] || fail "--without should leave an account out"
expect NO_MATCH 1 -- versions_resolve --role builder --without second --without first
expect ACCOUNTS 0 -- invoke accounts excluded first
expect RESOLVED 0 -- versions_resolve --role orchestrator
[ "$(jget "['target']['providerInstanceId']")" = second ] || fail "a newer version beats the account order"
expect RESOLVED 0 -- versions_resolve --role builder
[ "$(jget "['target']['providerInstanceId']")" = first ] || fail "the order must not admit an account that cannot run the task"
# An account without the wanted effort does not hide one that has it. A newer version without it is refused, not replaced by an older one.
cat >"$WORK/efforts.json" <<'EOF'
{"inheritedProviderInstanceId":"first","providers":[
 {"providerInstanceId":"first","driverKind":"codex","canRunChildTask":true,"canRunCrossProviderChildTask":true,"models":[{"id":"gpt-8-astra","options":[{"id":"reasoningEffort","values":["low"]}]},{"id":"gpt-9-sol"}]},
 {"providerInstanceId":"second","driverKind":"codex","canRunChildTask":true,"canRunCrossProviderChildTask":true,"models":[{"id":"gpt-8-astra","options":[{"id":"reasoningEffort","values":["low","high"]}]},{"id":"gpt-8-sol","options":[{"id":"reasoningEffort","values":["high"]}]}]}]}
EOF
expect ACCOUNTS 0 -- invoke accounts first second
expect SET 0 -- invoke set --harness t3 --role builder --model codex:astra@high --model codex:astra@low --model codex:sol@high
efforts_resolve() { invoke resolve --harness t3 --role builder --roster "$WORK/efforts.json" "$@"; }
expect RESOLVED 0 -- efforts_resolve
[ "$(jget "['target']")" = "{'model': 'gpt-8-astra', 'options': {'reasoningEffort': 'high'}, 'providerInstanceId': 'second'}" ] || fail "the account with the effort should win: $LAST_OUT"
expect RESOLVED 0 -- efforts_resolve --step 2
[ "$(jget "['target']['providerInstanceId']")" = first ] || fail "the order decides when both accounts have the effort"
expect NO_MATCH 1 -- efforts_resolve --step 3
[ "$(jget "['search']")" = sol ] && [ "$(jget "['model']")" = gpt-9-sol ] || fail "a refused effort should name the search and the model"
expect ACCOUNTS 0 -- invoke accounts excluded first
expect RESET 0 -- invoke reset
expect RESOLVED 0 -- invoke resolve --harness t3 --role exceptional --roster "$WORK/efforts.json"
expect REFUSED 1 -- invoke resolve --harness t3 --role exceptional --step 2 --roster "$WORK/efforts.json"   # a second choice is the owner's to set
expect SHOWN 0 -- invoke show
[ "$(jget "['accounts']")" = "['excluded', 'first']" ] || fail "reset of the mapping should keep the account order"
expect SYNTAX 1 -- invoke accounts first first
expect SYNTAX 1 -- invoke accounts --clear first
printf '{not json' >"$WORK/ship-models-accounts.json"
expect ACCOUNTS 1 -- versions_resolve --role builder
expect ACCOUNTS 0 -- invoke accounts first
expect ACCOUNTS 0 -- invoke accounts --clear
[ ! -e "$WORK/ship-models-accounts.json" ] || fail "--clear should remove the order"
# red: break the neon matcher in a copy; the same assertion must now fail
BROKEN="$WORK/ship-models-broken.py"
sed 's/ and "orchestrator" not in leaf//' "$SCRIPT" >"$BROKEN"
cmp -s "$SCRIPT" "$BROKEN" && fail "t3 red copy was not changed"
expect SET 0 -- invoke set --harness t3 --role reviewer --model antigravity:neon@high
broken_model="$("$PY" "$BROKEN" resolve --harness t3 --role reviewer --roster "$T3CAPS" | sed -n '2p')"
case "$broken_model" in *gemini-5-pro-orchestrator-neon*) ;; *) fail "t3 red copy should pick the orchestrator-neon model: $broken_model";; esac
expect RESET 0 -- invoke reset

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
