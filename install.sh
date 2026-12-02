#!/usr/bin/env bash
# Install the ship-loop skills for Claude Code, with what they need.
#
#   curl -fsSL https://raw.githubusercontent.com/dcb/ce-ship-loop/main/install.sh | bash
#
# In order:
#   1. the system commands the skills run (git, jq, flock, python3 3.9+, bash 4+):
#      installed with Homebrew when it is there; otherwise the package manager's
#      command is shown and, when there is a terminal to ask on, run with sudo
#      only after you say yes;
#   2. the skills ship-loop, ship-unit, ship-models and root-fix, into your skills
#      folder. A folder of the same name already there is moved to
#      <skills folder>.bak/<name>-<time>, never overwritten;
#   3. the compound-engineering Claude Code plugin (ce-plan, ce-work, ce-compound),
#      through the `claude` command, when it is missing or disabled;
#   4. the quality tools: mutator, crapper and dryer (github.com/unclebob) and
#      jscpd, at pinned commits whose digests are checked before anything is
#      unpacked. They need Python 3.11+; without it they are skipped, with the reason.
#
# Options:
#   --no-tools      skip step 4
#   --no-plugin     skip step 3
#   --yes           install missing system packages without asking (sudo where needed)
#   --ref REF       a branch, tag or commit of the repository (default: main)
#   --dir DIR       the skills folder (default: $CLAUDE_SKILLS_DIR, else ~/.claude/skills)
#   -h, --help      a short summary
#
# SHIP_LOOP_TARBALL=<file> installs from a local archive instead of downloading (for tests).
set -euo pipefail

REPO="dcb/ce-ship-loop"
SKILLS=(ship-loop ship-unit ship-models root-fix)
CE_MARKETPLACE="EveryInc/compound-engineering-plugin"
CE_PLUGIN="compound-engineering@compound-engineering-plugin"
ref="main"
dir="${CLAUDE_SKILLS_DIR:-$HOME/.claude/skills}"
tools=1 plugin=1 yes=0

usage() {
  cat <<'EOF'
install.sh [--no-tools] [--no-plugin] [--yes] [--ref REF] [--dir DIR]
Installs the ship-loop skills into ~/.claude/skills (existing ones are moved to
~/.claude/skills.bak/<name>-<time>), the compound-engineering plugin if missing,
and the quality tools (mutator, crapper, dryer, jscpd; need Python 3.11+).
Missing system commands (git, jq, flock, python3, bash 4+) are installed with
Homebrew, or with sudo after you say yes (--yes: without asking).
EOF
}
say() { printf 'ship-loop: %s\n' "$*"; }
warn() { printf 'ship-loop: WARNING: %s\n' "$*" >&2; }
die() { printf 'ship-loop: %s\n' "$*" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --no-tools) tools=0; shift ;;
    --no-plugin) plugin=0; shift ;;
    --yes|-y) yes=1; shift ;;
    --ref) [ $# -ge 2 ] || die "--ref needs a value"; ref="$2"; shift 2 ;;
    --dir) [ $# -ge 2 ] || die "--dir needs a value"; dir="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown option '$1' (try --help)" ;;
  esac
done
dir="${dir%/}"
for cmd in tar mkdir mv cp; do command -v "$cmd" >/dev/null || die "$cmd is required"; done

# ------------------------------------------------------------ 1. system commands
# Ask on the terminal even when this script arrives through a pipe (stdin is the script).
ask() {
  [ "$yes" = 1 ] && return 0
  [ -r /dev/tty ] && [ -w /dev/tty ] || return 1
  local answer
  printf 'ship-loop: %s [y/N] ' "$1" >/dev/tty
  read -r answer </dev/tty || return 1
  case "$answer" in y|Y|yes|YES) return 0 ;; *) return 1 ;; esac
}

bash_ok() { local b; b="$(command -v bash)" && "$b" -c '[ "${BASH_VERSINFO[0]}" -ge 4 ]'; }
python_ok() { command -v python3 >/dev/null && python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)'; }

