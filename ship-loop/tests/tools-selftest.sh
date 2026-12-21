#!/usr/bin/env bash
# Self-test of the generic helpers in ship-loop/tools/bin: cpu, waitfor, show,
# replace, mine, breakred, ship-commit, standalone-check, review-round, quality-legs, brief-fill.
# Self-contained: temp dirs and synthetic fixtures only.
# Usage: tools-selftest.sh [cpu|waitfor|show|replace|mine|breakred|shipcommit|standalone|reviewround|qlegs|minecost|brieffill ...]   (default: all)
# TOOLS_BIN points the test at another copy of the commands (used to check
# that every case can fail: break a copy, run the test against it).
set -u
# The CI and design gates are covered by tests/test_plan_guard_gates.py; the runs locked here do without them.
export PLAN_GUARD_GATES=none
here=$(cd "$(dirname "$0")" && pwd)
BIN="${TOOLS_BIN:-$here/../tools/bin}"
BIN=$(cd "$BIN" && pwd)
tmp=$(mktemp -d); trap 'jobs -p | xargs -r kill 2>/dev/null; [ -n "${KEEP_TMP:-}" ] && echo "kept: $tmp" || rm -rf "$tmp"' EXIT
unset CPU_BUDGET CPU_MARGIN CPU_WAIT_MAX HOST_HEALTH_CMD HOST_HEALTH_POLL SHIP_CPU_HELD SHOW_DENY SHOW_MAX WAITFOR_MAX BREAKRED_LOCK_WAIT BREAKRED_LINK BREAKRED_TMP SHOW_LOCK_WAIT
export PATH="$BIN:$PATH"
cd "$tmp" || exit 1   # not a git repository: no .plan-guard.conf is read
pass=0; fail=0
ok() { # name, then a command that must succeed
  local name="$1"; shift
  if "$@" >/dev/null 2>&1; then pass=$((pass + 1)); echo "ok   $name"; else fail=$((fail + 1)); echo "FAIL $name"; fi
}
eq() { [ "$1" = "$2" ]; }
has() { grep -qF -- "$2" <<<"$1"; }
lacks() { ! grep -qF -- "$2" <<<"$1"; }
want="${*:-cpu waitfor show replace mine breakred shipcommit standalone reviewround qlegs minecost brieffill}"
sel() { case " $want " in *" $1 "*) return 0 ;; *) return 1 ;; esac; }

# ---------------------------------------------------------------- conf
if sel cpu; then
  mkdir -p repo && (cd repo && git init -q . && printf '# c\nCPU_BUDGET = "2"\nSHOW_DENY=*.zzz\n' > .plan-guard.conf)
  v=$(cd repo && "$BIN/cpu" cores); ok "conf: CPU_BUDGET from .plan-guard.conf caps cores" eq "$v" 2
  v=$(cd repo && CPU_BUDGET=1 "$BIN/cpu" cores); ok "conf: environment overrides the file" eq "$v" 1
  mkdir -p sd && (cd sd && git init -q . && printf 'SCRATCH_DIR=%s/sd-scratch\n' "$tmp" > .plan-guard.conf)
  v=$(cd sd && TMPDIR=/nonexistent bash -c ". '$BIN/_conf.sh'; mktemp")
  ok "conf: SCRATCH_DIR becomes TMPDIR for what the tools start" eq "${v%/*}" "$tmp/sd-scratch"
fi

# ---------------------------------------------------------------- cpu
if sel cpu; then
  export CPU_POOL_DIR="$tmp/pool" CPU_BUDGET=3
  v=$(cpu cores); ok "cpu cores is capped by CPU_BUDGET" eq "$v" 3
  echo "200000 100000" > cg.max
  v=$(CPU_CGROUP_FILE="$tmp/cg.max" CPU_BUDGET= cpu cores); ok "cpu cores is capped by the cgroup quota" test "$v" -le 2
  echo "150000 100000" > cg.max
  v=$(CPU_CGROUP_FILE="$tmp/cg.max" CPU_BUDGET= cpu cores); ok "cpu cores rounds a fractional quota down, as quality-run does" eq "$v" 1
  v=$(CPU_POOL_DIR="$tmp/pool1" CPU_BUDGET= CPU_MARGIN=100 cpu run --width 1 -- sh -c 'echo $SHIP_CPU_WIDTH'); ok "pool size is at least 1" eq "$v" 1

  cat > job.sh <<'J'
#!/bin/bash
# job.sh WIDTH DIR: adds its width to a shared counter, records the maximum
w=$1; d=$2
( flock 9; cur=$(cat "$d/cur" 2>/dev/null || echo 0); cur=$((cur + w)); echo "$cur" > "$d/cur"
  m=$(cat "$d/max" 2>/dev/null || echo 0); [ "$cur" -gt "$m" ] && echo "$cur" > "$d/max" ) 9> "$d/lock"
