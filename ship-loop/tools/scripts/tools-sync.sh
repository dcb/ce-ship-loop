#!/usr/bin/env bash
#
# Install the three quality tools -- mutator, crapper, dryer -- at pinned
# commits into one virtualenv BESIDE the skills root, or skip and say why.
#
# Same shape as ce-sync.sh, and for the same reasons: tools.pin records a
# commit AND a tarball digest, the digest is verified before a byte is
# extracted, and ownership is recorded in a manifest that sits next to
# SKILL_ROOT, never in it. SKILL_ROOT is enumerated by the Wonderful Code
# server and every entry is joined with SKILL.md, so any non-directory in it
# stops the app from starting (docs/solutions/workflow-issues/
# state-in-a-directory-someone-else-enumerates.md). The tools therefore live in
#
#   ${SKILL_ROOT%/}.wonderful-ce-tools/        the venv and the installed pins
#   ${SKILL_ROOT%/}.wonderful-ce-tools.json    the ownership manifest
#
# What is installed, and how (KTD4):
#   * dependencies and the build backend come from tools.requirements.txt with
#     `pip install --require-hashes`: every distribution file is hash-pinned;
#   * each tool then installs with `--no-deps --no-build-isolation`, so the
#     build never reaches out for anything the hash file did not name.
#
# Python 3.11+ is required by the tools. When none is found this script prints
# the reason on stderr and exits 0: the quality phases skip rather than the
# whole install failing (R18).
#
# KNOWN LIMITS, stated rather than implied:
#   * TOOLS_PIN_FILE, TOOLS_REQUIREMENTS_FILE, TOOLS_TARBALL_DIR,
#     TOOLS_URL_TEMPLATE, TOOLS_ALLOWED_HOSTS, TOOLS_PIP and TOOLS_PYTHON are
#     the root of trust and are overridable so tests can run offline. A caller
#     who controls them controls what gets installed; the digest is always
#     enforced, against whichever pin is named.
#   * The manifest is an unauthenticated file; --uninstall refuses a recorded
#     directory that is not exactly the path computed from SKILL_ROOT.
#   * Python is the first 3.11+ found scanning python3.14 down to python3.11,
#     then python3. "Newest" is therefore bounded at 3.14: a pre-release
#     interpreter without wheels for tree-sitter is never picked by accident.
#     TOOLS_PYTHON overrides.
#
# Usage:
#   tools-sync.sh [sync]               install at the pins (no-op if current)
#   tools-sync.sh --uninstall          remove only the recorded tools directory
#   tools-sync.sh --repin DRYER_REF CRAPPER_REF MUTATOR_REF [--dry-run]
#   tools-sync.sh --tools-dir          print the tools directory
#   tools-sync.sh --manifest-path      print the manifest path
#
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SELF="$REPO_ROOT/scripts/tools-sync.sh"

# An EMPTY SKILL_ROOT is a failed expansion, not a request for the default;
# see the matching guard in ce-sync.sh. ${SKILL_ROOT+x} distinguishes set-but-
# empty from unset, which ${SKILL_ROOT:-default} cannot.
if [ -n "${SKILL_ROOT+x}" ] && [ -z "$SKILL_ROOT" ]; then
  printf 'tools-sync: SKILL_ROOT is set but empty; refusing to fall back to the default.\n' >&2
  printf 'tools-sync: an empty value is a failed expansion, not a request for\n' >&2
  printf 'tools-sync: %s. Unset it to mean that.\n' "$HOME/.claude/skills" >&2
  exit 1
fi
SKILL_ROOT="${SKILL_ROOT:-$HOME/.claude/skills}"

# Every spelling of the same directory must yield the same destinations, or
# "skills//" and "skills/." would put the tools INSIDE the skills root. An
# existing directory is resolved physically (symlinks and ".." included); a
# missing one is normalized lexically: repeated slashes, "." components and the
# trailing slash go.
normalize_root() {
  local raw="$1" phys
  if [ -d "$raw" ] && phys="$(cd "$raw" 2>/dev/null && pwd -P)"; then
    printf '%s' "$phys"
  else
    python3 -c 'import os, sys; print(os.path.normpath(sys.argv[1]), end="")' "$raw"
  fi
}
SKILL_ROOT="$(normalize_root "$SKILL_ROOT")"
[ -n "$SKILL_ROOT" ] && [ "$SKILL_ROOT" != "/" ] \
  || { printf 'tools-sync: refusing SKILL_ROOT %s: it has no sibling to hold the tools\n' "'$SKILL_ROOT'" >&2; exit 1; }
