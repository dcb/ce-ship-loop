# Splits the jq stream of `mine` into agents.tsv and calls.tsv rows, and does
# the text normalization (see _mine_norm.awk). Input rows:
#   A <agent> ...                     agent summary, passed through
#   C agent id tool pattern cmd start end err ref tmo file off lim tok ctx rtxt tf tt
# Output calls.tsv columns: agent id tool pattern head start end error refusal
# timeout file offset limit tokens context refusal_message polled_file test_files tests
BEGIN { FS = "\t"; OFS = "\t" }
$1 == "A" { print substr($0, 3) >> agents; next }
$1 == "C" {
  tool = $4; pat = $5; head = ""; wf = ""; rmsg = ""
  if (tool == "Bash") { c = clean($6); pat = cmd_pattern(c); head = head_clean(c); wf = polled_file(c) }
  if ($10 == 1) rmsg = text_norm($17)
  print $2, $3, tool, pat, head, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, rmsg, wf, $18, $19 >> calls
}
