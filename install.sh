#!/usr/bin/env bash
# Install the ship-loop skills for Claude Code.
#
#   curl -fsSL https://raw.githubusercontent.com/dcb/ce-ship-loop/main/install.sh | bash
#   curl -fsSL https://raw.githubusercontent.com/dcb/ce-ship-loop/main/install.sh | bash -s -- --with-tools
#
# It downloads the repository, copies ship-loop, ship-unit, ship-models and
# root-fix into your skills folder, and checks what they need. A skill folder of
# the same name that is already there is moved aside to <skills folder>.bak/<name>-<time> (outside the
# skills folder, so Claude Code does not load it twice), never overwritten.
#
# Options:
#   --with-tools    also install the optional quality tools (mutator, crapper,
#                   dryer) at their pinned, digest-checked commits; needs Python 3.11+
#   --ref REF       a branch, tag or commit of the repository (default: main)
#   --dir DIR       the skills folder (default: $CLAUDE_SKILLS_DIR, else ~/.claude/skills)
#   -h, --help      this text
#
# SHIP_LOOP_TARBALL=<file> installs from a local archive instead of downloading (for tests).
set -euo pipefail

REPO="dcb/ce-ship-loop"
SKILLS=(ship-loop ship-unit ship-models root-fix)
ref="main"
dir="${CLAUDE_SKILLS_DIR:-$HOME/.claude/skills}"
with_tools=0

usage() {
  cat <<'EOF'
install.sh [--with-tools] [--ref REF] [--dir DIR]
  --with-tools  also install the optional quality tools (needs Python 3.11+)
  --ref REF     a branch, tag or commit of the repository (default: main)
  --dir DIR     the skills folder (default: $CLAUDE_SKILLS_DIR, else ~/.claude/skills)
An existing skill folder of the same name is moved to <skills folder>.bak/<name>-<time>, never overwritten.
EOF
}
say() { printf 'ship-loop: %s\n' "$*"; }
die() { printf 'ship-loop: %s\n' "$*" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --with-tools) with_tools=1; shift ;;
    --ref) [ $# -ge 2 ] || die "--ref needs a value"; ref="$2"; shift 2 ;;
    --dir) [ $# -ge 2 ] || die "--dir needs a value"; dir="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown option '$1' (try --help)" ;;
  esac
done

for cmd in tar mkdir mv cp; do command -v "$cmd" >/dev/null || die "$cmd is required"; done

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

if [ -n "${SHIP_LOOP_TARBALL:-}" ]; then
  cp "$SHIP_LOOP_TARBALL" "$work/src.tar.gz"
else
  url="https://codeload.github.com/$REPO/tar.gz/$ref"
  say "downloading $REPO at $ref"
  if command -v curl >/dev/null; then
    curl -fsSL "$url" -o "$work/src.tar.gz" || die "download failed: $url"
  elif command -v wget >/dev/null; then
    wget -qO "$work/src.tar.gz" "$url" || die "download failed: $url"
  else
    die "curl or wget is required"
  fi
fi

mkdir -p "$work/src"
tar -xzf "$work/src.tar.gz" -C "$work/src" --strip-components=1 || die "the archive could not be unpacked"
for s in "${SKILLS[@]}"; do
  [ -f "$work/src/$s/SKILL.md" ] || die "the archive has no $s/SKILL.md; is --ref right?"
done

dir="${dir%/}"
mkdir -p "$dir"
stamp="$(date +%Y%m%d-%H%M%S)"
# Copy everything next to the skills folder first (same filesystem), so each
# skill is then swapped in by a rename: an interrupted install never leaves a
# skill half-copied or missing.
stage="$dir.ship-loop-new-$stamp"
mkdir -p "$stage"
trap 'rm -rf "$work" "$stage"' EXIT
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

# What the skills need. Missing pieces are named, not installed: this script uses no sudo.
missing=()
for cmd in git jq flock awk python3; do command -v "$cmd" >/dev/null || missing+=("$cmd"); done
if command -v python3 >/dev/null && ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)'; then
  missing+=("python3 >= 3.9")
fi
[ ${#missing[@]} -eq 0 ] || say "still needed on this machine: ${missing[*]}"

if [ "$with_tools" = 1 ]; then
  say "installing the quality tools"
  SKILL_ROOT="$dir" bash "$dir/ship-loop/tools/scripts/tools-sync.sh" sync
else
  say "optional: the quality tools (mutation, duplication, complexity) install with"
  say "  SKILL_ROOT=\"$dir\" bash \"$dir/ship-loop/tools/scripts/tools-sync.sh\""
fi
say "the skills also use the compound-engineering Claude Code plugin (ce-plan, ce-work, ce-compound)"
say "restart Claude Code, then run /ship-loop on a plan"
