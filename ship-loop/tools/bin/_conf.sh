#!/usr/bin/env bash
# Shared configuration for the ship-loop helper commands (sourced, not run).
#
# Configuration comes from KEY=VALUE lines in `.plan-guard.conf` at the git top
# level of the current directory (if there is one). An environment variable of
# the same name always wins. Lines that are empty or start with # are ignored;
# a value may be wrapped in one pair of single or double quotes. The file is
# parsed, never executed.

conf_load() {
  local top file line key val
  top=$(git rev-parse --show-toplevel 2>/dev/null) || return 0
  file="$top/.plan-guard.conf"
  [ -f "$file" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line#"${line%%[![:space:]]*}"}"
    case "$line" in ''|'#'*) continue ;; esac
    key="${line%%=*}"
    [ "$key" = "$line" ] && continue
    key="${key%"${key##*[![:space:]]}"}"
    [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    val="${line#*=}"
    val="${val#"${val%%[![:space:]]*}"}"
    val="${val%"${val##*[![:space:]]}"}"
    case "$val" in
      \"*\") val="${val#\"}"; val="${val%\"}" ;;
      \'*\') val="${val#\'}"; val="${val%\'}" ;;
    esac
    # an environment variable of the same name wins (even when set to empty)
    if [ -z "${!key+x}" ]; then
      export "$key=$val"
    fi
  done < "$file"
}
conf_load

# SCRATCH_DIR: where the run's temporary files go. Exported as TMPDIR, so this tool and every
# command it starts (mktemp, go, bun, git worktrees) write there, not to a small system /tmp.
if [ -n "${SCRATCH_DIR:-}" ]; then mkdir -p "$SCRATCH_DIR" && export TMPDIR="$SCRATCH_DIR"; fi

# Print the leading comment block of the calling script (its usage text) to
# stderr and exit 64. Usage: usage_exit "$0"
usage_exit() {
  awk 'NR==1{next} /^#/{sub(/^# ?/,""); print; next} {exit}' "$1" >&2
  exit 64
}

# Print the path of the tree lock, <git common dir>/ship-tree.lock, or nothing
# outside a git repository. Whoever changes shared files for a moment (breakred)
# holds it exclusively; whoever reads the tree for a check holds it shared:
#   flock -s <lock> CMD
tree_lock_path() {
  local d
  d=$(git rev-parse --git-common-dir 2>/dev/null) || return 0
  d=$(cd "$d" 2>/dev/null && pwd -P) || return 0
  printf '%s/ship-tree.lock' "$d"
}

# The controller beside these tools, and a run's directory (same default as the
# controller's runs_root). Used by ship-commit, review-round and quality-legs.
tools_home() { cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/../.." && pwd; }
plan_guard() { python3 "$(tools_home)/scripts/plan-guard.py" "$@"; }
run_dir() { printf '%s/%s' "${SHIP_LOOP_RUNS_ROOT:-/tmp/ship-loop-$(id -u)}" "$1"; }
# Second line of a controller answer (the JSON), then a jq filter.
pg_json() { jq -r "$1" 2>/dev/null; }
