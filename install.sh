#!/usr/bin/env bash
# Install the skills that build a plan with AI agents, and the `ship` command they use, for every Claude Code account, Codex and
# Antigravity in your home folder.
#
#   bash install.sh                  the newest version in this checkout
#   bash install.sh --version v2.1   that version
#
# Run it from a git checkout of this repository. It needs Python 3.11 or newer, git and flock.
#
# ~/.local/share/ship/<version>/ gets the files of that version, read-only. A build keeps using the version it started with, so a
# folder that is there is never changed. A harness finds a skill by its name, of which there is only one: each skill folder gets a
# short text that sends the reader to the version of the build at hand. `ship` on the PATH is the newest version installed, and
# hands a call over to the build's own.
set -euo pipefail

SKILLS=(ship-loop ship-plan ship-builder ship-models root-fix)
ANYWHERE=(ship-models root-fix)  # used outside a build too, so their text names the newest version instead of asking `ship`
EARLIER=(ship ship-planner)  # names our texts had in v2.0. `ship-unit` is from before that

usage() {
  sed -n '2,/^set /{/^set /d;s/^# \{0,1\}//;p}' "${BASH_SOURCE[0]}"
}
say() { printf 'ship-loop: %s\n' "$*"; }
warn() { printf 'ship-loop: WARNING: %s\n' "$*" >&2; }
die() { printf 'ship-loop: %s\n' "$*" >&2; exit 1; }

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