PIN_FILE="${TOOLS_PIN_FILE:-$REPO_ROOT/tools.pin}"
REQ_FILE="${TOOLS_REQUIREMENTS_FILE:-$REPO_ROOT/tools.requirements.txt}"
# SKILL_ROOT is normalized above, so these are always siblings of it.
TOOLS_DIR="$SKILL_ROOT.wonderful-ce-tools"
MANIFEST="$SKILL_ROOT.wonderful-ce-tools.json"
case "$TOOLS_DIR" in
  "$SKILL_ROOT"|"$SKILL_ROOT"/*) printf 'tools-sync: refusing: the tools directory %s would be inside %s\n' "$TOOLS_DIR" "$SKILL_ROOT" >&2; exit 1 ;;
esac
case "$MANIFEST" in
  "$SKILL_ROOT"|"$SKILL_ROOT"/*) printf 'tools-sync: refusing: the manifest %s would be inside %s\n' "$MANIFEST" "$SKILL_ROOT" >&2; exit 1 ;;
esac
VENV="$TOOLS_DIR/venv"
STATE_FILE="$TOOLS_DIR/installed.pins"

TOOLS="dryer crapper mutator"
TOOLS_TARBALL_DIR="${TOOLS_TARBALL_DIR:-}"
TOOLS_PIP="${TOOLS_PIP:-}"
TOOLS_PYTHON="${TOOLS_PYTHON:-}"
TOOLS_ALLOWED_HOSTS="${TOOLS_ALLOWED_HOSTS:-github.com codeload.github.com}"
TOOLS_URL_TEMPLATE="${TOOLS_URL_TEMPLATE:-https://github.com/unclebob/@TOOL@/archive/@REF@.tar.gz}"
TOOLS_UPSTREAM_BASE="${TOOLS_UPSTREAM_BASE:-https://github.com/unclebob}"
TOOLS_MAX_ENTRIES="${TOOLS_MAX_ENTRIES:-20000}"
TOOLS_MAX_BYTES="${TOOLS_MAX_BYTES:-268435456}"
TOOLS_MAX_DOWNLOAD="${TOOLS_MAX_DOWNLOAD:-104857600}"

die() { printf 'tools-sync: %s\n' "$*" >&2; exit 1; }
note() { printf 'tools-sync: %s\n' "$*" >&2; }

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | awk '{print $1}'
  else
    python3 - "$1" <<'PY'
import hashlib, sys
h = hashlib.sha256()
with open(sys.argv[1], "rb") as fh:
    for chunk in iter(lambda: fh.read(1 << 20), b""):
        h.update(chunk)
print(h.hexdigest())
PY
  fi
}

upper() { printf '%s' "$1" | tr 'a-z' 'A-Z'; }

# Exactly one line per key; a duplicate is a refusal, not first-one-wins.
pin_field() {
  local file="$1" key="$2" n
  n="$(grep -cE "^${key}=" "$file" || true)"
  [ "$n" = "1" ] || die "expected exactly one ${key}= line in $file, found $n"
  sed -n "s/^${key}=[[:space:]]*\([^[:space:]]*\).*$/\1/p" "$file"
}

# Reads and validates the whole pin file into PIN_REF_<tool> / PIN_SHA_<tool>.
read_pins() {
  local t u ref sha
  [ -r "$PIN_FILE" ] || die "cannot read pin file $PIN_FILE; run from the repo, or set TOOLS_PIN_FILE"
  for t in $TOOLS; do
    u="$(upper "$t")"
    ref="$(pin_field "$PIN_FILE" "${u}_REF")"
    sha="$(pin_field "$PIN_FILE" "${u}_SHA256")"
    printf '%s' "$ref" | grep -Eq '^[0-9a-f]{40}$' \
      || die "${u}_REF in $PIN_FILE must be a full 40-character commit sha (a tag or branch can move): '$ref'"
    printf '%s' "$sha" | grep -Eq '^[0-9a-f]{64}$' \
      || die "${u}_SHA256 in $PIN_FILE is not a 64-character lowercase hex digest"
    eval "PIN_REF_$t=\$ref"
    eval "PIN_SHA_$t=\$sha"
  done
}
pin_ref() { eval "printf '%s' \"\$PIN_REF_$1\""; }
pin_sha() { eval "printf '%s' \"\$PIN_SHA_$1\""; }

# --------------------------------------------------------------- python ------
py_version() { "$1" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true; }
version_ok() {
  case "$1" in
    [0-9]*.[0-9]*) : ;;
    *) return 1 ;;
  esac
  local major="${1%%.*}" minor="${1#*.}"
  { [ "$major" -gt 3 ] || { [ "$major" -eq 3 ] && [ "$minor" -ge 11 ]; }; } 2>/dev/null
}
# Sets PY and PYVER, or leaves PY empty with REASON set.
find_python() {
  PY=""; PYVER=""; REASON=""
  local cand v minor
  if [ -n "$TOOLS_PYTHON" ]; then
    v="$(py_version "$TOOLS_PYTHON")"
    if [ -z "$v" ]; then
      REASON="TOOLS_PYTHON=$TOOLS_PYTHON could not be run"
    elif version_ok "$v"; then
      PY="$TOOLS_PYTHON"; PYVER="$v"
    else
      REASON="TOOLS_PYTHON=$TOOLS_PYTHON is Python $v; the quality tools need 3.11 or newer"
    fi
    return 0
  fi
  minor=14
  while [ "$minor" -ge 11 ]; do
    cand="python3.$minor"
    if command -v "$cand" >/dev/null 2>&1; then
      v="$(py_version "$cand")"
      if version_ok "$v"; then PY="$(command -v "$cand")"; PYVER="$v"; return 0; fi
    fi
    minor=$((minor - 1))
  done
  if command -v python3 >/dev/null 2>&1; then
    v="$(py_version python3)"
    if version_ok "$v"; then PY="$(command -v python3)"; PYVER="$v"; return 0; fi
    REASON="no Python 3.11 or newer found (python3 is $v); set TOOLS_PYTHON to one"
  else
    REASON="no Python 3.11 or newer found on PATH; set TOOLS_PYTHON to one"
  fi
}

# ------------------------------------------------------------- manifest ------
manifest_py() {
  python3 - "$MANIFEST" "$TOOLS_DIR" "$@" <<'PY'
import json, os, sys, tempfile

path, tools_dir, op = sys.argv[1], sys.argv[2], sys.argv[3]
args = sys.argv[4:]

def load():
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        sys.stderr.write("tools-sync: manifest %s is unreadable (%s)\n" % (path, exc))
        sys.exit(4)
    if not isinstance(data, dict) or not isinstance(data.get("tools_dir"), str):
        sys.stderr.write("tools-sync: manifest %s has no tools_dir\n" % path)
        sys.exit(4)
    return data

if op == "recorded-dir":
    data = load()
    if data:
        print(data["tools_dir"])
elif op == "write":
    # args: python, then name=ref:sha ... ; atomic replace so an interrupted
    # write cannot leave a half-written manifest.
    tools = {}
    for item in args[1:]:
        name, rest = item.split("=", 1)
        ref, sha = rest.split(":", 1)
        tools[name] = {"ref": ref, "sha256": sha}
    doc = {"schema": 1, "tools_dir": tools_dir, "python": args[0], "tools": tools}
    parent = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=parent, prefix=".wonderful-ce-tools-")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)
else:
    sys.stderr.write("tools-sync: unknown manifest op %r\n" % op)
    sys.exit(2)
PY
}

# ---------------------------------------------------------------- fetch ------
# fetch_tool NAME REF DEST: a local tarball when TOOLS_TARBALL_DIR is set (the
# digest is still verified by the caller), else a hardened download.
fetch_tool() {
  local name="$1" ref="$2" dest="$3" url effective host h allowed
  if [ -n "$TOOLS_TARBALL_DIR" ]; then
    [ -r "$TOOLS_TARBALL_DIR/$name.tar.gz" ] \
      || die "TOOLS_TARBALL_DIR is set but $TOOLS_TARBALL_DIR/$name.tar.gz is not readable"
    cp "$TOOLS_TARBALL_DIR/$name.tar.gz" "$dest"
    return 0
  fi
  command -v curl >/dev/null 2>&1 || die "curl is required to fetch the pinned tools"
  url="${TOOLS_URL_TEMPLATE//@TOOL@/$name}"
  url="${url//@REF@/$ref}"
  note "fetching $name at $ref"
  effective="$(curl --proto '=https' --proto-redir '=https' --tlsv1.2 \
                    --fail --silent --show-error --location --max-redirs 5 \
                    --max-time 300 --max-filesize "$TOOLS_MAX_DOWNLOAD" \
                    --write-out '%{url_effective}' --output "$dest" "$url")" \
    || die "fetch failed for $url; there is no local fallback"
  host="$(printf '%s' "$effective" | sed -E 's#^https://([^/?#]+).*$#\1#')"
  allowed=0
  for h in $TOOLS_ALLOWED_HOSTS; do
    [ "$host" = "$h" ] && allowed=1 && break
  done
  [ "$allowed" = "1" ] \
    || die "refusing content redirected to unexpected host '$host'; allowed: $TOOLS_ALLOWED_HOSTS"
}

# extract_tool TARBALL DEST: validate the whole archive, then extract by hand.
# Unlike CE's skills/ subtree, a tool archive has no legitimate link, device,
# or setuid entry anywhere, so the scan covers every entry.
extract_tool() {
  python3 - "$1" "$2" "$TOOLS_MAX_ENTRIES" "$TOOLS_MAX_BYTES" <<'PY' \
    || die "archive rejected; nothing was installed"
import os, stat, sys, tarfile

tarball, dest = sys.argv[1], sys.argv[2]
max_entries, max_bytes = int(sys.argv[3]), int(sys.argv[4])
rejects = []

def done():
    for r in rejects[:25]:
        sys.stderr.write("tools-sync: REJECT %s\n" % r)
    sys.exit(3)

try:
    tf = tarfile.open(tarball, "r:gz")
    members = tf.getmembers()
except (tarfile.TarError, OSError, EOFError) as exc:
    sys.stderr.write("tools-sync: cannot read archive: %s\n" % exc)
    sys.exit(3)

with tf:
    if not members:
        sys.stderr.write("tools-sync: archive is empty\n")
        sys.exit(3)
    if len(members) > max_entries:
        sys.stderr.write("tools-sync: archive declares %d entries, over the %d limit\n" % (len(members), max_entries))
        sys.exit(3)
    if sum(m.size for m in members if m.isfile()) > max_bytes:
        sys.stderr.write("tools-sync: archive expands past the %d byte limit\n" % max_bytes)
        sys.exit(3)
    for m in members:
        norm = os.path.normpath(m.name)
        if os.path.isabs(m.name) or norm == ".." or norm.startswith(".." + os.sep):
            rejects.append("path escapes the archive root: %r" % m.name)
        elif m.issym() or m.islnk():
            rejects.append("link entry: %r" % m.name)
        elif m.ischr() or m.isblk() or m.isfifo():
            rejects.append("device or fifo entry: %r" % m.name)
        elif not (m.isfile() or m.isdir()):
            rejects.append("unsupported entry type: %r" % m.name)
        elif m.mode & (stat.S_ISUID | stat.S_ISGID | stat.S_ISVTX):
            rejects.append("setuid/setgid/sticky bit set: %r" % m.name)
    if rejects:
        done()
    tops = {n.split("/", 1)[0] for n in tf.getnames() if n not in ("", ".")}
    if len(tops) != 1:
        rejects.append("expected exactly one top-level directory, found %d" % len(tops))
        done()
    top = tops.pop()
    dest_real = os.path.realpath(dest)
    os.makedirs(dest, exist_ok=True)
    written = 0
    for m in members:
        rel = m.name[len(top):].lstrip("/")
        if not rel:
            continue
        target = os.path.join(dest, rel)
        resolved = os.path.realpath(target)
        if resolved != dest_real and not resolved.startswith(dest_real + os.sep):
            sys.stderr.write("tools-sync: REJECT resolved path escapes the stage: %r\n" % m.name)
            sys.exit(3)
        if m.isdir():
            os.makedirs(target, exist_ok=True)
            continue
        os.makedirs(os.path.dirname(target), exist_ok=True)
        src = tf.extractfile(m)
        with open(target, "wb") as out:
            while True:
                chunk = src.read(1 << 20)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    sys.stderr.write("tools-sync: REJECT archive expanded past the byte limit\n")
                    sys.exit(3)
                out.write(chunk)
        os.chmod(target, 0o755 if (m.mode & 0o111) else 0o644)
if not os.path.isfile(os.path.join(dest, "pyproject.toml")):
    sys.stderr.write("tools-sync: REJECT archive has no pyproject.toml at its root\n")
    sys.exit(3)
PY
}

run_pip() {
  if [ -n "$TOOLS_PIP" ]; then
    "$TOOLS_PIP" "$@"
  else
    "$VENV/bin/python" -m pip "$@"
  fi
}

# The installed-pins record: everything whose change must trigger a reinstall.
desired_state() {
  local t
  for t in $TOOLS; do printf '%s=%s:%s\n' "$t" "$(pin_ref "$t")" "$(pin_sha "$t")"; done
  printf 'requirements=%s\n' "$(sha256_of "$REQ_FILE")"
  printf 'python=%s %s\n' "$PY" "$PYVER"
}

# ----------------------------------------------------------------- sync ------
do_sync() {
  local t state stage recorded pkg
  read_pins
  [ -r "$REQ_FILE" ] || die "cannot read $REQ_FILE; run from the repo, or set TOOLS_REQUIREMENTS_FILE"
  find_python
  if [ -z "$PY" ]; then
    note "skipping the quality tools: $REASON"
    note "mutation, duplication and CRAP evidence will be reported as skipped until a Python 3.11+ is available and ship-loop/tools/scripts/tools-sync.sh is re-run"
    exit 0
  fi

  state="$(desired_state)"
  if [ -f "$STATE_FILE" ] && [ -x "$VENV/bin/python" ] && [ "$(cat "$STATE_FILE")" = "$state" ]; then
    note "quality tools already current in $TOOLS_DIR"
    return 0
  fi

  recorded="$(manifest_py recorded-dir)"
  if { [ -e "$TOOLS_DIR" ] || [ -L "$TOOLS_DIR" ]; } && [ "$recorded" != "$TOOLS_DIR" ]; then
    die "$TOOLS_DIR already exists and the manifest $MANIFEST does not record it;
       another writer owns it. Move or remove it yourself, then re-run. Nothing was written."
  fi

  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  stage="$tmp/src"
  mkdir -p "$stage"

  # Every archive is fetched and every digest checked before anything is
  # extracted or written, so one bad tool refuses the whole run.
  local bad=0 actual
  for t in $TOOLS; do
    fetch_tool "$t" "$(pin_ref "$t")" "$tmp/$t.tar.gz"
    actual="$(sha256_of "$tmp/$t.tar.gz")"
    if [ "$actual" != "$(pin_sha "$t")" ]; then
      printf 'tools-sync: %s tarball digest does not match %s\n' "$t" "$PIN_FILE" >&2
      printf 'tools-sync:   expected %s\n' "$(pin_sha "$t")" >&2
      printf 'tools-sync:   actual   %s\n' "$actual" >&2
      bad=1
    fi
  done
  if [ "$bad" = "1" ]; then
    printf 'tools-sync: nothing was extracted and nothing was written.\n' >&2
    printf 'tools-sync: if upstream legitimately changed a pinned commit, review it and then run tools-sync.sh --repin.\n' >&2
    exit 1
  fi
  for t in $TOOLS; do
    extract_tool "$tmp/$t.tar.gz" "$stage/$t"
  done

  mkdir -p "$(dirname "$TOOLS_DIR")"
  # Recorded before the first write into TOOLS_DIR: an interrupted run leaves
  # a recorded directory the next run treats as ours, not an unrecorded one
  # every later run misreports as another writer's.
  manifest_py write "$PY" $(for t in $TOOLS; do printf '%s=%s:%s ' "$t" "$(pin_ref "$t")" "$(pin_sha "$t")"; done)
  mkdir -p "$TOOLS_DIR"
  rm -f "$STATE_FILE"
  if [ -d "$VENV" ] && [ ! -L "$VENV" ]; then rm -rf "$VENV"; elif [ -L "$VENV" ]; then rm -f "$VENV"; fi
  "$PY" -m venv "$VENV" || die "could not create the virtualenv at $VENV with $PY"

  note "installing hash-pinned dependencies from $REQ_FILE"
  # --only-binary :all: on top of --require-hashes: an sdist would build with
  # whatever backend pip resolves, which the hash file does not pin.
  if ! run_pip install --require-hashes --only-binary :all: --no-input --disable-pip-version-check \
         -r "$REQ_FILE" >"$tmp/pip.log" 2>&1; then
    cat "$tmp/pip.log" >&2
    pkg="$(sed -n 's/.*No matching distribution found for \([^ ]*\).*/\1/p' "$tmp/pip.log" | head -1)"
    die "dependency install failed (wheels only): ${pkg:-a package} has no wheel for Python $PYVER on this platform, or a hash did not match.
       Pick another interpreter with TOOLS_PYTHON. The tools were not installed."
  fi
  cat "$tmp/pip.log" >&2
  for t in $TOOLS; do
    note "installing $t"
    run_pip install --no-deps --no-build-isolation --no-input --disable-pip-version-check "$stage/$t" >&2 \
      || die "installing $t failed"
    if [ -z "$TOOLS_PIP" ] && [ ! -x "$VENV/bin/$t" ]; then
      die "$t installed but $VENV/bin/$t is missing"
    fi
  done
  printf '%s\n' "$state" > "$STATE_FILE"
  note "quality tools installed in $TOOLS_DIR"
  note "manifest: $MANIFEST"
}

