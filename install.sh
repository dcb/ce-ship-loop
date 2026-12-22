#!/usr/bin/env bash
# Install the ship-loop skills for Claude Code or Codex, with what they need.
#
#   curl -fsSL https://raw.githubusercontent.com/dcb/ce-ship-loop/main/install.sh | bash
#
# In order:
#   1. the system commands the skills run (git, jq, flock, python3 3.9+, bash 4+):
#      installed with Homebrew when it is there; otherwise the package manager's
#      command is shown and, when there is a terminal to ask on, run with sudo
#      only after you say yes;
#   2. load the ship skills from a checkout or archive;
#   3. install Compound Engineering and the ship skills per harness. Existing skills
#      are moved to <skills folder>.bak/<name>-<time>;
#   4. the quality tools: mutator, crapper and dryer (github.com/unclebob) and
#      jscpd, at pinned commits whose digests are checked before anything is
#      unpacked. They need Python 3.11+; without it they are skipped, with the reason.
#
# Options:
#   --claude, --codex, --antigravity   select one harness instead of autodetecting
#   --no-tools      skip step 4
#   --no-plugin     skip Compound Engineering installation
#   --yes           install missing system packages without asking (sudo where needed)
#   --force         replace an installed controller even if it has commands this one lacks
#   --ref REF       a branch, tag or commit of the repository (default: main)
#   --dir DIR       override the selected harness's skills folder
#   -h, --help      a short summary
#
# The new process (`ship`) is installed on its own, beside all of the above, with no other option:
#   bash install.sh --version v2.0
#
# SHIP_LOOP_TARBALL=<file> installs from a local archive instead of downloading (for tests).
set -euo pipefail

REPO="dcb/ce-ship-loop"
SKILLS=(ship-loop ship-unit ship-models ship-plan root-fix)
CE_MARKETPLACE="EveryInc/compound-engineering-plugin"
CE_PLUGIN="compound-engineering@compound-engineering-plugin"
ref=""
harness=""
dir=""
tools=1 plugin=1 yes=0 force=0

usage() {
  cat <<'EOF'
install.sh [--claude | --codex | --antigravity] [--no-tools] [--no-plugin] [--yes] [--force] [--ref REF] [--dir DIR]
Installs for every detected Claude Code, Codex and Antigravity installation.
Use a harness flag to select just one. --dir overrides a single destination.
Existing skills are backed up. Installs the Compound Engineering plugin
and the quality tools (mutator, crapper, dryer, jscpd; need Python 3.11+).
Missing system commands (git, jq, flock, python3, bash 4+) are installed with
Homebrew, or with sudo after you say yes (--yes: without asking).

install.sh --version TAG
Installs that version of the new process (ship, ship-builder, ship-planner) for every
Claude Code account, Codex and Antigravity, beside the versions already there.
EOF
}
say() { printf 'ship-loop: %s\n' "$*"; }
warn() { printf 'ship-loop: WARNING: %s\n' "$*" >&2; }
die() { printf 'ship-loop: %s\n' "$*" >&2; exit 1; }

# ------------------------------------------------------------ one version of the new process
# ~/.local/share/ship/<tag>/ gets the files of that tag, read-only. A build keeps using the version it started with,
# so a folder that is there is never changed. A harness finds a skill by its name, of which there is only one: each
# skill folder gets a short text that sends the reader to the version of the build at hand. `ship` on the PATH is the
# newest version installed, and hands a call over to the build's own.
STUB_MARK="This is a signpost, written by install.sh. The instructions are kept per version, because a build keeps the version it started with."

skill_folders() {
  [ ! -d "$HOME/.claude" ] || echo "$HOME/.claude/skills"
  local account
  for account in "$HOME"/.claude?*/; do  # a further Claude account is a folder with a .claude.json of its own
    [ ! -f "$account.claude.json" ] || echo "${account}skills"
  done
  [ ! -d "${CODEX_HOME:-$HOME/.codex}" ] || echo "${CODEX_HOME:-$HOME/.codex}/skills"
  [ ! -d "$HOME/.gemini/config" ] || echo "$HOME/.gemini/config/skills"
}

