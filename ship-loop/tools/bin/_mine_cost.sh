#!/usr/bin/env bash
# Sourced by `mine`: tokens, turns, context and estimated cost from the
# transcripts' usage fields. Uses: out list since here; writes cost.tsv,
# cost_models.tsv, turns.tsv(temporary) and cost lines in totals.tsv.
prices="${MINE_PRICES:-$here/../prices.conf}"
turns="$out/.turns.tsv"; : > "$turns"
while IFS= read -r f; do
  a=$(basename "$f" .jsonl); is_top=1
  case "$f" in */subagents/*) is_top=0 ;; esac
  jq -n -R -r --arg agent "$a" --argjson top "$is_top" --argjson since "$since" -f "$here/_mine.cost.jq" "$f" 2>/dev/null
done < "$list" >> "$turns"

awk -F'\t' -v OFS='\t' -v prices="$prices" -v agents_out="$out/cost.tsv" -v models_out="$out/cost_models.tsv" -v tot="$out/totals.tsv" -v price_note="$out/.price_note" '
  function median(arr, n,   i, j, t) { # insertion sort of arr[1..n], then the middle
    for (i = 2; i <= n; i++) { t = arr[i]; for (j = i - 1; j >= 1 && arr[j] > t; j--) arr[j + 1] = arr[j]; arr[j + 1] = t }
    return n ? arr[int((n + 1) / 2)] : 0 }
  function price(model,   p, best, bl) { best = ""; bl = -1
    for (p in pin) if (index(model, p) == 1 && length(p) > bl) { best = p; bl = length(p) }
    return best }
  BEGIN {
    crm = 0.1; ccm = 1.25
    while ((getline line < prices) > 0) {
      if (line ~ /^[ \t]*(#|$)/) continue
      if (line ~ /^CACHE_READ_MULT=/) { sub(/^[^=]*=/, "", line); crm = line + 0; continue }
      if (line ~ /^CACHE_CREATE_MULT=/) { sub(/^[^=]*=/, "", line); ccm = line + 0; continue }
      n = split(line, f, /[ \t]+/); if (n >= 3 && f[2] ~ /^[0-9.]+$/) { pin[f[1]] = f[2] + 0; pout[f[1]] = f[3] + 0 }
    }
  }
  { ag = $1; top[ag] = $2; m = $3
    turns[ag]++; ctx = $8; nctx[ag]++; c[ag, nctx[ag]] = ctx; if (ctx > maxc[ag]) maxc[ag] = ctx
    key = ag SUBSEP m; in_[key] += $4; cc[key] += $5; cr[key] += $6; out_[key] += $7; seenm[key] = 1; if (index(agm[ag], m) == 0) agm[ag] = agm[ag] (agm[ag] == "" ? "" : ",") m
    mt[m]++; min_[m] += $4; mcc[m] += $5; mcr[m] += $6; mout[m] += $7; if (!((m, ag) in ma)) { ma[m, ag] = 1; mag[m]++ }
    all[ag] = 1 }
  END {
    print "agent", "top_level", "models", "turns", "input", "cache_creation", "cache_read", "output", "median_context", "max_context", "cost_usd" > agents_out
    print "model", "agents", "turns", "input", "cache_creation", "cache_read", "output", "cost_usd", "priced" > models_out
    for (k in seenm) { split(k, q, SUBSEP); ag = q[1]; m = q[2]; p = price(m)
      if (p == "") { unpriced[m] = 1; unp_tok += in_[k] + cc[k] + cr[k] + out_[k]; continue }
      cost = (in_[k] * pin[p] * (1) + cc[k] * pin[p] * ccm + cr[k] * pin[p] * crm + out_[k] * pout[p]) / 1e6
      acost[ag] += cost; mcost[m] += cost; total += cost }
    best = ""; bestc = -1
    for (ag in all) {
      n = nctx[ag]; for (i = 1; i <= n; i++) tmp[i] = c[ag, i]
      med = median(tmp, n)
      ai = ac = ao = ar = 0
      for (k in seenm) { split(k, q, SUBSEP); if (q[1] == ag) { ai += in_[k]; ac += cc[k]; ar += cr[k]; ao += out_[k] } }
      printf "%s\t%d\t%s\t%d\t%d\t%d\t%d\t%d\t%d\t%d\t%.2f\n", ag, top[ag], agm[ag], turns[ag], ai, ac, ar, ao, med, maxc[ag], acost[ag] > agents_out
      if (top[ag] == 1 && acost[ag] + 0 > dcost) { dcost = acost[ag]; dag = ag }
      if (acost[ag] + 0 > bestc) { bestc = acost[ag] + 0; best = ag }
      nag++
    }
    if (dag == "") { dag = best; dcost = bestc + 0; dsrc = "largest" } else dsrc = "top-level"
    for (m in mt) { p = price(m)
      printf "%s\t%d\t%d\t%d\t%d\t%d\t%d\t%.2f\t%s\n", m, mag[m], mt[m], min_[m], mcc[m], mcr[m], mout[m], mcost[m], (p == "" ? "no" : "yes") > models_out }
    # the driver: its turns, median context, share of the cost
    dturns = 0; dmed = 0
    if (dag != "") { dturns = turns[dag]; n = nctx[dag]; for (i = 1; i <= n; i++) tmp2[i] = c[dag, i]; dmed = median(tmp2, n) }
    printf "cost_usd\t%.2f\n", total >> tot
    printf "driver_agent\t%s\n", dag >> tot
    printf "driver_source\t%s\n", dsrc >> tot
    printf "driver_cost_usd\t%.2f\n", dcost >> tot
    printf "driver_share_pct\t%.0f\n", (total > 0 ? 100 * dcost / total : 0) >> tot
    printf "driver_turns\t%d\n", dturns >> tot
    printf "driver_median_context\t%d\n", dmed >> tot
    printf "unpriced_tokens\t%d\n", unp_tok + 0 >> tot
    for (m in unpriced) printf "%s ", m > price_note
  }' "$turns"
rm -f "$turns"
# sorted by cost, so the report shows the top rows
{ head -1 "$out/cost.tsv"; tail -n +2 "$out/cost.tsv" | sort -t$'\t' -k11,11nr -k1,1; } > "$out/.cost.sorted" && mv "$out/.cost.sorted" "$out/cost.tsv"
{ head -1 "$out/cost_models.tsv"; tail -n +2 "$out/cost_models.tsv" | sort -t$'\t' -k8,8nr -k1,1; } > "$out/.cm.sorted" && mv "$out/.cm.sorted" "$out/cost_models.tsv"