# ------------------------------------------------------------ uninstall ------
do_uninstall() {
  local recorded
  if [ ! -f "$MANIFEST" ]; then
    note "no manifest at $MANIFEST; nothing recorded, nothing removed"
    return 0
  fi
  recorded="$(manifest_py recorded-dir)" || die "the manifest at $MANIFEST is unreadable; nothing was removed"
  if [ "$recorded" != "$TOOLS_DIR" ]; then
    die "the manifest records '$recorded', not $TOOLS_DIR; refusing to remove it. Nothing was removed."
  fi
  if [ -L "$TOOLS_DIR" ]; then
    rm -f "$TOOLS_DIR"
  elif [ -d "$TOOLS_DIR" ]; then
    rm -rf "$TOOLS_DIR"
  fi
  rm -f "$MANIFEST"
  note "removed $TOOLS_DIR and its manifest"
}

# --------------------------------------------------------------- repin -------
# Resolves a branch or tag to a commit, downloads that commit, computes the
# digest, regenerates tools.requirements.txt from the tools' pyproject files,
# and proves the candidate by running the real installer against it in a
# throwaway root. tools.pin and tools.requirements.txt change only if that
# passes; --dry-run prints and writes nothing.
resolve_ref() {
  local name="$1" ref="$2" sha
  if printf '%s' "$ref" | grep -Eq '^[0-9a-f]{40}$'; then
    printf '%s' "$ref"
    return 0
  fi
  command -v git >/dev/null 2>&1 || die "git is required to resolve '$ref' to a commit"
  sha="$(git ls-remote "$TOOLS_UPSTREAM_BASE/$name" "refs/heads/$ref" "refs/tags/$ref^{}" "refs/tags/$ref" 2>/dev/null \
         | awk 'NR==1 {print $1}')"
  printf '%s' "$sha" | grep -Eq '^[0-9a-f]{40}$' \
    || die "could not resolve '$ref' for $name to a commit; pass a full 40-character sha, a branch, or a tag"
  note "'$ref' for $name resolved to $sha"
  printf '%s' "$sha"
}