stub() {  # stub <SKILL.md of a version> <skill name>: the header a harness reads, then the way to the text
  awk -v name="name: $2" 'NR == 1 && $0 != "---" { exit } { print } NR > 1 && $0 == "---" { whole = named && described; exit }
    $0 == name { named = 1 } /^[^ ]/ { open = /^description:/ }
    open && /^description: *["\047]?[^ |>"\047]|^ +[^ ]/ { described = 1 } END { exit !whole }' "$1" || return 1
  cat <<EOF

$STUB_MARK

1. Run \`ship status\` in the repository you work in, or \`ship --run RUN status\` if you were given a run. If it lists several
   runs, use the line of yours. If \`ship\` is not found, use \`~/.local/bin/ship\`.
2. It prints \`Instructions:\` and a folder, also when no run is open.
3. Read \`$2/SKILL.md\` in that folder in full and follow it. Paths in it start at its own folder. Read it again after
   your session was compressed and after \`ship upgrade\`.
EOF
}

install_version() {  # install_version <tag> <folder of this script>
  local version="$1" source="$2" root="$HOME/.local/share/ship" link="$HOME/.local/bin/ship"
  local target="$root/$1" stage="$root/.new/$1" commit edited newest name file line folders=()
  local names=(ship ship-builder ship-planner)
  [[ "$version" =~ ^v[0-9]+(\.[0-9]+)*$ ]] || die "a version is a tag such as v2.0, not '$version'"
  for name in git flock python3; do command -v "$name" >/dev/null || die "$name is required"; done
  python3 -c 'import tomllib' 2>/dev/null || die "Python 3.11 or newer is required"

  # Everything that can refuse comes before the first change.
  [ "$(git -C "$source" rev-parse --show-prefix 2>/dev/null || echo none)" = "" ] && [ -f "$source/ship/version.py" ] ||
    die "--version installs from a git checkout of the skills repository. Clone it and run its install.sh"
  edited="$(git -C "$source" status --porcelain --untracked-files=all)"
  [ -z "$edited" ] || die "$source has changes that are not committed, so nothing was installed. Commit them, or use a fresh clone:"$'\n'"$edited"
  commit="$(git -C "$source" rev-parse --verify --quiet "refs/tags/$version^{commit}")" || die "there is no tag $version in $source"
  local needed=(ship/{ship.py,version.py,hook.sh,checklist.md,briefs/review.md,briefs/fix-check.md}
    ship-models/{SKILL.md,scripts/ship-models.py} "${names[@]/%//SKILL.md}")
  for name in "${needed[@]}"; do
    git -C "$source" cat-file -e "$commit:$name" 2>/dev/null || die "$version has no $name, so it cannot be installed"
  done
  while IFS= read -r line; do folders+=("$line"); done < <(skill_folders)
  [ ${#folders[@]} -gt 0 ] || die "found no Claude Code, Codex or Antigravity in $HOME. Start one of them once, then install again"
  for line in "${folders[@]}"; do
    for name in "${names[@]}"; do
      file="$line/$name"
      # A folder without a SKILL.md is what an interrupted install leaves.
      if [ -L "$file" ] || [ -f "$file" ] || { [ -e "$file/SKILL.md" ] && ! grep -qF "$STUB_MARK" "$file/SKILL.md"; }; then
        die "$file is there already and is not from this installer, or its SKILL.md was edited. Move $file to a place outside $line, then install again"
      fi
    done
  done
  if [ -e "$link" ] || [ -L "$link" ]; then
    [[ "$(readlink "$link")" == "$root"/* ]] || die "$link is there already and is not from this installer. Move it away, then install again"
  fi

  mkdir -p "$root" "$(dirname "$link")"
  exec 9>"$root/install.lock"
  flock 9

  # Made in .new, where nothing looks for a version, and moved into place whole. Read-only comes last: the move needs write access.
  new="$root/.new"
  rm -rf "$new"
  trap 'rm -rf "$new"' EXIT
  mkdir -p "$stage"
  git -C "$source" archive --format=tar "$commit" -- ship ship-models "${names[@]:1}" ':(exclude)ship/tests' ':(exclude)*selftest*' |
    tar -xf - -C "$stage"
  for name in "${needed[@]}"; do
    [ -f "$stage/$name" ] || die "$version has no $name in its archive, so it cannot be installed. See export-ignore in .gitattributes"
  done
  for name in "${names[@]}"; do
    stub "$stage/$name/SKILL.md" "$name" >/dev/null ||
      die "$name/SKILL.md of $version does not begin with a header between two --- lines that has 'name: $name' and a description"
  done
  python3 "$source/ship/version.py" describe "$stage" "$commit"
  # Every call to `ship` starts in the newest version, so one that does not start would stop every build.
  line="$(PYTHONDONTWRITEBYTECODE=1 "$stage/ship/ship.py" --help 2>&1)" || die "$version does not start, so it was not installed: ${line##*$'\n'}"
  if [ -e "$target" ]; then
    line="$root/.edited/$version-$(date +%Y%m%d-%H%M%S)-$$"
    edited="$(python3 "$source/ship/version.py" repair "$stage" "$target" "$line")" || exit 1
    [ -z "$edited" ] || warn "these files of $version had been changed. They are restored, and what was there is in $line:"$'\n'"$edited"
    say "$version is already installed in $target"
  else
    mv "$stage" "$target"
    say "installed $version in $target"
  fi
  chmod -R a-w "$target"

  newest="$(python3 "$source/ship/version.py" newest "$root")"
  mkdir "$new/texts"
  for name in "${names[@]}"; do
    stub "$root/$newest/$name/SKILL.md" "$name" >"$new/texts/$name.md" || die "$newest was edited. Install $newest again to restore it"
  done
  python3 "$source/ship/version.py" connect "$root/$newest" "$new/texts" "${folders[@]}"
  line="$root/$newest/ship/ship.py"
  [ "$(readlink "$link")" = "$line" ] || { ln -s "$line" "$new/link"; mv -f "$new/link" "$link"; }
  say "\`ship\` starts $newest. The skills ${names[*]} are in: ${folders[*]}"
  [ "$(command -v ship)" = "$link" ] || warn "\`ship\` is not found as $link. Put $(dirname "$link") first on your PATH"
}

if [ "${1:-}" = --version ]; then
  [ $# -eq 2 ] || die "--version takes one tag and no other option, for example: bash install.sh --version v2.0"
  [ -f "${BASH_SOURCE[0]:-}" ] || die "--version needs a checkout of the skills repository. Clone it and run its install.sh"
  install_version "$2" "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  exit 0
fi

while [ $# -gt 0 ]; do
  case "$1" in
    --claude|--codex|--antigravity)
      [ -z "$harness" ] || die "choose one harness flag, or omit it to autodetect"
      harness="${1#--}"; shift ;;
    --no-tools) tools=0; shift ;;
    --no-plugin) plugin=0; shift ;;
    --yes|-y) yes=1; shift ;;
    --force) force=1; shift ;;
    --ref) [ $# -ge 2 ] || die "--ref needs a value"; ref="$2"; shift 2 ;;
    --dir) [ $# -ge 2 ] || die "--dir needs a value"; dir="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown option '$1' (try --help)" ;;
  esac
done
targets=()
if [ -n "$harness" ]; then
  targets=("$harness")
elif [ -n "$dir" ]; then
  # Preserve the original single-directory Claude installer behavior.
  targets=(claude)
else
  if command -v claude >/dev/null; then targets+=(claude); fi
  if command -v codex >/dev/null; then targets+=(codex); fi
  if command -v agy >/dev/null || command -v antigravity >/dev/null; then
    targets+=(antigravity)
  fi
fi
[ "${#targets[@]}" -gt 0 ] || die "no supported harness detected; select one with a harness flag"
custom_dir="$dir"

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

# ------------------------------------------------------------ 2. load the skills
work="$(mktemp -d)"
stage=""
trap 'rm -rf "$work" ${stage:+"$stage"}' EXIT

source_dir=""
if [ -n "${BASH_SOURCE[0]:-}" ]; then
  source_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi
if [ -z "${SHIP_LOOP_TARBALL:-}" ] && [ -z "$ref" ] && [ -n "$source_dir" ] && [ -f "$source_dir/ship-loop/SKILL.md" ]; then
  src="$source_dir"
else
  src="$work/src"
  if [ -n "${SHIP_LOOP_TARBALL:-}" ]; then
    cp "$SHIP_LOOP_TARBALL" "$work/src.tar.gz"
  else
    ref="${ref:-main}"
    url="https://codeload.github.com/$REPO/tar.gz/$ref"
    say "downloading $REPO at $ref"
    if command -v curl >/dev/null; then
      curl -fsSL "$url" -o "$work/src.tar.gz" || die "download failed: $url"
    else
      wget -qO "$work/src.tar.gz" "$url" || die "download failed: $url"
    fi
  fi
  mkdir -p "$src"
  tar -xzf "$work/src.tar.gz" -C "$src" --strip-components=1 || die "the archive could not be unpacked"
fi
for s in "${SKILLS[@]}"; do
  [ -f "$src/$s/SKILL.md" ] || die "the archive has no $s/SKILL.md; is --ref right?"
done

install_plugin() {
  if [ "$plugin" = 1 ]; then
    if [ "$harness" = codex ]; then
      command -v codex >/dev/null || { warn "codex is required to install Compound Engineering"; return 1; }
      if ! codex plugin marketplace list | awk '$1 == "compound-engineering-plugin" { found = 1 } END { exit !found }'; then
        codex plugin marketplace add "https://github.com/$CE_MARKETPLACE.git" || return 1
      fi
      codex plugin add "$CE_PLUGIN"
    elif [ "$harness" = antigravity ]; then
      if command -v agy >/dev/null; then
        state="$(agy plugin list --json | jq -r '
          [.[] | select(.name == "compound-engineering")] |
          if length == 0 then "missing" elif any(.enabled) then "enabled" else "disabled" end
        ')" || return 1
        case "$state" in
          enabled) say "Compound Engineering is already installed for Antigravity" ;;
          disabled) agy plugin enable compound-engineering ;;
          missing) agy plugin install "https://github.com/$CE_MARKETPLACE" ;;
        esac
      elif [ ! -f "$HOME/.gemini/config/plugins/compound-engineering/skills/ce-work/SKILL.md" ]; then
        warn "install Compound Engineering through Antigravity's plugin manager or the agy CLI"
        return 1
      fi
    elif ! command -v claude >/dev/null; then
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
}

# ------------------------------------------------------------ 3. install per harness
for harness in "${targets[@]}"; do
  case "$harness" in
    claude) dir="${CLAUDE_SKILLS_DIR:-$HOME/.claude/skills}" ;;
    codex) dir="${CODEX_HOME:-$HOME/.codex}/skills" ;;
    antigravity)
      dir="$HOME/.gemini/config/skills"
      # Refresh the existing ship-tools bundle in place to avoid duplicate skill names.
      if [ -f "$HOME/.gemini/config/plugins/ship-tools/skills/ship-loop/SKILL.md" ]; then
        dir="$HOME/.gemini/config/plugins/ship-tools/skills"
      fi
      ;;
  esac
  dir="${custom_dir:-$dir}"
  dir="${dir%/}"
  [ -n "$dir" ] || die "the skills directory cannot be /"
  say "installing for $harness"
  if ! install_plugin; then
    warn "Compound Engineering installation failed for $harness"
    plugin_failed=1
  fi

  mkdir -p "$dir"
  stamp="$(date +%Y%m%d-%H%M%S)-$$"
  # Stage the files on the same filesystem so each new directory moves in whole.
  stage="$dir.ship-loop-new-$stamp"
  mkdir -p "$stage"
  for s in "${SKILLS[@]}"; do cp -R "$src/$s" "$stage/$s"; done
  find "$stage" -type d -name __pycache__ -prune -exec rm -rf {} +
  chmod +x "$stage"/ship-loop/tools/bin/* "$stage"/ship-loop/scripts/*.sh "$stage"/ship-loop/scripts/*.py \
    "$stage"/ship-loop/tests/*.sh "$stage"/ship-loop/tools/scripts/* "$stage"/ship-models/scripts/* 2>/dev/null || true
  # An install from another checkout once replaced a newer controller with an older one unnoticed.
  # Refuse to drop controller commands unless the caller says so.
  pg_cmds() { grep -o 'add_parser("[a-z-]*"' "$1" 2>/dev/null | sed 's/.*("//; s/"$//' | sort -u; }
  if [ -f "$dir/ship-loop/scripts/plan-guard.py" ]; then
    lost="$(comm -23 <(pg_cmds "$dir/ship-loop/scripts/plan-guard.py") <(pg_cmds "$stage/ship-loop/scripts/plan-guard.py") | tr '\n' ' ')"
    if [ -n "$lost" ] && [ "$force" != 1 ]; then
      rm -rf "${stage:?}"; stage=""
      die "the installed controller in $dir has commands this one lacks: $lost(an older or different copy?). Nothing changed. Re-run with --force to replace it anyway."
    fi
    [ -n "$lost" ] && warn "replacing a controller that had: $lost(--force)"
  fi
  kept=()
  for s in "${SKILLS[@]}"; do
    if [ -e "$dir/$s" ] || [ -L "$dir/$s" ]; then
      mkdir -p "$dir.bak"
      mv "$dir/$s" "$dir.bak/$s-$stamp"
      kept+=("$dir.bak/$s-$stamp")
    fi
    mv "$stage/$s" "$dir/$s"
  done
  rmdir "$stage"
  stage=""
  for k in ${kept[@]+"${kept[@]}"}; do say "kept your existing $(basename "${k%-"$stamp"}") as $k"; done
  say "installed ${SKILLS[*]} into $dir"
  # The builder, reviewer and scout agents carry only the tools their role needs, so every
  # turn of theirs is smaller. Claude Code reads them from the agents folder beside the skills.
  if [ "$harness" = claude ] && [ -d "$dir/ship-loop/agents" ]; then
    agents="${CLAUDE_AGENTS_DIR:-$(dirname "$dir")/agents}"
    if mkdir -p "$agents" && cp "$dir"/ship-loop/agents/ship-*.md "$agents"/; then
      say "installed the ship agents into $agents"
    else
      warn "the ship agents were not installed into $agents"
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

done

say 'done. Start a new session and invoke /ship-loop (Claude Code or Antigravity) or $ship-loop (Codex)'
exit "${plugin_failed:-0}"
