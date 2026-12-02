# jq program of `mine`: one transcript file in, tab-separated rows out.
# Row kinds:  A<TAB>agent summary   C<TAB>one tool call
# The text of commands and refusal messages is normalized afterwards, in awk
# (_mine_norm.awk), so nothing raw is ever written to the output folder.
# Arguments: $agent $since (epoch) $refusal_re $timeout_re

def ts: if type == "string" and length >= 20 then
    ((.[0:19] + "Z" | fromdateiso8601)
     + (if .[19:20] == "." then ("0" + .[19:] | rtrimstr("Z") | tonumber) else 0 end))
  else null end;

def flat: gsub("[\t\r\n]+"; " ");
def resulttext: (.content // "") | if type == "array" then map(.text? // "") | join(" ") else tostring end;

# Test summary of a Bash result, read from the common runners' summary lines:
# {files: N or null, tests: N or null}. files: vitest, jest, cargo test
# targets, go packages; tests: pytest and PHPUnit (their summaries print tests,
# not files). Only numbers leave this function, never text.
def lastnum($re): [match($re; "g").captures[0].string | tonumber] | last;
def gocount: "(^|\n)(ok|FAIL)\\s+\\S+\\s+(\\(cached\\)|[0-9.]+s)";
def pyline: "(^|\n)(=+ )?\\d+ (passed|failed)[^\n]* in [0-9.]+s";
def testcount:
  . as $t
  | {files:
      (if ($t | contains("Test Files")) and ($t | test("Test Files\\s+[^\n]*\\(\\d+\\)")) then $t | lastnum("Test Files\\s+[^\n]*\\((\\d+)\\)")
       elif ($t | contains("Test Suites:")) and ($t | test("Test Suites:[^\n]*?(\\d+) total")) then $t | lastnum("Test Suites:[^\n]*?(\\d+) total")
       elif ($t | contains("test result:")) then [$t | match("(^|\n)\\s*test result:"; "g")] | length
       elif ($t | test(gocount)) then [$t | match(gocount; "g")] | length
       else null end),
     tests:
      (if ($t | contains(" in ")) and ($t | test(pyline)) then
         [$t | match(pyline; "g").string] | last | [match("(\\d+) (passed|failed)"; "g").captures[0].string | tonumber] | add
       elif ($t | contains("Tests:")) and ($t | test("Tests:\\s+\\d+")) then $t | lastnum("Tests:\\s+(\\d+)")
       elif ($t | test("OK \\(\\d+ tests?,")) then $t | lastnum("OK \\((\\d+) tests?,")
       else null end)};

(reduce (inputs | fromjson? | select(type == "object")) as $e (
  {first: null, last: null, gaps: 0, gapsec: 0, tok: 0, seen: {}, ctxseen: {}, pend: {}, rows: []};
  ($e.timestamp | ts) as $t
  | if $t != null and $t < $since then .
    else
      (if $t != null then
        (if .first == null then .first = $t else . end)
        | (if .last != null and ($t - .last) > 1800 then .gaps += 1 | .gapsec += ($t - .last) else . end)
        | .last = $t
       else . end)
      | if $e.type == "assistant" and ($e.message.content | type) == "array" then
          ($e.message.usage // {}) as $u
          | ($e.message.id // null) as $mid
          | (($u.input_tokens // 0) + ($u.cache_read_input_tokens // 0)
             + ($u.cache_creation_input_tokens // 0) + ($u.output_tokens // 0)) as $tk
          | (($u.input_tokens // 0) + ($u.cache_read_input_tokens // 0)) as $cx
          | (if $mid == null or (.seen[$mid] | not) then .tok += $tk | (if $mid != null then .seen[$mid] = true else . end) else . end)
          | reduce ($e.message.content[] | select(.type == "tool_use")) as $b (.;
              (if $mid != null and .ctxseen[$mid] then [null, null] else [$cx, $tk] end) as $m
              | (if $mid != null then .ctxseen[$mid] = true else . end)
              | .pend[$b.id] = {tool: $b.name, input: ($b.input // {}), start: $t, ctx: $m[0], tok: $m[1]})
        elif $e.type == "user" and ($e.message.content | type) == "array" then
          reduce ($e.message.content[] | select(.type == "tool_result")) as $r (.;
            (.pend[$r.tool_use_id]) as $p
            | if $p == null then . else
                ($r | resulttext | .[0:1000]) as $txt
                | (if $p.tool == "Bash" then ($r | resulttext | testcount) else {files: null, tests: null} end) as $tc
                | (($r.is_error // false) == true) as $err
                | ($p.tool == "Bash") as $isbash
                | ($err and ($txt | test($refusal_re))) as $ref
                | (($err or ($isbash and ($txt | length) < 400)) and ($txt | test($timeout_re))) as $tmo
                | .rows += [{
                    id: $r.tool_use_id, tool: $p.tool,
                    pattern: (if $isbash then ""
                              elif $p.tool == "Read" then (if ($p.input.offset // null) != null then "Read offset" else "Read" end)
                              else $p.tool end),
                    cmd: (if $isbash then ($p.input.command // "" | if type == "string" then .[0:20000] else "" end
                                          | gsub("[\t\r]"; " ") | split("\n") | join("\u0001")) else "" end),
                    start: $p.start, end: ($t // $p.start), err: $err, ref: $ref, tmo: $tmo,
                    file: (if $p.tool == "Read" then ($p.input.file_path // "") else "" end),
                    off: (if $p.tool == "Read" then ($p.input.offset // "") else "" end),
                    lim: (if $p.tool == "Read" then ($p.input.limit // "") else "" end),
                    ctx: $p.ctx, tok: $p.tok, tf: $tc.files, tt: $tc.tests,
                    rtxt: (if $ref then ($txt | .[0:300]) else "" end)
                  }]
                | del(.pend[$r.tool_use_id]) end)
        else . end
    end
)) as $s
| ($s.rows | length) as $n
| ($s.rows | map(select(.err)) | length) as $fails
| ($s.rows | map(select(.ref)) | length) as $refs
| ((($s.last // 0) - ($s.first // 0))) as $wall
| [("A", $agent, $n, $fails, $refs, $s.tok, $wall, $s.gaps, ($s.gapsec / 60 | floor))] | @tsv,
  ($s.rows[] | ["C", $agent, .id, .tool, .pattern, .cmd, .start, .end, (if .err then 1 else 0 end),
     (if .ref then 1 else 0 end), (if .tmo then 1 else 0 end), .file, .off, .lim, (.tok // ""), (.ctx // ""), .rtxt, (.tf // ""), (.tt // "")]
     | map(tostring | gsub("[\t\r\n]+"; " ") ) | join("\t"))