sleep 1
( flock 9; cur=$(cat "$d/cur"); echo $((cur - w)) > "$d/cur" ) 9> "$d/lock"
J
  chmod +x job.sh; mkdir cnt
  for w in 2 2 1 3; do cpu run --width $w -- ./job.sh $w "$tmp/cnt" 2>/dev/null & done
  wait
  mx=$(cat cnt/max); ok "cpu: concurrent jobs never hold more than the pool (max $mx of 3)" eq "$mx" 3

  ( cpu run --width 2 --label holder-x -- sleep 3 ) &
  for _ in $(seq 1 30); do cpu status | grep -q holder-x && break; sleep 0.2; done
  st=$(cpu status)
  ok "cpu status shows label and width" has "$st" "holder-x"$'\t'"width=2"
  wait
  st=$(cpu status); ok "cpu status is empty after the job" has "$st" "held 0 tokens"

  ok "cpu: a nested run does not deadlock" timeout 10 cpu run --width 3 -- cpu run --width 3 -- true
  v=$(cpu run --width 2 -- sh -c 'echo $SHIP_CPU_WIDTH $SHIP_INNER_WORKERS')
  ok "cpu: SHIP_CPU_WIDTH and SHIP_INNER_WORKERS reach CMD" eq "$v" "2 1"
  v=$(timeout 10 cpu run --width 9 -- sh -c 'echo $SHIP_CPU_WIDTH' 2>err.txt)
  ok "cpu: a width over the pool is clamped" eq "$v" 3
  ok "cpu: the clamp is announced on stderr" grep -q 'bigger than the pool' err.txt
  base=$(nice); want_nice=$((base + 17 > 19 ? 19 : base + 17))
  v=$(CPU_NICE=17 cpu run --width 1 -- nice); ok "cpu: CMD runs under nice" eq "$v" "$want_nice"
  cpu run --width 1 -- sh -c 'exit 7'; ok "cpu: CMD's exit code is passed on" eq "$?" 7

  ( cpu run --width 3 --label hog -- sleep 4 ) &
  for _ in $(seq 1 30); do cpu status | grep -q hog && break; sleep 0.2; done
  CPU_WAIT_MAX=1 cpu run --width 1 -- true 2>err.txt; rc=$?
  ok "cpu: CPU_WAIT_MAX gives exit 75" eq "$rc" 75
  ok "cpu: one waiting line, not one per retry" eq "$(grep -c '^cpu: waiting for' err.txt)" 1
  wait

  # A wide job waiting is not overtaken by a narrow job that arrives later (backfill off).
  rm -f order.txt
  ( cpu run --width 2 --label narrow-first -- sleep 3 ) &
  for _ in $(seq 1 30); do cpu status | grep -q narrow-first && break; sleep 0.2; done
  ( CPU_BACKFILL_MAX=0 cpu run --width 3 -- sh -c "echo wide >> $tmp/order.txt" 2>/dev/null ) &
  sleep 0.7
  ( CPU_BACKFILL_MAX=0 cpu run --width 1 -- sh -c "echo late-narrow >> $tmp/order.txt" 2>/dev/null ) &
  wait
  ok "cpu: a waiting wide job is not overtaken by a later narrow one" eq "$(head -1 order.txt)" wide

  cpu run --width 3 -- sleep 30 & pid=$!
  for _ in $(seq 1 30); do cpu status | grep -q 'held 3' && break; sleep 0.2; done
  kill -TERM "$pid"; wait "$pid" 2>/dev/null
  ok "cpu: tokens are released when a job is killed by a signal" timeout 5 cpu run --width 3 -- true

  rm -f ok.flag ran.flag
  export HOST_HEALTH_CMD="test -f $tmp/ok.flag || { echo latency-high; exit 1; }" HOST_HEALTH_POLL=1
  ( cpu run --width 1 --heavy -- touch "$tmp/ran.flag" 2>health.err ) & hp=$!
  sleep 2.5
  ok "cpu: a failing health check holds a heavy job" test ! -e ran.flag
  ok "cpu: a light job ignores the health check" timeout 5 cpu run --width 1 -- true
  touch ok.flag
  for _ in $(seq 1 12); do [ -e ran.flag ] && break; sleep 1; done
  ok "cpu: the heavy job runs once the health check passes" test -e ran.flag
  wait "$hp" 2>/dev/null
  ok "cpu: one 'host busy' line with the first line of the output" eq "$(grep -c 'host busy: latency-high' health.err)" 1

  # ---- fixed pool size, reset
  cpu run --width 1 -- true
  v=$(CPU_BUDGET=7 cpu run --width 5 -- sh -c 'echo $SHIP_CPU_WIDTH' 2>err2.txt)
  ok "cpu: a later caller uses the size the pool was created with" eq "$v" 3
  ok "cpu: the differing size is announced once on stderr" eq "$(grep -c 'pool was created with 3 tokens' err2.txt)" 1
  v=$(env -u CPU_BUDGET -u CPU_AFFINITY "$BIN/cpu" run --width 1 -- true 2>&1)
  ok "cpu: a caller with no settings of its own uses the pool quietly" eq "$v" ""
  ok "cpu: status shows the stored size, not the caller's" eq "$(CPU_BUDGET=7 cpu status --json | jq .pool)" 3
  ( cpu run --width 1 --label rs-holder -- sleep 2 ) &
  for _ in $(seq 1 30); do cpu status | grep -q rs-holder && break; sleep 0.2; done
  CPU_BUDGET=5 cpu reset 2>err3.txt; rc=$?
  ok "cpu reset: refused while a job holds tokens" eq "$rc" 1
  ok "cpu reset: the refusal names the holder" grep -q rs-holder err3.txt
  wait
  CPU_BUDGET=5 cpu reset >/dev/null; ok "cpu reset: recreates the pool at the new size" eq "$(CPU_BUDGET=9 cpu status --json | jq .pool)" 5
  CPU_BUDGET=3 cpu reset >/dev/null

  # ---- status --json and LONG
  ok "cpu status --json: a missing pool directory prints the size it would have" eq "$(CPU_POOL_DIR="$tmp/nopool" cpu status --json)" '{"pool":3,"held":0,"affinity":"","jobs":[]}'
  ok "cpu status --json: asking does not create the pool directory" test ! -e "$tmp/nopool"
  ( cpu run --width 1 --label js-job -- sleep 3 ) &
  for _ in $(seq 1 30); do cpu status | grep -q js-job && break; sleep 0.2; done
  sleep 1.2
  js=$(cpu status --json)
  ok "cpu status --json: the object has the contract's keys and types" jq -e '.pool == 3 and .held == 1 and (.jobs | length) == 1
    and (.jobs[0] | (.label | type) == "string" and (.width | type) == "number" and (.pid | type) == "number"
    and (.since | type) == "number" and (.minutes | type) == "number" and (.cores_used | type) == "number")' <<<"$js"
  ok "cpu status --json: an unpinned pool has an empty affinity" eq "$(jq -c .affinity <<<"$js")" '""'
  st=$(CPU_LONG_MINUTES=0.01 cpu status); ok "cpu status: a job older than CPU_LONG_MINUTES is marked LONG" has "$st" LONG
  st=$(cpu status); ok "cpu status: a young job is not marked LONG" lacks "$st" LONG
  wait

  # ---- measured width: jobs.tsv and OVER
  export CPU_POOL_DIR="$tmp/pool-m"
  ( cpu run --width 1 --label spin -- sh -c 'for i in 1 2; do (timeout 2 sh -c "while :; do :; done") & done; wait' ) &
  for _ in $(seq 1 30); do cpu status | grep -q spin && break; sleep 0.2; done
  seen_over=0; for _ in $(seq 1 12); do cpu status | grep -q 'OVER' && { seen_over=1; break; }; sleep 0.3; done
  ok "cpu status: a job using more than 1.5 x its width is marked OVER" eq "$seen_over" 1
  wait
  row=$(tail -1 "$CPU_POOL_DIR/jobs.tsv")
  ok "cpu: jobs.tsv has the six columns for the job" eq "$(awk -F'\t' '{print NF ":" $1 ":" $2}' <<<"$row")" "6:spin:1"
  ok "cpu: the measured cores_used of two busy loops is above 1.5" eq "$(awk -F'\t' '{print ($6 > 1.5)}' <<<"$row")" 1
  ok "cpu: wall and cpu seconds are recorded" eq "$(awk -F'\t' '{print ($4 >= 2 && $5 >= 3)}' <<<"$row")" 1
  export CPU_POOL_DIR="$tmp/pool"

  # ---- pinning
  if command -v taskset >/dev/null 2>&1; then
    first=$(taskset -cp $$ | sed 's/.*: //; s/[,-].*//')
    pin_out() { cpu run --width 1 -- "$@" sh -c 'taskset -cp $$'; }
    v=$(CPU_POOL_DIR="$tmp/pool-pin" CPU_BUDGET=1 CPU_AFFINITY="$first" pin_out | sed 's/.*: //')
    ok "cpu: CMD runs under taskset -c CPU_AFFINITY" eq "$v" "$first"
    v=$(CPU_POOL_DIR="$tmp/pool-pin" CPU_BUDGET=1 CPU_AFFINITY="$first" cpu run --width 1 -- cpu run --width 1 -- sh -c 'taskset -cp $$' | sed 's/.*: //')
    ok "cpu: a nested run keeps the parent's pinning" eq "$v" "$first"
    v=$(CPU_POOL_DIR="$tmp/pool-pin" CPU_BUDGET=1 CPU_AFFINITY= pin_out 2>/dev/null | sed 's/.*: //')
    ok "cpu: a later caller without CPU_AFFINITY gets the pool's pinning" eq "$v" "$first"
    ok "cpu status --json: affinity is the pinning stored with the pool" eq "$(CPU_POOL_DIR="$tmp/pool-pin" CPU_AFFINITY= cpu status --json | jq -r .affinity)" "$first"
  else
    echo "skip cpu pinning cases: taskset is not installed"
  fi
  v=$(CPU_CGROUP_FILE=/dev/null CPU_BUDGET= CPU_AFFINITY=0-3,8 cpu cores); ok "cpu cores counts the CPU_AFFINITY list" eq "$v" 5
  v=$(CPU_CGROUP_FILE=/dev/null CPU_BUDGET=2 CPU_AFFINITY=0-3,8 cpu cores); ok "cpu cores: CPU_BUDGET still caps the affinity list" eq "$v" 2
  CPU_AFFINITY=x-y cpu cores >/dev/null 2>&1; ok "cpu cores: a bad CPU_AFFINITY exits 64" eq "$?" 64

  # ---- bounded backfill
  rm -f order2.txt
  ( cpu run --width 2 --label bf-holder -- sleep 5 ) &
  for _ in $(seq 1 30); do cpu status | grep -q bf-holder && break; sleep 0.2; done
  ( CPU_BACKFILL_MAX=2 cpu run --width 3 -- sh -c "echo wide >> $tmp/order2.txt" 2>/dev/null ) &
  sleep 0.6
  s=$(date +%s); CPU_BACKFILL_MAX=2 timeout 5 cpu run --width 1 -- sh -c "echo young >> $tmp/order2.txt" 2>/dev/null; e=$(date +%s)
  ok "cpu: a 1-wide job passes a waiting wide head while the head is young" eq "$(cat order2.txt)" young
  ok "cpu: ...and at once" test $((e - s)) -le 2
  sleep 2.2
  ( CPU_BACKFILL_MAX=2 cpu run --width 1 -- sh -c "echo old >> $tmp/order2.txt" 2>/dev/null ) &
  sleep 1.5
  ok "cpu: nobody passes a head older than CPU_BACKFILL_MAX" eq "$(tr '\n' , < order2.txt)" "young,"
  wait
  ok "cpu: the old head runs first, then the narrow job" eq "$(tr '\n' , < order2.txt)" "young,wide,old,"
  unset HOST_HEALTH_CMD HOST_HEALTH_POLL CPU_POOL_DIR CPU_BUDGET
fi

# ---------------------------------------------------------------- waitfor
if sel waitfor; then
  printf 'a\nb\nneedle here\nc\n' > w1
  out=$(waitfor w1 needle --max 3 --context 1); rc=$?
  ok "waitfor: finds a line already there, with context" eq "$rc:$out" "0:b"$'\n'"needle here"
  : > w2; ( sleep 1; echo 'later hit' >> w2 ) &
  s=$(date +%s); out=$(waitfor w2 'later|never' --max 8); rc=$?; e=$(date +%s)
  ok "waitfor: sees a line written later" eq "$rc:$out" "0:later hit"
  ok "waitfor: returns soon after the line appears" test $((e - s)) -le 4
  wait
  waitfor w1 needle --new --max 2 >/dev/null 2>&1; rc=$?
  ok "waitfor --new ignores lines already there (exit 124)" eq "$rc" 124
  ( sleep 1; echo 'needle again' >> w1 ) &
  out=$(waitfor w1 needle --new --max 8 --context 0); ok "waitfor --new sees a later line" eq "$out" "needle again"
  wait
  seq 1 15 | sed 's/^/line/' > w3
  out=$(waitfor w3 nomatch --max 1 2>/dev/null); rc=$?
  ok "waitfor: timeout exits 124" eq "$rc" 124
  ok "waitfor: timeout prints the last 10 lines" eq "$(printf '%s\n' "$out" | head -1):$(printf '%s\n' "$out" | wc -l)" "line6:10"
  sleep 1 & p=$!; waitfor --pid $p --max 6; ok "waitfor --pid returns when the process ends" eq "$?" 0
  sleep 30 & p=$!; waitfor --pid $p --max 1 2>/dev/null; rc=$?; kill $p 2>/dev/null
  ok "waitfor --pid times out with 124" eq "$rc" 124
  : > w4; ( sleep 1; rm w4 ) & waitfor --gone w4 --max 6; ok "waitfor --gone returns when the file is gone" eq "$?" 0
  wait
  waitfor --gone w1 --max 1 2>/dev/null; ok "waitfor --gone times out with 124" eq "$?" 124
  WAITFOR_MAX=1 waitfor w3 nomatch >/dev/null 2>&1; ok "waitfor: WAITFOR_MAX is the default --max" eq "$?" 124
  waitfor >/dev/null 2>&1; ok "waitfor: wrong arguments exit 64" eq "$?" 64
fi

