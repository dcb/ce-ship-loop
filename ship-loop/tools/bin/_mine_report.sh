#!/usr/bin/env bash
# Sourced by `mine`: writes $out/report.md from the tables in $out.
# Uses: out top min_agents min_minutes compare median nagents since

tot() { awk -F'\t' -v k="$1" '$1 == k {print $2}' "$out/totals.tsv"; }

# tsv_table FILE K [COLUMN...]: the first K rows of a table as markdown
tsv_table() {
  local file="$1" k="$2"; shift 2
  awk -F'\t' -v k="$k" '
    function esc(s) { gsub(/\|/, "\\|", s); return s }
    NR == 1 { nf = NF; line = "|"; sep = "|"; for (i = 1; i <= NF; i++) { line = line " " $i " |"; sep = sep "---|" } print line; print sep; next }
    NR - 1 <= k { line = "|"; for (i = 1; i <= nf; i++) line = line " " esc($i) " |"; print line }' "$file"
}

# proposals: one line per finding that crosses a threshold
proposals() {
  awk -F'\t' -v ma="$min_agents" -v mm="$min_minutes" -v med="$median" '
    function action(p) { return (p ~ /(^| \| |>> )sleep( |$)/) ? "run it in the background with waitfor" : "make a tool" }
    NR > 1 && $2 == "Bash" && ($3 >= ma || $6 >= mm) {
      printf "- **%s**: pattern `%s`: agents %d, calls %d, minutes %.1f, context tokens %d (%d calls x %d)\n", action($1), $1, $3, $4, $6, $4 * med, $4, med }' "$out/patterns.tsv"
  awk -F'\t' -v ma="$min_agents" -v mm="$min_minutes" -v med="$median" '
    function action(p) { return (p ~ /(^| \| |>> )sleep( |$)/) ? "run it in the background with waitfor" : "make a tool" }
    NR > 1 && ($3 >= ma || $5 >= mm) {
      printf "- **%s**: sequence `%s`: agents %d, calls %d, minutes %.1f, context tokens %d (%d calls x %d)\n", action($1), $1, $3, $4, $5, $4 * med, $4, med }' "$out/sequences.tsv"
  awk -F'\t' -v ma="$min_agents" -v med="$median" '
    NR > 1 && $2 >= ma {
      printf "- **%s**: refusal `%s`: agents %d, calls %d, minutes -, context tokens %d (%d calls x %d)\n", ($3 >= 2 * $2 ? "make the hook rewrite the call" : "fix the brief"), $1, $2, $3, $3 * med, $3, med }' "$out/refusals.tsv"
  local sc sa sm pc pa pm tc ta tm re ra
  sc=$(tot sleep_calls); sa=$(tot sleep_agents); sm=$(tot sleep_minutes)
  pc=$(tot poll_calls); pa=$(tot poll_agents); pm=$(tot poll_minutes)
  tc=$(tot timeout_calls); ta=$(tot timeout_agents); tm=$(tot timeout_minutes)
  re=$(tot reread_extra); ra=$(tot reread_agents)
  echo "- **run it in the background with waitfor**: waiting with sleep: agents $sa, calls $sc, minutes $sm, context tokens $((sc * median))"
  echo "- **run it in the background with waitfor**: the same file read again with cat or tail 3 or more times by one agent: agents $pa, calls $pc, minutes $pm, context tokens $((pc * median))"
  echo "- **run it in the background with waitfor**: calls ended by a time limit: agents $ta, calls $tc, minutes $tm, context tokens $((tc * median))"
  echo "- **fix the brief**: the same file range read twice by one agent: agents $ra, extra reads $re, context tokens $((re * median))"
}

{
  echo "# Transcript mining report"
  echo
  echo "Transcripts: $(tot agents) agents. Generated $(date -u +%Y-%m-%dT%H:%M:%SZ).${compare:+ Compared with \`$compare\`.}"
  echo
  echo "## Totals"
  echo
  echo "| measure | value |"
  echo "|---|---|"
  for k in agents calls failures refusals tokens wall_hours idle_gaps idle_minutes median_context_tokens sleep_calls timeout_calls reread_extra; do
    echo "| $k | $(tot $k) |"
  done
  echo
  echo "Median context per tool call (input + cache read tokens of the assistant line): $median tokens. Every cost below is calls times this median."
  echo
  echo "## Patterns (top $top by calls)"
  echo
  tsv_table "$out/patterns.tsv" "$top"
  echo
  echo "## Sequences of Bash patterns (top $top by calls)"
  echo
  tsv_table "$out/sequences.tsv" "$top"
  echo
  echo "## Refusals (top $top by agents)"
  echo
  tsv_table "$out/refusals.tsv" "$top"
  echo
  echo "## Files read again (top $top)"
  echo
  tsv_table "$out/rereads.tsv" "$top"
  echo
  echo "## Agents (top $top by tokens)"
  echo
  { head -1 "$out/agents.tsv"; tail -n +2 "$out/agents.tsv" | sort -t$'\t' -k5,5nr; } > "$out/.agents.sorted"
  tsv_table "$out/.agents.sorted" "$top"
  rm -f "$out/.agents.sorted"
  echo
  echo "## Proposals"
  echo
  echo "Thresholds: used by at least $min_agents agents, or costing at least $min_minutes minutes."
  echo
  proposals
} > "$out/report.md"