missing_commands() {  # prints the package names still missing, by generic name
  local m=()
  command -v git >/dev/null || m+=(git)
  command -v jq >/dev/null || m+=(jq)
  command -v flock >/dev/null || m+=(flock)
  command -v curl >/dev/null || command -v wget >/dev/null || m+=(curl)
  python_ok || m+=(python3)
  bash_ok || m+=(bash)
  printf '%s\n' ${m[@]+"${m[@]}"}
}

install_command() {  # install_command <generic names...>: the command for this machine, or nothing
  local pm="" names=() n sudo=""
  [ "$(id -u)" = 0 ] || sudo="sudo "
  if command -v brew >/dev/null; then pm=brew; sudo=""
  elif command -v apt-get >/dev/null; then pm=apt
  elif command -v dnf >/dev/null; then pm=dnf
  elif command -v yum >/dev/null; then pm=yum
  elif command -v pacman >/dev/null; then pm=pacman
  elif command -v zypper >/dev/null; then pm=zypper
  elif command -v apk >/dev/null; then pm=apk
  else return 0; fi
  for n in "$@"; do
    case "$pm:$n" in
      brew:flock) names+=(flock) ;;
      *:flock) names+=(util-linux) ;;
      apt:python3|dnf:python3|yum:python3|zypper:python3|apk:python3) names+=(python3) ;;
      pacman:python3|brew:python3) names+=(python) ;;
      *) names+=("$n") ;;
    esac
  done
  case "$pm" in
    brew) echo "brew install ${names[*]}" ;;
    apt) echo "${sudo}apt-get update && ${sudo}apt-get install -y ${names[*]}" ;;
    dnf|yum) echo "${sudo}$pm install -y ${names[*]}" ;;
    pacman) echo "${sudo}pacman -S --needed --noconfirm ${names[*]}" ;;
    zypper) echo "${sudo}zypper install -y ${names[*]}" ;;
    apk) echo "${sudo}apk add ${names[*]}" ;;
  esac
}