# requirements_py OUT CURRENT DIR...: write the hash-pinned requirements.
# Needs tomllib, so it runs under the 3.11+ interpreter.
requirements_py() {
  "$PY" - "$@" <<'PY'
import json, os, re, sys, tomllib, urllib.request

out, current = sys.argv[1], sys.argv[2]
tool_dirs = sys.argv[3:]
PYPI_DIR = os.environ.get("TOOLS_PYPI_DIR", "")

def norm(name):
    return re.sub(r"[-_.]+", "-", name).lower()

def vtuple(text):
    return tuple(int(p) for p in text.split("."))

def stable(text):
    return re.fullmatch(r"\d+(\.\d+)*", text) is not None

def parse_req(text):
    text = text.split(";", 1)[0].strip()
    m = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[^\]]*\])?\s*(.*)", text)
    if not m:
        sys.exit("tools-sync: cannot parse requirement %r" % text)
    specs = [s.strip() for s in m.group(3).strip("() ").split(",") if s.strip()]
    return norm(m.group(1)), specs

def satisfies(version, specs):
    v = vtuple(version)
    for spec in specs:
        m = re.fullmatch(r"(>=|<=|==|!=|~=|>|<)\s*(\d+(?:\.\d+)*)", spec)
        if not m:
            sys.exit("tools-sync: unsupported version specifier %r" % spec)
        op, want = m.group(1), vtuple(m.group(2))
        pad = max(len(v), len(want))
        a = v + (0,) * (pad - len(v))
        b = want + (0,) * (pad - len(want))
        if op == ">=" and not a >= b: return False
        if op == "<=" and not a <= b: return False
        if op == ">" and not a > b: return False
        if op == "<" and not a < b: return False
        if op == "==" and not a == b: return False
        if op == "!=" and not a != b: return False
        if op == "~=":
            upper = want[:-1] if len(want) > 1 else want
            upper = upper[:-1] + (upper[-1] + 1,)
            up = upper + (0,) * (pad - len(upper))
            if not (a >= b and a < up):
                return False
    return True