stub() {  # stub <folder of a version> <skill name> [<version>]: the header a harness reads, then the way to the text
  awk -v name="name: $2" 'NR == 1 && $0 != "---" { exit } { print } NR > 1 && $0 == "---" { whole = named && described; exit }
    $0 == name { named = 1 } /^[^ ]/ { open = /^description:/ }
    open && /^description: *["\047]?[^ |>"\047]|^ +[^ ]/ { described = 1 } END { exit !whole }' "$1/$2/SKILL.md" || return 1
  printf '\n%s\n\n' "$STUB_MARK"
  if [[ " ${ANYWHERE[*]} " == *" $2 "* ]]; then
    echo "Read \`~/.local/share/ship/${3:-}/$2/SKILL.md\` in full and follow it. Paths in it start at its own folder."
    return
  fi
  cat <<EOF
1. Run \`ship status\` in the repository you work in, or \`ship --run RUN status\` if you were given a run. If it lists several
   runs, use the line of yours. If \`ship\` is not found, use \`~/.local/bin/ship\`.
2. It prints \`Instructions:\` and a folder, also when no run is open.
3. Read \`$2/SKILL.md\` in that folder in full and follow it. Paths in it start at its own folder. Read it again after
   your session was compressed and after \`ship upgrade\`.
EOF
}

retire() {  # retire <skill folder>...: what lies where our texts go, and the skills of earlier versions
  local folder name there stamp
  stamp="$(date +%Y%m%d-%H%M%S)-$$"
  for folder in "$@"; do
    for name in "${EARLIER[@]}"; do
      there="$folder/$name"
      [ ! -L "$there" ] && grep -qsF "$STUB_MARK" "$there/SKILL.md" || continue
      rm "$there/SKILL.md"
      rmdir "$there" 2>/dev/null || true
    done
    for name in "${SKILLS[@]}" ship-unit; do
      there="$folder/$name"
      [ -L "$there" ] || { [ -e "$there" ] && ! grep -qsF "$STUB_MARK" "$there/SKILL.md"; } || continue
      if [ -L "$there" ] || [ -n "$(ls -A "$there")" ]; then
        mkdir -p "$folder.bak"
        mv "$there" "$folder.bak/$name-$stamp"
        say "moved your earlier $there to $folder.bak/$name-$stamp"
      fi
    done
  done
}

install_version() {  # install_version <tag> <folder of this script>
  local version="$1" source="$2" root="$HOME/.local/share/ship" link="$HOME/.local/bin/ship"
  local target="$root/$1" stage="$root/.new/$1" commit edited newest name file line folders=()
  [[ "$version" =~ ^v[0-9]+(\.[0-9]+)*$ ]] || die "a version is a tag such as v2.0, not '$version'"
  for name in git flock python3; do command -v "$name" >/dev/null || die "$name is required"; done
  python3 -c 'import tomllib' 2>/dev/null || die "Python 3.11 or newer is required"

  # Everything that can refuse comes before the first change.
  [ "$(git -C "$source" rev-parse --show-prefix 2>/dev/null || echo none)" = "" ] && [ -f "$source/ship/version.py" ] ||
    die "this needs a git checkout of the skills repository. Clone it and run its install.sh"
  edited="$(git -C "$source" status --porcelain --untracked-files=all)"
  [ -z "$edited" ] || die "$source has changes that are not committed, so nothing was installed. Commit them, or use a fresh clone:"$'\n'"$edited"
  commit="$(git -C "$source" rev-parse --verify --quiet "refs/tags/$version^{commit}")" || die "there is no tag $version in $source"
  ! git -C "$source" cat-file -e "$commit:ship/SKILL.md" 2>/dev/null || die "$version is older than this installer. Use the install.sh of that version"
  local needed=(ship/{ship.py,version.py,hook.sh,checklist.md,briefs/review.md,briefs/fix-check.md}
    ship-models/scripts/ship-models.py "${SKILLS[@]/%//SKILL.md}")
  for name in "${needed[@]}"; do
    git -C "$source" cat-file -e "$commit:$name" 2>/dev/null || die "$version has no $name, so it cannot be installed"
  done
  while IFS= read -r line; do folders+=("$line"); done < <(skill_folders)
  [ ${#folders[@]} -gt 0 ] || die "found no Claude Code, Codex or Antigravity in $HOME. Start one of them once, then install again"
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
  git -C "$source" archive --format=tar "$commit" -- ship "${SKILLS[@]}" ':(exclude)ship/tests' ':(exclude)*selftest*' |
    tar -xf - -C "$stage"
  for name in "${needed[@]}"; do
    [ -f "$stage/$name" ] || die "$version has no $name in its archive, so it cannot be installed. See export-ignore in .gitattributes"
  done
  for name in "${SKILLS[@]}"; do
    stub "$stage" "$name" >/dev/null ||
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
  for name in "${SKILLS[@]}"; do
    stub "$root/$newest" "$name" "$newest" >"$new/texts/$name.md" || die "$newest was edited. Install $newest again to restore it"
  done
  retire "${folders[@]}"
  python3 "$source/ship/version.py" connect "$root/$newest" "$new/texts" "${folders[@]}"
  line="$root/$newest/ship/ship.py"
  [ "$(readlink "$link")" = "$line" ] || { ln -s "$line" "$new/link"; mv -f "$new/link" "$link"; }
  say "\`ship\` starts $newest. The skills ${SKILLS[*]} are in: ${folders[*]}"
  [ "$(command -v ship)" = "$link" ] || warn "\`ship\` is not found as $link. Put $(dirname "$link") first on your PATH"
}

[ -f "${BASH_SOURCE[0]:-}" ] || die "this needs a checkout of the skills repository. Clone it and run its install.sh"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
case "${1:-}" in
  --version) [ $# -eq 2 ] || die "--version takes one tag and no other option, for example: bash install.sh --version v2.1"; version="$2" ;;
  "")
    version="$(git -C "$here" tag --merged HEAD --list 'v[0-9]*' --sort=-v:refname | head -n 1)"
    [ -n "$version" ] || die "this checkout has no version tag. Fetch the tags, or name one with --version" ;;
  -h|--help) usage; exit 0 ;;
  *) die "unknown option '$1' (try --help)" ;;
esac
install_version "$version" "$here"