mapfile_missing() {
  missing=()
  local l
  while IFS= read -r l; do
    if [ -n "$l" ]; then missing+=("$l"); fi
  done < <(missing_commands)
}
mapfile_missing
if [ ${#missing[@]} -gt 0 ]; then
  cmd="$(install_command "${missing[@]}")"
  if [ -z "$cmd" ]; then
    warn "missing: ${missing[*]}; no package manager found here, so install them yourself"
  elif [[ "$cmd" == brew* ]] || ask "missing: ${missing[*]}. Run: $cmd ?"; then
    say "installing ${missing[*]}: $cmd"
    bash -c "$cmd" || warn "the install command failed; the skills need: ${missing[*]}"
  else
    warn "missing: ${missing[*]}. Install them with: $cmd"
  fi
  mapfile_missing
  [ ${#missing[@]} -eq 0 ] || warn "still missing: ${missing[*]} (the skills will not run fully without them)"
fi
command -v curl >/dev/null || command -v wget >/dev/null || die "curl or wget is required to download"

# ------------------------------------------------------------ 2. the skills
work="$(mktemp -d)"
stage=""
trap 'rm -rf "$work" ${stage:+"$stage"}' EXIT

if [ -n "${SHIP_LOOP_TARBALL:-}" ]; then
  cp "$SHIP_LOOP_TARBALL" "$work/src.tar.gz"
else
  url="https://codeload.github.com/$REPO/tar.gz/$ref"
  say "downloading $REPO at $ref"
  if command -v curl >/dev/null; then
    curl -fsSL "$url" -o "$work/src.tar.gz" || die "download failed: $url"
  else
    wget -qO "$work/src.tar.gz" "$url" || die "download failed: $url"
  fi
fi
mkdir -p "$work/src"
tar -xzf "$work/src.tar.gz" -C "$work/src" --strip-components=1 || die "the archive could not be unpacked"
for s in "${SKILLS[@]}"; do
  [ -f "$work/src/$s/SKILL.md" ] || die "the archive has no $s/SKILL.md; is --ref right?"
done

mkdir -p "$dir"
stamp="$(date +%Y%m%d-%H%M%S)"
# Copied next to the skills folder first (same filesystem), then each skill is
# swapped in by a rename: an interrupted install never leaves one half-copied or missing.
stage="$dir.ship-loop-new-$stamp"
mkdir -p "$stage"
for s in "${SKILLS[@]}"; do cp -R "$work/src/$s" "$stage/$s"; done
chmod +x "$stage"/ship-loop/tools/bin/* "$stage"/ship-loop/scripts/*.sh "$stage"/ship-loop/scripts/*.py \
  "$stage"/ship-loop/tests/*.sh "$stage"/ship-loop/tools/scripts/* "$stage"/ship-models/scripts/* 2>/dev/null || true
kept=()
for s in "${SKILLS[@]}"; do
  if [ -e "$dir/$s" ]; then
    mkdir -p "$dir.bak"
    mv "$dir/$s" "$dir.bak/$s-$stamp"
    kept+=("$dir.bak/$s-$stamp")
  fi
  mv "$stage/$s" "$dir/$s"
done
for k in ${kept[@]+"${kept[@]}"}; do say "kept your existing $(basename "${k%-"$stamp"}") as $k"; done
say "installed ${SKILLS[*]} into $dir"

# ------------------------------------------------------------ 3. the compound-engineering plugin
if [ "$plugin" = 1 ]; then
  if ! command -v claude >/dev/null; then
    warn "the claude command is not on PATH, so the compound-engineering plugin was not checked. Install it from Claude Code:"
    warn "  claude plugin marketplace add $CE_MARKETPLACE && claude plugin install $CE_PLUGIN --scope user"
  else
    state="$(claude plugin list --json 2>/dev/null | jq -r --arg id "$CE_PLUGIN" \
      '[.[] | select(.id == $id)] | if length == 0 then "missing" elif any(.enabled) then "enabled" else "disabled" end' 2>/dev/null || echo unknown)"
    case "$state" in
      enabled) say "the compound-engineering plugin is already installed" ;;
      disabled)
        say "enabling the compound-engineering plugin"
        claude plugin enable "$CE_PLUGIN" >/dev/null || warn "could not enable it; run: claude plugin enable $CE_PLUGIN" ;;
      *)
        say "installing the compound-engineering plugin ($CE_MARKETPLACE)"
        if ! claude plugin marketplace list --json 2>/dev/null | jq -e '.[] | select(.name == "compound-engineering-plugin")' >/dev/null 2>&1; then
          claude plugin marketplace add "$CE_MARKETPLACE" >/dev/null || warn "could not add the marketplace $CE_MARKETPLACE"
        fi
        claude plugin install "$CE_PLUGIN" --scope user >/dev/null \
          || warn "could not install it; run: claude plugin marketplace add $CE_MARKETPLACE && claude plugin install $CE_PLUGIN --scope user" ;;
    esac
  fi
fi

# ------------------------------------------------------------ 4. the quality tools
if [ "$tools" = 1 ]; then
  say "installing the quality tools (mutator, crapper, dryer) at their pinned commits"
  SKILL_ROOT="$dir" bash "$dir/ship-loop/tools/scripts/tools-sync.sh" sync \
    || warn "the quality tools did not install; retry with: SKILL_ROOT=\"$dir\" bash \"$dir/ship-loop/tools/scripts/tools-sync.sh\""
  if python_ok; then
    say "installing jscpd (duplication in PHP and JavaScript) at its pinned version"
    SKILL_ROOT="$dir" python3 "$dir/ship-loop/tools/scripts/jscpd-sync.py" \
      || warn "jscpd did not install; retry with: SKILL_ROOT=\"$dir\" python3 \"$dir/ship-loop/tools/scripts/jscpd-sync.py\""
  fi
fi

say "done. Restart Claude Code, then run /ship-loop on a plan"