def fetch(rel_name, url):
    if PYPI_DIR:
        with open(os.path.join(PYPI_DIR, rel_name), encoding="utf-8") as fh:
            return json.load(fh)
    if not url.startswith("https://pypi.org/"):
        sys.exit("tools-sync: refusing non-PyPI url %s" % url)
    with urllib.request.urlopen(url, timeout=60) as resp:
        return json.load(resp)

def index(name):
    return fetch("%s.json" % name, "https://pypi.org/pypi/%s/json" % name)

def release(name, version):
    return fetch("%s-%s.json" % (name, version), "https://pypi.org/pypi/%s/%s/json" % (name, version))

pinned = {}
if os.path.isfile(current):
    for line in open(current, encoding="utf-8"):
        m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==(\S+?)\s*\\?$", line)
        if m:
            pinned[norm(m.group(1))] = m.group(2)

wanted = {}
for d in tool_dirs:
    with open(os.path.join(d, "pyproject.toml"), "rb") as fh:
        doc = tomllib.load(fh)
    reqs = list(doc.get("project", {}).get("dependencies", []))
    reqs += list(doc.get("build-system", {}).get("requires", []))
    for text in reqs:
        name, specs = parse_req(text)
        wanted.setdefault(name, []).extend(specs)

resolved = {}
queue = sorted(wanted)
while queue:
    name = queue.pop(0)
    if name in resolved:
        continue
    specs = wanted.get(name, [])
    version = pinned.get(name)
    if not (version and satisfies(version, specs)):
        files = index(name)["releases"]
        candidates = [v for v, fs in files.items()
                      if stable(v) and fs and not all(f.get("yanked") for f in fs) and satisfies(v, specs)]
        if not candidates:
            sys.exit("tools-sync: no release of %s satisfies %s" % (name, specs))
        version = max(candidates, key=vtuple)
    meta = release(name, version)
    hashes = sorted({f["digests"]["sha256"] for f in meta["urls"]})
    if not hashes:
        sys.exit("tools-sync: %s %s publishes no distribution files" % (name, version))
    resolved[name] = (version, hashes)
    for text in meta["info"].get("requires_dist") or []:
        if "extra ==" in text or "extra==" in text:
            continue
        dep, dspecs = parse_req(text)
        wanted.setdefault(dep, []).extend(dspecs)
        if dep not in resolved:
            queue.append(dep)

