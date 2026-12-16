# Aggregates a `cpu` jobs.tsv (label width start_epoch wall_seconds cpu_seconds
# cores_used) per label. Needs _mine_norm.awk (the label is normalized like any
# text, so no path, id or number of a label reaches the output). Rows out:
# label jobs wall_minutes width cpu_minutes cores_used max_cores_used over_jobs real_width
# cores_used is the CPU seconds over the wall seconds of all the label's jobs;
# real_width is the highest cores_used rounded up. over_jobs counts the jobs
# that used more than 1.5 x their width.
BEGIN { FS = "\t"; OFS = "\t" }
$1 == "label" || NF < 6 || $2 !~ /^[0-9]+$/ { next }
{
  l = text_norm($1); if (!(l in jobs)) order[++nl] = l
  jobs[l]++; wall[l] += $4; cpu[l] += $5
  if ($2 > width[l]) width[l] = $2
  if ($6 > mx[l]) mx[l] = $6
  if ($6 > 1.5 * $2) over[l]++
}
END {
  for (i = 1; i <= nl; i++) {
    l = order[i]; rw = int(mx[l]); if (rw < mx[l]) rw++
    printf "%s\t%d\t%.1f\t%d\t%.1f\t%.2f\t%.2f\t%d\t%d\n", l, jobs[l], wall[l] / 60, width[l], cpu[l] / 60, (wall[l] > 0 ? cpu[l] / wall[l] : 0), mx[l], over[l] + 0, rw
  }
}
