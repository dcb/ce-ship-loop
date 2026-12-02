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

# Print the leading comment block of the calling script (its usage text) to
# stderr and exit 64. Usage: usage_exit "$0"
usage_exit() {
  awk 'NR==1{next} /^#/{sub(/^# ?/,""); print; next} {exit}' "$1" >&2
  exit 64
}