lines = [
    "# Hash-pinned dependencies of the quality tools (mutator, crapper, dryer) and the",
    "# build backend, installed with `pip install --require-hashes`. Every distribution",
    "# file PyPI publishes for each version is listed, so the file works on any platform.",
    "# Generated by scripts/tools-sync.sh --repin from the tools' pyproject files.",
    "",
]
for name in sorted(resolved):
    version, hashes = resolved[name]
    lines.append("%s==%s \\" % (name, version))
    lines.append(" \\\n".join("    --hash=sha256:%s" % h for h in hashes))
with open(out, "w", encoding="utf-8") as fh:
    fh.write("\n".join(lines) + "\n")
PY
}

do_repin() {
  local dry=0 refs=() arg t u i sha digest cand_pin cand_req old_pin_ok=1
  for arg in "$@"; do
    case "$arg" in
      --dry-run) dry=1 ;;
      -*) die "unknown option '$arg' (expected --dry-run)" ;;
      *) refs+=("$arg") ;;
    esac
  done
  [ "${#refs[@]}" -eq 3 ] || die "usage: tools-sync.sh --repin DRYER_REF CRAPPER_REF MUTATOR_REF [--dry-run]"
  [ -r "$PIN_FILE" ] || die "cannot read $PIN_FILE"
  find_python
  [ -n "$PY" ] || die "repin needs Python 3.11+ to read the tools' pyproject files: $REASON"

  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  mkdir -p "$tmp/tarballs" "$tmp/src"
  cand_pin="$tmp/candidate.pin"
  cand_req="$tmp/candidate.requirements.txt"
  printf '# candidate pin, written by tools-sync.sh --repin -- not the repo pin\n' > "$cand_pin"

  i=0
  for t in $TOOLS; do
    sha="$(resolve_ref "$t" "${refs[$i]}")"
    i=$((i + 1))
    fetch_tool "$t" "$sha" "$tmp/tarballs/$t.tar.gz"
    digest="$(sha256_of "$tmp/tarballs/$t.tar.gz")"
    extract_tool "$tmp/tarballs/$t.tar.gz" "$tmp/src/$t"
    printf '%s_REF=%s\n%s_SHA256=%s\n' "$(upper "$t")" "$sha" "$(upper "$t")" "$digest" >> "$cand_pin"
  done

  requirements_py "$cand_req" "$REQ_FILE" "$tmp/src/dryer" "$tmp/src/crapper" "$tmp/src/mutator"

  if [ -r "$REQ_FILE" ] && cmp -s "$cand_req" "$REQ_FILE"; then
    for t in $TOOLS; do
      u="$(upper "$t")"
      [ "$(pin_field "$cand_pin" "${u}_REF")" = "$(pin_field "$PIN_FILE" "${u}_REF")" ] || old_pin_ok=0
      [ "$(pin_field "$cand_pin" "${u}_SHA256")" = "$(pin_field "$PIN_FILE" "${u}_SHA256")" ] || old_pin_ok=0
    done
    if [ "$old_pin_ok" = "1" ]; then
      note "already pinned to these commits with these digests; nothing to do"
      return 0
    fi
  fi

  note "verifying: digests, archive validation, and a full install into a throwaway root"
  if ! TOOLS_PIN_FILE="$cand_pin" TOOLS_REQUIREMENTS_FILE="$cand_req" TOOLS_TARBALL_DIR="$tmp/tarballs" \
       SKILL_ROOT="$tmp/root/skills" "$SELF" sync >"$tmp/log" 2>&1; then
    sed 's/^/tools-sync:   /' "$tmp/log" >&2
    die "the candidate pins did not install cleanly; tools.pin and tools.requirements.txt were NOT changed"
  fi
  sed 's/^/tools-sync:   /' "$tmp/log" >&2

  printf '\ntools-sync: --- pin ---\n'
  grep -v '^#' "$cand_pin"
  printf '\ntools-sync: --- requirements ---\n'
  grep -E '^[A-Za-z0-9]' "$cand_req" | sed 's/ *\\$//'
  printf '\n'
  if [ "$dry" = "1" ]; then
    note "--dry-run: tools.pin and tools.requirements.txt left unchanged"
    return 0
  fi

  # Rewritten through temp files, so an interrupted write cannot leave a
  # half-written pin -- the file every install trusts.
  local new_pin="$tmp/tools.pin.new"
  python3 - "$PIN_FILE" "$cand_pin" "$new_pin" <<'PY'