# ---------------------------------------------------------------- show
if sel show; then
  seq 1 100 | sed 's/^/row /' > s1; seq 1 5 > s2
  out=$(show s1:5-7)
  ok "show: a range, with header and numbers" eq "$out" "== s1:5-7 (of 100 lines)"$'\n'"     5  row 5"$'\n'"     6  row 6"$'\n'"     7  row 7"
  out=$(show s1:98); ok "show: PATH:A is cut at the end of the file" has "$out" "== s1:98-100 (of 100 lines)"
  out=$(show s1:10 | wc -l); ok "show: PATH:A prints A to A+40" eq "$out" 42
  out=$(SHOW_MAX=10 show s1); ok "show: the whole file is capped at SHOW_MAX" has "$out" "== s1:1-10 (of 100 lines)"
  ok "show: the cut is named" has "$out" "cut after line 10; 90 more lines"
  out=$(show s2:1-2 s1:50-50 s2); ok "show: several ranges in one call" eq "$(grep -c '^== ' <<<"$out")" 3
  for n in .env .env.local a.pem a.key id_rsa id_ed25519.pub my_secret.txt gcloud-credentials.json a.p12 a.pfx; do echo x > "$n"; done
  all=$(show .env .env.local a.pem a.key id_rsa id_ed25519.pub my_secret.txt gcloud-credentials.json a.p12 a.pfx); rc=$?
  ok "show: every secret-like name is refused" eq "$(grep -c 'refused' <<<"$all")" 10
  ok "show: a refusal does not print the content" lacks "$all" "== "
  ok "show: a refusal makes the exit code 1" eq "$rc" 1
  echo x > b.log; out=$(SHOW_DENY='*.log' show b.log); ok "show: SHOW_DENY adds globs" has "$out" "refused b.log"
  printf 'abc\0def\n' > bin.dat; out=$(show bin.dat); ok "show: a binary file is refused" has "$out" "binary"
  out=$(show nofile); ok "show: a missing file gets one line" has "$out" "no such file"
  show >/dev/null 2>&1; ok "show: no arguments exit 64" eq "$?" 64
fi

# ---------------------------------------------------------------- replace
if sel replace; then
  printf 'alpha\nbeta gamma\ndelta\n' > r1; chmod 640 r1
  replace r1 --old 'beta gamma' --new 'BETA' >out.txt; rc=$?
  ok "replace: one match is replaced" eq "$rc:$(cat r1 | tr '\n' ,)" "0:alpha,BETA,delta,"
  ok "replace: the region is shown with line numbers" has "$(cat out.txt)" "     2  BETA"
  ok "replace: the mode is kept" eq "$(stat -c %a r1)" 640
  replace r1 --old 'zzz' --new x 2>err.txt; rc=$?
  ok "replace: no match exits 1" eq "$rc" 1
  printf 'one two\nfoo bar baz\nlast\n' > r2
  replace r2 --old 'foo bar bax' --new x 2>err.txt
  ok "replace: no match names the closest line" has "$(cat err.txt)" "     2  foo bar baz"
  printf 'x\nx\n' > r3
  replace r3 --old x --new y 2>err.txt; rc=$?
  ok "replace: two matches exit 1 without --all" eq "$rc:$(tr '\n' , < r3)" "1:x,x,"
  ok "replace: the line numbers of the matches are printed" eq "$(grep -c '^  [12]$' err.txt)" 2
  out=$(replace r3 --old x --new y --all); ok "replace --all replaces every match and prints the count" eq "$(tr '\n' , < r3):$out" "y,y,:replace: 2 replacements in r3 (original lines: 1 2)"
  printf 'p=a/b & c\\d $HOME "q" '"'"'s'"'"'\t\\1 ${x} * ? [a]\nend' > r4
  replace r4 --old 'a/b & c\d $HOME "q" '"'"'s'"'"'	\1 ${x} * ? [a]' --new '& \0 $(id) / "'"'"'*' >/dev/null
  ok "replace: special characters are literal" eq "$(cat r4)" 'p=& \0 $(id) / "'"'"'*'$'\n''end'
  ok "replace: no trailing newline is added" eq "$(tail -c 3 r4)" end
  printf 'a\nb\n' > r5
  replace r5 --old a --new 'c*' >/dev/null; ok "replace: a glob character in the new text" eq "$(head -1 r5)" 'c*'
  printf 'k *\nk x\n' > r6; replace r6 --old '*' --new Z >/dev/null; ok "replace: a glob character in the old text matches only itself" eq "$(tr '\n' , < r6)" "k Z,k x,"
  printf 'head\nline one\nline two\ntail\n' > r7
  printf 'line one\nline two\n' > old.txt; printf 'NEW A\nNEW B\nNEW C\n' > new.txt
  replace r7 --old-file old.txt --new-file new.txt >out.txt; rc=$?
  ok "replace: multi-line blocks through files" eq "$rc:$(tr '\n' , < r7)" "0:head,NEW A,NEW B,NEW C,tail,"
  ok "replace: the replaced region is marked in the output" has "$(cat out.txt)" "lines 2-4 replaced"
  ln -s r7 r7.link; replace r7.link --old tail --new END >/dev/null
  ok "replace: a symbolic link stays a link" test -L r7.link
  ok "replace: the target of the link was changed" eq "$(tail -1 r7)" END
  ok "replace: no temp file is left" eq "$(ls -A | grep -c '^\.replace\.')" 0
  replace r7 --old '' --new x >/dev/null 2>&1; ok "replace: an empty old text exits 64" eq "$?" 64
  replace r7 --old x >/dev/null 2>&1; ok "replace: a missing --new exits 64" eq "$?" 64
fi

# ---------------------------------------------------------------- mine
if sel mine; then
  T() { date -u -d "@$((1767225600 + $1))" +%Y-%m-%dT%H:%M:%S.000Z; }
  bash_call() { # file id start end command result iserr
    jq -nc --arg id "$2" --arg s "$(T "$3")" --arg e "$(T "$4")" --arg c "$5" --arg res "$6" --argjson err "$7" '
      {type:"assistant",timestamp:$s,message:{id:("m-"+$id),usage:{input_tokens:100,cache_read_input_tokens:900,cache_creation_input_tokens:0,output_tokens:10},content:[{type:"tool_use",id:$id,name:"Bash",input:{command:$c}}]}},
      {type:"user",timestamp:$e,message:{content:[{type:"tool_result",tool_use_id:$id,content:$res,is_error:$err}]}}' >> "$1"
  }
  read_call() { # file id start end path offset
    jq -nc --arg id "$2" --arg s "$(T "$3")" --arg e "$(T "$4")" --arg p "$5" --argjson off "$6" '
      {type:"assistant",timestamp:$s,message:{id:("m-"+$id),usage:{input_tokens:100,cache_read_input_tokens:900,cache_creation_input_tokens:0,output_tokens:10},content:[{type:"tool_use",id:$id,name:"Read",input:{file_path:$p,offset:$off,limit:50}}]}},
      {type:"user",timestamp:$e,message:{content:[{type:"tool_result",tool_use_id:$id,content:[{type:"text",text:"file text"}],is_error:false}]}}' >> "$1"
  }
  mkdir fx fx2
  for a in a1 a2 a3 a4 a5 a6; do
    f="fx/$a.jsonl"; echo '{"type":"user","timestamp":"2026-01-01T00:00:00.000Z","message":{"content":"task text"}}' > "$f"
    bash_call "$f" "$a-1" 10 12 'sed -n 10,20p src/foo.php' "ok" false
    bash_call "$f" "$a-2" 20 21 "grep -n 'SECRETPASSWORD123' src/x.php | head -5" "ok" false
    cp "$f" "fx2/$a.jsonl"
  done
  # secrets, heredocs, credential flags and env assignments: nothing of them may reach an output
  bash_call fx/a1.jsonl a1-3 30 31 'curl -H "Authorization: Bearer sk-abc123SECRETTOKEN" https://example.com/x?k=QQQ9' "ok" false
  bash_call fx/a1.jsonl a1-4 32 33 'mysql --password hunter2xyz db' "ok" false
  bash_call fx/a1.jsonl a1-5 34 35 $'cat <<\'EOF\' > out.txt\nSECRETHEREDOC\nEOF\nls -la' "ok" false
  bash_call fx/a1.jsonl a1-6 36 37 'TOKEN=abcd1234 ./run.sh --key=supersecretvalue user@example.org' "ok" false
  bash_call fx/a1.jsonl a1-7 38 39 'echo "it'"'"'s SECRETUNTERMINATED' "ok" false
  # waiting, polling, time limits, refusals, re-reads, idle gap
  bash_call fx/a2.jsonl a2-3 30 60 'sleep 30 && tail -5 /tmp/run.log' "ok" false
  for i in 1 2 3; do bash_call fx/a2.jsonl "a2-p$i" $((70 + i * 3)) $((71 + i * 3)) 'cat /tmp/run.log' "ok" false; done
  bash_call fx/a3.jsonl a3-3 30 31 'make test' "Command timed out after 2m" true
  read_call fx/a3.jsonl a3-4 40 41 /srv/app/Foo.php 10; read_call fx/a3.jsonl a3-5 42 43 /srv/app/Foo.php 10; read_call fx/a3.jsonl a3-6 44 45 /srv/app/Foo.php 60
  for a in a1 a2 a3 a4; do bash_call "fx/$a.jsonl" "$a-r" 90 91 'git add -A "secret dir/x 99887"' 'PreToolUse:Bash hook error: use the tool X at /srv/y 12345 instead' true; done
  bash_call fx/a5.jsonl a5-3 30 31 'cd /srv/app && git status' "ok" false
  bash_call fx/a4.jsonl a4-9 2500 2501 'echo late' "ok" false
  rm -f fx2/a1.jsonl; # a1 left out, and in fx2 nobody runs the sed pattern:
  for a in a2 a3 a4 a5 a6; do grep -v 'sed -n 10,20p' "fx/$a.jsonl" > "fx2/$a.jsonl"; done

  mine --out out1 --min-agents 3 --min-minutes 1000 fx >/dev/null 2>mine.err; rc=$?
  ok "mine: runs on a fixture" eq "$rc" 0
  ok "mine: writes the tables and the report" test -s out1/calls.tsv -a -s out1/patterns.tsv -a -s out1/sequences.tsv -a -s out1/refusals.tsv -a -s out1/agents.tsv -a -s out1/report.md
  all=$(cat out1/*.tsv out1/report.md)
  leaks=$(grep -c -e SECRETPASSWORD123 -e sk-abc123SECRETTOKEN -e hunter2xyz -e SECRETHEREDOC -e abcd1234 -e supersecretvalue -e SECRETUNTERMINATED -e 'secret dir' -e 99887 -e QQQ9 -e user@example <<<"$all")
  ok "mine: no quoted, secret or customer-like text reaches an output" eq "$leaks" 0
  ok "mine: a heredoc body is cut" lacks "$all" "SECRETHEREDOC"
  pat=$(cat out1/patterns.tsv)
  ok "mine: a sed range is one normalized pattern used by 6 agents" has "$pat" $'sed -n N,Np\tBash\t6\t6\t'
  ok "mine: a quoted string becomes S" has "$pat" "grep -n S | head -N"
  ok "mine: a cd prefix does not fragment patterns" lacks "$pat" "cd P"
  ok "mine: a credential value after a flag is gone" has "$pat" $'mysql --password R\tBash'
  ok "mine: a heredoc leaves its command word" has "$pat" "cat | ls -la"
  ok "mine: KEY=value becomes KEY=V" has "$pat" "run.sh --key=V E"
  ok "mine: the sleep pattern is found" has "$pat" "sleep N | tail -N P"
  seq=$(cat out1/sequences.tsv)
  ok "mine: a 2-step sequence with its agents" has "$seq" $'sed -n N,Np >> grep -n S | head -N\t2\t6\t6\t'
  rf=$(sed -n 2p out1/refusals.tsv)
  ok "mine: refusals are grouped by normalized message (4 agents)" eq "$(cut -f2,3 <<<"$rf")" $'4\t4'
  ok "mine: the refusal message holds no path or number" has "$rf" "use the tool X at P N instead"
  ag=$(cat out1/agents.tsv)
  ok "mine: an idle gap over 30 minutes is counted" has "$ag" $'a4\t4\t1\t1\t'
  ok "mine: the idle gap minutes are reported" eq "$(awk -F'\t' '$1=="a4"{print $7":"($8>=30)}' out1/agents.tsv)" "1:1"
  ok "mine: refusals are counted per agent" eq "$(awk -F'\t' '$1=="a1"{print $4}' out1/agents.tsv)" 1
  ok "mine: a re-read of the same file and range is found" has "$(cat out1/rereads.tsv)" $'/srv/app/Foo.php\t1\t1'
  tt=$(cat out1/totals.tsv)
  ok "mine: the time-limit call is counted" has "$tt" $'timeout_calls\t1'
  ok "mine: sleep calls are counted" has "$tt" $'sleep_calls\t1'
  ok "mine: repeated polling of one file is counted" has "$tt" $'poll_files\t1'
  ok "mine: the median context per call is 1000" has "$tt" $'median_context_tokens\t1000'
  rep=$(cat out1/report.md)
  prop=$(sed -n '/^## Proposals/,$p' <<<"$rep")
  ok "mine: Proposals names a pattern used by enough agents" has "$prop" '**make a tool**: pattern `sed -n N,Np`: agents 6, calls 6'
  ok "mine: Proposals carries the context cost" has "$prop" "context tokens 6000 (6 calls x 1000)"
  ok "mine: Proposals names a refusal" has "$prop" "refusal"
  ok "mine: Proposals names the waits" has "$prop" "waiting with sleep"
  mine --out out2 --min-agents 7 --min-minutes 1000 fx >/dev/null 2>&1
  prop2=$(sed -n '/^## Proposals/,$p' out2/report.md)
  ok "mine: the agent threshold keeps small patterns out of Proposals" lacks "$prop2" 'pattern `sed -n N,Np`'
  mine --out out3 --min-agents 7 --min-minutes 0 fx >/dev/null 2>&1
  ok "mine: the minutes threshold lets costly patterns in" has "$(sed -n '/^## Proposals/,$p' out3/report.md)" 'pattern `sed -n N,Np`'
  mine --out out4 --min-agents 3 --compare out1 fx2 >/dev/null 2>&1
  row=$(grep -F $'sed -n N,Np\t' out4/patterns.tsv | head -1)
  ok "mine --compare: a pattern that disappeared shows -100%" eq "$(cut -f4,9 <<<"$row")" $'0\t-100'
  ok "mine --compare: the previous calls per agent are shown" eq "$(cut -f8 <<<"$row")" "1.000"
  row=$(grep -F $'grep -n S | head -N\t' out4/patterns.tsv | head -1)
  ok "mine --compare: the grep pattern has 5 agents now (not 6)" eq "$(cut -f3 <<<"$row")" 5
  mine --out out5 --since "$(T 1000)" --min-agents 3 fx >/dev/null 2>&1
  ok "mine --since drops older events" eq "$(awk -F'\t' 'NR>1{n+=$2} END{print n+0}' out5/agents.tsv)" 1
  mine >/dev/null 2>&1; ok "mine: no arguments exit 64" eq "$?" 64

  # ---- test files per call, and the cpu log
  mkdir fx3
  for a in b1 b2 b3; do echo '{"type":"user","timestamp":"2026-01-01T00:00:00.000Z","message":{"content":"task text"}}' > "fx3/$a.jsonl"; done
  vt() { printf ' RUN  v1\n\n Test Files  %s failed | %s passed (%s)\n      Tests  900 passed (900)\n' "$1" "$2" "$(( $1 + $2 ))"; }
  bash_call fx3/b1.jsonl b1-1 10 20 'npx vitest run' "$(vt 3 60)" false
  bash_call fx3/b1.jsonl b1-2 30 40 'npx vitest run' "$(vt 0 80)" false
  bash_call fx3/b2.jsonl b2-1 10 20 'npx vitest run' "$(vt 0 70)" false
  bash_call fx3/b3.jsonl b3-1 10 20 'npx vitest run' "$(vt 0 5)" false
  bash_call fx3/b3.jsonl b3-2 30 40 'go test ./...' $'ok  \tgit.example/app/a\t0.4s\nok  \tgit.example/app/b\t(cached)\nFAIL\tgit.example/app/c\t1.1s\n?   \tgit.example/app/d\t[no test files]' false
  bash_call fx3/b3.jsonl b3-3 50 60 'pytest -q' $'..........\n=== 120 passed, 2 failed in 3.40s ===' false
  bash_call fx3/b3.jsonl b3-4 70 80 'cargo test' $'test result: ok. 3 passed\ntest result: ok. 9 passed' false
  bash_call fx3/b3.jsonl b3-5 90 95 'jest --ci' $'Test Suites: 1 failed, 11 passed, 12 total\nTests: 40 passed' false
  bash_call fx3/b3.jsonl b3-6 100 105 'vendor/bin/phpunit' $'OK (35 tests, 80 assertions)' false
  bash_call fx3/b3.jsonl b3-7 110 115 'ls -la' 'no tests here' false
  mine --out out6 --min-agents 99 --min-minutes 99999 fx3 >/dev/null 2>&1
  tf() { awk -F'\t' -v id="$1" -v c="$2" '$2 == id { print $c }' out6/calls.tsv; }
  ok "mine: vitest test files are read from its summary (total, failed and passed)" eq "$(tf b1-1 18)" 63
  ok "mine: go packages are counted from ok and FAIL lines" eq "$(tf b3-2 18)" 3
  ok "mine: cargo test targets are counted from test result lines" eq "$(tf b3-4 18)" 2
  ok "mine: jest suites are read from its total" eq "$(tf b3-5 18)" 12
  ok "mine: pytest records tests, not files" eq "$(tf b3-3 18):$(tf b3-3 19)" ":122"
  ok "mine: PHPUnit records tests, not files" eq "$(tf b3-6 18):$(tf b3-6 19)" ":35"
  ok "mine: a call without a test summary has both columns empty" eq "$(tf b3-7 18):$(tf b3-7 19)" ":"
  prow=$(grep -F $'npx vitest run\tBash' out6/patterns.tsv)
  ok "mine: patterns.tsv has the max, median and wide calls of test files" eq "$(cut -f8-10 <<<"$prow")" $'80\t63\t3'
  prop=$(sed -n '/^## Proposals/,$p' out6/report.md)
  ok "mine: 3 wide calls make the pattern a proposal" has "$prop" '**narrow the test command**: pattern `npx vitest run`: 3 calls ran up to 80 test files'
  ok "mine: the proposal points at run-tooling.md section 4" has "$prop" "run only the tests that depend on the change (run-tooling.md section 4)"
  ok "mine: narrow runs alone are not a proposal" lacks "$prop" 'pattern `go test P`'
  MINE_WIDE_TEST_FILES=75 mine --out out7 --min-agents 99 --min-minutes 99999 fx3 >/dev/null 2>&1
  ok "mine: MINE_WIDE_TEST_FILES raises the bar (only 1 call at 75+)" lacks "$(sed -n '/^## Proposals/,$p' out7/report.md)" "narrow the test command"
  mine --out out8 --min-agents 99 --min-minutes 99999 --compare out6 fx3 >/dev/null 2>&1
  prow=$(grep -F $'npx vitest run\tBash' out8/patterns.tsv)
  ok "mine --compare: the test-file columns follow the comparison columns" eq "$(cut -f4,8,9,10-12 <<<"$prow")" $'4\t1.333\t0\t80\t63\t3'

  printf 'tests\t1\t100\t120.00\t300.00\t2.50\ntests\t1\t300\t120.00\t100.00\t0.83\nlint\t2\t500\t60.00\t90.00\t1.50\n/home/bob/secret-project 12\t1\t900\t30.00\t30.00\t1.00\n' > cpujobs.tsv
  mine --out out9 --min-agents 99 --min-minutes 99999 --cpu-log cpujobs.tsv fx3 >/dev/null 2>&1
  ok "mine --cpu-log: per label jobs, wall minutes, width and cores_used" eq "$(grep -F $'tests\t' out9/cpu.tsv | cut -f1-9)" $'tests\t2\t4.0\t1\t6.7\t1.67\t2.50\t1\t3'
  ok "mine --cpu-log: a label's path and number are normalized away" lacks "$(cat out9/cpu.tsv out9/report.md)" "secret-project"
  prop=$(sed -n '/^## Proposals/,$p' out9/report.md)
  ok "mine --cpu-log: a job over 1.5 x width gets the real-width proposal" has "$prop" "label \`tests\`: 1 of 2 jobs used over 1.5 x their width, up to 2.50 cores; the job's real width is 3, not 1"
  ok "mine --cpu-log: a job within 1.5 x width is not proposed" lacks "$prop" 'label `lint`'
  ok "mine --cpu-log: the report has the CPU section" has "$(cat out9/report.md)" "## CPU width"
  mine --out out10 --cpu-log nofile.tsv fx3 >/dev/null 2>&1; ok "mine --cpu-log: a missing file exits 64" eq "$?" 64
fi


# ---------------------------------------------------------------- breakred
if sel breakred; then
  mkdir -p brrepo && cd brrepo || exit 1
  git init -q . && git config user.email t@t && git config user.name t
  printf 'value=1\n' > src.txt; printf 'other=1\n' > other.txt; mkdir -p sub node_modules; printf 'x\n' > sub/inner.txt
  printf 'node_modules/\n' > .gitignore
  git add -A && git commit -q -m init
  lock=$(cd . && git rev-parse --git-common-dir)/ship-tree.lock
  chk() { grep -q 'value=1' src.txt; }   # the "test": green only while the line is intact
  cat > chk.sh <<'C'
#!/bin/sh
grep -q 'value=1' "${1:-src.txt}"
C
  chmod +x chk.sh; git add chk.sh; git commit -q -m chk

  out=$(breakred src.txt --old value=1 --new value=2 -- ./chk.sh); rc=$?
  ok "breakred: a test that sees the line is red as expected (exit 0)" eq "$rc" 0
  ok "breakred: it prints the change, the exit code and the verdict" has "$out" "red as expected"
  ok "breakred: the change is shown with the replaced line" has "$out" "value=2"
  ok "breakred: the file is restored after a red run" eq "$(cat src.txt)" "value=1"
  out=$(breakred src.txt --old value=1 --new 'value=1 ' -- true); rc=$?
  ok "breakred: a test that does not see the line is STILL GREEN (exit 1)" eq "$rc" 1
  ok "breakred: the STILL GREEN text" has "$out" "STILL GREEN: the test does not see this line"
  ok "breakred: the file is restored after a green run" eq "$(cat src.txt)" "value=1"
  breakred src.txt --old nothere --new x -- true >/dev/null 2>&1; ok "breakred: no unique match exits 2" eq "$?" 2
  ok "breakred: no match leaves the file alone" eq "$(cat src.txt)" "value=1"
  breakred src.txt --old value=1 --new x -- no-such-cmd-zz >/dev/null 2>&1; ok "breakred: an unknown command exits 2 without touching the file" eq "$?:$(cat src.txt)" "2:value=1"
  ok "breakred: no saved copy is left after a normal run" eq "$(ls "$(dirname "$lock")" | grep -c '^breakred-saved')" 0

  # the file is changed while CMD runs: the saved copy is kept, nothing is overwritten
  err=$(breakred src.txt --old value=1 --new value=2 -- sh -c 'echo foreign > src.txt' 2>&1 >/dev/null); rc=$?
  ok "breakred: a foreign change exits 2" eq "$rc" 2
  ok "breakred: the foreign change is not overwritten" eq "$(cat src.txt)" foreign
  ok "breakred: it says where the original is saved" has "$err" "NOT restored. The original is saved at"
  saved=$(sed -n 's/.*saved at //p' <<<"$err")
  ok "breakred: the saved copy holds the original" eq "$(cat "$saved")" "value=1"
  printf 'value=1\n' > src.txt; rm -f "$saved"

  # a signal restores the file and frees the lock
  breakred src.txt --old value=1 --new value=2 -- sleep 30 >/dev/null 2>&1 &
  bp=$!
  for _ in $(seq 1 50); do grep -q value=2 src.txt && break; sleep 0.1; done
  ok "breakred: while CMD runs, the file is broken" eq "$(cat src.txt)" "value=2"
  kill -TERM "$bp"; wait "$bp" 2>/dev/null
  ok "breakred: a TERM restores the file" eq "$(cat src.txt)" "value=1"
  ok "breakred: a TERM frees the tree lock" flock -x -n "$lock" true
  set -m; breakred src.txt --old value=1 --new value=2 -- sleep 30 >/dev/null 2>&1 &   # job control: a background job keeps SIGINT
  bp=$!; set +m
  for _ in $(seq 1 50); do grep -q value=2 src.txt && break; sleep 0.1; done
  kill -INT "$bp"; wait "$bp" 2>/dev/null
  ok "breakred: an INT restores the file" eq "$(cat src.txt)" "value=1"

  # lock exclusion: a shared reader waits while the file is broken
  breakred src.txt --old value=1 --new value=2 -- sleep 3 >/dev/null 2>&1 &
  bp=$!
  for _ in $(seq 1 50); do grep -q value=2 src.txt && break; sleep 0.1; done
  ok "breakred: a shared-lock reader waits while the file is broken" test "$(flock -s -w 0.3 "$lock" true; echo $?)" -ne 0
  note=$(SHOW_LOCK_WAIT=0.3 show src.txt); ok "breakred: show waits briefly, then goes on with a note" has "$note" "the tree is locked by a break-to-red in progress"
  ok "breakred: show still prints the lines after the note" has "$note" "value=2"
  wait "$bp"
  ok "breakred: after the run a shared reader gets the lock" flock -s -w 2 "$lock" true
  ok "breakred: show has no note when the tree is not locked" lacks "$(show src.txt)" "locked"

  # --copy: the shared tree stays untouched while CMD runs
  printf 'other=2\n' > other.txt; printf 'fresh\n' > new.txt
  shared="$PWD"
  cat > cpcheck.sh <<'C'
#!/bin/sh
# exit 1 (red) only when every condition of the copy holds
[ "$(cat "$SHARED/src.txt")" = value=1 ] || { echo "shared file was touched" >&2; exit 0; }
[ "$(cat src.txt)" = value=2 ] || { echo "the copy was not changed" >&2; exit 0; }
[ "$BREAKRED_TREE" != "$SHARED" ] && [ "$(pwd -P)" = "$(cd "$BREAKRED_TREE" && pwd -P)" ] || { echo "wrong tree" >&2; exit 0; }
[ "$(cat other.txt)" = other=2 ] || { echo "tracked change not copied" >&2; exit 0; }
[ "$(cat new.txt)" = fresh ] || { echo "untracked file not copied" >&2; exit 0; }
[ -L node_modules ] || { echo "dependency folder not linked" >&2; exit 0; }
exit 1
C
  chmod +x cpcheck.sh; git add cpcheck.sh; git commit -q -m cp
  out=$(SHARED="$shared" BREAKRED_TMP="$tmp" breakred src.txt --old value=1 --new value=2 --copy -- ./cpcheck.sh 2>&1); rc=$?
  ok "breakred --copy: the copy sees the change, the changes of the tree and the links (red)" eq "$rc" 0
  ok "breakred --copy: the verdict" has "$out" "red as expected"
  ok "breakred --copy: the shared file is untouched afterwards" eq "$(cat src.txt)" "value=1"
  ok "breakred --copy: the temporary worktree is removed" eq "$(git worktree list | wc -l)" 1
  ok "breakred --copy: no temporary directory is left" eq "$(ls "$tmp" | grep -c '^breakred\.')" 0
  out=$(SHARED="$shared" BREAKRED_TMP="$tmp" breakred sub/inner.txt --old x --new y --copy -- sh -c 'cd ..; true' 2>&1); rc=$?
  ok "breakred --copy: STILL GREEN works too, from a subfolder path" eq "$rc" 1
  (cd sub && SHARED="$shared" BREAKRED_TMP="$tmp" breakred inner.txt --old x --new y --copy -- sh -c 'test "$(cat inner.txt)" = y && test "$(basename "$PWD")" = sub && exit 1; exit 0' >/dev/null 2>&1)
  ok "breakred --copy: CMD runs in the same subfolder of the copy" eq "$?" 0
  breakred src.txt --old nothere --new x --copy -- true >/dev/null 2>&1; ok "breakred --copy: no unique match exits 2" eq "$?" 2
  ok "breakred --copy: a failed run leaves no worktree" eq "$(git worktree list | wc -l)" 1
  # a file git ignores (a secret, a local setting) is not in the copy: the failure it causes is not a red proof
  printf 'secret/\n' >> .gitignore; mkdir -p conf/secret; printf 'k\n' > conf/secret/key
  out=$(breakred src.txt --old value=1 --new value=2 --copy -- sh -c 'test -f conf/secret/key && ./chk.sh' 2>&1); rc=$?
  ok "breakred --copy: a command that fails without the change exits 2" eq "$rc" 2
  ok "breakred --copy: it says the run proves nothing, never red as expected" has "$out" "PROVES NOTHING"
  ok "breakred --copy: no red verdict when the copy is incomplete" lacks "$out" "red as expected"
  ok "breakred --copy: that refusal leaves no worktree" eq "$(git worktree list | wc -l)" 1
  out=$(BREAKRED_LINK="node_modules conf/secret" breakred src.txt --old value=1 --new value=2 --copy -- sh -c 'test -f conf/secret/key && ./chk.sh' 2>&1); rc=$?
  ok "breakred --copy: a nested path in BREAKRED_LINK is linked, and the test is red for the change" eq "$rc:$(grep -c 'red as expected' <<<"$out")" "0:1"
  ok "breakred --copy: removing the copy leaves the linked folder alone" eq "$(cat conf/secret/key)" k
  cat > proof.sh <<'PROOF'
#!/bin/sh
if grep -qx value=1 src.txt; then echo 'RUN TestGuard'; exit 0; fi
case "$1" in
  compile) echo 'build failed'; exit 1 ;;
  absent) echo 'RUN TestOther'; exit 0 ;;
  setup) echo 'RUN TestGuard'; echo 'fixture missing'; exit 1 ;;
  red) echo 'RUN TestGuard'; echo 'wanted refusal' >&2; exit 1 ;;
esac
PROOF
  proof() {
    breakred src.txt --old value=1 --new value=2 --copy --ran 'RUN TestGuard' --assert 'wanted refusal' -- sh proof.sh "$1" 2>&1
  }
  for reason in compile absent setup; do
    out=$(proof "$reason"); rc=$?
    ok "breakred: $reason proves nothing" eq "$rc:$(grep -c 'PROVES NOTHING' <<<"$out")" "2:1"
    ok "breakred: $reason cannot count as red" lacks "$out" "red as expected"
    case "$reason" in
      compile) ok "breakred: report failure before target" has "$out" 'failed before the target ran' ;;
      absent) ok "breakred: report unmatched target" has "$out" 'target did not run' ;;
      setup) ok "breakred: report missing assertion" has "$out" 'without the target assertion' ;;
    esac
  done
  out=$(proof red); rc=$?
  ok "breakred: a failed target assertion on stderr is evidence" eq "$rc:$(grep -c 'red as expected' <<<"$out")" "0:1"
  ok "breakred: show the failed assertion" has "$out" "wanted refusal"
  cd "$tmp" || exit 1
fi

# ---------------------------------------------------------------- shared fixture for the run-aware tools
PG="$here/../scripts/plan-guard.py"
export SHIP_LOOP_RUNS_ROOT="$tmp/runs"
mkunit_repo() { # dir [conf line]: a repo with a locked one-unit plan (U1 declares src/ and docs/), packet written
  local d="$1" name
  name=$(basename "$d")
  mkdir -p "$d/src" "$d/docs" && git -C "$d" init -q && git -C "$d" config user.email t@example.com \
    && git -C "$d" config user.name t && git -C "$d" config commit.gpgsign false
  printf 'seed\n' > "$d/seed.txt"; printf 'QUALITY_HARD_GATE=off\n%s\n' "${2:-}" > "$d/.plan-guard.conf"
  printf '## Implementation Units\n\n### U1. One\n\n**Goal** - g\n**Dependencies** - none\n**Files** - `src/`, `docs/`\n**Approach** - x\n' > "$d/plan.md"
  git -C "$d" add -A && git -C "$d" commit -qm seed
  (cd "$d" && python3 "$PG" lock --plan plan.md --run-id "run-$name" --repo . --no-plan-check selftest >/dev/null \
    && python3 "$PG" packet --run-id "run-$name" --unit U1 >/dev/null)
}

# ---------------------------------------------------------------- ship-commit
if sel shipcommit; then
  mkunit_repo "$tmp/sc"; R=run-sc
  (cd sc && python3 "$PG" install-hook --run-id $R >/dev/null && python3 "$PG" override --run-id $R --unit U1 --reason selftest >/dev/null)
  printf 'feat: add a\n\nbody line\n' > sc.msg
  printf 'a\n' > sc/src/a.txt; printf 'stray\n' > sc/stray.txt
  head0=$(git -C sc rev-parse HEAD)
  out=$(cd sc && ship-commit --run-id $R --unit U1 --message-file ../sc.msg 2>&1); rc=$?
  ok "ship-commit: a path the unit does not cover is refused (red)" eq "$rc" 1
  ok "ship-commit: the refusal lists that path" has "$out" "stray.txt"
  ok "ship-commit: the refusal is its own, before git and the hook" has "$out" "not covered by U1"
  ok "ship-commit: a refusal commits nothing" eq "$(git -C sc rev-parse HEAD)" "$head0"
  ok "ship-commit: a refusal stages nothing" git -C sc diff --cached --quiet
  mv sc/stray.txt "$tmp/stray.txt"
  out=$(cd sc && ship-commit --run-id $R --unit U1 --message-file ../sc.msg --coauthor "Pat Doe <pat@example.com>" 2>&1); rc=$?
  ok "ship-commit: the covered path is committed (green)" eq "$rc" 0
  ok "ship-commit: it prints one line, sha and file count" eq "$(printf '%s' "$out" | grep -cE '^[0-9a-f]{12} 1 files$')" 1
  msg=$(git -C sc log -1 --format=%B)
  ok "ship-commit: the message keeps the body" has "$msg" "body line"
  ok "ship-commit: Plan-Unit trailer" has "$msg" "Plan-Unit: U1"
  ok "ship-commit: Ship-Token trailer" has "$msg" "Ship-Token: "
  ok "ship-commit: the co-author line is the one given" has "$msg" "Co-Authored-By: Pat Doe <pat@example.com>"
  ok "ship-commit: the commit holds exactly the file" eq "$(git -C sc show --name-only --format= HEAD)" "src/a.txt"
  ok "ship-commit: the real index matches HEAD afterwards" git -C sc diff --cached --quiet
  ok "ship-commit: nothing is left changed in the tree" eq "$(git -C sc status --porcelain)" ""
  printf 'x\n' > sc/docs/n.md; git -C sc add docs/n.md; printf 'y\n' >> sc/docs/n.md
  (cd sc && ship-commit --run-id $R --unit U1 --message-file ../sc.msg >/dev/null 2>&1)
  ok "ship-commit: a file staged and edited again is committed as the tree has it" eq "$(git -C sc show HEAD:docs/n.md | wc -l | tr -d ' ')" 2
  git -C sc rm -q --cached src/a.txt; mv sc/src/a.txt "$tmp/a.gone"; printf 'z\n' > sc/docs/m.md
  (cd sc && ship-commit --run-id $R --unit U1 --message-file ../sc.msg >/dev/null 2>&1)
  ok "ship-commit: a deletion is committed with the rest" eq "$(git -C sc show --name-status --format= HEAD | sort | tr '\n\t' ' ')" "A docs/m.md D src/a.txt "
  out=$(cd sc && ship-commit --run-id $R --unit U1 --message-file ../sc.msg 2>&1); rc=$?
  ok "ship-commit: nothing to commit is an error" eq "$rc" 1
  out=$(cd sc && ship-commit --run-id $R --unit U9 --message-file ../sc.msg 2>&1); rc=$?
  ok "ship-commit: a unit with no commit token is refused" eq "$rc" 1
fi

# ---------------------------------------------------------------- standalone-check
if sel standalone; then
  mkdir sk && git -C sk init -q && git -C sk config user.email t@example.com && git -C sk config user.name t && git -C sk config commit.gpgsign false
  printf 'good:\n\ttrue\nbad:\n\tfalse\nslow:\n\tsleep 2\n' > sk/Makefile; git -C sk add -A && git -C sk commit -qm mk
  conf() { printf '%s\n' "$@" > sk/.plan-guard.conf; }
  conf "STANDALONE_SETUP=touch $tmp/early" "STANDALONE_CHECK=true" "REACCEPT_BUDGET_SECONDS=600" "REACCEPT_BUDGET_COMMAND=false"
  (cd sk && standalone-check --units U1 >/dev/null 2>&1); rc=$?
  ok "standalone-check: a budget refusal stops setup" eq "$rc$(test -e "$tmp/early" && echo ran)" 1
  conf "STANDALONE_SETUP=touch built" "STANDALONE_CHECK=test {unit} = U1" "STANDALONE_COMMANDS=good bad" "STANDALONE_RESTORE=touch $tmp/restored"
  out=$(cd sk && standalone-check --units "U1 U2" 2>&1); rc=$?
  ok "standalone-check: a failing command fails the run (red)" eq "$rc" 1
  ok "standalone-check: the failing command is named" has "$out" "FAIL bad "
  ok "standalone-check: a unit whose check fails is named, {unit} replaced" has "$out" "FAIL check:U2 "
  ok "standalone-check: a passing step is ok" has "$out" "ok   check:U1 "
  ok "standalone-check: a later step runs after a failure" has "$out" "ok   good "
  ok "standalone-check: setup ran" has "$out" "ok   setup "
  ok "standalone-check: the restore ran although steps failed" test -f "$tmp/restored"
  ok "standalone-check: the worktree is removed" eq "$(git -C sk worktree list | wc -l | tr -d ' ')" 1
  ok "standalone-check: it names the log" has "$out" "log: "
  mv "$tmp/restored" "$tmp/restored.1"
  conf "STANDALONE_SETUP=false" "STANDALONE_CHECK=true" "STANDALONE_COMMANDS=good" "STANDALONE_RESTORE=touch $tmp/restored"
  out=$(cd sk && standalone-check --units "U1" 2>&1); rc=$?
  ok "standalone-check: a failed setup fails the run and still restores" eq "$rc$(test -f "$tmp/restored" && echo R)" "1R"
  ok "standalone-check: a failed setup is named" has "$out" "FAIL setup "
  ok "standalone-check: a failed setup skips the steps after it" lacks "$out" "ok   good "
  conf "STANDALONE_CHECK=true" "STANDALONE_COMMANDS=good"
  out=$(cd sk && standalone-check --units "U1" 2>&1); rc=$?
  ok "standalone-check: everything green exits 0 (green)" eq "$rc" 0
  conf "STANDALONE_COMMANDS=good"
  out=$(cd sk && standalone-check --units "U1" 2>&1); rc=$?
  ok "standalone-check: --units without STANDALONE_CHECK names the key" eq "$rc$(printf '%s' "$out" | grep -c STANDALONE_CHECK)" "11"
  conf "# nothing"
  out=$(cd sk && standalone-check --units "U1" 2>&1); rc=$?
  ok "standalone-check: no commands configured names the keys" eq "$rc$(printf '%s' "$out" | grep -c 'STANDALONE_COMMANDS')" "11"
  conf "STANDALONE_COMMANDS=slow" "CI_BUDGET_SECONDS=1"
  printf 'slow\t1\n' > prev.tsv
  out=$(cd sk && standalone-check --times "$tmp/times.tsv" --prev "$tmp/prev.tsv" 2>&1); rc=$?
  ok "standalone-check: a step 20% slower than the previous area is marked" has "$out" "SLOWER+"
  ok "standalone-check: a step over CI_BUDGET_SECONDS is marked" has "$out" "OVER-BUDGET"
  ok "standalone-check: --times writes the seconds" eq "$(cut -f1 "$tmp/times.tsv")" "slow"
  (cd sk && standalone-check --units U1 --rev nosuchrev >/dev/null 2>&1); ok "standalone-check: an unknown revision is refused" eq "$?" 1
fi

# ---------------------------------------------------------------- review-round
if sel reviewround; then
  mkunit_repo "$tmp/rr" "GENERATED_PATHS=gen/**"; R=run-rr
  mkdir -p rr/gen; printf 'package gen\n' > rr/gen/x.go; printf 'one\n' > rr/src/a.txt; printf 'x\n' > rr/seed.txt
  out=$(cd rr && review-round --run-id $R --unit U1 --round 1 --lens correctness --lens security --model-note "other family" 2>&1); rc=$?
  ok "review-round: round 1 with two lenses succeeds" eq "$rc" 0
  d="$SHIP_LOOP_RUNS_ROOT/$R"
  ok "review-round: it prints the two brief paths" eq "$(printf '%s\n' "$out" | grep -c '^/.*U1-r1-.*\.md$')" 2
  ok "review-round: the diff has the modified file" grep -q '^diff --git a/seed.txt' "$d/reviews/U1-r1.diff"
  ok "review-round: the diff has the untracked file (intent-to-add)" grep -q '^diff --git a/src/a.txt' "$d/reviews/U1-r1.diff"
  ok "review-round: the diff leaves out a GENERATED_PATHS file" eq "$(grep -c 'gen/x.go' "$d/reviews/U1-r1.diff")" 0
  ok "review-round: the real index is untouched" git -C rr diff --cached --quiet
  kc=$(sed -n 's/^Your key: `\([0-9a-f]*\)`.*/\1/p' "$d/briefs/U1-r1-correctness.md")
  ks=$(sed -n 's/^Your key: `\([0-9a-f]*\)`.*/\1/p' "$d/briefs/U1-r1-security.md")
  ok "review-round: each brief holds its own key" test -n "$kc" -a -n "$ks" -a "$kc" != "$ks"
  ok "review-round: a key is in exactly one brief (correctness)" eq "$(grep -l "$kc" "$d"/briefs/U1-r1-*.md | wc -l | tr -d ' ')" 1
  ok "review-round: a key is in exactly one brief (security)" eq "$(grep -l "$ks" "$d"/briefs/U1-r1-*.md | wc -l | tr -d ' ')" 1
  ok "review-round: the correctness brief submits the verdict" grep -q -- "--kind verdict" "$d/briefs/U1-r1-correctness.md"
  ok "review-round: the security brief submits findings only" eq "$(grep -c -- '--kind verdict' "$d/briefs/U1-r1-security.md")" 0
  ok "review-round: the Test discipline is quoted from ship-unit" grep -q '^- \*\*R9\.\*\*' "$d/briefs/U1-r1-security.md"
  ok "review-round: the model note is in the brief" grep -q 'other family' "$d/briefs/U1-r1-security.md"
  digest=$(python3 "$PG" status --run-id $R | sed -n 2p | jq -r .plan_digest)
  ok "review-round: the plan digest is in the verdict instruction" grep -q "$digest" "$d/briefs/U1-r1-correctness.md"
  ok "review-round: no placeholder is left" eq "$(cat "$d"/briefs/U1-r1-*.md | grep -c '{{')" 0
  # the submission a reviewer makes with the key in its brief is accepted by the controller
  printf '{"unit":"U1","round":1,"lens":"security","findings":[]}\n' > rr.findings.json
  out=$(cd rr && python3 "$PG" submit --run-id $R --unit U1 --key "$ks" --kind findings --file ../rr.findings.json 2>&1)
  ok "review-round: the key in a brief is accepted by plan-guard submit" eq "$(printf '%s\n' "$out" | sed -n 1p)" SUBMITTED
  # planted fault: without the conf line the generated file is in the diff
  printf 'QUALITY_HARD_GATE=off\n' > rr/.plan-guard.conf
  (cd rr && review-round --run-id $R --unit U1 --round 2 --lens correctness >/dev/null 2>&1)
  ok "review-round: without GENERATED_PATHS the generated file is in the diff (red)" grep -q 'gen/x.go' "$d/reviews/U1-r2.diff"
  ok "review-round: round 2 writes an interdiff" test -s "$d/reviews/U1-r1-to-r2.interdiff"
  ok "review-round: the interdiff names the file that changed between rounds" grep -q '^=== gen/x.go' "$d/reviews/U1-r1-to-r2.interdiff"
  ok "review-round: the interdiff leaves out files that did not change" eq "$(grep -c '^=== src/a.txt' "$d/reviews/U1-r1-to-r2.interdiff")" 0
  ok "review-round: a round 2 brief verifies the fixes" grep -q 'verifies the fixes' "$d/briefs/U1-r2-correctness.md"
  ok "review-round: independently inspect existing R8 proof" grep -q 'Inspect R8 evidence' "$d/briefs/U1-r2-correctness.md"
  ok "review-round: a round 2 brief points at the interdiff" grep -q 'U1-r1-to-r2.interdiff' "$d/briefs/U1-r2-correctness.md"
  (cd rr && review-round --run-id $R --unit U1 --round 3 --lens nonsense >/dev/null 2>&1); ok "review-round: an unknown lens is a usage error" eq "$?" 64
  (cd rr && review-round --run-id no-such --unit U1 --round 1 --lens ci >/dev/null 2>&1); ok "review-round: an unknown run is refused" eq "$?" 1
fi

# ---------------------------------------------------------------- quality-legs
if sel qlegs; then
  mkunit_repo "$tmp/ql" "GENERATED_PATHS=**/*.gen.ts"; R=run-ql
  printf 'export const x = 1;\n' > ql/src/api.gen.ts
  d="$SHIP_LOOP_RUNS_ROOT/$R/quality/U1"
  out=$(cd ql && quality-legs --run-id $R --unit U1 --rigor normal 2>&1); rc=$?
  ok "quality-legs: a unit whose only changed file is generated runs (green)" eq "$rc" 0
  ok "quality-legs: one summary line per leg" eq "$(printf '%s\n' "$out" | grep -cE '^(acceptance|mutation|dry|crap) ')" 4
  ok "quality-legs: the mutation leg says only generated files changed" has "$out" "only generated files changed"
  ok "quality-legs: no leg is a missing-coverage skip" lacks "$out" "coverage tooling missing"
  ok "quality-legs: each leg's .out and .json are saved" eq "$(ls "$d" | grep -cE '^(acceptance|mutation|dry|crap)\.(out|json)$')" 8
  ok "quality-legs: quality.json holds the sha" eq "$(jq -r .sha "$d/quality.json")" "$(git -C ql rev-parse HEAD)"
  ok "quality-legs: quality.json holds four legs" eq "$(jq '.legs | length' "$d/quality.json")" 4
  ok "quality-legs: quality.json is valid for plan-guard" python3 - "$PG" "$d/quality.json" <<'PYV'
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("pg", sys.argv[1]); pg = importlib.util.module_from_spec(spec); spec.loader.exec_module(pg)
errors = pg.validate_quality(json.load(open(sys.argv[2])))
sys.exit(1 if errors else 0)
PYV
  ok "quality-legs: it says it did not record" has "$out" "not recorded"
  ok "quality-legs: it recorded no quality round" eq "$(python3 "$PG" status --run-id $R | sed -n 2p | jq -r '.units.U1.quality_rounds // 0')" 0
  printf '[{"site":"src/a.go:3 a -> b","reason":"no test can tell"}]\n' > ql.eq
  (cd ql && quality-legs --run-id $R --unit U1 --rigor normal --legs dry --equivalents ../ql.eq >/dev/null 2>&1)
  ok "quality-legs: --equivalents goes into quality.json" eq "$(jq -r '.equivalents[0].reason' "$d/quality.json")" "no test can tell"
  ok "quality-legs: --legs picks the legs" eq "$(jq '.legs | length' "$d/quality.json")" 1
  # planted fault: a leg that errors (a unit the plan does not have)
  out=$(cd ql && quality-legs --run-id $R --unit U9 --rigor normal 2>&1); rc=$?
  ok "quality-legs: a leg that ends ERROR fails the call (red)" eq "$rc" 1
  ok "quality-legs: it names the leg that failed" has "$out" "ERROR"
  ok "quality-legs: it writes no quality.json for it" test ! -e "$SHIP_LOOP_RUNS_ROOT/$R/quality/U9/quality.json"
  (cd ql && quality-legs --run-id $R --unit U1 --rigor odd >/dev/null 2>&1); ok "quality-legs: an unknown rigor is a usage error" eq "$?" 64
fi

# ---------------------------------------------------------------- mine: tokens, context and cost
if sel minecost; then
  mkdir -p mc/s1/subagents
  ev() { # file id model input cache_creation cache_read output
    jq -nc --arg id "$2" --arg m "$3" --argjson i "$4" --argjson cc "$5" --argjson cr "$6" --argjson o "$7" \
      '{type:"assistant",timestamp:"2026-12-14T05:00:00Z",message:{id:$id,model:$m,content:[{type:"text",text:"x"}],usage:{input_tokens:$i,cache_creation_input_tokens:$cc,cache_read_input_tokens:$cr,output_tokens:$o}}}' >> "$1"
  }
  ev mc/s1.jsonl m1 claude-opus-5-5 10 1000 0 50
  ev mc/s1.jsonl m1 claude-opus-5-5 10 1000 0 50
  ev mc/s1.jsonl m2 claude-opus-5-5 20 0 1000 100
  ev mc/s1/subagents/agent-a.jsonl s1 claude-sonnet-5-5 100 0 0 1000
  ev mc/s1/subagents/agent-a.jsonl s2 mystery-model 5 0 0 5
  printf 'CACHE_READ_MULT=0.1\nCACHE_CREATE_MULT=1.25\nclaude-opus-5 10000 50000\nclaude-sonnet-5 2000 10000\n' > mc/prices.conf
  MINE_PRICES="$tmp/mc/prices.conf" mine --out mc/out mc/s1.jsonl mc/s1/subagents/agent-a.jsonl >/dev/null 2>&1
  row() { awk -F'\t' -v a="$1" -v c="$2" 'NR==1{for(i=1;i<=NF;i++)h[$i]=i; next} $1==a{print $h[c]}' mc/out/cost.tsv; }
  ok "mine cost: a message written twice is one turn" eq "$(row s1 turns)" 2
  ok "mine cost: input tokens are summed over turns" eq "$(row s1 input)" 30
  ok "mine cost: cache creation tokens" eq "$(row s1 cache_creation)" 1000
  ok "mine cost: cache read tokens" eq "$(row s1 cache_read)" 1000
  ok "mine cost: output tokens" eq "$(row s1 output)" 150
  ok "mine cost: the median context is input + cache per turn" eq "$(row s1 median_context)" 1010
  ok "mine cost: the max context" eq "$(row s1 max_context)" 1020
  # 30 x 10000 + 1000 x 10000 x 1.25 + 1000 x 10000 x 0.1 + 150 x 50000 = 21,300,000 / 1e6 = 21.30
  ok "mine cost: the cost comes from the price file" eq "$(row s1 cost_usd)" 21.30
  ok "mine cost: a top-level transcript is marked" eq "$(row s1 top_level)" 1
  ok "mine cost: a subagent transcript is not" eq "$(row agent-a top_level)" 0
  tot() { awk -F'\t' -v k="$1" '$1==k{print $2}' "$2/totals.tsv"; }
  ok "mine cost: the driver is the top-level session" eq "$(tot driver_agent mc/out)" s1
  ok "mine cost: a model with no price is unpriced, not free" eq "$(tot unpriced_tokens mc/out)" 10
  ok "mine cost: the report has a Cost section" grep -q '^## Cost' mc/out/report.md
  ok "mine cost: a driver share over 35% is a proposal" grep -q 'move work out of the driver' mc/out/report.md
  ev mc/s1/subagents/agent-b.jsonl s3 claude-sonnet-5-5 1000 0 0 1000000
  MINE_PRICES="$tmp/mc/prices.conf" mine --out mc/out2 mc/s1.jsonl mc/s1/subagents/agent-a.jsonl mc/s1/subagents/agent-b.jsonl >/dev/null 2>&1
  ok "mine cost: a driver under 35% proposes nothing (red for the rule)" eq "$(grep -c 'move work out of the driver' mc/out2/report.md)" 0
fi

# ---------------------------------------------------------------- brief-fill
if sel brieffill; then
  mkdir -p bf && printf 'ignored\n=== BRIEF ===\nHello {{WHO}}\n@@if loud\nLOUD {{WHO}}\n@@end\n@@if !loud\nquiet\n@@end\n{{FILES}}\n{{BODY}}\n' > bf/t.md
  : > bf/a.txt; : > bf/b.txt; printf 'line one\nline & two\\n\n' > bf/body.txt
  bfill() { brief-fill bf/t.md --out bf/o.md --set 'WHO=a&b' --list "FILES=$tmp/bf/*.txt" --file BODY=bf/body.txt "$@"; }
  out=$(bfill); ok "brief-fill: prints the output path" eq "$out" bf/o.md
  ok "brief-fill: a value with & is literal" grep -qF 'Hello a&b' bf/o.md
  ok "brief-fill: text before the BRIEF line is dropped" lacks "$(cat bf/o.md)" ignored
  ok "brief-fill: a negated block is kept without its flag" grep -qx quiet bf/o.md
  ok "brief-fill: a flag block is dropped without its flag" lacks "$(cat bf/o.md)" LOUD
  ok "brief-fill: --list gives sorted '- path' lines" eq "$(grep -c "^- $tmp/bf/[ab].txt$" bf/o.md)" 2
  ok "brief-fill: --file inserts the file" grep -qF 'line & two' bf/o.md
  ok "brief-fill: the output is mode 600" eq "$(stat -c %a bf/o.md)" 600
  bfill --flag loud >/dev/null
  ok "brief-fill: --flag keeps its block" grep -qF 'LOUD a&b' bf/o.md
  ok "brief-fill: --flag drops the negated block" lacks "$(cat bf/o.md)" quiet
  rm -f bf/o2.md
  out=$(brief-fill bf/t.md --out bf/o2.md --set WHO=x 2>&1); rc=$?
  ok "brief-fill: an unfilled placeholder is refused (red)" eq "$rc" 1
  ok "brief-fill: the refusal names it" has "$out" "unfilled FILES"
  ok "brief-fill: a refusal writes nothing" test ! -e bf/o2.md
  out=$(bfill --set EXTRA=1 2>&1); rc=$?
  ok "brief-fill: an option the template does not use is refused" eq "$rc" 1
  ok "brief-fill: the refusal names the unused option" has "$out" "unused option EXTRA"
  # the shipped templates fill, and end with the closing line
  R="$BIN/../../references"
  brief-fill "$R/takeover-brief.md" --out bf/tk.md --set UNIT=U1 --set RUN_ID=r --set RUN_DIR=/rd --set REPO=/x --set PACKET=p --set NOTE=n --set GUARD=g --set CHECKLIST=c --list "HISTORY=$tmp/bf/*.txt" >/dev/null
  ok "brief-fill: the takeover brief fills" grep -q 'U1 takeover' bf/tk.md
  ok "brief-fill: the takeover brief has no verify part" lacks "$(cat bf/tk.md)" 'verify review of the takeover'
  brief-fill "$R/takeover-brief.md" --out bf/vf.md --flag verify --set UNIT=U1 --set RUN_ID=r --set RUN_DIR=/rd --set REPO=/x --set PACKET=p --set NOTE=n --set GUARD=g --set DIFF=d --set KEY=k --set FINDINGS_FILE=f --list "HISTORY=$tmp/bf/*.txt" >/dev/null
  ok "brief-fill: the verify brief fills" grep -q 'verify review of the takeover' bf/vf.md
  ok "brief-fill: verify independently checks R8 evidence" grep -q 'Check R8 evidence' bf/vf.md
  brief-fill "$R/unit-orchestrator-brief.md" --out bf/uo.md --set UNIT=U1 --set RUN_ID=r --set RUN_DIR=/rd --set REPO=/x --set SHIP_UNIT=/s/ship-unit/SKILL.md --set SHIP_LOOP=/s/ship-loop >/dev/null
  for f in tk vf uo; do ok "brief-fill: the $f brief ends with the closing line" eq "$(tail -n 4 bf/$f.md | grep -c 'Return at most 15 lines')" 1; done
  ok "brief-fill: the review template ends with the closing line" grep -q '^Return at most 15 lines' "$R/review-brief.md"
  ok "brief-fill: the role skeletons carry the closing line" grep -q 'Return at most 15 lines' "$R/role-briefs.md"
  mkunit_repo "$tmp/lessons" "REVIEW_CHECKLIST=checks.md"
  cat > lessons/checks.md <<'ROWS'
- always check this
- builder paths (applies: web/**, src/**)
- claimed path (applies: shared/**/*.go)
- only direct children (applies: *.go)
- unrelated (applies: other/**)
ROWS
  printf '=== BRIEF ===\nBuild.\nReturn at most 15 lines.\n' > lessons/t.md
  (cd lessons && python3 "$PG" claim --run-id run-lessons --unit U1 --file shared/a.go >/dev/null)
  fill_role() { (cd lessons && brief-fill t.md --out "$1.md" --role "$1" --run-id run-lessons --unit U1); }
  for role in builder repair; do
    out=$(fill_role "$role" 2>&1); rc=$?
    ok "brief-fill: fills $role" eq "$rc" 0
    for row in 'always check this' 'builder paths' 'claimed path'; do
      ok "brief-fill: $role includes $row" grep -qF "$row" "lessons/$role.md"
    done
    ok "brief-fill: $role drops unrelated rows" lacks "$(cat "lessons/$role.md" 2>/dev/null)" unrelated
    ok "brief-fill: $role anchors single stars to a path segment" lacks "$(cat "lessons/$role.md" 2>/dev/null)" 'only direct children'
    ok "brief-fill: $role checks conformance" grep -q "assertion path:line" "lessons/$role.md"
    ok "brief-fill: $role targets distinct safeguards" grep -q "distinct critical safeguards" "lessons/$role.md"
    ok "brief-fill: $role budgets copies" grep -q "Charge all copies" "lessons/$role.md"
    ok "brief-fill: $role separates tooling" grep -q "independent CI review" "lessons/$role.md"
    ok "brief-fill: $role preserves closing line" eq "$(tail -1 "lessons/$role.md" 2>/dev/null)" "Return at most 15 lines."
  done
  (cd bf && brief-fill ../lessons/t.md --out proof.md --role builder --run-id fixture --unit U1 >/dev/null)
  ok "brief-fill: proof with no checklist" grep -q 'builder-check' bf/proof.md
  rm lessons/checks.md
  out=$(fill_role repair 2>&1); rc=$?
  ok "brief-fill: missing checklist refused and named" eq "$rc:$(grep -c 'checks.md' <<<"$out")" "1:1"
fi

if sel cpu && sel waitfor; then
  for c in cpu waitfor show replace mine breakred ship-commit standalone-check review-round quality-legs brief-fill; do "$BIN/$c" -h >/dev/null 2>&1; ok "$c -h exits 64" eq "$?" 64; done
fi
echo "tools-selftest: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