import re, sys
old, cand, out = sys.argv[1:4]
values = dict(l.rstrip("\n").split("=", 1) for l in open(cand) if re.match(r"^[A-Z]+_(REF|SHA256)=", l))
lines = []
for line in open(old):
    m = re.match(r"^([A-Z]+_(?:REF|SHA256))=", line)
    if m and m.group(1) in values:
        line = "%s=%s\n" % (m.group(1), values[m.group(1)])
    lines.append(line)
open(out, "w").write("".join(lines))
PY
  cat "$new_pin" > "$PIN_FILE"
  cat "$cand_req" > "$REQ_FILE"
  note "updated $PIN_FILE and $REQ_FILE"
  note "commit them, and re-run 'make selftest' before relying on them"
}

# -------------------------------------------------------------- dispatch -----
case "${1:-sync}" in
  sync)            [ $# -le 1 ] || die "sync takes no further arguments"
                   do_sync ;;
  --uninstall)     [ $# -eq 1 ] || die "--uninstall takes no further arguments (got: $*)"
                   do_uninstall ;;
  --repin)         shift; do_repin "$@" ;;
  --tools-dir)     printf '%s\n' "$TOOLS_DIR" ;;
  --manifest-path) printf '%s\n' "$MANIFEST" ;;
  *) die "unknown option '$1' (expected sync, --uninstall, --repin, --tools-dir, or --manifest-path)" ;;
esac
