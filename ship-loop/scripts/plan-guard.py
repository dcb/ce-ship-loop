#!/usr/bin/env python3
"""plan-guard - fail-closed plan-adherence controller for the ship-loop skill.

Keeps an autonomous multi-unit build honest about its plan. The plan is hashed and
locked; each unit's brief is extracted from the plan *by this script* so no agent ever
retypes a spec; a unit cannot earn a commit token without a two-directional conformance
verdict; and an installed commit-msg hook rejects commits that carry no earned token.

Output contract
  success            status WORD on line 1, compact JSON on line 2, exit 0
  operational fail   WORD, optional JSON detail, message on stderr, exit 1
  trust fail         UNREADABLE, message on stderr, exit 4

Every failure message names the command that unblocks it.
"""
from __future__ import annotations

import argparse
import contextlib
import difflib
import fnmatch
import errno
import fcntl
import graphlib
import hashlib
import json
import math
import os
import posixpath
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ZERO_HASH = "0" * 64
RUN_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
UNIT_HEAD_RE = re.compile(r"^###\s+(U\d+)\.\s*(.*?)\s*$")
FIELD_RE = re.compile(r"^\*\*([A-Za-z][A-Za-z /-]*?)\s*:?\*\*\s*:?\s*(.*)$")
H2_RE = re.compile(r"^##\s+(?!#)(.*?)\s*$")
H3_RE = re.compile(r"^###\s+")
TRAILER_UNIT_RE = re.compile(r"^Plan-Unit:[ \t]*(U\d+)[ \t]*$", re.M)
TRAILER_CANDIDATE_RE = re.compile(r"^Ship-Candidate:[ \t]*(U\d+)[ \t]*$", re.M)
TRAILER_TOKEN_RE = re.compile(r"^Ship-Token:[ \t]*([0-9a-f]{32})[ \t]*$", re.M)
# A driver fix that spans units commits under its recorded fix id instead of a
# unit id (see cmd_fix_commit).
TRAILER_FIX_RE = re.compile(r"^Plan-Unit:[ \t]*(FIX-\d+)[ \t]*$", re.M)
UNIT_REF_RE = re.compile(r"\bU\d+\b")

PACKET_SECTIONS = (
    "Goal Capsule",
    "Verification Contract",
    "Definition of Done",
    "Scope Boundaries",
)
LOG_KINDS = ("decision", "blocker", "note", "relock", "override", "scope_expansion", "drift")
BYPASS_KINDS = ("override", "dependency")

# The escalation cap is read from a tracked file in the repo under work, never
# from the run manifest: the manifest is scratch state that every controller
# command rewrites, so a caller already writing there could raise its own
# ceiling. A config file change is one reviewable diff instead.
CONFIG_REL = ".plan-guard.conf"
CONFIG_LINE_RE = re.compile(r"^([A-Z][A-Z0-9_]*)=(.*)$")
ATTEMPT_CAP_KEY = "MAX_DRIFT_ATTEMPTS"
DEFAULT_ATTEMPT_CAP = 2
# Review rounds a unit gets while blocking findings keep arriving, before the
# loop stops patching and routes to a takeover by a different provider (see
# cmd_findings): a full review and two reviews of changes.
ROUND_CAP_KEY = "MAX_REVIEW_ROUNDS"
DEFAULT_ROUND_CAP = 3
# Minutes an open unit at the top of `status --order` may go without a
# recorded event before it is named in the alerts.
IDLE_ALERT_KEY, DEFAULT_IDLE_ALERT_MINUTES = "IDLE_ALERT_MINUTES", 20
# Minutes a job holding CPU tokens (`tools/bin/cpu`) may run before
# `status --order` names it, and the cores-per-token ratio past which a job is
# named as wider than the tokens it holds.
LONG_LEG_KEY, DEFAULT_LONG_LEG_MINUTES = "LONG_LEG_MINUTES", 30
OVER_WIDTH_FACTOR = 1.5
# Test-only: a command that stands in for the sibling `tools/bin/cpu`, so the
# self-test can feed `status --order` a pool with chosen jobs in it.
CPU_CMD_ENV = "PLAN_GUARD_CPU_CMD"
CPU_STATUS_TIMEOUT_SECONDS = 30
# ISO 8601 time that replaces the clock, so tests can fix "now".
CLOCK_ENV = "PLAN_GUARD_NOW"
# Equip-check (cmd_equip_check): before `quality` records a round, the real
# command of every heavy quality leg is printed and judged once for the run,
# and the gate re-reads the settings digest at every `quality` call.
# REQUIRE_EQUIP=0 turns the gate off, and status and audit then say so.
REQUIRE_EQUIP_KEY, DEFAULT_REQUIRE_EQUIP = "REQUIRE_EQUIP", True
# A project whose test runner cannot select tests per changed file accepts a
# whole-suite leg by writing why in .plan-guard.conf; equip-check logs it.
WHOLE_SUITE_REASON_KEY = "WHOLE_SUITE_REASON"
CPU_AFFINITY_KEY = "CPU_AFFINITY"
CPU_POOL_DIR_KEY = "CPU_POOL_DIR"
# Test selections of `quality-run.py commands` that run fewer tests than the suite.
NARROW_SELECTIONS = ("related", "package")
LEG_SELECTIONS = ("related", "package", "whole-suite", "unknown")
# The template key that narrows each leg to the given files, for the refusal's fix.
LEG_TEMPLATE_KEYS = {"mutation": ("MUTATION_TEST_COMMAND", "{file}"), "coverage": ("COVERAGE_COMMAND", "{files}")}
# Test-only: a command that stands in for the sibling `quality-run.py`, so the
# tests can feed equip-check and the gate a chosen `commands` output.
QUALITY_CMD_ENV = "PLAN_GUARD_QUALITY_CMD"
QUALITY_COMMANDS_TIMEOUT_SECONDS = 120
EQUIP_LABEL = "equip-check"
# Minutes a unit may sit on an outcome that needs the driver (LOOP_STOP,
# REPEATING, a refusal, ...) with no later event before `status --order`
# names it.
DRIVER_ALERT_KEY, DEFAULT_DRIVER_ALERT_MINUTES = "DRIVER_ALERT_MINUTES", 10
# Commands whose last outcome word is recorded per unit (equip-check's is
# recorded for the run: it names no unit).
OUTCOME_COMMANDS = ("findings", "quality", "verdict", "result")
# Outcome words after which nothing moves until the driver acts; any word
# containing REFUSED counts as well.
DRIVER_WORDS = (
    "LOOP_STOP",
    "REPEATING",
    "QUALITY_FINDINGS",
    "ESCALATE",
    "VERDICT_DRIFT",
    "FINDINGS_RECORDED",
    "SCOPE_EXPANSION",
    "CLAIM_CONFLICT",
    "EQUIP_REFUSED",
    "EQUIP_REQUIRED",
)
# Comma-separated globs of generated files a unit may regenerate without
# declaring them (lockfiles, snapshots, codegen output). Empty by default:
# which files are generated is a fact about the repo, not about this tool.
AUTO_ALLOW_GENERATED_KEY = "AUTO_ALLOW_GENERATED"

SEVERITIES = ("critical", "high", "medium", "low")
# Reviewer keys: `spawn` mints one per review/verify agent; the agent submits its
# own findings and verdict with it, and the driver never writes them.
SUBMISSION_KINDS = ("findings", "verdict")
SUBMISSIONS_DIR = "submissions"
# The shortest note `read` accepts: the driver says what it checked in the diff.
READ_NOTE_MIN_CHARS = 120
FINDING_ORIGINS = ("fix", "pre-existing", "unknown")
# A new file matching one of these, beside declared code, is not a scope
# expansion. Editing an EXISTING test is, because weakening a test to get green
# is the shortcut the declared-files gate exists to stop.
TEST_FILE_PATTERNS = (
    "*_test.go",
    "test_*.py",
    "*_test.py",
    "*.test.ts",
    "*.test.tsx",
    "*.test.js",
    "*.spec.ts",
    "*.spec.js",
)
TEST_DIR_SEGMENTS = ("testdata", "fixtures", "__fixtures__", "__snapshots__")

# Teams-tier caps, read from the same tracked config as the caps above.
PARALLEL_KEY, DEFAULT_PARALLEL = "MAX_PARALLEL_UNITS", 2
RECOVERIES_KEY, DEFAULT_RECOVERIES = "MAX_RECOVERIES", 2
STALL_KEY, DEFAULT_STALL_SECONDS = "STALL_SECONDS", 1800
REVIEW_STALL_KEY, DEFAULT_REVIEW_STALL_SECONDS = "REVIEW_STALL_SECONDS", 600
INTEGRATION_KEY, DEFAULT_INTEGRATION_ROUNDS = "MAX_INTEGRATION_ROUNDS", 3
BUILDER_UNITS_KEY, DEFAULT_BUILDER_MAX_UNITS = "BUILDER_MAX_UNITS", 3

# Quality-gauntlet bars (KTD8). Percentages are whole numbers, DRY_THRESHOLD is
# a fraction, QUALITY_HARD_GATE is a switch.
KILL_THRESHOLD_KEY, DEFAULT_KILL_THRESHOLD = "MUTATION_KILL_THRESHOLD", 90
MUTATION_BUDGET_KEY, DEFAULT_MUTATION_BUDGET = "MUTATION_TIME_BUDGET_SECONDS", 600
QUALITY_ROUNDS_KEY, DEFAULT_QUALITY_ROUNDS = "MAX_QUALITY_ROUNDS", 3
CRAP_KEY, DEFAULT_CRAP_THRESHOLD = "CRAP_THRESHOLD", 30
CRAP_FIX_KEY, DEFAULT_CRAP_FIX_COMPLEXITY = "CRAP_TEST_FIX_MAX_COMPLEXITY", 6
HARD_GATE_KEY, DEFAULT_HARD_GATE = "QUALITY_HARD_GATE", True
# Legs that do not hold a unit's commit: they run after it, off the critical path, and their blocking findings hold the
# area checkpoint instead (owner, 2026-12-16: mutation boxes kept the next units waiting for hours and never change a contract).
DEFERRED_KEY, DEFAULT_DEFERRED = "QUALITY_DEFERRED_LEGS", "mutation"
# DEFERRED_HOLDS_CHECKPOINT=off (owner, 2026-12-18: "mutation never holds a commit"; a day of mutation boxes held six
# built units at the grants checkpoint): the checkpoint records what is still owed and the audit keeps listing it, but
# the next area's review and commits go ahead.
DEFERRED_HOLDS_KEY = "DEFERRED_HOLDS_CHECKPOINT"
DRY_KEY, DEFAULT_DRY_THRESHOLD = "DRY_THRESHOLD", 0.82
RIGOR_LEVELS = ("critical", "normal", "trivial")
# Acceptance leg: a project command that runs the unit's real entry points on
# realistic data and checks the project's budgets.
ACCEPTANCE_COMMAND_KEY = "ACCEPTANCE_COMMAND"
ACCEPTANCE_GAP_KEY = "ACCEPTANCE_GAP_REASON"
ACCEPTANCE_NOT_SET = "ACCEPTANCE_COMMAND is not set"
# Areas (C5/C6): each area is finished and tested end to end before the next one
# starts. AREA_MAX_UNITS keeps an area small enough for that.
DEFAULT_AREA = "all"
AREA_MAX_KEY, DEFAULT_AREA_MAX_UNITS = "AREA_MAX_UNITS", 12
CHECKPOINT_KEY, DEFAULT_CHECKPOINT = "CHECKPOINT", "area"
CHECKPOINT_MODES = ("area", "user", "none")
# EARLY_BUILD=on (the user's choice): a unit of a later area may be built before the earlier
# areas are tested. Its review, verdict and override wait for their checkpoints instead.
EARLY_BUILD_KEY = "EARLY_BUILD"
# AREA_GATE=dependencies (owner, 2026-12-18: "parallelize as much as possible"): a unit waits only for the earlier
# areas that hold one of its plan dependencies (directly or through other units), not for every earlier area.
# `order` (default) keeps the strict order.
AREA_GATE_KEY, AREA_GATE_MODES = "AREA_GATE", ("order", "dependencies")
# The gates a run gets when it is locked. A run locked before a gate existed keeps running
# without it: a gate that appears under a run in flight halts it in the middle of a unit.
RUN_GATES = ("ci", "design", "candidate", "size", "checklist", "freeze", "lint", "planning")
# The self-tests lock runs without the gates they are not about (a comma list, or `none`); the lock
# reply and `status` name the gates a run has, so a run locked without one is visible.
GATES_ENV = "PLAN_GUARD_GATES"
# CI: no unit starts and no area closes while the branch's newest finished CI run is red.
# CI_STATUS_COMMAND prints one JSON line {"state": green|red|pending|none, "sha", "failed", "url"};
# unset, tools/bin/ci-status asks GitHub when the repo has workflows. CI_GAP_REASON says why the
# project has no CI to ask and turns the gate off.
CI_STATUS_KEY, CI_GAP_KEY, CI_CMD_ENV = "CI_STATUS_COMMAND", "CI_GAP_REASON", "PLAN_GUARD_CI_CMD"
CI_BEHIND_KEY, DEFAULT_CI_BEHIND = "CI_MAX_UNITS_BEHIND", 2
CI_STATES = ("green", "red", "pending", "none")
CI_TIMEOUT_SECONDS = 120
# Candidate: every commit of the run is checked as the exact tree it will be (CANDIDATE_CHECK_COMMAND,
# run by ship-commit on a clean checkout). CANDIDATE_GAP_REASON says why a project has no such command.
CANDIDATE_GAP_KEY = "CANDIDATE_GAP_REASON"
# Size: a unit is one operation end to end. The plan estimates each unit's written lines
# (**Size:**); lock refuses a unit with no estimate or one over UNIT_MAX_LINES, and the first code
# review refuses a unit that grew past UNIT_GROWTH times the limit. A unit starts beside another
# one only when its area's contract unit (**Kind:** contract) is committed.
UNIT_MAX_KEY, DEFAULT_UNIT_MAX_LINES, UNIT_GROWTH = "UNIT_MAX_LINES", 1500, 1.5
SIZE_RE = re.compile(r"(\d[\d,. ]*)")
# Lint: a plan the controller would misread is refused at lock, not built wrong. A heading that
# looks like a unit and is not read as one would be dropped without a word.
UNIT_LIKE_HEAD_RE = re.compile(r"^#{2,6}\s+(U\d+\w*)\s*[.:)\-]")
# Checklist: a rule nothing checks is not kept. The review checklist holds at most
# REVIEW_CHECKLIST_MAX rows (top-level list items); a row a test or lint can enforce becomes that
# check, and a new row replaces an old one.
CHECKLIST_KEY, DEFAULT_CHECKLIST = "REVIEW_CHECKLIST", "docs/review-checklist.md"
CHECKLIST_MAX_KEY, DEFAULT_CHECKLIST_MAX = "REVIEW_CHECKLIST_MAX", 12
CHECKLIST_ROW_RE = re.compile(r"^(?:[-*+]|\d+[.)])\s+\S")
# Freeze: the skill a run was locked with is the skill it finishes with. A change to the skill's
# files, during a run or since the project's last one, starts no unit until it is on trial.
SKILL_PARTS = ("ship-loop", "ship-unit", "ship-plan")
SKILL_ROOT_ENV = "PLAN_GUARD_SKILL_ROOT"   # the self-tests point this at a stand-in skill
# Design: reviewers read a unit's design note before any builder writes a file.
DESIGN_REVIEW_KEY = "DESIGN_REVIEW"
DESIGN_REVIEWERS_KEY, DEFAULT_DESIGN_REVIEWERS = "DESIGN_REVIEWERS", 2
# Metrics outlive the run directory, which lives in /tmp.
METRICS_DIR_ENV, METRICS_DIR_KEY = "SHIP_LOOP_METRICS_DIR", "METRICS_DIR"
TRIAL_METRICS = ("first_review_per_kloc", "hours_to_clean", "test_minutes")
DEFAULT_TRIAL_UNITS = 3
CHECKPOINT_REPORT_MIN_CHARS = 200
AREA_REPORTS_DIR = "areas"
IMPLEMENTATION_UNITS_HEADING = "implementation units"
PLAN_CHECK_HEADINGS = ("Request", "Size", "Design risks", "Cuts proposed")
PLAN_CHECK_FILE = "plan-check.md"
MARKDOWN_HEADING_RE = re.compile(r"^#{1,6}\s")
BOOLEAN_SPELLINGS = {"on": True, "true": True, "yes": True, "1": True,
                     "off": False, "false": False, "no": False, "0": False}

MANIFEST_VERSION = 2
LOCK_FILE = "lock"
LOCK_WAIT_SECONDS = 30
LOCK_POLL_SECONDS = 0.05
# Commands that name no run. hook-check names none either, but it does write
# (the heartbeat and reaping), so cmd_hook_check takes the locks it needs
# itself once it knows which run it resolved.
# candidate-check and reaccept release the lock while testing a detached tree.
UNLOCKED_COMMANDS = ("check-citations", "check-workflow", "hook-check", "candidate-check", "reaccept")

# One unit's life. The edges are the unit stage machine in the plan's
# High-Level Technical Design, and nothing else is a legal move.
STAGES = (
    "pending",
    "building",
    "candidate",
    "reviewing",
    "fixing",
    "certified",
    "integrating",
    "integrated",
    "recovering",
    "blocked",
    "escalated",
)
TRANSITIONS = {
    "pending": ("building", "blocked"),
    "building": ("candidate", "blocked", "recovering"),
    "candidate": ("fixing", "reviewing"),
    "reviewing": ("fixing", "certified", "recovering"),
    "fixing": ("candidate", "recovering", "escalated"),
    "certified": ("integrating", "recovering"),
    "integrating": ("integrating", "fixing", "candidate", "integrated", "recovering"),
    "recovering": ("building", "fixing", "reviewing", "certified", "escalated"),
    "escalated": ("blocked",),
    "blocked": ("pending",),
    "integrated": (),
}
# A unit holds the checkout, a worktree, or an owner in these stages. The run
# stops counting it once it has a commit token.
IN_FLIGHT_STAGES = (
    "building",
    "candidate",
    "reviewing",
    "fixing",
    "certified",
    "integrating",
    "recovering",
)
TERMINAL_STAGES = ("pending", "integrated")
# The path a unit without an assignment walks to `certified`: it is briefed,
# reviewed in the same checkout, and a clean verdict closes the round.
LEGACY_CERTIFY_PATH = {
    "pending": ("building", "candidate", "reviewing", "certified"),
    "building": ("candidate", "reviewing", "certified"),
    "candidate": ("reviewing", "certified"),
    "reviewing": ("certified",),
    "fixing": ("candidate", "reviewing", "certified"),
    "recovering": ("certified",),
}
UNIT_STATE_DEFAULTS = (
    ("stage", "pending"),
    ("assignment_id", None),
    ("builder_sid", None),
    ("reviewer_sid", None),
    ("branch", None),
    ("worktree", None),
    ("base_sha", None),
    ("candidate_sha", None),
    ("reviewed_shas", list),
    ("integration", None),
    ("last_event_ts", None),
    ("assignment_role", None),
    ("assignment_kind", None),
    ("assignment_open", False),
    ("assignment_ts", None),
    ("report_path", None),
    ("ingested_seq", 0),
    ("recoveries", 0),
    ("pending_fix_reason", None),
    ("fix_context", None),
    ("escalation_reason", None),
    ("last_reported_sha", None),
    ("last_review", None),
    ("quality_path", None),
    ("quality_rounds", list),
    ("rigor", None),
    ("settled_sids", list),
    ("retired_sids", list),
)
OWNER_VIEW_KEYS = (
    "stage",
    "assignment_id",
    "builder_sid",
    "reviewer_sid",
    "branch",
    "worktree",
    "base_sha",
    "candidate_sha",
    "reviewed_shas",
    "last_event_ts",
    "assignment_kind",
    "assignment_open",
    "recoveries",
)

SKILL_DIR = Path(__file__).resolve().parent.parent
RESULT_SCHEMA_REL = Path("ce-work") / "references" / "implementation-result-schema.json"
# Kept for the error message's sake: the name to say when the file is absent.
RESULT_SCHEMA_PATH = SKILL_DIR.parent / RESULT_SCHEMA_REL


def claude_plugin_ce_roots() -> list:
    """CE installed as the Claude Code plugin: <installPath>/skills per recorded install."""
    manifest = Path("~/.claude/plugins/installed_plugins.json").expanduser()
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    roots = []
    for key, installs in (data.get("plugins") or {}).items():
        if not key.startswith("compound-engineering@") or not isinstance(installs, list):
            continue
        for entry in installs:
            path = entry.get("installPath") if isinstance(entry, dict) else None
            if isinstance(path, str) and path:
                roots.append(Path(path) / "skills")
    return roots


def codex_plugin_ce_roots() -> list:
    """Find Compound Engineering skills in Codex's local plugin cache."""
    home = Path(os.environ.get("CODEX_HOME") or "~/.codex").expanduser()
    cache = home / "plugins/cache/compound-engineering-plugin/compound-engineering"
    versions = sorted(
        cache.glob("[0-9]*"),
        key=lambda path: tuple(int(part) for part in path.name.split("."))
        if all(part.isdecimal() for part in path.name.split(".")) else (),
        reverse=True,
    )
    return [version / "skills" for version in versions]


def ce_roots():
    """Where a CE tree might be, in the order worth trying.

    CE installed side by side with this skill needs no environment.
    SKILL_ROOT names another skills root that holds the ce-* skills, such as a
    throwaway copy for a test. Otherwise look in the Codex, Claude Code and Antigravity plugin installs.
    """
    roots = [SKILL_DIR.parent]
    env = os.environ.get("SKILL_ROOT")
    if env:
        # An explicit SKILL_ROOT is the caller naming the skills root. Falling
        # back past it to somewhere else would contradict the instruction --
        # and would make "CE is absent" unreachable to a test on a machine
        # that happens to have the plugin installed.
        roots.append(Path(env).expanduser())
    else:
        codex = codex_plugin_ce_roots()
        claude = claude_plugin_ce_roots()
        antigravity = Path.home() / ".gemini/config/plugins/compound-engineering/skills"
        if ".claude" in SKILL_DIR.parts:
            roots.extend(claude + codex + [antigravity])
        elif ".gemini" in SKILL_DIR.parts:
            roots.extend([antigravity] + codex + claude)
        else:
            roots.extend(codex + claude + [antigravity])
    return roots


def ce_prerequisite(rel: Path) -> Path:
    """Resolve a path inside the synced CE tree, or refuse legibly.

    A bare "no such file" naming a path under someone's skills directory
    reads as a bug in this controller. It is a missing prerequisite, and the
    recovery is one command, so the refusal says which one.
    """
    tried = []
    for root in ce_roots():
        candidate = root / rel
        if candidate.exists():
            return candidate
        tried.append(str(candidate))
    raise Operational(
        "BLOCKED",
        "Compound Engineering is not installed, so %s is missing; install the "
        "compound-engineering plugin for your harness, or re-run with SKILL_ROOT=<dir> naming "
        "a skills root that holds the ce-* skills" % rel,
        {"missing": str(rel), "looked_in": tried},
    )


class Operational(Exception):
    """A refusal the caller can act on. Exit 1."""

    def __init__(self, word: str, message: str, detail=None):
        super().__init__(message)
        self.word = word
        self.detail = detail


class TrustFailure(Exception):
    """State cannot be trusted. Exit 4."""


# --------------------------------------------------------------------------- io


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def clock_epoch() -> float:
    """Seconds since the epoch: PLAN_GUARD_NOW when it is set, else the clock.

    Only the times this tool records and compares against its own records go
    through here; leases and reaping keep the real clock, so a fixed test
    time can never reap a live run.
    """
    raw = os.environ.get(CLOCK_ENV)
    if not raw:
        return time.time()
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise Operational(
            "REFUSED",
            "%s=%r is not an ISO 8601 time (e.g. 2026-01-31T12:00:00Z); fix or unset it"
            % (CLOCK_ENV, raw),
        )
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp()


def now_ts() -> str:
    return datetime.fromtimestamp(clock_epoch(), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def secure_dir(path: Path) -> Path:
    if path.is_symlink():
        raise TrustFailure("state path is a symlink: %s" % path)
    if not path.exists():
        path.mkdir(parents=True, exist_ok=True)
    if not path.is_dir():
        raise TrustFailure("state path is not a directory: %s" % path)
    st = path.stat()
    if st.st_uid != os.geteuid():
        raise TrustFailure("state directory not owned by this user: %s" % path)
    if st.st_mode & 0o077:
        os.chmod(path, 0o700)
    return path


def read_secure(path: Path) -> bytes:
    try:
        fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as exc:
        raise TrustFailure("cannot open state file %s: %s" % (path, exc))
    try:
        st = os.fstat(fd)
        if st.st_uid != os.geteuid():
            raise TrustFailure("state file not owned by this user: %s" % path)
        if st.st_mode & 0o077:
            raise TrustFailure("state file is group/world accessible: %s" % path)
        return os.read(fd, st.st_size) if st.st_size else b""
    finally:
        os.close(fd)


def write_secure(path: Path, data: bytes) -> None:
    secure_dir(path.parent)
    tmp = path.parent / ("%s.%d.%s.tmp" % (path.name, os.getpid(), secrets.token_hex(4)))
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
    except BaseException:
        os.close(fd)
        with contextlib.suppress(OSError):
            os.unlink(str(tmp))
        raise
    os.close(fd)
    os.replace(str(tmp), str(path))
    os.chmod(path, 0o600)


def read_json_file(path: Path):
    if not path.exists():
        raise Operational("NOT_FOUND", "file does not exist: %s" % path)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Operational("REFUSED", "not readable JSON: %s (%s)" % (path, exc))


# ------------------------------------------------------------------------- git


def git(repo: Path, *args: str, check: bool = True) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo)] + list(args),
        capture_output=True,
        text=True,
    )
    if check and proc.returncode != 0:
        raise Operational(
            "REFUSED",
            "git %s failed: %s" % (" ".join(args), proc.stderr.strip()),
        )
    return proc.stdout


def repo_toplevel(start: Path) -> Path:
    proc = subprocess.run(
        ["git", "-C", str(start), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise Operational(
            "REFUSED",
            "not inside a git repository: %s; run plan-guard from the repo, or pass --repo"
            % start,
        )
    return Path(proc.stdout.strip()).resolve()


def current_head(repo: Path):
    proc = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True
    )
    return proc.stdout.strip() if proc.returncode == 0 else None


def commit_records(repo: Path, base, ref: str = "HEAD"):
    """[{sha, subject, body, unit}] for commits after base (or all of history)."""
    rng = ("%s..%s" % (base, ref)) if base else ref
    proc = subprocess.run(
        ["git", "-C", str(repo), "log", "--reverse", "--format=%H%x1f%s%x1f%B%x1e", rng],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return []
    out = []
    for chunk in proc.stdout.split("\x1e"):
        chunk = chunk.strip("\n")
        if not chunk.strip():
            continue
        parts = chunk.split("\x1f")
        if len(parts) < 3:
            continue
        sha, subject, body = parts[0].strip(), parts[1], parts[2]
        found = TRAILER_UNIT_RE.findall(body)
        fixes = TRAILER_FIX_RE.findall(body)
        out.append(
            {
                "sha": sha,
                "subject": subject,
                "body": body,
                "unit": found[-1] if found else None,
                "fix": fixes[-1] if fixes and not found else None,
            }
        )
    return out


def commit_files(repo: Path, sha: str):
    out = git(repo, "show", "--pretty=", "--name-only", sha, check=False)
    return [line.strip() for line in out.splitlines() if line.strip()]


# ------------------------------------------------------------------ plan parser


def parse_fields(lines):
    fields = {}
    current = None
    for line in lines:
        if H3_RE.match(line) or H2_RE.match(line):
            break
        m = FIELD_RE.match(line)
        if m:
            current = m.group(1).strip()
            fields[current] = m.group(2).strip()
        elif current is not None:
            fields[current] = (fields[current] + "\n" + line).strip()
    return fields


# The label may be written `**Files**` or `**Files:**` -- FIELD_RE accepts the
# colon inside the bold markers, and that is the form this plan prescribes for
# standalone-synthesized plans, which is the very path the exemption exists to
# serve. The separator after it may be a hyphen, a double hyphen, an en dash,
# an em dash or a colon. Accepting only some of these meant a legitimate
# append silently stopped earning the exemption on a typographic choice --
# exactly the needless re-review the exemption is meant to prevent.
FILES_FIELD_RE = re.compile(
    r"^\s*(?:[-*+]\s+)?(?:\*\*Files\s*:?\*\*\s*:?\s*(?:--|[-\u2013\u2014:])?\s*)?(.*)$"
)


def looks_like_path(token: str) -> bool:
    """Could this backtick-quoted token be a declared file path?

    Whitespace is the discriminator that matters: prose reads as a path to a
    bare extension check -- `do not touch b.py` ends in `.py` -- while a real
    declared path in these plans never contains a space. The shape rules below
    are the ones extract_files uses; unlike extract_files this does not strip
    trailing decoration, so a decorated token fails closed here.
    """
    token = token.strip()
    if not token or any(ch.isspace() for ch in token):
        return False
    if token.startswith(("http://", "https://")):
        # extract_files skips URLs, so one contributes no declared path --
        # deleting it would otherwise look like a Files-only edit.
        return False
    if token.startswith("./"):
        token = token[2:]
    if not token or token in (".", ".."):
        return False
    return bool(
        "/" in token
        or re.search(r"\.[A-Za-z0-9]{1,6}$", token)
        or BARE_FILE_RE.match(token)
    )


def is_files_declaration_line(line: str) -> bool:
    """True when this line declares paths and says nothing else.

    The widening exemption is decided by asking which lines changed, not by
    carving a field out of the body. Carving it out was wrong twice over: the
    field's span runs to the next field, so unlabelled prose beneath it was
    erased from the comparison and a meaning-reversing edit rode through as a
    widening; and stopping the span at the first blank line instead broke the
    ordinary `**Files**` + blank line + bulleted list layout, invalidating
    genuine appends.

    So a line qualifies only if, after removing an optional bullet marker and
    an optional `**Files**` label, it carries at least one backtick-quoted
    token, EVERY such token looks like a path, and nothing outside them
    remains but separators. A blank line qualifies too.

    Checking only the text outside the backticks was not enough: a line whose
    whole content sits inside one backtick span passed regardless of what it
    said, and a fully-backticked bullet is the commonest shape in these plan
    bodies. Deleting a required `- \u0060make install\u0060` verification step then
    counted as a Files widening and kept its certification.
    """
    if not line.strip():
        return True
    # FILES_FIELD_RE is all-optional groups plus (.*), so it matches any line.
    rest = FILES_FIELD_RE.match(line).group(1)
    if not rest.strip():
        # The bare `**Files**` label on its own line, as used before a
        # bulleted list.
        return bool(FIELD_RE.match(line.strip()))
    tokens = re.findall(r"`([^`]*)`", rest)
    if not tokens:
        return False
    if not all(looks_like_path(token) for token in tokens):
        return False
    remainder = re.sub(r"`[^`]*`", "", rest)
    return remainder.strip(" \t,;.") == ""


def files_field_span(lines):
    """[start, end) line range of the `**Files**` field, or None.

    The span runs to the next field label and deliberately does NOT stop at a
    blank line, because a field's value legitimately continues across
    one -- `**Files**`, blank, bulleted paths is ordinary Markdown and is how
    parse_fields reads it too.
    """
    start = None
    for idx, line in enumerate(lines):
        if FIELD_RE.match(line):
            if start is not None:
                return (start, idx)
            if FIELD_RE.match(line).group(1).strip() == "Files":
                start = idx
    return (start, len(lines)) if start is not None else None


def files_only_widening(old_body: str, new_body: str):
    """(is_widening, changed_lines) for one unit's body across a relock.

    A widening means every line that differs -- in either direction -- both
    looks like a path declaration AND lies inside its own body's `**Files**`
    field. Shape alone was not enough: it is position-blind, so a bulleted
    Test-scenario, Goal or Approach line made of path-shaped tokens counted as
    a declaration wherever it sat, and deleting `- \u0060AUDIT_CLEAN\u0060` from the
    test scenarios while appending a path passed as a widening with the
    pre-edit certification intact. Position alone was not enough either --
    that was the field-carving approach, which hid prose living inside the
    field's span. Requiring both is what actually means "only the Files
    declaration changed".
    """
    old_lines = old_body.splitlines()
    new_lines = new_body.splitlines()
    spans = (files_field_span(old_lines), files_field_span(new_lines))
    changed = []
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        changed.extend((old_lines[k], 0, k) for k in range(i1, i2))
        changed.extend((new_lines[k], 1, k) for k in range(j1, j2))
    ok = True
    for line, side, idx in changed:
        span = spans[side]
        if span is None or not (span[0] <= idx < span[1]):
            ok = False
            break
        if not is_files_declaration_line(line):
            ok = False
            break
    return ok, [line for line, _, _ in changed]


def extract_unit_refs(value: str):
    if not value:
        return []
    refs = UNIT_REF_RE.findall(value)
    if not refs and "none" in value.lower():
        return []
    seen, out = set(), []
    for ref in refs:
        if ref not in seen:
            seen.add(ref)
            out.append(ref)
    return out


# A backtick-marked filename with no usable extension: Makefile, LICENSE, and
# dotfiles such as .gitignore, whose only dot is the leading one.
BARE_FILE_RE = re.compile(r"^\.?[A-Za-z0-9][A-Za-z0-9._+-]*$")


def extract_files(value: str):
    out = []
    for raw in (value or "").splitlines():
        line = re.sub(r"^[-*+]\s+", "", raw.strip())
        if not line:
            continue
        ticked = re.findall(r"`([^`]+)`", line)
        candidates = ticked if ticked else re.split(r"[,\s]+", line)
        for cand in candidates:
            cand = re.sub(r"\(.*?\)", "", cand).strip()
            # Trim decoration WITHOUT touching a leading dot: a dot-path like
            # `.gitignore` or `.github/workflows/ci.yml` must survive verbatim.
            cand = cand.strip("`*").lstrip("([").rstrip(",;:.)]").strip()
            if not cand or cand.startswith("**") or cand.startswith(("http://", "https://")):
                continue
            # Strip at most one leading "./", never a bare leading dot.
            if cand.startswith("./"):
                cand = cand[2:]
            if not cand or cand in (".", ".."):
                continue
            has_ext = re.search(r"\.[A-Za-z0-9]{1,6}$", cand)
            # Extensionless names (Makefile, Dockerfile, LICENSE) count only when the
            # author marked them as paths with backticks, so prose can't leak in.
            bare_ok = bool(ticked) and BARE_FILE_RE.match(cand)
            if "/" in cand or has_ext or bare_ok:
                out.append(cand)
    seen, res = set(), []
    for path in out:
        if path not in seen:
            seen.add(path)
            res.append(path)
    return res


FRONTMATTER_FIELD_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*):\s*(.*)$")


def parse_frontmatter(text: str):
    """Flat "key: value" lines from a `---`-delimited block at the very top of
    the plan, or None if the plan has no such block. Only enough of YAML's
    front-matter shape is read to gate on a couple of scalar keys - this is
    not a YAML parser and does not need to be one for that.

    Returns None when there is genuinely no block, and raises when a block is
    opened and never closed. Those two cases must not be conflated: treating
    an unterminated block as "no frontmatter" made the readiness gate fail
    OPEN, so a plan marked requirements-only locked successfully as long as
    its closing `---` was missing.
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    end = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end = idx
            break
    if end is None:
        raise Operational(
            "REFUSED",
            "the plan opens a '---' frontmatter block on line 1 that is never closed; "
            "add the closing '---' so the readiness keys can be read, then re-run lock",
        )
    fields = {}
    for raw in lines[1:end]:
        raw = raw.strip()
        if not raw:
            continue
        m = FRONTMATTER_FIELD_RE.match(raw)
        if not m:
            continue
        value = m.group(2).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        fields[m.group(1)] = value
    return fields


def parse_plan(text: str):
    lines = text.splitlines()

    heads2 = []
    for idx, line in enumerate(lines):
        m = H2_RE.match(line)
        if m:
            heads2.append((m.group(1).strip(), idx))
    sections = {}
    for pos, (name, start) in enumerate(heads2):
        end = heads2[pos + 1][1] if pos + 1 < len(heads2) else len(lines)
        if name not in sections:
            sections[name] = "\n".join(lines[start:end]).rstrip()

    heads3 = []
    for idx, line in enumerate(lines):
        m = UNIT_HEAD_RE.match(line)
        if m:
            heads3.append((m.group(1), m.group(2), idx))

    # The area headings: every level-2 heading after "## Implementation Units".
    area_heads, in_units = [], False
    for name, idx in heads2:
        if name.strip().lower() == IMPLEMENTATION_UNITS_HEADING:
            in_units = True
        elif in_units:
            area_heads.append((idx, name.strip()))

    units, duplicates = {}, []
    for order, (uid, title, start) in enumerate(heads3):
        end = len(lines)
        for j in range(start + 1, len(lines)):
            if H3_RE.match(lines[j]) or H2_RE.match(lines[j]):
                end = j
                break
        if uid in units:
            if uid not in duplicates:
                duplicates.append(uid)
            continue
        fields = parse_fields(lines[start + 1 : end])
        declared_area = next(
            (ln.strip().strip("`").strip() for ln in (fields.get("Area") or "").splitlines() if ln.strip()), ""
        )
        heading_area = next((name for idx, name in reversed(area_heads) if idx < start), "")
        units[uid] = {
            "unit": uid,
            "title": title,
            "area": declared_area or heading_area or DEFAULT_AREA,
            "order": order,
            "body": "\n".join(lines[start:end]).rstrip(),
            "dependencies": extract_unit_refs(fields.get("Dependencies", "")),
            "files": extract_files(fields.get("Files", "")),
            "size": parse_size(fields.get("Size", "")),
            "contract": (fields.get("Kind") or "").strip().strip("`").lower().startswith("contract"),
        }
    return {"sections": sections, "units": units, "duplicates": sorted(duplicates)}


def parse_size(text: str):
    """The unit's estimated written lines ("900 lines", "~1,200"), or None."""
    m = SIZE_RE.search(text or "")
    digits = re.sub(r"\D", "", m.group(1)) if m else ""
    return int(digits) if digits else None


# ----------------------------------------------------------------- run state


def runs_root() -> Path:
    env = os.environ.get("SHIP_LOOP_RUNS_ROOT")
    return Path(env) if env else Path("/tmp/ship-loop-%d" % os.geteuid())


def run_dir(run_id: str) -> Path:
    return runs_root() / run_id


class _LockBusy(Exception):
    """A non-blocking lock attempt found the lock held."""


_RUN_LOCKS_HELD = {}


@contextlib.contextmanager
def _flock_file(path: Path, what: str, detail: dict, wait: bool = True):
    fd = os.open(str(path), os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                    raise
                if not wait:
                    raise _LockBusy(str(path))
                if time.monotonic() >= deadline:
                    raise Operational(
                        "BUSY",
                        "another plan-guard command held %s for %d seconds; retry the command, "
                        "and if no other command is running, remove that file"
                        % (path, LOCK_WAIT_SECONDS),
                        dict(detail, lock=str(path), what=what),
                    )
                time.sleep(LOCK_POLL_SECONDS)
        yield
    finally:
        os.close(fd)


@contextlib.contextmanager
def run_lock(run_id: str, create: bool = False):
    """Hold the run's exclusive lock for the length of one command.

    The manifest and the log are read-modify-write files, so two commands
    interleaving lose one of the updates, and a log append that loses a race
    breaks the hash chain. One flock per run, taken once per command in main,
    makes every command a critical section. A run that has no directory yet
    has nothing to protect, so `create` is only passed by `lock`, which makes
    the directory; any other command leaves a typo'd run id unrecorded.

    Lock order is fixed: a run lock is taken before any pointer lock, never
    after one. Code holding only a pointer lock must not take a run lock.
    """
    directory = run_dir(run_id)
    if not directory.is_dir() and not create:
        yield
        return
    if _RUN_LOCKS_HELD.get(run_id):
        _RUN_LOCKS_HELD[run_id] += 1
        try:
            yield
        finally:
            _RUN_LOCKS_HELD[run_id] -= 1
        return
    secure_dir(directory)
    with _flock_file(directory / LOCK_FILE, "run", {"run_id": run_id}):
        _RUN_LOCKS_HELD[run_id] = 1
        try:
            yield
        finally:
            del _RUN_LOCKS_HELD[run_id]


@contextlib.contextmanager
def try_run_lock(run_id: str):
    """Yield True holding the run's lock, or False when someone else holds it
    or this process already does. Never waits.

    A run with no state directory has nothing to lock and counts as free.
    """
    directory = run_dir(run_id)
    if _RUN_LOCKS_HELD.get(run_id):
        yield False
        return
    if not directory.is_dir():
        yield True
        return
    try:
        secure_dir(directory)
        guard = _flock_file(directory / LOCK_FILE, "run", {"run_id": run_id}, wait=False)
        guard.__enter__()
    except _LockBusy:
        yield False
        return
    _RUN_LOCKS_HELD[run_id] = 1
    try:
        yield True
    finally:
        del _RUN_LOCKS_HELD[run_id]
        guard.__exit__(None, None, None)


_POINTER_LOCKS_HELD = {}


@contextlib.contextmanager
def pointer_lock(repo: Path):
    """Exclusive lock on one repository's active-run pointer.

    Wraps every read-modify-write of the pointer: registration, heartbeat,
    reaping, release and uninstall. Reentrant within one process. Taken after
    the run lock when both are needed (see run_lock).
    """
    path = pointer_path(repo)
    key = str(path)
    if _POINTER_LOCKS_HELD.get(key):
        _POINTER_LOCKS_HELD[key] += 1
        try:
            yield
        finally:
            _POINTER_LOCKS_HELD[key] -= 1
        return
    secure_dir(path.parent)
    with _flock_file(path.with_name(path.name + ".lock"), "pointer", {"repo": str(repo)}):
        _POINTER_LOCKS_HELD[key] = 1
        try:
            yield
        finally:
            del _POINTER_LOCKS_HELD[key]


def pointer_path(repo: Path) -> Path:
    return runs_root() / ("active-%s" % sha256_text(str(repo))[:16])


# Env vars follow the naming style of SHIP_LOOP_RUNS_ROOT: a single override per
# duration, read fresh on every call so a run's own environment can change the
# default without a restart.
RUN_TTL_ENV = "SHIP_LOOP_RUN_TTL_SECONDS"
DEFAULT_RUN_TTL_SECONDS = 24 * 60 * 60
STATE_RETENTION_ENV = "SHIP_LOOP_STATE_RETENTION_SECONDS"
DEFAULT_STATE_RETENTION_SECONDS = 14 * 24 * 60 * 60
# A dead owning process only accelerates reaping once the run has also been
# quiet for this long. See touch_active_run for why a dead pid on its own is
# not trustworthy evidence that a run has ended.
DEAD_PID_GRACE_ENV = "SHIP_LOOP_DEAD_PID_GRACE_SECONDS"
DEFAULT_DEAD_PID_GRACE_SECONDS = 30 * 60


def _env_seconds(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if value >= 0 else default


def run_ttl_seconds() -> float:
    return _env_seconds(RUN_TTL_ENV, DEFAULT_RUN_TTL_SECONDS)


def state_retention_seconds() -> float:
    return _env_seconds(STATE_RETENTION_ENV, DEFAULT_STATE_RETENTION_SECONDS)


def dead_pid_grace_seconds() -> float:
    return _env_seconds(DEAD_PID_GRACE_ENV, DEFAULT_DEAD_PID_GRACE_SECONDS)


def active_records(repo: Path):
    """Parse the active-runs pointer into [{"run_id", "ts", "pid"}, ...].

    The current format is one record per line: run-id, a tab, a wall-clock
    timestamp, a tab, and a PID (or "-" for unknown). RUN_ID_RE excludes tabs,
    so the separator can never collide with a run id. A legacy line with no
    tab is still a valid run id on its own; it is read with the pointer
    file's own mtime as its timestamp and an unknown PID, so old state
    written before this format keeps working rather than failing closed.
    """
    path = pointer_path(repo)
    if not path.exists():
        return []
    mtime = path.stat().st_mtime
    records = []
    for ln in read_secure(path).decode("utf-8").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        parts = ln.split("\t")
        if len(parts) == 1:
            records.append({"run_id": parts[0], "ts": mtime, "pid": None})
            continue
        if len(parts) != 3:
            continue
        run_id, ts_raw, pid_raw = parts
        try:
            ts = float(ts_raw)
        except ValueError:
            ts = mtime
        pid = None
        if pid_raw and pid_raw != "-":
            try:
                pid = int(pid_raw)
            except ValueError:
                pid = None
        records.append({"run_id": run_id, "ts": ts, "pid": pid})
    return records


def set_active_records(repo: Path, records) -> None:
    path = pointer_path(repo)
    if not records:
        if path.exists():
            path.unlink()
        return
    lines = [
        "%s\t%s\t%s" % (rec["run_id"], rec["ts"], rec["pid"] if rec["pid"] is not None else "-")
        for rec in records
    ]
    write_secure(path, ("\n".join(lines) + "\n").encode("utf-8"))


def safe_active_records(repo: Path, reset_log: list, allow_reset: bool = False):
    """active_records, with release's explicit recovery for unreadable state.

    read_secure refuses a pointer whose mode has become group- or
    world-accessible, and every other command treats that as fail-closed --
    correctly, since unreadable state must never be assumed empty. But that
    left a repository uncommittable with no way out: release could not read
    the pointer either, so the command whose purpose is to un-brick a
    repository was the one thing that could not.

    Resetting it is destructive and cannot be selective: the records are
    unreadable, so every run registered in that file loses its registration,
    not only the one being released. Doing that automatically turned one
    problem into a silent one -- releasing a single run wiped a sibling's
    registration and removed the shared hook, reported as a clean success. So
    it takes an explicit flag, in the same spirit as every other destructive
    step in this repository, and the refusal names it.
    """
    try:
        return active_records(repo)
    except TrustFailure:
        path = pointer_path(repo)
        if not allow_reset:
            raise Operational(
                "REFUSED",
                "the active-runs pointer for %s is unreadable (%s), so which runs it "
                "registers cannot be determined. Resetting it discards EVERY run "
                "registered there, not just this one. If that is acceptable, re-run "
                "with: plan-guard.py release --all --reset-pointer --repo %s"
                % (repo, path, repo),
                {"unreadable_pointer": str(path)},
            )
        try:
            path.unlink()
        except OSError:
            pass
        reset_log.append(str(path))
        return []


def touch_active_run(repo: Path, run_id: str, create: bool = False) -> None:
    """Refresh this run's timestamp and owning process group.

    `create=True` registers the run if it is not already in the pointer; the
    default only refreshes a record that already exists.

    **The timestamp is the liveness signal. The pid is only an accelerator.**

    No process identity available to us survives the way a reader might
    expect. This invocation's own pid is gone before the next command runs.
    The parent pid is a throwaway `$(...)` subshell whenever a caller
    captures our output. The process *group* is stable across substitutions
    within one driving script -- but an agent driver is a sequence of
    independent shell invocations, each its own short-lived group, so a
    group recorded by `lock` is already dead when the next command looks at
    it. Measured: consecutive invocations reported pgids 19516 then 19580,
    with the first already unreachable.

    That mattered a great deal, because a record judged dead is removed, and
    a repository with no active run is one the commit hook waves through in
    silence. Tying liveness to any of these identities therefore disabled
    enforcement moments after it was installed -- an uncertified commit with
    no trailers was accepted -- which is far worse than a stale lock.

    So: every command that operates on a run refreshes its timestamp, and a
    run is reaped when it has gone *quiet*, not when some process has
    exited. The recorded group id is kept because it is genuinely useful in
    the one case it describes -- a wrapper driving the whole run from a
    single long-lived script, where a crash kills the group -- and there it
    reaps after a short grace period instead of waiting out the full TTL.
    It can never reap a run that is still checking in.
    """
    with pointer_lock(repo):
        _touch_active_run_locked(repo, run_id, create)


def _touch_active_run_locked(repo: Path, run_id: str, create: bool) -> None:
    records = active_records(repo)
    now, pid = time.time(), os.getpgrp()
    found = False
    for rec in records:
        if rec["run_id"] == run_id:
            rec["ts"], rec["pid"] = now, pid
            found = True
    if not found:
        if not create:
            # A refresh must never resurrect a record. Otherwise any later
            # command naming a released run -- `status`, `audit` -- would
            # re-register it and silently re-gate every commit in the
            # repository, which is the opposite of what release promised.
            return
        records.append({"run_id": run_id, "ts": now, "pid": pid})
    set_active_records(repo, records)


def _pid_alive(pid) -> bool:
    if pid is None:
        # Unknown PID is not itself evidence of death - only the TTL reaps
        # a record whose owning process cannot be checked.
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def reap_stale_runs(repo: Path, exempt_run_id=None, allow_pid_reap: bool = True):
    """Drop pointer records that have gone quiet. Returns surviving run ids.

    Two independent triggers, both requiring silence:

      * the record has not been refreshed for longer than the TTL; or
      * its owning process group is gone AND it has not been refreshed for
        longer than the shorter dead-pid grace period.

    A dead process group alone is deliberately NOT enough. An agent driver
    runs each command in its own short-lived shell, so the recorded group is
    routinely dead while the run is healthy, and reaping on that signal
    removed the active run and left the commit hook silently passing
    everything. The grace period is what makes the pid usable: it still
    shortens recovery for a wrapper-driven run that really did crash,
    without being able to fire while the run is checking in.

    A record naming exempt_run_id is always kept -- that is the run this
    invocation is operating on, so it is alive by construction.

    `allow_pid_reap=False` disables the dead-pid accelerator entirely,
    leaving only the TTL. The commit hook passes it, because that caller is
    the one place where reaping can *only* ever turn enforcement off, and
    under an agent driver the recorded process group is always dead -- which
    reduced the accelerator to a plain timer there: go quiet for the grace
    period and the next commit reaped the live run and was accepted with no
    trailers. The accelerator still belongs to `lock` and `packet`, which run
    in the driver's own hand, where reaping a genuinely abandoned run is the
    point and a mistake is visible immediately.
    """
    with pointer_lock(repo):
        candidates = [
            rec["run_id"]
            for rec in active_records(repo)
            if _record_is_stale(rec, exempt_run_id, allow_pid_reap)
        ]
    # A run whose lock is held has a live command, so it is not stale however
    # old its timestamp. Candidates are locked before the pointer is (run
    # lock, then pointer lock), one at a time, and rechecked under both.
    for run_id in sorted(set(candidates)):
        with try_run_lock(run_id) as free:
            if not free:
                continue
            with pointer_lock(repo):
                records = active_records(repo)
                kept = [
                    rec
                    for rec in records
                    if rec["run_id"] != run_id
                    or not _record_is_stale(rec, exempt_run_id, allow_pid_reap)
                ]
                if len(kept) != len(records):
                    set_active_records(repo, kept)
    with pointer_lock(repo):
        seen, ids = set(), []
        for rec in active_records(repo):
            if rec["run_id"] not in seen:
                seen.add(rec["run_id"])
                ids.append(rec["run_id"])
        return ids


def _record_is_stale(rec, exempt_run_id, allow_pid_reap: bool) -> bool:
    if rec["run_id"] == exempt_run_id:
        return False
    age = time.time() - rec["ts"]
    if age > run_ttl_seconds():
        return True
    return allow_pid_reap and age > dead_pid_grace_seconds() and not _pid_alive(rec["pid"])


def _all_pointer_files():
    root = runs_root()
    if not root.exists():
        return []
    return [
        p
        for p in root.iterdir()
        if p.is_file() and p.name.startswith("active-") and not p.name.endswith(".lock")
    ]


def _scan_active_run_ids():
    """(run ids across every pointer, paths of pointers that could not be read).

    The unreadable paths are returned rather than swallowed because callers
    that decide whether to REMOVE a hook must treat "a pointer I cannot read"
    as "might hold a run that still needs this hook". Dropping those pointers
    silently made a genuinely active run invisible to the survivor scan, and
    its shared gate was deleted while the command reported success.
    """
    ids, unreadable = set(), []
    for pointer in _all_pointer_files():
        try:
            for ln in read_secure(pointer).decode("utf-8").splitlines():
                ln = ln.strip()
                if ln:
                    ids.add(ln.split("\t", 1)[0])
        except TrustFailure:
            unreadable.append(str(pointer))
    return ids, unreadable


def _all_active_run_ids():
    """Run ids only. For callers that are not deciding whether to disarm."""
    ids, _ = _scan_active_run_ids()
    return ids


def mark_run_collectable(run_id: str) -> None:
    """Flag a released run's state directory as eligible for later pruning.

    Only an existing directory is marked. secure_dir creates what it is given,
    so marking unconditionally meant a typo'd run id left a brand-new state
    directory behind, carrying a collectable marker for a run that never ran.
    """
    d = run_dir(run_id)
    if not d.is_dir():
        return
    try:
        d = secure_dir(d)
    except TrustFailure:
        return
    write_secure(d / "collectable", ("%s\n" % time.time()).encode("utf-8"))


def prune_collectable_state() -> None:
    """Remove collectable run-state directories past the retention window.

    Never prunes a run that is currently active for any repository, however
    old its collectable marker is.
    """
    root = runs_root()
    if not root.exists():
        return
    active = _all_active_run_ids()
    retention = state_retention_seconds()
    now = time.time()
    for entry in root.iterdir():
        if not entry.is_dir() or entry.name in active:
            continue
        marker = entry / "collectable"
        if not marker.exists():
            continue
        try:
            age = now - marker.stat().st_mtime
        except OSError:
            continue
        if age >= retention:
            shutil.rmtree(entry, ignore_errors=True)


def assert_plan_lockable(parsed, plan_text: str, recovery: str) -> None:
    """Refuse a plan that cannot carry an implementation run.

    Shared by lock and relock on purpose. Applying these only at lock left
    relock as a way in: a plan could be re-locked down to zero units, or down
    to one declaring itself not ready to implement, which lock refuses
    outright -- and every certification in the run survived that.
    """
    if not parsed["units"]:
        raise Operational(
            "REFUSED",
            "plan has no unit sections; each unit needs a heading of the form "
            "'### U<N>. <Title>' (example: '### U1. Parser'); fix the plan, then: "
            "plan-guard.py %s" % recovery,
        )
    frontmatter = parse_frontmatter(plan_text)
    if frontmatter is None:
        return
    if frontmatter.get("build_authorized", "").lower() == "false":
        raise Operational("REFUSED", "plan explicitly lacks build authorization")
    if "artifact_readiness" not in frontmatter and "execution" not in frontmatter:
        return
    required = {"artifact_readiness": "implementation-ready", "execution": "code"}
    for key, want in required.items():
        got = frontmatter.get(key)
        if got != want:
            raise Operational(
                "REFUSED",
                "plan frontmatter requires artifact_readiness: implementation-ready and "
                "execution: code before it can be locked for an implementation run; %s "
                "is %s, not %r; fix the frontmatter, then: plan-guard.py %s"
                % (key, "missing" if got is None else repr(got), want, recovery),
            )


def unit_record(info):
    """The manifest's record of one planned unit.

    Two digests, deliberately: body_digest covers the whole section, while
    the stored body text lets relock see which lines moved, which is what
    tells a Files widening apart from a change to what the unit must do.
    """
    return {
        "title": info["title"],
        "area": info.get("area") or DEFAULT_AREA,
        "order": info["order"],
        "dependencies": info["dependencies"],
        "files": info["files"],
        "size": info.get("size"),
        "contract": bool(info.get("contract")),
        "body_digest": sha256_text(info["body"]),
        # The body itself, not only its digest: telling a Files widening apart
        # from a specification change needs to know WHICH lines moved, and a
        # digest cannot answer that.
        "body": info["body"],
    }


def _recorded_mode(repo: Path, rel: str, full: Path) -> str:
    """The mode git would record for this path.

    Decided the way git itself decides, by `core.fileMode`:

      * true (the default): the exec bit on disk is authoritative, so read it
        from the filesystem. Reading the index instead broke the ordinary
        edit-then-review-then-stage order this suite itself uses -- a mode
        change made to an already-tracked file is not in the index until it is
        staged, so the baseline captured the stale pre-edit mode and a
        legitimate, reviewed exec-bit change was reported as drift.
      * false: git is telling us the filesystem cannot carry the bit, so the
        recorded mode is the only meaningful one. Reading the filesystem there
        made an unchanged file disagree with its own commit in both
        directions, putting a clean audit out of reach for any unit that
        declares a script.
    """
    setting = git(repo, "config", "--get", "core.fileMode", check=False).strip().lower()
    if setting in ("false", "0", "off", "no"):
        for line in git(repo, "ls-files", "-s", "--", rel, check=False).splitlines():
            fields = line.split("\t", 1)[0].split()
            # During an unresolved merge a path has stage 1/2/3 and no stage 0;
            # only an unambiguous stage-0 entry describes the recorded mode.
            if len(fields) == 3 and fields[2] == "0" and fields[0] in ("100644", "100755"):
                return fields[0]
    return "100755" if os.stat(full).st_mode & 0o100 else "100644"


def _entry_worktree(repo: Path, rel: str):
    """"<mode>:<blob id>" for a path in the worktree, or None if not a file.

    Mode as well as content, because blob ids are content-only: flipping a
    file to executable with identical bytes is a change the reviewer never saw
    and it was passing unnoticed. This plan cares particularly -- its
    Verification Contract requires upstream's executable scripts to survive
    the install.

    Blob ids rather than raw bytes because git applies clean filters when it
    stores a file: under `* text=auto` the worktree holds CRLF while the blob
    holds LF, so hashing the bytes on disk reported a change nobody made.
    Asking git for the id it would store compares like with like.

    A symlink is hashed as git stores it -- mode 120000 over the link text --
    rather than by following it. Returning nothing for a symlink made any unit
    declaring one drift forever, the same dead end the directory case had.
    """
    full = repo / rel
    if full.is_symlink():
        proc = subprocess.run(
            ["git", "-C", str(repo), "hash-object", "--stdin"],
            input=os.readlink(full).encode("utf-8", "surrogateescape"),
            capture_output=True,
        )
        if proc.returncode != 0:
            return None
        return "120000:%s" % proc.stdout.decode().strip()
    if not full.is_file():
        # Missing, or a directory: nothing a blob comparison can say.
        return None
    proc = subprocess.run(
        ["git", "-C", str(repo), "hash-object", "--path", rel, "--", str(full)],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    return "%s:%s" % (_recorded_mode(repo, rel, full), proc.stdout.strip())


def _entry_at_commit(repo: Path, sha: str, rel: str):
    """"<mode>:<blob id>" for a path as committed at sha, or None.

    One ls-tree rather than a type probe plus a rev-parse, and it yields the
    recorded mode directly. A tree or a gitlink reads as None: neither is
    something a blob comparison can speak about.
    """
    out = git(repo, "ls-tree", sha, "--", rel, check=False)
    line = out.splitlines()[0] if out.splitlines() else ""
    if not line or "\t" not in line:
        return None
    meta = line.split("\t", 1)[0].split()
    if len(meta) != 3 or meta[1] != "blob":
        return None
    return "%s:%s" % (meta[0], meta[2])


def assert_declared_paths_safe(unit: str, paths) -> None:
    """Refuse a declared path that is absolute or climbs out of the repo."""
    for rel in paths:
        parts = Path(os.path.normpath(rel)).parts
        # An empty component list means the path normalized to the repo root,
        # which declares no file at all. Reachable from a plan: the Files
        # parser strips only a trailing run of dots, so `a/../..` survives as
        # `a/../`, which normalizes to `.`.
        if os.path.isabs(rel) or ".." in parts or not parts:
            raise Operational(
                "REFUSED",
                "%s declares a path outside the repository (%r); fix the plan's Files "
                "list, then lock the plan again -- plan-guard.py lock for a new run, or "
                "plan-guard.py relock --acknowledge \"<reason>\" for one already under way"
                % (unit, rel),
            )


def snapshot_content_baseline(man, state, unit: str) -> None:
    """Record what the reviewer actually saw, by content rather than by diff.

    The previous check digested `git diff HEAD` at review time and compared it
    with a commit-range diff at audit time. Those are different
    representations: an untracked file contributes nothing to the first and a
    whole addition to the second, so every unit that created files was
    reported as content-drifted forever, while units that only modified
    tracked files passed.

    Scoped to the unit's DECLARED paths, not to everything dirty in the
    worktree, which would drag in the uncommitted plan file and any unrelated
    work in progress. A unit that declares nothing records None rather than an
    empty mapping: no paths means nothing was recorded, which is the same
    epistemic state as a missing baseline and must not read as a pass.
    """
    repo = unit_repo(man, unit)
    declared = sorted(
        set(state.get("files_declared") or man.get("units", {}).get(unit, {}).get("files", []))
    )
    assert_declared_paths_safe(unit, declared)
    if not declared:
        state["content_baseline"] = None
        return
    baseline = {rel: _entry_worktree(repo, rel) for rel in declared}
    # All-absent is the same epistemic state as no record at all: a unit
    # declaring only directories would otherwise read as checked-and-matching.
    state["content_baseline"] = baseline if any(baseline.values()) else None


ARTIFACT_ROOTS = (".metrics", "target", "coverage", ".coverage")


def worktrees_dir(repo: Path, run_id: str) -> Path:
    return Path(str(repo) + ".ship-worktrees") / run_id


def run_pointer_repos(man) -> list:
    """Every checkout the run registers an active-run pointer for.

    A legacy run registers the main checkout. A Teams run registers the
    controller's head worktree and each unit worktree instead, so the operator's
    own checkout is never gated by it.
    """
    out = [Path(man["head_worktree"]) if man.get("teams") else Path(man["repo"])]
    for state in (man.get("unit_state") or {}).values():
        if state.get("worktree"):
            out.append(Path(state["worktree"]))
    seen, unique = set(), []
    for path in out:
        if str(path) not in seen:
            seen.add(str(path))
            unique.append(path)
    return unique


def unit_repo(man, unit: str) -> Path:
    """The checkout a unit's files live in: its registered worktree if it is on
    disk, else the run's main checkout. Run-level things stay on man["repo"]."""
    wt = ((man.get("unit_state") or {}).get(unit) or {}).get("worktree")
    return Path(wt) if wt and Path(wt).is_dir() else Path(man["repo"])


def unit_for_worktree(man, checkout: Path):
    """The open unit whose registered worktree is this checkout, or None. An
    integrated unit no longer holds its worktree: a later unit may reuse the path."""
    for uid, state in (man.get("unit_state") or {}).items():
        if unit_stage(state) == "integrated":
            continue
        wt = state.get("worktree")
        if wt and Path(wt).resolve() == checkout.resolve():
            return uid
    return None


def _git_discovered(repo: Path, *args: str) -> str:
    """git run by directory discovery only. Inside a hook git exports GIT_DIR and
    friends, which would make every other repository answer as the committing one."""
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR")}
    proc = subprocess.run(["git", "-C", str(repo)] + list(args), capture_output=True, text=True, env=env)
    return proc.stdout if proc.returncode == 0 else ""


def git_common_dir(repo: Path):
    out = _git_discovered(repo, "rev-parse", "--git-common-dir").strip()
    if not out:
        return None
    path = Path(out)
    return (path if path.is_absolute() else Path(repo) / path).resolve()


def _blob_entries(output: str, staged: bool) -> dict:
    entries = {}
    for item in output.split("\0"):
        if not item or "\t" not in item:
            continue
        meta, path = item.split("\t", 1)
        fields = meta.split()
        if staged:
            if len(fields) == 3 and fields[2] == "0":
                entries[path] = "%s:%s" % (fields[0], fields[1])
        elif len(fields) == 3 and fields[1] == "blob":
            entries[path] = "%s:%s" % (fields[0], fields[2])
    return entries


def blob_set_at(repo: Path, sha: str, declared) -> dict:
    """{path: "<mode>:<blob id>"} for every file the declared paths cover at sha.

    A declared directory covers every file under it. Read from git's object
    store, never from a working tree.
    """
    entries = {}
    for rel in sorted(set(declared)):
        out = git(repo, "ls-tree", "-r", "-z", sha, "--", rel, check=False)
        entries.update(_blob_entries(out, staged=False))
    return entries


def staged_blob_set(repo: Path, declared) -> dict:
    """The same mapping, read from the index of this checkout."""
    entries = {}
    for rel in sorted(set(declared)):
        out = git(repo, "ls-files", "-s", "-z", "--", rel, check=False)
        entries.update(_blob_entries(out, staged=True))
    return entries


def unit_declared(man, unit: str) -> list:
    state = (man.get("unit_state") or {}).get(unit, {})
    return list(state.get("files_declared") or man.get("units", {}).get(unit, {}).get("files", []))


def certified_blobs_hold(man, unit: str, sha: str) -> bool:
    """True when the declared files at sha carry exactly the certified blob set.

    A conflict-free rebase over other files keeps it true; any edit to a
    declared file makes it false (KTD20). A unit with no certified set holds
    nothing.
    """
    state = (man.get("unit_state") or {}).get(unit) or {}
    certified = state.get("certified_blobs")
    if certified is None:
        return False
    return blob_set_at(unit_repo(man, unit), sha, unit_declared(man, unit)) == certified


def worktree_dirt(worktree: Path) -> list:
    """Porcelain lines that make a worktree dirty: a tracked change, or an
    untracked file that is neither git-ignored nor a tool artifact."""
    dirty = []
    for line in git(worktree, "status", "--porcelain", "--untracked-files=normal").splitlines():
        if not line.strip():
            continue
        if line.startswith("?? "):
            root = line[3:].strip('"').rstrip("/").split("/")[0]
            if root in ARTIFACT_ROOTS:
                continue
        dirty.append(line)
    return dirty


def read_repo_config(repo: Path) -> dict:
    """Parse the repo's `KEY=VALUE` plan-guard config, same shape as ce.pin.

    Absent is not an error: every key has a compiled-in default. A malformed
    line is, because the alternative is honouring half a file the operator
    believes is in force.
    """
    path = repo / CONFIG_REL
    if not path.exists():
        return {}
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise Operational("REFUSED", "%s is not readable text (%s)" % (path, exc))
    return parse_repo_config(path, text)


def parse_repo_config(path: Path, text: str) -> dict:
    conf = {}
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        hit = CONFIG_LINE_RE.match(line)
        if not hit:
            raise Operational(
                "REFUSED",
                "%s:%d is not KEY=VALUE with an upper-case key: %r" % (path, lineno, raw),
            )
        value = hit.group(2).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        conf[hit.group(1)] = value
    return conf


def positive_int_conf(repo: Path, key: str, default: int):
    """A positive-integer cap from the repo config, as (value, source).

    A typo does not silently fall back to the default: an operator who wrote
    MAX_DRIFT_ATTEMPTS=fuor and got the built-in 2 would read the escalation
    as the controller malfunctioning rather than as their own typo.
    """
    conf = read_repo_config(repo)
    raw = conf.get(key)
    if raw is None:
        return default, "default"
    if not re.match(r"^\d+$", raw) or int(raw) < 1:
        raise Operational(
            "REFUSED",
            "%s in %s must be a positive integer, got %r" % (key, repo / CONFIG_REL, raw),
        )
    return int(raw), str(repo / CONFIG_REL)


def review_round_cap(repo: Path):
    """How many review rounds one unit gets before blocking findings stop the loop.

    Same contract as attempt_cap: MAX_REVIEW_ROUNDS=abc must be a refusal, not
    a silent fall back to the default that the operator would read as the
    controller ignoring their file.
    """
    return positive_int_conf(repo, ROUND_CAP_KEY, DEFAULT_ROUND_CAP)


def idle_alert_minutes(repo: Path):
    return positive_int_conf(repo, IDLE_ALERT_KEY, DEFAULT_IDLE_ALERT_MINUTES)


def long_leg_minutes(repo: Path):
    return positive_int_conf(repo, LONG_LEG_KEY, DEFAULT_LONG_LEG_MINUTES)


def auto_allow_globs(repo: Path) -> list:
    """The AUTO_ALLOW_GENERATED globs from the repo config; empty when unset."""
    raw = read_repo_config(repo).get(AUTO_ALLOW_GENERATED_KEY) or ""
    return [g.strip() for g in raw.split(",") if g.strip()]


def existed_at(repo: Path, ref, path: str) -> bool:
    """Did `path` exist in the tree of `ref`? No ref means an empty history: nothing did."""
    if not ref:
        return False
    proc = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "-e", "%s:%s" % (ref, path)],
        capture_output=True,
        text=True,
    )
    return proc.returncode == 0

WORKTREE_SETUP_KEY = "WORKTREE_SETUP"
WORKTREE_SETUP_TIMEOUT_KEY = "WORKTREE_SETUP_TIMEOUT_SECONDS"
DEFAULT_WORKTREE_SETUP_TIMEOUT = 1800


def boolean_conf(repo: Path, key: str, default: bool):
    """An on/off switch from the repo config, as (value, source).

    A misspelling refuses for the reason positive_int_conf does: a hard gate
    the operator believes is on must not silently be off.
    """
    raw = read_repo_config(repo).get(key)
    if raw is None:
        return default, "default"
    if raw.strip().lower() not in BOOLEAN_SPELLINGS:
        raise Operational(
            "REFUSED",
            "%s in %s must be one of %s, got %r"
            % (key, repo / CONFIG_REL, ", ".join(sorted(BOOLEAN_SPELLINGS)), raw),
        )
    return BOOLEAN_SPELLINGS[raw.strip().lower()], str(repo / CONFIG_REL)


def fraction_conf(repo: Path, key: str, default: float):
    """A decimal from 0 to 1 inclusive, as (value, source)."""
    raw = read_repo_config(repo).get(key)
    if raw is None:
        return default, "default"
    if not re.match(r"^\d+(\.\d+)?$", raw) or not 0 <= float(raw) <= 1:
        raise Operational(
            "REFUSED",
            "%s in %s must be a decimal from 0 to 1, got %r" % (key, repo / CONFIG_REL, raw),
        )
    return float(raw), str(repo / CONFIG_REL)


def percent_conf(repo: Path, key: str, default: int):
    """A whole percentage from 1 to 100, as (value, source)."""
    value, source = positive_int_conf(repo, key, default)
    if value > 100:
        raise Operational(
            "REFUSED",
            "%s in %s must be a whole percentage from 1 to 100, got %r" % (key, repo / CONFIG_REL, value),
        )
    return value, source


def attempt_cap(repo: Path):
    """How many drift verdicts one unit gets before the loop escalates."""
    return positive_int_conf(repo, ATTEMPT_CAP_KEY, DEFAULT_ATTEMPT_CAP)

def auto_allow_reason(repo: Path, base_ref, path: str, declared, generated_globs):
    """Why `path` needs no declaration, or None when it does.

    Two cases, both narrow on purpose. A configured generated file is allowed
    whether new or modified, since nobody hand-edits it and declaring it adds
    noise. A test or fixture is allowed only when it is NEW at `base_ref` and
    sits beside declared code (the directory of a declared file, inside a
    declared directory, or, for testdata-style trees, the directory above
    that tree). A test that already existed at the base must still be
    declared: an unreviewed edit to it is how a failing test gets weakened
    until it passes.
    """
    path = path.replace("\\", "/").lstrip("/")
    for glob in generated_globs:
        if fnmatch.fnmatch(path, glob):
            return "generated"
    parts = path.split("/")
    candidates = []
    if any(fnmatch.fnmatch(parts[-1], pat) for pat in TEST_FILE_PATTERNS):
        candidates.append("/".join(parts[:-1]))
    for idx, seg in enumerate(parts[:-1]):
        if seg in TEST_DIR_SEGMENTS:
            candidates.append("/".join(parts[:idx]))
            break
    if not candidates:
        return None
    # A declared entry ending in "/" is a directory; any other entry is taken
    # as a file, so its parent directory is the one that counts as "beside".
    declared_file_dirs = {posixpath.dirname(d) for d in declared if not d.endswith("/")}
    beside = any(
        cand in declared_file_dirs or (cand and _covered_by_declared(cand, declared))
        for cand in candidates
    )
    if not beside:
        return None
    if existed_at(repo, base_ref, path):
        return None
    return "new-test"


def kill_threshold(repo: Path):
    return percent_conf(repo, KILL_THRESHOLD_KEY, DEFAULT_KILL_THRESHOLD)


def mutation_budget(repo: Path):
    return positive_int_conf(repo, MUTATION_BUDGET_KEY, DEFAULT_MUTATION_BUDGET)


def quality_cap(repo: Path):
    """How many quality rounds of one kind a unit gets before blocking escalate."""
    return positive_int_conf(repo, QUALITY_ROUNDS_KEY, DEFAULT_QUALITY_ROUNDS)


def crap_threshold(repo: Path):
    return positive_int_conf(repo, CRAP_KEY, DEFAULT_CRAP_THRESHOLD)


def crap_fix_complexity(repo: Path):
    return positive_int_conf(repo, CRAP_FIX_KEY, DEFAULT_CRAP_FIX_COMPLEXITY)


def hard_gate(repo: Path):
    return boolean_conf(repo, HARD_GATE_KEY, DEFAULT_HARD_GATE)


def dry_threshold(repo: Path):
    return fraction_conf(repo, DRY_KEY, DEFAULT_DRY_THRESHOLD)


def max_parallel_units(repo: Path):
    """How many units may be in flight at once."""
    return positive_int_conf(repo, PARALLEL_KEY, DEFAULT_PARALLEL)


def max_recoveries(repo: Path):
    """How many times one unit's silent or malformed owner is replaced."""
    return positive_int_conf(repo, RECOVERIES_KEY, DEFAULT_RECOVERIES)


def stall_seconds(repo: Path):
    """How long a unit may show no event before it counts as silent."""
    return positive_int_conf(repo, STALL_KEY, DEFAULT_STALL_SECONDS)


def review_stall_seconds(repo: Path):
    """How long a reviewer may show no event before it counts as silent."""
    return positive_int_conf(repo, REVIEW_STALL_KEY, DEFAULT_REVIEW_STALL_SECONDS)


def max_integration_rounds(repo: Path):
    """How many rebase-and-verify rounds one unit gets before it escalates."""
    return positive_int_conf(repo, INTEGRATION_KEY, DEFAULT_INTEGRATION_ROUNDS)


def builder_max_units(repo: Path):
    """How many units one builder session serves before it is replaced."""
    return positive_int_conf(repo, BUILDER_UNITS_KEY, DEFAULT_BUILDER_MAX_UNITS)


def run_limits(repo: Path) -> dict:
    return {
        PARALLEL_KEY: max_parallel_units(repo)[0],
        RECOVERIES_KEY: max_recoveries(repo)[0],
        STALL_KEY: stall_seconds(repo)[0],
        REVIEW_STALL_KEY: review_stall_seconds(repo)[0],
        INTEGRATION_KEY: max_integration_rounds(repo)[0],
        BUILDER_UNITS_KEY: builder_max_units(repo)[0],
    }


def drift_count(man, unit: str) -> int:
    """Drift verdicts recorded against a unit, by the two records that hold them.

    Incremented by `verdict` itself, never by the caller, and deliberately
    absent from CERTIFICATION_KEYS: a relock unmakes a certification because
    the document it described moved, but it does not unmake the two rounds
    that already failed. Clearing it would make "edit the plan, relock" the
    reset button the cap exists to withhold.

    The manifest is scratch state under /tmp, so on its own it is a counter
    the counted party can zero. Each drift is therefore also a `drift` entry
    in the hash-chained decision log, and the effective count is whichever
    record is higher: a reset has to touch both records, and a partial edit
    of the log breaks the chain that `log --verify` walks. Inflating either
    only escalates the caller's own unit sooner.

    What this does NOT buy, stated plainly because the chain invites the
    stronger claim: the log has no anchor outside the run's own state, so a
    caller who deletes it wholesale, or rewrites it consistently, defeats
    both records and `log --verify` alike. Nor does the counter outlive a
    release-and-relock under a new run id. The cap is a brake on a loop that
    has stopped converging, not a control against a driver set on destroying
    its own audit trail; what covers that is the git-side audit, which reads
    commits rather than run state.
    """
    state = (man.get("unit_state") or {}).get(unit) or {}
    try:
        stored = max(0, int(state.get("drift_count") or 0))
    except (TypeError, ValueError):
        stored = 0
    try:
        logged = sum(
            1
            for entry in read_log(man["run_id"])
            if entry.get("kind") == "drift" and entry.get("unit") == unit
        )
    except (TrustFailure, KeyError, OSError):
        # An unreadable log is its own alarm, raised by `log --verify`. It
        # must not be a way to make this return less than the manifest knows.
        logged = 0
    return max(stored, logged)


def escalate(run_id: str, unit: str, count: int, cap: int, source: str, extra=None):
    detail = {"unit": unit, "drift_count": count, "attempt_cap": cap, "cap_source": source}
    detail.update(extra or {})
    raise Operational(
        "ESCALATE",
        "%s has drifted %d time(s), at or past the cap of %d (%s); stop looping and "
        "get a human. The exits are: land it uncertified and on the record with "
        "plan-guard.py override --run-id %s --unit %s --reason \"<why>\", or raise %s "
        "in %s if more rounds are genuinely warranted"
        % (unit, count, cap, source, run_id, unit, ATTEMPT_CAP_KEY, CONFIG_REL),
        detail,
    )


def record_bypass(state, reason: str, kind: str = "override") -> None:
    """Append a bypass to a record a later verdict cannot rewrite.

    Reporting overrides from `token_source` made the exception erasable: a
    verdict run after the override-token commit reset that field to "verdict"
    and re-snapshotted the baseline from the already-committed worktree, so
    the audit came back clean with the override nowhere in it. KTD9 wants the
    exception read, not discoverable only by whoever thinks to look in the
    log.

    `kind` separates the two exceptions the audit reports under different
    names -- a skipped conformance verdict and a skipped dependency -- so that
    one record covers both and neither can be filed as the other.
    """
    if kind not in BYPASS_KINDS:
        raise Operational("REFUSED", "unknown bypass kind %r; allowed: %s" % (kind, BYPASS_KINDS))
    state.setdefault("bypasses", []).append({"kind": kind, "reason": reason, "at": now_ts()})


def head_on_any_remote(repo: Path):
    """Remote-tracking branches that already contain HEAD.

    The no-push boundary is instruction-enforced, so this is the compensating
    control: it cannot prevent a push, but it makes one visible afterwards.
    """
    head = current_head(repo)
    if not head:
        return []
    out = git(repo, "branch", "-r", "--contains", head, check=False)
    return sorted(line.strip() for line in out.splitlines() if line.strip())


def manifest_path(run_id: str) -> Path:
    return run_dir(run_id) / "manifest.json"


def load_manifest(run_id: str, touch: bool = True):
    """Load a run's manifest, and by default mark the run as still alive.

    The heartbeat lives here rather than in each command so that no command
    can be added later that operates on a run without proving it is active.
    Any invocation naming a run is evidence its driver is still going, which
    is the only liveness signal that survives a driver made of independent
    shell invocations (see touch_active_run). Without it the timestamp was
    written once at lock and never again, so a long run would eventually be
    reaped out from under its own commit hook.

    `touch=False` is for release, which is about to remove the record.
    """
    if not RUN_ID_RE.match(run_id or ""):
        raise Operational("REFUSED", "invalid --run-id (allowed: A-Za-z0-9._- up to 128)")
    path = manifest_path(run_id)
    if not path.exists():
        raise Operational(
            "NOT_FOUND",
            "no run '%s'; start one with: plan-guard.py lock --plan <path> --run-id %s"
            % (run_id, run_id),
        )
    try:
        man = json.loads(read_secure(path).decode("utf-8"))
    except ValueError as exc:
        raise TrustFailure("run manifest is not valid JSON (%s); state is unusable" % exc)
    migrate_manifest(man)
    if touch:
        if man.get("repo"):
            for pointer_repo in run_pointer_repos(man):
                try:
                    touch_active_run(pointer_repo, run_id)
                except (OSError, TrustFailure):
                    # A heartbeat is best-effort: never fail a command because the
                    # pointer could not be refreshed.
                    pass
    return man


def save_manifest(man):
    man["version"] = MANIFEST_VERSION
    write_secure(manifest_path(man["run_id"]), (canonical(man) + "\n").encode("utf-8"))


def fill_unit_defaults(state) -> None:
    for key, default in UNIT_STATE_DEFAULTS:
        if key not in state:
            state[key] = default() if callable(default) else default


def unit_state(man, unit: str):
    state = man.setdefault("unit_state", {}).setdefault(unit, {})
    fill_unit_defaults(state)
    return state


def migrate_manifest(man) -> None:
    """Bring a manifest of an older version up to this one, in memory.

    The file is rewritten at the next save. A unit that was in flight is
    dropped back to pending, because the stored boolean said "somebody holds
    this" and nobody holds anything across a controller upgrade; a unit with
    a commit token keeps its certification, and its stage says so.
    """
    version = man.get("version", 1)
    if not isinstance(version, int) or version > MANIFEST_VERSION:
        raise TrustFailure(
            "run manifest is version %r; this plan-guard reads up to version %d"
            % (version, MANIFEST_VERSION)
        )
    states = man.get("unit_state") or {}
    if version < MANIFEST_VERSION:
        committed = None
        for uid, state in states.items():
            state.pop("in_flight", None)
            if "stage" in state:
                continue
            if state.get("commit_token"):
                if committed is None:
                    try:
                        committed = committed_units(man)
                    except (Operational, OSError):
                        committed = set()
                _set_stage(state, "integrated" if uid in committed else "certified")
            else:
                _set_stage(state, "pending")
        man["version"] = MANIFEST_VERSION
    for state in states.values():
        fill_unit_defaults(state)


def _set_stage(state, stage: str) -> None:
    """The only place a unit's stage is assigned."""
    state["stage"] = stage
    state["last_event_ts"] = now_ts()


def unit_stage(state) -> str:
    return (state or {}).get("stage") or "pending"


def is_in_flight(state) -> bool:
    """An assigned unit holds its slot until integrated; an unassigned (legacy)
    unit is released the moment it earns a commit token."""
    state = state or {}
    if unit_stage(state) not in IN_FLIGHT_STAGES:
        return False
    return bool(state.get("assignment_id")) or not state.get("commit_token")


def transition(man, unit: str, to: str, because: str, reset: bool = False) -> str:
    """Move a unit to another stage, or refuse. Returns the stage it left.

    `reset` is for the two moves the stage machine has no edge for because
    the unit's work stops being current: a relock that expires the unit's
    spec, and the legacy abandon of an in-flight unit. It only ever targets
    `pending`.
    """
    if to not in STAGES:
        raise Operational("REFUSED", "%s is not a stage; stages: %s" % (to, ", ".join(STAGES)))
    state = unit_state(man, unit)
    current = unit_stage(state)
    legal = TRANSITIONS.get(current, ())
    if reset:
        if to != "pending":
            raise Operational("REFUSED", "a stage reset only targets pending, not %s" % to)
    elif to not in legal:
        raise Operational(
            "REFUSED",
            "%s is in stage %s and cannot move to %s; legal next stages: %s"
            % (unit, current, to, ", ".join(legal) or "none"),
            {"unit": unit, "stage": current, "requested": to, "legal": list(legal)},
        )
    _set_stage(state, to)
    append_log(
        man["run_id"],
        "note",
        "stage %s -> %s" % (current, to),
        unit=unit,
        because=because,
    )
    return current


def certify_stage(man, unit: str, because: str) -> None:
    """A clean verdict or an override closes a unit that has no assignment."""
    path = LEGACY_CERTIFY_PATH.get(unit_stage(unit_state(man, unit)), ())
    for stage in path:
        transition(man, unit, stage, because)


def sync_committed_stages(man) -> bool:
    """Mark certified units whose commit is on HEAD as integrated."""
    states = man.get("unit_state") or {}
    pending = [
        uid
        for uid, state in states.items()
        if unit_stage(state) == "certified" and state.get("commit_token")
    ]
    if not pending:
        return False
    committed = committed_units(man)
    changed = False
    for uid in sorted(pending):
        if uid in committed:
            transition(man, uid, "integrating", "commit found on HEAD")
            transition(man, uid, "integrated", "commit found on HEAD")
            changed = True
    return changed


def plan_abs(man) -> Path:
    return Path(man["repo"]) / man["plan_rel"]


def verify_plan_digest(man):
    path = plan_abs(man)
    if not path.exists():
        raise Operational(
            "BLOCKED",
            "locked plan is missing from the worktree: %s; restore it, or re-point the run with: "
            "plan-guard.py relock --run-id %s --acknowledge \"<reason>\"" % (path, man["run_id"]),
        )
    digest = sha256_bytes(path.read_bytes())
    if digest != man["plan_digest"]:
        raise Operational(
            "BLOCKED",
            "selected plan content no longer matches the locked digest; if the change is "
            "intended, record it with: plan-guard.py relock --run-id %s --acknowledge \"<reason>\""
            % man["run_id"],
            {"locked_digest": man["plan_digest"], "worktree_digest": digest},
        )
    return digest


def history_ref(man) -> str:
    """The ref whose history carries the run's certified commits."""
    return man["run_head_branch"] if man.get("teams") else "HEAD"


def committed_units(man):
    repo = Path(man["repo"])
    return {
        rec["unit"]
        for rec in commit_records(repo, man.get("base_head"), history_ref(man))
        if rec["unit"]
    }


def scoped_units(man) -> list:
    """Units this run executes: the --only unit alone, else the whole plan."""
    only = man.get("only_unit")
    return [only] if only else list(man.get("units", {}))


SCOPED_RECOVERY = (
    "ship %s in this run first, or record a deliberate exception: "
    "plan-guard.py allow-dependency --run-id %s --unit %s --reason \"<why>\""
)


def shipped_dependencies(man) -> set:
    """Units whose commits satisfy a dependency gate. A scoped run owns one unit,
    so only dependencies integrated in this run count."""
    return set() if man.get("only_unit") else committed_units(man)


def has_clean_verdict(man, unit: str) -> bool:
    state = man.get("unit_state", {}).get(unit, {})
    verdict = state.get("verdict")
    return bool(verdict and verdict.get("verdict") == "conforms")


# ------------------------------------------------------------------------- log


def log_path(run_id: str) -> Path:
    return run_dir(run_id) / "log.jsonl"


def read_log(run_id: str):
    path = log_path(run_id)
    if not path.exists():
        return []
    entries = []
    for lineno, line in enumerate(read_secure(path).decode("utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            entries.append(json.loads(line))
        except ValueError:
            raise TrustFailure(
                "decision log line %d is not valid JSON; the log has been tampered with "
                "or truncated" % lineno
            )
    return entries


def append_log(run_id: str, kind: str, text: str, unit=None, because=None):
    entries = read_log(run_id)
    prev = entries[-1]["hash"] if entries else ZERO_HASH
    entry = {
        "seq": len(entries) + 1,
        "ts": now_ts(),
        "kind": kind,
        "unit": unit,
        "text": text,
        "because": because,
        "prev_hash": prev,
    }
    entry["hash"] = sha256_text(prev + canonical(entry))
    path = log_path(run_id)
    existing = read_secure(path) if path.exists() else b""
    write_secure(path, existing + (canonical(entry) + "\n").encode("utf-8"))
    return entry


def verify_log(run_id: str):
    prev = ZERO_HASH
    entries = read_log(run_id)
    for entry in entries:
        body = {k: v for k, v in entry.items() if k != "hash"}
        if entry.get("prev_hash") != prev:
            raise TrustFailure(
                "decision log broken at seq %s: prev_hash does not match the previous entry"
                % entry.get("seq")
            )
        if sha256_text(prev + canonical(body)) != entry.get("hash"):
            raise TrustFailure(
                "decision log broken at seq %s: entry hash does not match its content"
                % entry.get("seq")
            )
        prev = entry["hash"]
    return entries


# -------------------------------------------------------------- validation


def validate_result(doc):
    schema = read_json_file(ce_prerequisite(RESULT_SCHEMA_REL))
    props = schema.get("properties", {})
    errors = []
    if not isinstance(doc, dict):
        return ["root: must be a JSON object"]
    for key in schema.get("required", []):
        if key not in doc:
            errors.append("%s: required" % key)
    for key in doc:
        if key not in props:
            errors.append("%s: additional properties are not allowed" % key)
    enum = props.get("terminal_status", {}).get("enum", [])
    if "terminal_status" in doc and doc["terminal_status"] not in enum:
        errors.append("terminal_status: must be one of %s" % "|".join(enum))
    if "summary" in doc and (
        not isinstance(doc["summary"], str) or not doc["summary"].strip()
    ):
        errors.append("summary: non-empty string required")
    for key in ("changed_files", "evidence"):
        if key in doc:
            value = doc[key]
            if not isinstance(value, list) or any(
                not isinstance(item, str) or not item.strip() for item in value
            ):
                errors.append("%s: array of non-empty strings required" % key)
            elif key == "changed_files" and len(set(value)) != len(value):
                errors.append("changed_files: items must be unique")
    expansion = doc.get("scope_expansion")
    if expansion is not None:
        if not isinstance(expansion, dict):
            errors.append("scope_expansion: must be null or an object")
        else:
            for key in expansion:
                if key not in ("requested_paths", "reason"):
                    errors.append(
                        "scope_expansion.%s: additional properties are not allowed" % key
                    )
            paths = expansion.get("requested_paths")
            if (
                not isinstance(paths, list)
                or not paths
                or any(not isinstance(p, str) or not p.strip() for p in paths)
                or len(set(paths)) != len(paths)
            ):
                errors.append(
                    "scope_expansion.requested_paths: non-empty unique array of strings required"
                )
            reason = expansion.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                errors.append("scope_expansion.reason: non-empty string required")
    return errors


def validate_verdict(doc, unit: str, plan_digest: str):
    if not isinstance(doc, dict):
        return ["root: must be a JSON object"]
    errors = []
    allowed = {"unit", "plan_digest", "verdict", "extra_work", "missing_work", "notes"}
    for key in doc:
        if key not in allowed:
            errors.append("%s: additional properties are not allowed" % key)
    if doc.get("unit") != unit:
        errors.append("unit: must be %s" % unit)
    if doc.get("plan_digest") != plan_digest:
        errors.append(
            "plan_digest: must be the locked digest %s - the reviewer must read the "
            "packet's plan, not a remembered one" % plan_digest
        )
    if doc.get("verdict") not in ("conforms", "drift"):
        errors.append("verdict: must be 'conforms' or 'drift'")
    for key in ("extra_work", "missing_work"):
        if key not in doc:
            errors.append(
                "%s: required - both drift directions must be answered, even when empty" % key
            )
        elif not isinstance(doc[key], list) or any(
            not isinstance(item, str) or not item.strip() for item in doc[key]
        ):
            errors.append("%s: array of non-empty strings required" % key)
    if "notes" in doc and not isinstance(doc["notes"], str):
        errors.append("notes: must be a string")
    if not errors and doc["verdict"] == "conforms":
        if doc["extra_work"] or doc["missing_work"]:
            errors.append(
                "verdict: contradicts its own findings - 'conforms' requires both "
                "extra_work and missing_work to be empty"
            )
    return errors


def mint_token(run_id, unit, plan_digest, packet_digest, payload_digest) -> str:
    material = "\0".join([run_id, unit, plan_digest, packet_digest or "", payload_digest])
    return sha256_text(material)[:32]


# ---------------------------------------------------------------- commands


def create_run_head(man, repo: Path) -> None:
    """Cut `ship/<run-id>/head` from the main checkout's HEAD and check it out
    in a controller-owned worktree beside the repository (KTD22).

    The main checkout's branch, index, and files are not touched: `git branch`
    and `git worktree add <path> <branch>` only add a ref and a sibling
    checkout.
    """
    head = current_head(repo)
    if not head:
        raise Operational("REFUSED", "%s has no commit to cut a run head from" % repo)
    branch = "ship/%s/head" % man["run_id"]
    if git(repo, "rev-parse", "--verify", "--quiet", "refs/heads/" + branch, check=False).strip():
        raise Operational(
            "REFUSED",
            "branch %s already exists with no run manifest behind it; delete it or use "
            "a new --run-id" % branch,
        )
    directory = worktrees_dir(repo, man["run_id"])
    directory.mkdir(parents=True, exist_ok=True)
    worktree = directory.resolve() / "head"
    original = git(repo, "symbolic-ref", "--short", "-q", "HEAD", check=False).strip() or None
    git(repo, "branch", branch, head)
    git(repo, "worktree", "add", str(worktree), branch)
    man.update(
        {
            "teams": True,
            "run_head_branch": branch,
            "head_worktree": str(worktree),
            "original_branch": original,
        }
    )


def unit_area(man, unit: str) -> str:
    return (man.get("units", {}).get(unit) or {}).get("area") or DEFAULT_AREA


def areas_of(man, scoped: bool = True) -> dict:
    """{area: [unit, ...]} in the order each area first appears, units in plan order."""
    units = man.get("units", {})
    names = scoped_units(man) if scoped else list(units)
    ordered = sorted((u for u in names if u in units), key=lambda u: units[u]["order"])
    areas = {}
    for uid in ordered:
        areas.setdefault(unit_area(man, uid), []).append(uid)
    return areas


def area_max_units(repo: Path):
    return positive_int_conf(repo, AREA_MAX_KEY, DEFAULT_AREA_MAX_UNITS)


def assert_areas_small(parsed, repo: Path) -> None:
    """Refuse an area with more units than can be finished and tested end to end at once."""
    limit = area_max_units(repo)[0]
    counts = Counter(info.get("area") or DEFAULT_AREA for info in parsed["units"].values())
    for area, n in counts.items():
        if n > limit:
            raise Operational(
                "REFUSED",
                "area %s has %d units; split it so each area is small enough to finish and test end "
                "to end before the next builds on it (an `**Area:**` field per unit, or `## ` headings "
                "under Implementation Units). The limit is %d (%s in %s)"
                % (area, n, limit, AREA_MAX_KEY, CONFIG_REL),
                {"area": area, "units": n, "limit": limit},
            )


def assert_plan_reads_whole(parsed, plan_text: str) -> None:
    """Refuse a plan whose units or order the controller would read differently from its author."""
    units = parsed["units"]
    stray = []
    for line in plan_text.splitlines():
        m = UNIT_LIKE_HEAD_RE.match(line)
        if m and not UNIT_HEAD_RE.match(line):
            stray.append(line.strip())
    if stray:
        raise Operational(
            "REFUSED",
            "these headings look like units and are not read as units, so they would never be built: "
            "%s. A unit heading is `### U<number>. <Title>` (U8, never U8a or a deeper heading): "
            "renumber them" % "; ".join(stray[:6]),
            {"unread_headings": stray},
        )
    other_plan = (
        "A unit of another plan is never written as a bare U-number in **Dependencies:** "
        "(write it with its plan's prefix, S2U4, or in words, \"Step 2 unit 4\"): the controller "
        "reads every U<number> there as a unit of this plan"
    )
    unknown = {u: sorted(d for d in info["dependencies"] if d not in units) for u, info in units.items()}
    unknown = {u: deps for u, deps in unknown.items() if deps}
    if unknown:
        raise Operational(
            "REFUSED",
            "dependencies on units this plan does not have: %s. %s"
            % ("; ".join("%s on %s" % (u, ", ".join(d)) for u, d in sorted(unknown.items())), other_plan),
            {"unknown_dependencies": unknown},
        )
    state, cycle = {}, []

    def walk(unit, trail):
        state[unit] = "open"
        for dep in units[unit]["dependencies"]:
            if cycle:
                return
            if state.get(dep) == "open":
                cycle.extend(trail[trail.index(dep):] + [dep] if dep in trail else [unit, dep])
            elif dep not in state:
                walk(dep, trail + [dep])
        state[unit] = "done"

    for unit in sorted(units, key=lambda u: units[u]["order"]):
        if unit not in state and not cycle:
            walk(unit, [unit])
    if cycle:
        raise Operational(
            "REFUSED",
            "the units' dependencies go round in a circle (%s), so none of them could ever start. %s"
            % (" -> ".join(cycle), other_plan),
            {"cycle": cycle},
        )


def unit_max_lines(repo: Path) -> int:
    return positive_int_conf(repo, UNIT_MAX_KEY, DEFAULT_UNIT_MAX_LINES)[0]


def sizing(repo, units):
    """Reserve room for the same growth factor used at review. Never change a lock."""
    limit = unit_max_lines(repo)
    target = max(1, int(limit / UNIT_GROWTH))
    return {"target_lines": target, "review_limit": int(limit * UNIT_GROWTH),
            "split_candidates": {u: info["size"] for u, info in units.items()
                                 if (info.get("size") or 0) > target}}


def tooling_inventory(repo):
    """Report configured entry points without running commands or revealing their arguments."""
    config = read_repo_config(repo)
    hooks = {}
    for key in ("ACCEPTANCE_COMMAND", "CANDIDATE_CHECK_COMMAND", "MUTATION_TEST_COMMAND",
                "RELATED_TESTS_COMMAND", "COVERAGE_COMMAND", "REACCEPT_COMMAND",
                "REACCEPT_LIST_COMMAND", "REACCEPT_BUDGET_COMMAND"):
        value = config.get(key, "").strip()
        if not value:
            hooks[key] = "unset"
            continue
        # A shell expression may resolve a tool at runtime. Never infer a pass from existence.
        hooks[key] = "configured"
        head = value.split()[0]
        if re.fullmatch(r"[a-zA-Z0-9_./+-]+", head) and "/" in head:
            path = repo / head
            hooks[key] = "present" if path.is_file() and os.access(path, os.X_OK) else "check_launcher"
    return hooks


def workload(man):
    """A read-only progress report, usable even before project tooling exists."""
    repo = Path(man["repo"])
    sizes = sizing(repo, man["units"])
    active = {}
    for uid, state in man.get("unit_state", {}).items():
        if not is_in_flight(state):
            continue
        planned = man["units"][uid].get("size")
        written = unit_written_lines(man, uid)
        checks = state.get("design_checks") or []
        active[uid] = {
            "stage": unit_stage(state), "planned_lines": planned, "written_lines": written,
            "over_estimate": bool(planned and written > planned),
            "over_review_limit": written > sizes["review_limit"],
            "design_checks": len(checks), "design_blocking": len(checks[-1]["blocking"]) if checks else None,
            "code_rounds": counted_rounds(state),
        }
    return {"run_id": man["run_id"], "tools": tooling_inventory(repo),
            "sizing": sizes, "active": active}


def assert_units_small(parsed, repo: Path) -> None:
    """Refuse a unit the plan does not size, or sizes beyond what one review can hold."""
    limit = unit_max_lines(repo)
    how = (
        "A unit is one operation end to end (its statement, its handler, its tests). Give each unit "
        "`**Size:** <n> lines`: the hand-written lines it adds, tests included, generated files left "
        "out. The limit is %d (%s in %s)" % (limit, UNIT_MAX_KEY, CONFIG_REL)
    )
    unsized = [uid for uid, info in parsed["units"].items() if info.get("size") is None]
    if unsized:
        raise Operational("REFUSED", "no size is planned for %s. %s" % (", ".join(unsized), how),
                          {"unsized": unsized, "limit": limit})
    big = {uid: info["size"] for uid, info in parsed["units"].items() if info["size"] > limit}
    if big:
        raise Operational(
            "REFUSED",
            "%s planned beyond the limit: split each into units that stand alone. %s"
            % (", ".join("%s (%d lines)" % kv for kv in sorted(big.items())), how),
            {"oversized": big, "limit": limit},
        )


def generated_globs(repo: Path) -> list:
    """Paths nobody writes by hand: AUTO_ALLOW_GENERATED and GENERATED_PATHS."""
    return auto_allow_globs(repo) + [
        g.strip() for g in (read_repo_config(repo).get("GENERATED_PATHS") or "").split(",") if g.strip()
    ]


def unit_written_lines(man, unit: str) -> int:
    """Lines the unit has added to its declared and claimed files, uncommitted, generated left out."""
    repo = unit_repo(man, unit)
    paths = sorted(set(unit_declared(man, unit) + own_claimed(man, unit)))
    if not paths:
        return 0
    generated, total = generated_globs(repo), 0
    for line in git(repo, "diff", "--numstat", "--no-renames", "HEAD", "--", *paths, check=False).splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and parts[0].isdigit() and not is_merge_free(parts[2], generated):
            total += int(parts[0])
    new = git(repo, "ls-files", "--others", "--exclude-standard", "-z", "--", *paths, check=False)
    for rel in (p for p in new.split("\0") if p and not is_merge_free(p, generated)):
        try:
            total += (repo / rel).read_bytes().count(b"\n")
        except OSError:
            continue
    return total


def require_unit_size(man, unit: str, state) -> None:
    """Before the first code review: a unit that outgrew its plan is split, not reviewed whole.
    Reviewers find a few defects per thousand lines; the size decides how many come back."""
    if "size" not in (man.get("gates") or ()) or state.get("review_rounds") or state.get("size_accepted"):
        return
    limit = int(unit_max_lines(Path(man["repo"])) * UNIT_GROWTH)
    lines = unit_written_lines(man, unit)
    if lines <= limit:
        return
    raise Operational(
        "UNIT_TOO_LARGE",
        "%s is %d written lines and is not reviewed whole above %d (%s x %s). Split it: keep the "
        "part that stands alone as %s, move the rest to a new unit in the plan and relock "
        "(plan-guard.py relock --run-id %s --acknowledge \"split %s\"). If it cannot be split, say "
        "why, on the record: plan-guard.py size-accept --run-id %s --unit %s --reason \"<why>\""
        % (unit, lines, limit, UNIT_MAX_KEY, UNIT_GROWTH, unit, man["run_id"], unit, man["run_id"], unit),
        {"unit": unit, "lines": lines, "limit": limit},
    )


def cmd_size_accept(args):
    """Let one unit be reviewed above the size limit, with the reason on the record."""
    man = load_manifest(args.run_id)
    require_briefed(man, args.unit, "accepting its size")
    reason = (args.reason or "").strip()
    if len(reason) < 40:
        raise Operational("REFUSED", "--reason must say why %s cannot be split (at least 40 characters)" % args.unit)
    state = unit_state(man, args.unit)
    lines = unit_written_lines(man, args.unit)
    state["size_accepted"] = {"reason": reason, "lines": lines, "at": now_ts()}
    save_manifest(man)
    append_log(args.run_id, "decision", "%s is reviewed whole at %d written lines" % (args.unit, lines),
               unit=args.unit, because=reason)
    return "SIZE_ACCEPTED", {"unit": args.unit, "lines": lines}


def require_contract(man, parsed, unit: str, beside) -> None:
    """Units are built side by side only against interfaces that are already committed."""
    if "size" not in (man.get("gates") or ()) or not beside or parsed["units"][unit].get("contract"):
        return
    area = parsed["units"][unit].get("area") or DEFAULT_AREA
    contracts = [u for u, info in parsed["units"].items()
                 if info.get("contract") and (info.get("area") or DEFAULT_AREA) == area]
    done = committed_units(man)
    if contracts and all(u in done for u in contracts):
        return
    raise Operational(
        "CONTRACT_FIRST",
        "%s cannot start beside %s: %s. Units built at the same time agree on their interfaces first, "
        "in a commit: the API definitions, tables, error codes and signatures they share, with no "
        "behaviour. Give the area a unit with `**Kind:** contract` that the others depend on and "
        "relock, or build %s after %s"
        % (unit, ", ".join(beside),
           "the contract of area %s (%s) is not committed" % (area, ", ".join(contracts)) if contracts
           else "area %s has no contract unit" % area,
           unit, ", ".join(beside)),
        {"unit": unit, "area": area, "contracts": contracts, "in_flight": list(beside)},
    )


def checkpoint_mode(repo: Path) -> str:
    raw = (read_repo_config(repo).get(CHECKPOINT_KEY) or DEFAULT_CHECKPOINT).strip().lower()
    if raw not in CHECKPOINT_MODES:
        raise Operational(
            "REFUSED", "%s in %s must be one of %s, got %r"
            % (CHECKPOINT_KEY, repo / CONFIG_REL, ", ".join(CHECKPOINT_MODES), raw),
        )
    return raw


def early_build(repo: Path) -> bool:
    raw = (read_repo_config(repo).get(EARLY_BUILD_KEY) or "off").strip().lower()
    if raw not in BOOLEAN_SPELLINGS:
        raise Operational(
            "REFUSED", "%s in %s must be on or off, got %r" % (EARLY_BUILD_KEY, repo / CONFIG_REL, raw)
        )
    return BOOLEAN_SPELLINGS[raw]


def plan_check_problems(text: str) -> list:
    """The required level-2 headings of the plan check that are missing or empty."""
    lines = text.splitlines()
    bodies, current = {}, None
    for line in lines:
        hit = H2_RE.match(line)
        if hit:
            current = hit.group(1).strip().lower()
            bodies.setdefault(current, [])
        elif MARKDOWN_HEADING_RE.match(line):
            current = None
        elif current is not None:
            bodies[current].append(line)
    return [
        name for name in PLAN_CHECK_HEADINGS
        if not any(ln.strip() for ln in bodies.get(name.lower(), []))
    ]


def read_plan_check(args):
    """(file bytes, approval or None) of a valid plan check, or (None, None) when it is
    skipped on the record; a refusal when neither was given."""
    skipped = (getattr(args, "no_plan_check", None) or "").strip()
    if getattr(args, "no_plan_check", None) is not None and not skipped:
        raise Operational("REFUSED", "--no-plan-check needs a reason: it is logged and shown by audit")
    if skipped:
        if args.plan_check or args.approval:
            raise Operational("REFUSED", "--no-plan-check excludes --plan-check and --approval")
        return None, None
    recovery = (
        "lock --run-id %s --plan %s --plan-check <file with the headings %s>"
        % (args.run_id, args.plan, ", ".join("## " + h for h in PLAN_CHECK_HEADINGS))
    )
    if not args.plan_check:
        raise Operational(
            "REFUSED",
            "a plan is locked with its plan check: --plan-check FILE (and --approval TEXT when the "
            "user approved it), or --no-plan-check REASON; run: plan-guard.py " + recovery,
        )
    path = Path(args.plan_check)
    if not path.is_file():
        raise Operational("NOT_FOUND", "plan check file does not exist: %s" % path)
    data = path.read_bytes()
    missing = plan_check_problems(data.decode("utf-8", "replace"))
    if missing:
        raise Operational(
            "REFUSED",
            "the plan check lacks %s (each level-2 heading needs at least one line under it); "
            "fix %s, then run: plan-guard.py %s"
            % (", ".join("## " + m for m in missing), path, recovery),
            {"missing": missing},
        )
    return data, (args.approval or "").strip() or None


PLAN_LENSES = ("data", "failure", "security", "consistency")


def decision_conflicts(repo, text):
    proposed = re.findall(r"(?im)^\s*(?:[-*] )?\**(?:new|proposed) decision[: *]+(\d{4,})\b", text)
    cited = set(proposed) | set(re.findall(r"(?i)\bdecision\s+(\d{4,})\b", text))
    if not cited:
        return []
    paths = {str(p.relative_to(repo)) for p in (repo / "docs/decisions").glob("*.md")}
    refs = git(repo, "for-each-ref", "--format=%(tree)", "refs/heads", "refs/remotes")
    for tree in sorted(set(refs.split())):
        paths.update(git(repo, "ls-tree", "-r", "--name-only", tree, "--", "docs/decisions").splitlines())
    problems = []
    for number in sorted(cited):
        hits = sorted(p for p in paths if re.match(number + r"[-_.]", Path(p).name))
        if len(hits) > 1 or (number in proposed and (hits or proposed.count(number) > 1)):
            problems.append("decision %s already allocated: %s" % (number, ", ".join(hits) or "twice in plan"))
    return problems


def section_problems(repo, plan, text):
    """Local Markdown section links only. Never fetch external URLs."""
    from urllib.parse import unquote
    anchors = {}
    for name, anchor in re.findall(r"\]\(([^#()\s]*?\.md|)#([^()\s]+)\)", text, re.I):
        if ":" in name:
            continue
        path = (plan.parent / unquote(name)).resolve() if name else plan
        if repo not in path.parents or not path.is_file():
            yield "missing or outside repository: %s#%s" % (name, anchor)
            continue
        if path not in anchors:
            ids = set()
            source = text if path == plan else path.read_text(encoding="utf-8")
            for heading in re.findall(r"(?m)^#{1,6}[ \t]+(.+)$", source):
                slug = re.sub(r"[^\w -]", "", heading.strip().lower()).replace(" ", "-")
                key, n = slug, 0
                while key in ids:
                    n += 1
                    key = "%s-%d" % (slug, n)
                ids.add(key)
            anchors[path] = ids
        if unquote(anchor) not in anchors[path]:
            yield "missing section: %s#%s" % (name, anchor)


def mutation_reach(repo, units):
    """Planning hints only. Old maps are never proof that a test passed."""
    template = read_repo_config(repo).get("MUTATION_PERTEST_MAP")
    if not template:
        return {}
    report = {}
    for unit, info in units.items():
        broad, unknown = [], []
        for path in info["files"]:
            if not path.endswith(".go") or path.endswith("_test.go"):
                continue
            name = template.replace("{file_sha256}", hashlib.sha256(path.encode()).hexdigest()).replace("{file}", path)
            try:
                doc = json.loads((repo / name).read_text())
                if not isinstance(doc, dict) or doc.get("file", path) != path:
                    raise ValueError()
                hits = Counter()
                for test in doc["tests"].values():
                    lines = test["lines"]
                    if not isinstance(lines, list) or not all(type(n) is int and n > 0 for n in lines):
                        raise ValueError()
                    hits.update(set(lines))
                if not hits:
                    raise ValueError()
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                unknown.append(path)
                continue
            # A common constructor must not hide a second hot branch in another function.
            try:
                source = (repo / path).read_text().splitlines()
            except (OSError, UnicodeError):
                source = []
            functions = {}
            name = ""
            for line, text in enumerate(source, 1):
                match = re.match(r"^func (?:\([^)]*\) )?(\w+)", text)
                if match:
                    name = match[1]
                functions[line] = name
            reported = set()
            for line, count in hits.most_common():
                if count < 50 or len(reported) >= 5:
                    break
                function = functions.get(line, "")
                if function not in reported:
                    reported.add(function)
                    hint = dict(file=path, line=line, historical_tests=count)
                    if function:
                        hint["function"] = function
                    broad.append(hint)
        if broad or unknown:
            report[unit] = dict(broad=broad, unmeasured=unknown)
    return report


def planning_report(repo, plan, text, parsed):
    problems = decision_conflicts(repo, text) + list(section_problems(repo, plan, text))
    units = parsed["units"]
    if parsed["duplicates"]:
        problems.append("duplicate units: " + ", ".join(parsed["duplicates"]))
    declared = re.findall(r"(?m)^[ \t]*(?:[-*] |#{1,6} )?\**(R\d+)\b", text.split("## Implementation Units")[0])
    coverage = {rid: [] for rid in declared}
    areas = {}
    for uid, info in units.items():
        fields = parse_fields(info["body"].splitlines()[1:])
        if not info["size"] and info["size"] is not None:
            problems.append("%s needs a positive size" % uid)
        if re.search(r"\bU\d+\s*(?:[-–—]|to)\s*U?\d+", fields.get("Dependencies", "")):
            problems.append("%s must list dependencies individually, ranges drop intermediate units" % uid)
        requirements = fields.get("Requirements", "")
        refs = set(re.findall(r"\bR\d+\b", requirements))
        for start, end in re.findall(r"\bR(\d+)\s*(?:[-–—]|to)\s*R?(\d+)\b", requirements):
            if not 0 <= int(end) - int(start) < len(coverage):
                problems.append("%s has an invalid requirement range R%s-R%s" % (uid, start, end))
            else:
                refs.update("R%d" % i for i in range(int(start), int(end) + 1))
        for rid in sorted(refs):
            if rid in coverage:
                coverage[rid].append(uid)
            elif declared:
                problems.append("%s names undeclared %s" % (uid, rid))
        areas.setdefault(info["area"], []).append(uid)
    for rid, owners in coverage.items():
        if not owners:
            problems.append("%s has no unit" % rid)
        if declared.count(rid) > 1:
            problems.append("duplicate requirement %s" % rid)
    for area, members in areas.items():
        contracts = [u for u in members if units[u]["contract"]]
        if contracts and (contracts != members[:1] or any(
                contracts[0] not in units[u]["dependencies"] for u in members[1:])):
            problems.append("%s needs one leading contract and a dependency on it in every following unit" % area)
    return {"problems": problems, "coverage": coverage, "areas": areas}


def test_template(parsed):
    return {"units": {uid: dict(fast="", integration="", basis="", critical=None,
                                fast_s=None, integration_s=None, mutation_s=None)
                      for uid in parsed["units"]},
            "exit": [{"name": "", "lane": "", "seconds": None}]}


def test_forecast(parsed, spec):
    def require(ok, message):
        if not ok:
            raise Operational("REFUSED", "test plan: " + message)

    def seconds(n):
        return type(n) is int and n >= 0

    def named(s):
        return isinstance(s, str) and bool(s.strip())

    require(isinstance(spec, dict) and isinstance(spec.get("units"), dict), "expected units object")
    units = spec["units"]
    diff = sorted(set(units) ^ set(parsed["units"]))
    require(not diff, "missing or obsolete units " + ", ".join(diff))
    totals, warnings = {}, []
    for uid, row in units.items():
        require(isinstance(row, dict) and all(named(row.get(k)) for k in ("fast", "integration", "basis")),
                uid + " needs fast, integration and basis")
        require(type(row.get("critical")) is bool, uid + " needs critical true or false")
        keys = ("fast_s", "integration_s", "mutation_s")
        require(all(seconds(row.get(k)) for k in keys) and row["fast_s"] > 0, uid + " invalid seconds")
        require(row["mutation_s"] or named(row.get("mutation_gap")), uid + " needs mutation_gap")
        limit = 900 if row["critical"] else 300
        if row["mutation_s"] > limit:
            warnings.append("%s mutation exceeds %ds" % (uid, limit))
        totals[uid] = sum(row[k] for k in keys)
    lanes = dict.fromkeys(("database", "browser", "static", "deploy", "exclusive"), 0)
    require(isinstance(spec.get("exit"), list) and spec["exit"], "list final checks")
    names = set()
    for check in spec["exit"]:
        require(isinstance(check, dict) and named(check.get("name")) and check["name"] not in names,
                "missing or duplicate final check")
        names.add(check["name"])
        require(named(check.get("lane")) and check["lane"] in lanes and seconds(check.get("seconds"))
                and check["seconds"] > 0, "invalid lane or seconds for " + check["name"])
        lanes[check["lane"]] += check["seconds"]
    wait = lanes["exclusive"] + max(v for k, v in lanes.items() if k != "exclusive")
    if wait >= 1800:
        warnings.append("final wait reaches 30 minutes")
    return dict(unit_seconds=totals, mutation_seconds=sum(row["mutation_s"] for row in units.values()),
                lanes=lanes, serial_exit_seconds=sum(lanes.values()), parallel_exit_seconds=wait, warnings=warnings)


def cmd_preflight(args):
    plan = Path(args.plan).resolve()
    if not plan.is_file():
        raise Operational("NOT_FOUND", "missing plan: %s" % plan)
    repo = repo_toplevel(plan.parent)
    data = plan.read_bytes()
    text = data.decode("utf-8")
    parsed = parse_plan(text)
    if args.test_template:
        print(json.dumps(test_template(parsed), indent=2))
        return 0
    report = planning_report(repo, plan, text, parsed)
    report["missing_sections"] = [name for name in PACKET_SECTIONS if name not in parsed["sections"]]
    report["mutation_reach"] = mutation_reach(repo, parsed["units"])
    if args.test_plan:
        report["test_forecast"] = test_forecast(parsed, read_json_file(Path(args.test_plan)))
    limit = unit_max_lines(repo)
    report["plan_digest"] = sha256_bytes(data)
    report["limit"] = limit
    report["sizing"] = sizing(repo, parsed["units"])
    report["tools"] = tooling_inventory(repo)
    report["slices"] = {
        u: {"estimate": i["size"], "minimum_parts": math.ceil(i["size"] / limit) if i["size"] else None}
        for u, i in parsed["units"].items() if not i["size"] or i["size"] > limit
    }
    report["serial_areas"] = [a for a, ids in report["areas"].items()
                              if len(ids) > 1 and not parsed["units"][ids[0]]["contract"]]
    try:
        assert_plan_lockable(parsed, text, "preflight --plan " + str(plan))
    except Operational as exc:
        report["build_blocker"] = str(exc)
        if not parsed["units"]:
            report["problems"].append(str(exc))
    for check, values in ((assert_plan_reads_whole, (parsed, text)), (assert_units_small, (parsed, repo)),
                          (assert_areas_small, (parsed, repo)), (assert_checkpoint_order, (parsed, repo))):
        try:
            check(*values)
        except Operational as exc:
            report["problems"].append(str(exc))
    if report["problems"]:
        raise Operational("REFUSED", "resolve planning problems before review", report)
    if args.reviews:
        validate_reviews(args.reviews, report["plan_digest"])
        return "REVIEWED", report
    return "READY", report


def require_planning(repo, plan, text, parsed, digest, review_path, skipped):
    problems = planning_report(repo, plan, text, parsed)["problems"]
    if problems:
        raise Operational("REFUSED", "; ".join(problems), {"problems": problems})
    if skipped or len(parsed["units"]) == 1:
        return None, None
    reviewed = validate_reviews(review_path, digest)
    test_path = plan.with_name(plan.stem + "-tests.json")
    if not test_path.is_file():
        raise Operational("REFUSED", "run ship-plan's test cost pass and save " + str(test_path))
    return reviewed, test_forecast(parsed, read_json_file(test_path))


def validate_reviews(review_path, digest):
    if not review_path:
        raise Operational("REFUSED", "multi-unit plan needs --reviews JSON (see ship-loop Step 1)")
    record = read_json_file(Path(review_path))
    if (not isinstance(record, dict) or record.get("plan_digest") != digest
            or set(record) - {"plan_digest", "reviews", "recheck"}):
        raise Operational("REFUSED", "reviews must cover the final plan digest from preflight")
    reviews = record.get("reviews")
    if not isinstance(reviews, dict) or set(reviews) != set(PLAN_LENSES):
        raise Operational("REFUSED", "one review each: " + ", ".join(PLAN_LENSES))
    findings, reviewers = set(), set()
    for lens, entry in reviews.items():
        if (not isinstance(entry, dict) or set(entry) != {"session", "summary", "findings"}
                or not isinstance(entry.get("findings"), dict)
                or not all(isinstance(entry.get(k), str) and entry[k].strip() for k in ("session", "summary"))):
            raise Operational("REFUSED", "%s needs session, summary and findings object" % lens)
        reviewers.add(entry["session"].strip())
        for key, issue in entry["findings"].items():
            if not key.strip() or key in findings or not isinstance(issue, str) or not issue.strip():
                raise Operational("REFUSED", "each finding needs a unique ID and description")
            findings.add(key)
    if len(reviewers) != len(PLAN_LENSES):
        raise Operational("REFUSED", "use a fresh session per lens")
    check = record.get("recheck")
    if findings:
        if (not isinstance(check, dict) or not isinstance(check.get("session"), str)
                or not check["session"].strip() or not isinstance(check.get("closed"), dict)
                or set(check["closed"]) != findings or set(check) != {"session", "closed"}
                or not all(isinstance(v, str) and v.strip() for v in check["closed"].values())):
            raise Operational("REFUSED", "one recheck must close exactly the original IDs with evidence")
    elif check is not None:
        raise Operational("REFUSED", "no findings to recheck")
    return record


def lock_gates() -> list:
    raw = os.environ.get(GATES_ENV)
    if raw is None:
        return list(RUN_GATES)
    names = [n.strip() for n in raw.split(",") if n.strip() and n.strip() != "none"]
    unknown = [n for n in names if n not in RUN_GATES]
    if unknown:
        raise Operational("REFUSED", "%s names no gate: %s (gates: %s)" % (GATES_ENV, ", ".join(unknown), ", ".join(RUN_GATES)))
    return [g for g in RUN_GATES if g in names]


def cmd_lock(args):
    if not RUN_ID_RE.match(args.run_id):
        raise Operational("REFUSED", "invalid --run-id (allowed: A-Za-z0-9._- up to 128)")
    plan = Path(args.plan).expanduser()
    if not plan.exists():
        raise Operational("NOT_FOUND", "plan file does not exist: %s" % plan)
    plan = plan.resolve()
    repo = repo_toplevel(Path(args.repo).resolve() if args.repo else plan.parent)
    try:
        plan_rel = str(plan.relative_to(repo))
    except ValueError:
        raise Operational(
            "REFUSED",
            "plan %s is outside the repository %s; move the plan into the repo so the "
            "digest can be checkpointed" % (plan, repo),
        )

    digest = sha256_bytes(plan.read_bytes())
    plan_text = plan.read_text(encoding="utf-8")
    parsed = parse_plan(plan_text)
    assert_plan_lockable(parsed, plan_text, "lock --run-id %s --plan %s" % (args.run_id, args.plan))
    # Before any packet can brief a worker on it. Validating only at verdict
    # meant the escaping path was handed out as a spec first and refused after
    # the work was done.
    for uid, info in parsed["units"].items():
        assert_declared_paths_safe(uid, info["files"])

    new_run = not manifest_path(args.run_id).exists()
    plan_check_data = approval = None
    if new_run:
        plan_check_data, approval = read_plan_check(args)
        assert_areas_small(parsed, repo)
        if "lint" in lock_gates():
            assert_plan_reads_whole(parsed, plan_text)
        if "size" in lock_gates():
            assert_units_small(parsed, repo)
        if "planning" in lock_gates():
            reviews, forecast = require_planning(repo, plan, plan_text, parsed, digest, args.reviews, plan_check_data is None)
        require_checklist(repo, lock_gates(), "lock the run")

    only = getattr(args, "only", None)
    if only and not args.teams:
        raise Operational("REFUSED", "--only needs --teams: it scopes a Teams run to one unit")
    if only and only not in parsed["units"]:
        raise Operational(
            "REFUSED",
            "--only %s is not a unit in %s; known units: %s"
            % (only, plan_rel, ", ".join(parsed["units"]) or "none"),
        )

    secure_dir(run_dir(args.run_id))
    for sub in ("packets", "results", "verdicts"):
        secure_dir(run_dir(args.run_id) / sub)

    resumed = False
    if manifest_path(args.run_id).exists():
        existing = load_manifest(args.run_id)
        if existing.get("plan_rel") != plan_rel:
            raise Operational(
                "REFUSED",
                "run '%s' is locked to a different plan (%s); use a new --run-id"
                % (args.run_id, existing.get("plan_rel")),
            )
        if existing.get("plan_digest") != digest:
            raise Operational(
                "REFUSED",
                "run '%s' is locked to different plan content; if the plan legitimately "
                "changed, record it with: plan-guard.py relock --run-id %s --acknowledge "
                "\"<reason>\"" % (args.run_id, args.run_id),
                {"locked_digest": existing.get("plan_digest"), "worktree_digest": digest},
            )
        if existing.get("only_unit") != only:
            raise Operational(
                "REFUSED",
                "run '%s' is locked with --only %s; resume it with the same --only, or use a "
                "new --run-id" % (args.run_id, existing.get("only_unit") or "(none)"),
            )
        man = existing
        resumed = True
        if args.teams and not man.get("teams"):
            raise Operational(
                "REFUSED",
                "run '%s' was locked without --teams and cannot become a Teams run; "
                "use a new --run-id" % args.run_id,
            )
    else:
        man = {
            "version": MANIFEST_VERSION,
            "run_id": args.run_id,
            "repo": str(repo),
            "plan_rel": plan_rel,
            "created_ts": now_ts(),
            "base_head": current_head(repo),
            "unit_state": {},
            "delegation": getattr(args, "delegation", None) or "native",
            "gates": lock_gates(),
        }
        if "freeze" in man["gates"]:
            hold_skill(man)
        if "planning" in man["gates"]:
            man["plan_reviews"] = reviews
            man["test_forecast"] = forecast
        if plan_check_data is None:
            man["plan_check"] = {"skipped": args.no_plan_check.strip()}
        else:
            write_secure(run_dir(args.run_id) / PLAN_CHECK_FILE, plan_check_data)
            man["plan_check"] = {
                "sha256": sha256_bytes(plan_check_data), "approval": approval, "at": now_ts(),
            }

    man["plan_digest"] = digest
    man["units"] = {
        uid: unit_record(info) for uid, info in parsed["units"].items()
    }
    man["duplicate_units"] = parsed["duplicates"]
    if only and not resumed:
        man["only_unit"] = only
    if args.teams and not man.get("teams"):
        create_run_head(man, repo)
    save_manifest(man)
    if not resumed:
        if plan_check_data is None:
            append_log(args.run_id, "decision", "plan check skipped: %s" % man["plan_check"]["skipped"])
        else:
            append_log(args.run_id, "decision", "plan checked: %s" % man["plan_check"]["sha256"][:8])
            if approval:
                append_log(args.run_id, "decision", "plan approved by the user: %s" % approval)

    reap_stale_runs(repo, exempt_run_id=args.run_id)
    # Also prune here, not only in release: a run released once with no later
    # release in this state root would otherwise keep its state forever, and
    # lock is the command guaranteed to run at the start of every new run.
    prune_collectable_state()
    if man.get("teams"):
        touch_active_run(Path(man["head_worktree"]), args.run_id, create=True)
    else:
        touch_active_run(repo, args.run_id, create=True)

    body = {
        "run_id": args.run_id,
        "repo": str(repo),
        "plan_rel": plan_rel,
        "plan_digest": digest,
        "gates": man.get("gates") or [],
        "skill_changed": skill_changes(man),
        "base_head": man["base_head"],
        "units": [
            {
                "unit": uid,
                "title": man["units"][uid]["title"],
                "area": man["units"][uid]["area"],
                "dependencies": man["units"][uid]["dependencies"],
                "files": man["units"][uid]["files"],
            }
            for uid in sorted(man["units"], key=lambda u: man["units"][u]["order"])
        ],
    }
    if man.get("plan_check"):
        body["plan_check"] = man["plan_check"]
    if parsed["duplicates"]:
        body["duplicate_units"] = parsed["duplicates"]
    if man.get("teams"):
        body.update(
            {
                "teams": True,
                "run_head_branch": man["run_head_branch"],
                "head_worktree": man["head_worktree"],
                "original_branch": man.get("original_branch"),
            }
        )
        if man.get("only_unit"):
            body["only_unit"] = man["only_unit"]
    return ("RESUMED" if resumed else "LOCKED"), body


SHARED_SURFACES = {
    "package.json",
    "pnpm-lock.yaml",
    "package-lock.json",
    "yarn.lock",
    "bun.lock",
    "cargo.lock",
    "go.sum",
    "makefile",
}


def leaf_name(path: str) -> str:
    return path.replace("\\", "/").rstrip("/").split("/")[-1].lower()


def is_shared_surface(path: str) -> bool:
    name = leaf_name(path)
    if name in SHARED_SURFACES:
        return True
    return name.startswith("vite.config.") or name.startswith("webpack.config.")


def units_in_flight(man, except_unit: str) -> list:
    return sorted(
        uid
        for uid, state in (man.get("unit_state") or {}).items()
        if uid != except_unit and is_in_flight(state)
    )


def wave_collisions(files, man, open_units: list) -> list:
    """Shared-checkout wave: disjoint declared files, no install or build surface."""
    incoming = [f.replace("\\", "/") for f in files]
    reasons = []
    for path in incoming:
        if is_shared_surface(path):
            reasons.append("%s is a shared surface" % path)
    for uid in open_units:
        declared = (man.get("unit_state") or {}).get(uid, {}).get("files_declared") or []
        other = [f.replace("\\", "/") for f in declared]
        overlap = sorted(set(incoming) & set(other))
        if overlap:
            reasons.append("%s also declares %s" % (uid, ", ".join(overlap)))
        for path in other:
            if is_shared_surface(path):
                reasons.append("%s declares shared surface %s" % (uid, path))
    return reasons


def recorded_checkpoint(man, area: str):
    """The latest recorded checkpoint of an area, or None."""
    found = [c for c in man.get("checkpoints") or [] if c.get("area") == area]
    return found[-1] if found else None


def checkpoint_view(record):
    if not record:
        return None
    return {"report": (record.get("report_sha") or "")[:8], "approval": record.get("approval")}


def plan_dependency_closure(man, unit: str) -> set:
    """Every unit of this plan the unit depends on, directly or through other units."""
    units = man.get("units") or {}
    seen, todo = set(), list((units.get(unit) or {}).get("dependencies") or [])
    while todo:
        dep = todo.pop()
        if dep in seen or dep not in units:
            continue
        seen.add(dep)
        todo.extend(units[dep].get("dependencies") or [])
    return seen


def earlier_checkpoint_areas(man, unit, areas):
    """Use the same edges in preflight and in the live checkpoint gate."""
    if checkpoint_mode(Path(man["repo"])) == "none":
        return
    mine = unit_area(man, unit)
    gate = (read_repo_config(Path(man["repo"])).get(AREA_GATE_KEY) or "order").strip().lower()
    if gate not in AREA_GATE_MODES:
        raise Operational(
            "REFUSED", "%s in %s must be one of %s, got %r"
            % (AREA_GATE_KEY, Path(man["repo"]) / CONFIG_REL, ", ".join(AREA_GATE_MODES), gate)
        )
    needed = None
    if gate == "dependencies":
        needed = {unit_area(man, dep) for dep in plan_dependency_closure(man, unit)}
    for name in areas:
        if name == mine:
            return
        if needed is not None and name not in needed:
            continue
        yield name


def assert_checkpoint_order(parsed, repo):
    """A checkpoint can depend on the very unit waiting for it, even in an acyclic plan."""
    areas = areas_of(parsed)
    plan = dict(parsed, repo=repo)
    graph = graphlib.TopologicalSorter()
    for area, members in areas.items():
        graph.add("checkpoint(%s)" % area, *members)
    for uid, info in parsed["units"].items():
        required = earlier_checkpoint_areas(plan, uid, areas)
        graph.add(uid, *info["dependencies"], *("checkpoint(%s)" % name for name in required))
    try:
        graph.prepare()
    except graphlib.CycleError as exc:
        # Ordinary unit cycles have a separate diagnostic in assert_plan_reads_whole.
        cycle = list(reversed(exc.args[1]))
        if any(node.startswith("checkpoint(") for node in cycle):
            raise Operational("REFUSED", "checkpoint dependency cycle (%s). Split the later work "
                              "into its own area before review." % " waits for ".join(cycle)) from exc


def require_earlier_checkpoints(man, unit: str) -> None:
    """CHECKPOINT=area: no unit starts while an earlier area of the run has no accepted checkpoint.
    With EARLY_BUILD=on a unit may start, but nothing of it is reviewed, certified or overridden."""
    areas = areas_of(man)
    for name in earlier_checkpoint_areas(man, unit, areas):
        if recorded_checkpoint(man, name) is None:
            raise Operational(
                "CHECKPOINT_NEEDED",
                "area %s is finished: test it end to end yourself, write the report, then record it: "
                "plan-guard.py checkpoint --run-id %s --area %s --report <file>%s"
                % (name, man["run_id"], shlex.quote(name),
                   ' --approval "<the user\'s words>"' if checkpoint_mode(Path(man["repo"])) == "user" else ""),
                {"unit": unit, "area": name, "units_of_area": areas[name]},
            )


def cmd_checkpoint(args):
    """Record that an area was tested end to end: the driver's report, and the user's words when asked."""
    man = load_manifest(args.run_id)
    areas = areas_of(man)
    if args.area not in areas:
        raise Operational(
            "NOT_FOUND",
            "%s is not an area of this run; areas: %s" % (args.area, ", ".join(areas) or "none"),
            {"areas": list(areas)},
        )
    done = committed_units(man)
    open_units = [u for u in areas[args.area] if u not in done]
    if open_units:
        raise Operational(
            "REFUSED",
            "area %s still has units without a commit (%s); finish them, then record the checkpoint"
            % (args.area, ", ".join(open_units)),
            {"area": args.area, "uncommitted": open_units},
        )
    require_ci(man, "close area %s" % args.area, units=areas[args.area])
    repo = Path(man.get("head_worktree") or man["repo"])
    final = args.area == next(reversed(areas_of(man, scoped=False)))
    require_reaccept(man, repo, area=final or not full_at_run(repo))
    owed = deferred_owed(man, areas[args.area])
    holds = (read_repo_config(Path(man["repo"])).get(DEFERRED_HOLDS_KEY) or "on").strip().lower()
    if holds not in ("on", "off"):
        raise Operational(
            "REFUSED", "%s in %s must be on or off, got %r" % (DEFERRED_HOLDS_KEY, Path(man["repo"]) / CONFIG_REL, holds)
        )
    if owed and holds == "on":
        raise Operational(
            "REFUSED",
            "area %s has deferred quality legs still owed (%s); run them and record the rounds (plan-guard.py quality), "
            "then record the checkpoint" % (args.area, "; ".join(owed)),
            {"area": args.area, "deferred_owed": owed},
        )
    report = Path(args.report)
    if not report.is_file():
        raise Operational("NOT_FOUND", "report file does not exist: %s" % report)
    data = report.read_bytes()
    size = len(re.sub(r"\s", "", data.decode("utf-8", "replace")))
    if size < CHECKPOINT_REPORT_MIN_CHARS:
        raise Operational(
            "REFUSED",
            "the report has %d non-blank characters; at least %d are needed. Write what you ran "
            "end to end in area %s, on what data, and what you saw"
            % (size, CHECKPOINT_REPORT_MIN_CHARS, args.area),
            {"area": args.area, "length": size, "minimum": CHECKPOINT_REPORT_MIN_CHARS},
        )
    approval = (args.approval or "").strip() or None
    if checkpoint_mode(Path(man["repo"])) == "user" and not approval:
        raise Operational(
            "REFUSED",
            "%s=user: area %s needs the user's words: plan-guard.py checkpoint --run-id %s --area %s "
            "--report %s --approval \"<the user's words>\""
            % (CHECKPOINT_KEY, args.area, args.run_id, shlex.quote(args.area), args.report),
        )
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", args.area).strip("._") or "area"
    write_secure(run_dir(args.run_id) / AREA_REPORTS_DIR / ("%s.md" % name), data)
    sha = sha256_bytes(data)
    man.setdefault("checkpoints", []).append(
        {"area": args.area, "report_sha": sha, "approval": approval, "deferred_owed": owed, "at": now_ts()}
    )
    save_manifest(man)
    append_log(args.run_id, "decision", "area %s tested end to end: %s" % (args.area, sha[:8]))
    if owed:
        append_log(args.run_id, "decision", "area %s recorded with deferred legs still owed (%s=off): %s"
                   % (args.area, DEFERRED_HOLDS_KEY, "; ".join(owed)))
    if approval:
        append_log(args.run_id, "decision", "area %s accepted by the user: %s" % (args.area, approval))
    return "CHECKPOINT", {"area": args.area, "units": areas[args.area], "report_sha": sha, "approval": approval,
                          "deferred_owed": owed, "metrics": record_metrics(man)}


def register_worktree(man, unit: str, raw: str) -> str:
    """Validate --worktree for a unit and return its resolved path, or refuse."""
    main = Path(man["repo"]).resolve()
    path = Path(raw).resolve()

    def refuse(why):
        raise Operational(
            "REFUSED",
            "--worktree %s: %s. Create one with: git -C %s worktree add -b <branch> <path> "
            "<run branch>, then re-run packet with --worktree <path>" % (raw, why, main),
            {"unit": unit, "worktree": str(path)},
        )

    held = unit_state(man, unit).get("worktree")
    if held and held != str(path):
        refuse("%s already has the worktree %s registered" % (unit, held))
    if not path.is_dir() or git_common_dir(path) is None:
        refuse("not a git worktree on disk")
    if path == main:
        refuse("that is the run's main checkout")
    if git_common_dir(path) != git_common_dir(main):
        refuse("not a worktree of this run's repository")
    if _git_discovered(path, "rev-parse", "--show-toplevel").strip() != str(path):
        refuse("not the top of a worktree")
    branch = _git_discovered(path, "symbolic-ref", "--short", "-q", "HEAD").strip()
    if not branch or branch == _git_discovered(main, "symbolic-ref", "--short", "-q", "HEAD").strip():
        refuse("it must be on a branch other than the main checkout's")
    return str(path)


def checklist_rows(repo: Path) -> tuple:
    path = repo / ((read_repo_config(repo).get(CHECKLIST_KEY) or "").strip() or DEFAULT_CHECKLIST)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return path, []
    return path, [line for line in text.splitlines() if CHECKLIST_ROW_RE.match(line)]


def require_checklist(repo: Path, gates, what: str) -> None:
    """A list that only grows stops being read: past the limit, something leaves before anything starts."""
    if "checklist" not in (gates or ()):
        return
    path, rows = checklist_rows(repo)
    limit = positive_int_conf(repo, CHECKLIST_MAX_KEY, DEFAULT_CHECKLIST_MAX)[0]
    if len(rows) <= limit:
        return
    raise Operational(
        "CHECKLIST_FULL",
        "cannot %s: %s has %d rows and the limit is %d (%s). For each row, in this order: if a test, "
        "a lint rule or a script can catch it, add that check to the project's own checks, prove it "
        "fails on a planted fault, and delete the row; if a design reviewer can answer it from a "
        "design note, keep it as one question; otherwise delete it. A new row replaces an old one"
        % (what, path, len(rows), limit, CHECKLIST_MAX_KEY),
        {"rows": len(rows), "limit": limit, "file": str(path)},
    )


def skill_files() -> dict:
    """{path: hash} of the files that decide how a run behaves; tests and caches left out."""
    root = Path(os.environ.get(SKILL_ROOT_ENV) or Path(__file__).resolve().parents[2])
    out = {}
    for part in SKILL_PARTS:
        base = root / part
        for path in sorted(base.rglob("*")) if base.is_dir() else []:
            parts = path.relative_to(root).parts
            rel = "/".join(parts)
            # Caches and tool droppings (.pytest_cache, __pycache__) change by themselves.
            if (not path.is_file() or any(p.startswith(".") or p in ("__pycache__", "tests") for p in parts)
                    or "selftest" in path.name or path.suffix == ".pyc"):
                continue
            out[rel] = sha256_bytes(path.read_bytes())[:16]
    return out


def skill_changes(man) -> list:
    """Skill files that differ from the ones this run is held to; empty when it is not held."""
    held = (man.get("skill") or {}).get("files")
    if "freeze" not in (man.get("gates") or ()) or held is None:
        return []
    now = skill_files()
    return sorted(rel for rel in set(held) | set(now) if held.get(rel) != now.get(rel))


def last_skill_record(man):
    """(run id, {path: hash}) of the skill the project's last measured run ended with, or None."""
    try:
        folder = metrics_dir(man)
        docs = []
        for path in folder.glob("*.json") if folder.is_dir() else []:
            if path.name == TRIALS_FILE or path.stem == man["run_id"]:
                continue
            doc = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(doc.get("skill"), dict):
                docs.append(doc)
    except (OSError, ValueError, Operational):
        return None
    last = max(docs, key=lambda d: d.get("recorded_at") or "", default=None)
    return (last.get("run_id"), last["skill"]) if last else None


def hold_skill(man) -> None:
    """At lock: hold the run to the skill as it is, or to the last run's when it changed since."""
    now, last = skill_files(), last_skill_record(man)
    if last and last[1] != now:
        man["skill"] = {"files": last[1], "since": last[0]}
    else:
        man["skill"] = {"files": now, "since": None}


def require_frozen(man, what: str) -> None:
    changed = skill_changes(man)
    if not changed:
        return
    since = (man.get("skill") or {}).get("since")
    raise Operational(
        "SKILL_CHANGED",
        "cannot %s: the skill is not the one %s (%s). A change to the loop is a trial, never an "
        "edit in passing: undo it, or say what was changed and the number it should move: "
        "plan-guard.py trial --run-id %s --name \"<short>\" --change \"<what, where>\" --metric "
        "<%s>. At most three run at once"
        % (what, "the project's last run (%s) ended with" % since if since else "this run was locked with",
           ", ".join(changed[:6]) + (" and %d more" % (len(changed) - 6) if len(changed) > 6 else ""),
           man["run_id"], "|".join(TRIAL_METRICS)),
        {"changed": changed, "since": since},
    )


def require_candidate(man, what: str) -> None:
    """A commit nobody ran the project's checks on is found out by CI, a unit later."""
    if "candidate" not in (man.get("gates") or ()):
        return
    repo = Path(man["repo"])
    if candidate_spec(repo) or read_repo_config(repo).get(CANDIDATE_GAP_KEY, "").strip():
        return
    raise Operational(
        "CANDIDATE_CHECK_MISSING",
        "cannot %s: %s sets no CANDIDATE_CHECK_COMMAND, so nothing runs the project's own checks "
        "on the tree a commit will have. Set it to the command CI runs for a push (lint, build, "
        "the fast tests; under ten minutes), or say why this project has none: %s=<reason>"
        % (what, repo / CONFIG_REL, CANDIDATE_GAP_KEY),
    )


def ci_status(man):
    """The newest finished CI run of the run's branch, or None when there is no CI to ask."""
    repo = Path(man["repo"])
    conf = read_repo_config(repo)
    if conf.get(CI_GAP_KEY, "").strip():
        return None
    command = os.environ.get(CI_CMD_ENV) or conf.get(CI_STATUS_KEY, "").strip()
    if not command:
        if not any((repo / ".github" / "workflows").glob("*.y*ml")):
            return None
        command = shlex.quote(str(Path(__file__).resolve().parent.parent / "tools" / "bin" / "ci-status"))
    fix = (
        "run it by hand in %s and repair it; a project with no CI says why in %s=<reason> in %s"
        % (repo, CI_GAP_KEY, CONFIG_REL)
    )
    try:
        proc = subprocess.run(
            command, shell=True, cwd=str(repo), capture_output=True, text=True, timeout=CI_TIMEOUT_SECONDS
        )
    except subprocess.TimeoutExpired:
        raise Operational("CI_UNKNOWN", "the CI status command gave no answer in %d s (%s); %s"
                          % (CI_TIMEOUT_SECONDS, command, fix))
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    try:
        status = json.loads(lines[-1]) if proc.returncode == 0 and lines else None
    except ValueError:
        status = None
    if not isinstance(status, dict) or status.get("state") not in CI_STATES:
        raise Operational(
            "CI_UNKNOWN",
            "the CI status command did not say green, red, pending or none (exit %d: %s); an unknown "
            "state is not a green one. %s"
            % (proc.returncode, (proc.stderr or proc.stdout).strip()[-300:] or "no output", fix),
            {"command": command},
        )
    return status


def units_after(man, sha) -> list:
    """Units committed after `sha`; None when this checkout does not have that commit."""
    repo = Path(man["repo"])
    known = subprocess.run(["git", "-C", str(repo), "cat-file", "-e", "%s^{commit}" % sha], capture_output=True)
    if not sha or known.returncode != 0:
        return None
    return sorted({rec["unit"] for rec in commit_records(repo, sha, history_ref(man)) if rec["unit"]})


def require_ci(man, what: str, units=None):
    """Refuse `what` on a red branch. With `units` (an area closing), CI must have finished
    green on a commit that holds every one of them."""
    if "ci" not in (man.get("gates") or ()):
        return None
    status = ci_status(man)
    if status is None:
        return None
    state, sha = status["state"], status.get("sha") or ""
    body = {"ci": status}
    if state == "red":
        raise Operational(
            "CI_RED",
            "cannot %s: the newest finished CI run of this branch failed (%s%s). Repair it as a "
            "driver fix (plan-guard.py fix-commit), push, and wait for a green run. %s"
            % (what, ", ".join(status.get("failed") or []) or "no job named",
               " at " + sha[:8] if sha else "", status.get("url") or ""),
            body,
        )
    committed = sorted(committed_units(man))
    if state == "none" and (committed or units):
        raise Operational(
            "CI_NOT_RUN",
            "cannot %s: %d unit(s) are committed and CI has never finished on this branch. Push the "
            "branch so CI runs" % (what, len(committed)),
            body,
        )
    behind = units_after(man, sha) if state == "green" else None
    if units is not None:
        missing = sorted(set(units) & set(behind)) if behind is not None else sorted(units)
        if state != "green" or missing:
            raise Operational(
                "CI_NOT_GREEN",
                "cannot %s: CI is %s%s, and an area closes only on a green run that holds all of its "
                "units (not yet in one: %s). Push and wait for it"
                % (what, state, " at " + sha[:8] if sha else "", ", ".join(missing) or "none"),
                body,
            )
    elif behind:
        limit, _ = positive_int_conf(Path(man["repo"]), CI_BEHIND_KEY, DEFAULT_CI_BEHIND)
        if len(behind) > limit:
            raise Operational(
                "CI_STALE",
                "cannot %s: %d committed unit(s) have never been through CI (%s); the limit is %d "
                "(%s). Push the branch and wait for the run"
                % (what, len(behind), ", ".join(behind), limit, CI_BEHIND_KEY),
                body,
            )
    return status


def cmd_packet(args):
    man = load_manifest(args.run_id)
    reap_stale_runs(Path(man["repo"]), exempt_run_id=args.run_id)
    verify_plan_digest(man)
    parsed = parse_plan(plan_abs(man).read_text(encoding="utf-8"))

    if args.unit in parsed["duplicates"]:
        raise Operational(
            "AMBIGUOUS",
            "%s heads more than one section in the plan; give each unit a unique U-ID, "
            "then: plan-guard.py relock --run-id %s --acknowledge \"deduplicated %s\""
            % (args.unit, args.run_id, args.unit),
        )
    if args.unit not in parsed["units"]:
        raise Operational(
            "NOT_FOUND",
            "%s is not a unit in %s; known units: %s"
            % (args.unit, man["plan_rel"], ", ".join(sorted(parsed["units"])) or "none"),
        )

    unit = parsed["units"][args.unit]
    prior = man.get("unit_state", {}).get(args.unit, {})
    worktree = register_worktree(man, args.unit, args.worktree) if args.worktree else None

    # Before the dependency gate: an escalated unit is a harder stop than an
    # out-of-order one, and both answers would otherwise depend on which the
    # caller happened to trip first.
    count = drift_count(man, args.unit)
    cap, cap_source = attempt_cap(Path(man["repo"]))
    if count >= cap:
        escalate(args.run_id, args.unit, count, cap, cap_source)
    floor = count + 1
    if args.attempt < floor:
        raise Operational(
            "REFUSED",
            "%s is on attempt %d: %d drift verdict(s) are on record, and the counter is "
            "the controller's, not the caller's. Re-run with --attempt %d"
            % (args.unit, floor, count, floor),
            {"unit": args.unit, "requested_attempt": args.attempt, "next_attempt": floor},
        )

    done = shipped_dependencies(man)
    if sync_committed_stages(man):
        save_manifest(man)
    allowed = set((prior.get("dependency_override") or {}).get("allowed") or [])
    unmet = [
        dep
        for dep in unit["dependencies"]
        if dep != args.unit and dep not in done and not has_clean_verdict(man, dep)
    ]
    # Scoped to the dependencies that were unmet when the allowance was
    # granted. A relock that adds a NEW dependency to this unit is not
    # something the earlier decision could have been about, so it blocks
    # again rather than riding through on a blanket exemption.
    blocking = [dep for dep in unmet if dep not in allowed]
    if blocking and man.get("only_unit"):
        raise Operational(
            "BLOCKED",
            "%s depends on %s, which are not integrated in this run; %s"
            % (args.unit, ", ".join(blocking), SCOPED_RECOVERY % (", ".join(blocking), args.run_id, args.unit)),
            {"unmet_dependencies": blocking, "allowed_dependencies": sorted(allowed)},
        )
    if blocking:
        raise Operational(
            "BLOCKED",
            "%s depends on %s, which are neither certified nor committed; ship them "
            "first, or -- if the order is deliberately wrong -- unblock this unit only, "
            "on the record, with: plan-guard.py allow-dependency --run-id %s --unit %s "
            "--reason \"<why out of order>\""
            % (args.unit, ", ".join(blocking), args.run_id, args.unit),
            {"unmet_dependencies": blocking, "allowed_dependencies": sorted(allowed)},
        )

    if not early_build(Path(man["repo"])):
        require_earlier_checkpoints(man, args.unit)
    if unit_stage(prior) == "pending":
        require_frozen(man, "start %s" % args.unit)
        require_checklist(Path(man["repo"]), man.get("gates"), "start %s" % args.unit)
        require_candidate(man, "start %s" % args.unit)
        require_ci(man, "start %s" % args.unit)
    missing = [name for name in PACKET_SECTIONS if name not in parsed["sections"]]
    parts = [
        "<!-- plan-guard packet: do not edit; regenerate with plan-guard.py packet -->",
        "# Packet %s - %s" % (args.unit, unit["title"]),
        "",
        "- run: `%s`" % args.run_id,
        "- plan: `%s`" % man["plan_rel"],
        "- plan_digest: `%s`" % man["plan_digest"],
        "- unit: `%s`" % args.unit,
        "- declared files: %s"
        % (", ".join("`%s`" % f for f in unit["files"]) if unit["files"] else "(none named)"),
        "",
        "This packet is the spec for this unit. It is copied verbatim from the plan; do "
        "not work from a paraphrase or from memory of the plan.",
        "",
    ]
    if "Goal Capsule" in parsed["sections"]:
        parts += [parsed["sections"]["Goal Capsule"], ""]
    parts += ["## Unit %s" % args.unit, "", unit["body"], ""]
    for name in ("Verification Contract", "Definition of Done", "Scope Boundaries"):
        if name in parsed["sections"]:
            parts += [parsed["sections"][name], ""]
    packet_text = "\n".join(parts).rstrip() + "\n"

    attempt = args.attempt
    state = unit_state(man, args.unit)
    everyone = units_in_flight(man, except_unit=args.unit)
    if unit_stage(prior) == "pending":
        require_contract(man, parsed, args.unit, everyone)
    # A unit in its own worktree shares no checkout with anyone: it neither
    # waits for the others nor makes them wait. Only the width still counts it.
    own_wt = state.get("worktree") or worktree
    open_units = [] if own_wt else [u for u in everyone if not unit_state(man, u).get("worktree")]
    if everyone != open_units:
        width, width_source = max_parallel_units(Path(man["repo"]))
        if len(everyone) + 1 > width:
            raise Operational(
                "REFUSED",
                "%d unit(s) are in flight (%s) and the width is %d (%s=%d from %s); wait for "
                "one to finish, or raise the width in %s"
                % (len(everyone), ", ".join(everyone), width, PARALLEL_KEY, width, width_source, CONFIG_REL),
                {"unit": args.unit, "in_flight": everyone, "width": width},
            )
    if open_units and not args.wave:
        raise Operational(
            "IN_FLIGHT",
            "%s is still in flight (%s); do not brief another unit in this checkout. "
            "Wait until it has a commit token, or — only if packet accepts the pair — "
            "re-run with --wave. To abandon the open unit: plan-guard.py release-flight "
            "--run-id %s --unit %s"
            % (open_units[0], ", ".join(open_units), args.run_id, open_units[0]),
            {"unit": args.unit, "in_flight": open_units},
        )
    if open_units and args.wave:
        collisions = wave_collisions(unit["files"], man, open_units)
        if collisions:
            raise Operational(
                "REFUSED",
                "--wave refused: %s. A shared checkout wave needs disjoint declared "
                "files and no package manifest, lockfile, or build config on either side."
                % "; ".join(collisions),
                {"unit": args.unit, "in_flight": open_units, "collisions": collisions},
            )
        width, width_source = max_parallel_units(Path(man["repo"]))
        if len(open_units) + 1 > width:
            raise Operational(
                "REFUSED",
                "--wave refused: %d unit(s) are in flight (%s) and the width is %d "
                "(%s=%d from %s); wait for one to finish, or raise the width in %s "
                "only if the verification contract is safe to run concurrently"
                % (
                    len(open_units),
                    ", ".join(open_units),
                    width,
                    PARALLEL_KEY,
                    width,
                    width_source,
                    CONFIG_REL,
                ),
                {"unit": args.unit, "in_flight": open_units, "width": width},
            )

    packet_file = run_dir(args.run_id) / "packets" / ("%s-attempt-%d.md" % (args.unit, attempt))
    write_secure(packet_file, packet_text.encode("utf-8"))
    packet_digest = sha256_text(packet_text)
    state.update(
        {
            "attempt": attempt,
            "packet_path": str(packet_file),
            "packet_digest": packet_digest,
            "files_declared": unit["files"],
            "dependencies": unit["dependencies"],
            "title": unit["title"],
        }
    )
    if worktree:
        state["worktree"] = worktree
        touch_active_run(Path(worktree), args.run_id, create=True)
    if unit_stage(state) == "pending":
        if reviewed_plan(man) and design_review_on(man):
            state["builder_check_required"] = True
        transition(man, args.unit, "building", "packet attempt %d" % attempt)
    # The declared files are claimed, but never refused: the plan may sequence
    # two units over one file. One already held by another open unit is
    # reported, and this unit's claim waits behind that one.
    repo = unit_repo(man, args.unit)
    open_units = open_claim_units(man)
    claims = active_claims(man)
    shared = []
    for declared in unit["files"]:
        path = claim_path(declared, repo)
        for claim in claim_blockers(args.unit, path, open_units, claims):
            shared.append({"file": path, "unit": claim["unit"], "claimed_at": claim["at"]})
        add_claim(man, args.unit, path, "declared")
    touch_activity(state)
    save_manifest(man)
    recorded = record_metrics(man)

    body = {
        "unit": args.unit,
        "metrics": recorded,
        "planned_lines": unit.get("size"),
        "target_lines": sizing(Path(man["repo"]), {})["target_lines"],
        "attempt": attempt,
        "packet_path": str(packet_file),
        "packet_digest": packet_digest,
        "files_declared": unit["files"],
        "dependencies": unit["dependencies"],
        "missing_sections": missing,
        "shared_declared": shared,
    }
    return "PREPARED", body


# What relock expires. Deliberately NOT "bypasses": a certification is a claim
# about a document, so it dies when the document moves, but a bypass is an
# event that happened and a later spec edit does not unmake it. Clearing it
# reopened the laundering route -- override, commit, reword the unit, relock,
# self-issue a verdict, and the audit came back clean.
CERTIFICATION_KEYS = (
    "verdict",
    "commit_token",
    "token_source",
    "content_baseline",
    "certified_blobs",
    "certified_sha",
)


def relock_unit_disposition(previous, record):
    """(disposition, reason) for one unit across a relock.

    A certification says "this work matches that spec". Once the spec moves,
    the claim is about a document that no longer exists, so the certification
    has to go -- otherwise a plan can be edited after the fact to make
    whatever was built conform.

    Three outcomes:
      unchanged   the section is byte-identical.
      widened     only the Files declaration changed, and only by addition.
                  That is a declaration catching up with reality, not a
                  change to what the unit must do, so certification survives.
      invalidated anything else -- including a Files list that lost a path,
                  and including a unit whose recorded digests are missing,
                  which cannot be compared and therefore fails closed.
    """
    if not previous:
        return "new", "unit was not in the previous lock"
    stored_body = previous.get("body_digest")
    stored_text = previous.get("body")
    if not stored_body or stored_text is None:
        return (
            "invalidated",
            "this run's manifest predates the per-unit records relock compares "
            "against, so an unchanged spec cannot be proven; failing closed",
        )
    if stored_body == record["body_digest"]:
        return "unchanged", ""
    widening, changed = files_only_widening(stored_text, record["body"])
    if widening:
        was, now = set(previous.get("files") or []), set(record["files"])
        removed = sorted(was - now)
        if removed:
            return (
                "invalidated",
                "the Files declaration dropped %s; only additions are a widening"
                % ", ".join(removed),
            )
        added = sorted(now - was)
        if not added:
            # The body changed, the spec did not, and the declared path set is
            # identical -- so the edit was inside the Files field but added
            # nothing: whitespace, reordering, backticks, prose. KTD7 exempts
            # APPENDING and nothing else, so this fails closed.
            return (
                "invalidated",
                "the Files field changed without declaring any new path, so the "
                "append exemption does not apply",
            )
        return (
            "widened",
            "Files declaration gained %s; the specification itself is unchanged"
            % ", ".join(added),
        )
    return "invalidated", "the unit's specification changed"


def cmd_relock(args):
    man = load_manifest(args.run_id)
    path = plan_abs(man)
    if not path.exists():
        raise Operational("NOT_FOUND", "locked plan is missing: %s" % path)
    old = man["plan_digest"]
    plan_text = path.read_text(encoding="utf-8")
    new = sha256_bytes(path.read_bytes())
    parsed = parse_plan(plan_text)
    # The same gates lock applies. Without them relock was a way to re-lock a
    # plan down to zero units, or to one declaring itself not ready to
    # implement, while every certification in the run survived.
    assert_plan_lockable(
        parsed, plan_text, "relock --run-id %s --acknowledge \"<reason>\"" % args.run_id
    )
    # Same check lock applies. Validating only at lock left relock as a way in:
    # a clean lock followed by a relock that adds an escaping path had the
    # packet brief a worker on it before verdict refused.
    for uid, info in parsed["units"].items():
        assert_declared_paths_safe(uid, info["files"])
    assert_areas_small(parsed, Path(man["repo"]))
    if "lint" in (man.get("gates") or ()):
        assert_plan_reads_whole(parsed, plan_text)
    if "size" in (man.get("gates") or ()):
        assert_units_small(parsed, Path(man["repo"]))
    if "planning" in man.get("gates", ()) and new != old:
        man["plan_reviews"], man["test_forecast"] = require_planning(
            Path(man["repo"]), path, plan_text, parsed, new, args.reviews, man.get("plan_check", {}).get("skipped"))
    previous_units = man.get("units") or {}

    def expire(uid, reason, bucket):
        """Drop everything that made this unit's work look current."""
        state = unit_state(man, uid)
        held = [key for key in CERTIFICATION_KEYS if state.get(key)]
        briefed = bool(state.get("packet_digest") or state.get("files_declared"))
        for key in CERTIFICATION_KEYS:
            state.pop(key, None)
        # The packet and its file snapshot described the old spec too. Leaving
        # them made audit keep enforcing a stale declared-file list and let an
        # implementer keep working from a brief that no longer matches.
        state.pop("packet_digest", None)
        state.pop("files_declared", None)
        if held or briefed:
            bucket.append(uid)
            reasons[uid] = reason
        if unit_stage(state) not in TERMINAL_STAGES:
            transition(man, uid, "pending", "plan relock: " + reason, reset=True)

    invalidated, respecified, widened, removed, reasons = [], [], [], [], {}
    units = {}
    for uid, info in parsed["units"].items():
        record = unit_record(info)
        disposition, reason = relock_unit_disposition(previous_units.get(uid), record)
        if disposition == "invalidated":
            # Certified work and merely-briefed work are reported separately:
            # a cleared certification is the headline, but a unit whose spec
            # moved while an implementer held its packet must not be silent.
            state = unit_state(man, uid)
            if any(state.get(key) for key in CERTIFICATION_KEYS):
                expire(uid, reason, invalidated)
            else:
                expire(uid, reason, respecified)
        elif disposition == "widened":
            widened.append(uid)
            reasons[uid] = reason
            # Make the exemption actually take effect. audit prefers the
            # snapshot taken when the packet was issued, so without this the
            # newly declared path is still reported as unexpected and the
            # re-review trap the exemption exists to avoid simply moves.
            state = unit_state(man, uid)
            if state.get("files_declared") is not None:
                state["files_declared"] = record["files"]
        units[uid] = record

    # A unit deleted from the plan is the most complete form of "the spec
    # changed", and it is the one case iterating the new plan cannot see. Its
    # certification used to survive, and hook-check reads the token from
    # unit_state without checking the unit still exists -- so the commit landed.
    for uid in sorted(set(man.get("unit_state") or {}) - set(parsed["units"])):
        expire(uid, "the unit was removed from the plan", removed)

    man["plan_digest"] = new
    man["units"] = units
    man["duplicate_units"] = parsed["duplicates"]
    save_manifest(man)

    detail = "plan re-locked: %s -> %s" % (old[:12], new[:12])
    if invalidated:
        detail += "; certification cleared for %s" % ", ".join(sorted(invalidated))
    if removed:
        detail += "; removed from the plan: %s" % ", ".join(sorted(removed))
    if respecified:
        detail += "; brief invalidated for %s" % ", ".join(sorted(respecified))
    if widened:
        detail += "; Files widened for %s" % ", ".join(sorted(widened))
    append_log(args.run_id, "relock", detail, because=args.acknowledge)
    labels = [
        (invalidated, "certification cleared"),
        (removed, "removed from the plan; certification cleared"),
        (respecified, "brief invalidated before any verdict"),
        (widened, "Files widened"),
    ]
    for bucket, label in labels:
        for uid in sorted(bucket):
            append_log(
                args.run_id, "relock", "%s: %s" % (uid, label), unit=uid, because=reasons[uid]
            )

    return "RELOCKED", {
        "run_id": args.run_id,
        "old_digest": old,
        "new_digest": new,
        "reason": args.acknowledge,
        "units": sorted(man["units"], key=lambda u: man["units"][u]["order"]),
        "invalidated_units": sorted(invalidated),
        "removed_units": sorted(removed),
        "respecified_units": sorted(respecified),
        "widened_units": sorted(widened),
    }


def result_shape_hint() -> str:
    """The expected shape of a result, in one line, read from the schema it is checked against."""
    try:
        schema = read_json_file(ce_prerequisite(RESULT_SCHEMA_REL))
        parts = []
        for key in schema.get("required", []):
            prop = (schema.get("properties") or {}).get(key) or {}
            if prop.get("enum"):
                kind = "|".join(prop["enum"])
            elif prop.get("type") == "array":
                kind = "[%s]" % ((prop.get("items") or {}).get("type") or "any")
            elif "oneOf" in prop:
                kind = " | ".join(
                    "null" if alt.get("type") == "null" else
                    "{%s}" % ", ".join("%s: %s" % (k, "[string]" if (v.get("type") == "array") else v.get("type", "any"))
                                       for k, v in (alt.get("properties") or {}).items())
                    for alt in prop["oneOf"]
                )
            else:
                kind = prop.get("type") or "any"
            parts.append("%s: %s" % (key, kind))
        return "expected shape: {%s}" % ", ".join(parts)
    except (Operational, OSError, ValueError, AttributeError):
        return "expected shape: see the schema file"


def builder_ids(body, note):
    """Only enumerate defined rows. References in examples or earlier findings aren't decisions."""
    requirements = parse_fields(body.splitlines()[1:]).get("Requirements", "")
    ids = set(re.findall(r"\bR\d+\b", requirements))
    for start, end in re.findall(r"\bR(\d+)\s*(?:[-–—]|to)\s*R?(\d+)\b", requirements):
        if not 0 <= int(end) - int(start) < 10000:
            raise Operational("REFUSED", "invalid builder requirement range")
        ids.update("R%d" % n for n in range(int(start), int(end) + 1))
    ids.update(re.findall(r"(?m)^[ \t]*(?:#+\s+|[-*|]\s+)?[*`]*([DFI]\d+[a-z]?)\b", note))
    # Use stable line anchors for unnumbered rows in the reviewed failure table.
    failure_table = False
    for number, line in enumerate(note.splitlines(), 1):
        if line.startswith("#"):
            failure_table = bool(re.search(r"\bfailure (?:cases|table)\b", line, re.I))
            rows = False
        elif failure_table and line.strip().startswith("|"):
            if re.match(r"^\s*\|\s*:?-{2,}", line):
                rows = True
            elif rows and not re.match(r"^\s*\|\s*[*`]*[DFI]\d+[a-z]?\b", line):
                ids.add("L%d" % number)
        else:
            rows = False
    return sorted(ids or {"unit"})


def builder_inputs(man, unit, state):
    packet = Path(state["packet_path"])
    if not packet.is_file() or sha256_bytes(packet.read_bytes()) != state["packet_digest"]:
        raise Operational("REFUSED", "the original packet changed")
    checks = state.get("design_checks") or []
    prior = (state.get("design_scope") or {}).get("prior")
    design = (checks[-1] if checks else prior) or {}
    note = Path(design["note"]) if design.get("note") else None
    if note and (not note.is_file() or sha256_bytes(note.read_bytes()) != design["digest"]):
        raise Operational("REFUSED", "the reviewed note changed")
    return dict(packet=state["packet_digest"], design=design.get("digest"),
                ids=builder_ids(man["units"][unit]["body"], note.read_text() if note else ""))


def validate_builder_proof(repo, proof, ids):
    """Validate locations and coverage, never infer test success from a citation."""
    def require(ok, message):
        if not ok:
            raise Operational("BUILDER_GAP", message)

    def detail(value):
        return isinstance(value, str) and value.strip().lower() not in ("", "-", "todo", "pending", "n/a", "pass", "ok")

    sources = {}
    def locate(location):
        path, _, number = location.rpartition(":")
        require(path and re.fullmatch(r"[1-9]\d{0,7}", number) and not Path(path).is_absolute()
                and ".." not in Path(path).parts and ".git" not in Path(path).parts,
                "expected repo-relative path:line")
        if path not in sources:
            source = repo / path
            try:
                require(source.is_file() and source.resolve() == repo.resolve() / path, "invalid source: " + path)
                sources[path] = source.read_bytes().splitlines()
            except (OSError, RuntimeError, ValueError):
                raise Operational("BUILDER_GAP", "unreadable evidence location")
        lines = sources[path]
        require(int(number) <= len(lines) and lines[int(number)-1].strip(), "missing or blank line: " + location)

    require(isinstance(proof, dict) and all(detail(proof.get(k)) for k in ("reuse", "regressions")),
            "describe required reuse and prior failure checks, or explain why absent")
    rows, tooling = proof.get("checks"), proof.get("equipment")
    require(isinstance(rows, list) and isinstance(tooling, list), "checks and equipment must be lists")
    covered = set()
    for row in rows + tooling:
        require(isinstance(row, list) and len(row) == 4 and all(map(detail, row)),
                "expected four populated fields per evidence row")
        label, code, test, outcome = row
        locate(code)
        locate(test)
        require(code != test, "cite a distinct assertion or verification line")
    for label, *_ in rows:
        covered.update(label.split())
    missing = sorted(set(ids) - covered)
    require(not missing, "missing implementation and assertion for " + ", ".join(missing))
    return sha256_text(canonical({path: sha256_bytes(b"\n".join(lines)) for path, lines in sources.items()}))


def cmd_builder_check(args):
    man = load_manifest(args.run_id)
    unit = args.unit
    require_briefed(man, unit, "checking builder evidence")
    state = unit_state(man, unit)
    require_design(man, unit, state, "check builder evidence")
    inputs = builder_inputs(man, unit, state)
    if not args.file:
        return "BUILDER_INPUTS", dict(inputs, checks=["IDs separated by spaces", "implementation:line",
            "assertion:line", "observed behaviour"], equipment=["approval and reason inseparable",
            "valid control:line", "fault control:line", "observed pass and refusal"])
    if state.get("review_rounds") or any(s["role"] == "review" and not s.get("retired") for s in state.get("spawns", [])):
        raise Operational("REFUSED", "preserve first-review evidence, report repairs in the existing result")
    proof = read_json_file(Path(args.file))
    citations = validate_builder_proof(unit_repo(man, unit), proof, inputs["ids"])
    path = run_dir(args.run_id) / "results" / (unit + "-builder-check.json")
    data = (canonical(proof) + "\n").encode()
    write_secure(path, data)
    state["builder_check"] = dict(inputs, sha=sha256_bytes(data), content=unit_content_fingerprint(man, unit),
                                  citations=citations, ci=bool(proof["equipment"]))
    save_manifest(man)
    return "BUILDER_CHECKED", dict(path=str(path), ids=inputs["ids"], ci=bool(proof["equipment"]))


def require_builder_check(man, unit, state):
    if state.get("review_rounds"):
        return
    record = state.get("builder_check")
    if not record and not state.get("builder_check_required"):
        return
    path = run_dir(man["run_id"]) / "results" / (unit + "-builder-check.json")
    if (not record or not path.is_file() or record["sha"] != sha256_bytes(path.read_bytes())
            or any(record[k] != v for k, v in builder_inputs(man, unit, state).items())
            or record["citations"] != validate_builder_proof(unit_repo(man, unit), read_json_file(path), record["ids"])
            or record["content"] != unit_content_fingerprint(man, unit)):
        raise Operational("BUILDER_GAP", "missing or stale evidence, run builder-check --run-id %s --unit %s --file FILE"
                          % (man["run_id"], unit))


def cmd_result(args):
    man = load_manifest(args.run_id)
    doc = read_json_file(Path(args.file))
    errors = validate_result(doc)
    if errors:
        raise Operational(
            "REFUSED",
            "implementation result does not satisfy %s; %s; fix the worker's return and "
            "re-run: plan-guard.py result --run-id %s --unit %s --file %s"
            % (RESULT_SCHEMA_PATH.name, result_shape_hint(), args.run_id, args.unit, args.file),
            {"errors": errors},
        )
    if doc["terminal_status"] == "completed" and not doc["evidence"]:
        raise Operational(
            "REFUSED",
            "terminal_status 'completed' requires at least one evidence entry - report "
            "'blocked' with what could not be verified rather than fabricating evidence",
        )

    repo = unit_repo(man, args.unit)
    reported = []
    for raw in doc["changed_files"]:
        path = claim_path(raw, repo)
        if path not in reported:
            reported.append(path)
    resumed = unpark(man, args.run_id, args.unit)
    taken = take_yielding_claims(man, args.run_id, args.unit, reported)
    conflicts = claim_conflicts(man, args.unit, reported)
    if conflicts:
        if taken or resumed:
            save_manifest(man)
        raise_claim_conflict(args.run_id, args.unit, conflicts, "result refused")

    state = unit_state(man, args.unit)
    state["result"] = doc
    for path in reported:
        add_claim(man, args.unit, path, "result")
    touch_activity(state)

    # A new test or fixture beside declared code, or a regenerated generated
    # file, is not an expansion of what the unit was asked to do. Only the
    # remainder is a decision for the orchestrator.
    expanding = bool(doc.get("scope_expansion") or doc["terminal_status"] == "scope_expansion")
    expansion = doc.get("scope_expansion") or {}
    requested = list(expansion.get("requested_paths", []))
    auto_allowed, remaining = {}, requested
    if expanding and requested:
        repo = unit_repo(man, args.unit)
        declared = state.get("files_declared") or man.get("units", {}).get(args.unit, {}).get(
            "files", []
        )
        globs = auto_allow_globs(repo)
        remaining = []
        for path in requested:
            reason = auto_allow_reason(repo, man.get("base_head"), path, declared, globs)
            if reason:
                auto_allowed[path] = reason
            else:
                remaining.append(path)
        if auto_allowed:
            state.setdefault("auto_allowed", {}).update(auto_allowed)
    save_manifest(man)
    result_file = run_dir(args.run_id) / "results" / ("%s.json" % args.unit)
    write_secure(result_file, (canonical(doc) + "\n").encode("utf-8"))

    if auto_allowed:
        append_log(
            args.run_id,
            "note",
            "auto-allowed %d path(s) for %s without declaration: %s"
            % (
                len(auto_allowed),
                args.unit,
                ", ".join("%s (%s)" % (p, r) for p, r in sorted(auto_allowed.items())),
            ),
            unit=args.unit,
            because="new test or fixture beside declared code, or configured generated file",
        )

    if expanding and (remaining or not auto_allowed):
        append_log(
            args.run_id,
            "scope_expansion",
            "worker requested paths outside %s: %s" % (args.unit, ", ".join(remaining)),
            unit=args.unit,
            because=expansion.get("reason"),
        )
        detail = {
            "unit": args.unit,
            "requested_paths": remaining,
            "reason": expansion.get("reason"),
        }
        if auto_allowed:
            detail["auto_allowed"] = auto_allowed
        raise Operational(
            "SCOPE_EXPANSION",
            "%s requested work outside its declared files; authorize it deliberately "
            "(log the decision and move the work to the plan's Deferred section) or "
            "re-brief the unit without it - it is never auto-accepted%s"
            % (
                args.unit,
                "; these were auto-allowed and are not part of the request: %s"
                % ", ".join(sorted(auto_allowed))
                if auto_allowed
                else "",
            ),
            detail,
        )

    body = {
        "unit": args.unit,
        "terminal_status": doc["terminal_status"],
        "changed_files": doc["changed_files"],
        "evidence_count": len(doc["evidence"]),
    }
    if auto_allowed:
        body["auto_allowed"] = auto_allowed
        if doc["terminal_status"] == "scope_expansion":
            body["hint"] = (
                "the worker stopped at scope_expansion but every path it asked for is "
                "auto-allowed; re-brief it to continue with those paths"
            )
    return "RESULT_RECORDED", body


def fingerprint_text(text: str, path: str = "") -> str:
    """Line numbers and wording noise excluded: a finding that moved is the same finding."""
    title = re.sub(r"[^a-z0-9]+", " ", str(text).lower()).strip()
    where = str(path or "").replace("\\", "/").strip().lower()
    return "%s::%s" % (where, title)


def validate_findings(doc, unit: str) -> list:
    errors = []
    if not isinstance(doc, dict):
        return ["findings file must be a JSON object"]
    if doc.get("unit") != unit:
        errors.append("unit must be %r" % unit)
    items = doc.get("findings")
    if not isinstance(items, list):
        errors.append("findings must be a list (empty when the review is clean)")
        return errors
    for i, item in enumerate(items):
        if not isinstance(item, dict) or not isinstance(item.get("title"), str) or not item["title"].strip():
            errors.append("findings[%d] needs a non-empty title" % i)
            continue
        if "file" in item and item["file"] is not None and not isinstance(item["file"], str):
            errors.append("findings[%d].file must be a string" % i)
        if "severity" in item and item["severity"] not in SEVERITIES:
            errors.append("findings[%d].severity must be one of %s" % (i, "|".join(SEVERITIES)))
        if "reachable" in item and not isinstance(item["reachable"], bool):
            errors.append("findings[%d].reachable must be true or false" % i)
        if "origin" in item and item["origin"] not in FINDING_ORIGINS:
            errors.append("findings[%d].origin must be one of %s" % (i, "|".join(FINDING_ORIGINS)))
        if "flow" in item and (not isinstance(item["flow"], str) or not item["flow"].strip()):
            errors.append("findings[%d].flow must be a non-empty string" % i)
        if "neighbor" in item and not isinstance(item["neighbor"], bool):
            errors.append("findings[%d].neighbor must be true or false" % i)
    return errors


def finding_is_blocking(item) -> bool:
    """Does this finding stand between a unit and its verdict?

    The gate used to be "a round with zero findings of any severity", which a
    fresh reviewer never produces: there is always another low-severity edge
    case. Critical and high block. Medium blocks unless the reviewer says it
    cannot happen in a real install (reachable: false). Low never blocks.
    A finding with no severity blocks, because "unknown" read as "harmless"
    would let a reviewer that skipped the field open the gate.
    """
    severity = item.get("severity")
    if severity is None or severity in ("critical", "high"):
        return True
    if severity == "medium":
        return item.get("reachable", True) is not False
    return False


def round_blocking(rnd) -> list:
    """Blocking fingerprints of a recorded round.

    Rounds written before the severity gate carry only `fingerprints`. Their
    severity is unknown, and unknown is blocking, so every one of them counts.
    """
    if "blocking" in rnd:
        return list(rnd.get("blocking") or [])
    return list(rnd.get("fingerprints") or [])


STATE_TABLE_ADVICE = (
    "a state table for the affected behaviour (every input and state, and what must "
    "happen in each), written by the driver as input for the takeover, never instead of it"
)

# ---------------------------------------------------------------- review loop
#
# A unit's review loop climbs one ladder: open -> escalation-required ->
# stopped. A blocking round with a loop signal (the cap included) hands the
# unit to a takeover by a different provider; no review or repair is spawned
# until it is registered. Every review, repair, takeover and verify
# agent is registered with `spawn` before it runs, so rounds the driver forgot
# to record, or recorded under another name, are still counted.

LOOP_OPEN = "open"
LOOP_LEGACY_DESIGN = "design-review-required"  # states saved before the takeover was the first step
LOOP_ESCALATE = "escalation-required"
LOOP_STOPPED = "stopped"
LOOP_HALTED = (LOOP_ESCALATE, LOOP_STOPPED)
SPAWN_ROLES = ("review", "repair", "takeover", "verify")
ROUND_ROLES = ("review", "verify")
MEDIUM_OR_WORSE = ("critical", "high", "medium")


def finding_is_medium_or_worse(item) -> bool:
    """A loop signal, not the blocking rule: reachability does not matter here.
    A finding with no severity counts, for the same reason it blocks."""
    severity = item.get("severity")
    return severity is None or severity in MEDIUM_OR_WORSE


def loop_state(state) -> str:
    loop = (state or {}).get("loop_state") or LOOP_OPEN
    return LOOP_ESCALATE if loop == LOOP_LEGACY_DESIGN else loop


def set_loop_state(state, new: str, round_no, because: str) -> None:
    """The only place a unit's loop state is assigned; every move is kept."""
    state["loop_state"] = new
    state.setdefault("loop_history", []).append(
        {"state": new, "round": round_no, "because": because, "at": now_ts()}
    )


def touch_activity(state) -> None:
    """Record that something happened to the unit (spawn, findings, result,
    verdict, claim), for `status --order`. Kept apart from last_event_ts,
    which the stall watchdog reads."""
    state["activity_ts"] = now_ts()


def spawn_counts(state) -> dict:
    counts = {role: 0 for role in SPAWN_ROLES}
    for entry in state.get("spawns") or []:
        if entry.get("role") in counts:
            counts[entry["role"]] += 1
    return counts


def spawned_rounds(state) -> int:
    """Review rounds as the spawn registry shows them.

    Round 1 runs several lenses at once, each spawned as a review, so one
    spawn is not one round. A review or verify spawn starts a new round when
    it is the first, when the spawn before it was not a review or verify (a
    repair, a takeover), or when a findings round was recorded since that
    spawn (the driver fixed the round itself, with no repair agent).
    """
    marks = {r.get("spawn_mark") for r in state.get("review_rounds") or []}
    rounds, previous_role = 0, None
    for index, entry in enumerate(state.get("spawns") or []):
        role = entry.get("role")
        if role in ROUND_ROLES and (previous_role not in ROUND_ROLES or index in marks):
            rounds += 1
        previous_role = role
    return rounds


def counted_rounds(state) -> int:
    """Review rounds as the controller counts them: the recorded rounds, or the
    rounds of review and verify agents spawned, whichever is more."""
    rounds = state.get("review_rounds") or []
    last = rounds[-1].get("round", len(rounds)) if rounds else 0
    return max(len(rounds), last, spawned_rounds(state))


def last_blocking_mark(state) -> int:
    """How many spawns were registered when the last blocking round was recorded."""
    for rnd in reversed(state.get("review_rounds") or []):
        if round_blocking(rnd):
            return rnd.get("spawn_mark", 0)
    return 0


def takeover_since_blocking(state) -> bool:
    spawns = state.get("spawns") or []
    return any(s.get("role") == "takeover" for s in spawns[last_blocking_mark(state):])


def verified_takeover(state) -> bool:
    """A takeover and then a verify agent, both after the last blocking round."""
    seen_takeover = False
    for entry in (state.get("spawns") or [])[last_blocking_mark(state):]:
        if entry.get("role") == "takeover":
            seen_takeover = True
        elif entry.get("role") == "verify" and seen_takeover:
            return True
    return False


def next_takeover_step(state) -> int:
    return spawn_counts(state)["takeover"] + 1


def resolve_exceptional_command(step: int) -> str:
    return (
        "python3 <skills-root>/ship-models/scripts/ship-models.py resolve --harness claude "
        "--role exceptional --step %d" % step
    )


def loop_recovery(run_id: str, unit: str, state) -> str:
    """What unblocks a halted loop, as commands."""
    loop = loop_state(state)
    if loop == LOOP_ESCALATE:
        step = next_takeover_step(state)
        if takeover_since_blocking(state):
            return (
                "the takeover is registered; spawn its verify review (a provider other than the "
                "takeover's): plan-guard.py spawn --run-id %s --unit %s --role verify --note "
                "\"provider=<p> model=<m>\", then record its findings: "
                "plan-guard.py findings --run-id %s --unit %s --file <json>"
                % (run_id, unit, run_id, unit)
            )
        return (
            "no review or repair is spawned until a takeover is registered. Resolve the takeover "
            "target (T3: references/t3-delegation.md and scripts/t3-review-target.py, a provider "
            "other than the builder's and the recurring reviewers'; otherwise the exceptional "
            "role: %s), then spawn it: plan-guard.py spawn --run-id %s --unit %s --role takeover "
            "--step %d --note \"provider=<p> model=<m> effort=high avoid=<providers of the "
            "builder and the recurring reviewers>\"; then its verify review. Optional input for "
            "it: %s, recorded with plan-guard.py design-review --run-id %s --unit %s --file "
            "<state table> --reason \"<text>\""
            % (resolve_exceptional_command(step), run_id, unit, step, STATE_TABLE_ADVICE, run_id, unit)
        )
    return (
        "the unit has stopped; tell the user in two lines what breaks and what is "
        "proposed. The exits take the user's decision as the reason: more repair, "
        "plan-guard.py reopen --run-id %s --unit %s --reason \"<their words>\"; or commit as "
        "it is, plan-guard.py override --run-id %s --unit %s --reason \"<their words>\""
        % (run_id, unit, run_id, unit)
    )


def require_briefed(man, unit: str, what: str) -> None:
    if unit not in (man.get("unit_state") or {}):
        raise Operational(
            "NOT_FOUND",
            "%s has no packet in this run; brief it before %s." % (unit, what),
            {"unit": unit},
        )


NOTE_FIELD_RE = re.compile(r"\b([a-z_]+)=(\S+)")
TAKEOVER_EFFORTS = ("high", "xhigh", "max")


def note_fields(note) -> dict:
    return dict(NOTE_FIELD_RE.findall(note or ""))


def check_provider_note(man, args, state, role: str) -> None:
    """A takeover and its verify review run on providers other than the author's.

    T3 run (`lock --delegation t3`): the spawn --note names the provider, model
    and effort (`provider=<p> model=<m> effort=high avoid=<p1,p2>`, avoid = the
    builder's and the recurring reviewers' providers); a takeover on a provider
    in `avoid`, or below high effort, is refused, and a verify review must name
    a provider other than the takeover's. Any other run has one provider: the
    takeover falls back to the exceptional role and the log says it was
    same-provider, so the accounting can.
    """
    fields = note_fields(args.note)
    if (man.get("delegation") or "native") != "t3":
        if role == "takeover":
            append_log(
                args.run_id, "note",
                "takeover of %s is same-provider: no second provider here, the exceptional role "
                "(step %s) stands in" % (args.unit, args.step),
                unit=args.unit, because="delegation is native (lock --delegation t3 for T3)",
            )
        return
    need = ("provider", "model", "effort", "avoid") if role == "takeover" else ("provider", "model")
    missing = [k for k in need if not fields.get(k)]
    if missing:
        raise Operational(
            "REFUSED",
            "a %s in a T3 run records where it runs: spawn --note must carry %s (missing: %s), "
            "for example --note \"provider=<instance> model=<id> effort=high avoid=<providers of "
            "the builder and the recurring reviewers>\". Resolve the target with "
            "scripts/t3-review-target.py" % (role, ", ".join(k + "=" for k in need), ", ".join(missing)),
            {"unit": args.unit, "role": role, "missing": missing},
        )
    provider = fields["provider"]
    if role == "takeover":
        if fields["effort"] not in TAKEOVER_EFFORTS:
            raise Operational(
                "REFUSED",
                "a takeover runs at high reasoning effort (%s), not %s"
                % ("|".join(TAKEOVER_EFFORTS), fields["effort"]),
                {"unit": args.unit, "role": role},
            )
        if provider in fields["avoid"].split(","):
            raise Operational(
                "REFUSED",
                "the takeover's provider %s is one of the builder's or the recurring reviewers' "
                "(avoid=%s); it must be a different provider" % (provider, fields["avoid"]),
                {"unit": args.unit, "role": role, "provider": provider},
            )
        return
    takeovers = [e for e in state.get("spawns") or [] if e.get("role") == "takeover"]
    if takeovers and note_fields(takeovers[-1].get("note")).get("provider") == provider:
        raise Operational(
            "REFUSED",
            "the verify review runs on %s, the takeover's own provider; it must be a different one"
            % provider,
            {"unit": args.unit, "role": role, "provider": provider},
        )


def cmd_spawn(args):
    """Register one review, repair, takeover or verify agent before it runs."""
    man = load_manifest(args.run_id)
    require_briefed(man, args.unit, "registering an agent for it")
    if args.role == "design":
        return spawn_design(man, args)
    require_earlier_checkpoints(man, args.unit)
    state = unit_state(man, args.unit)
    loop, role = loop_state(state), args.role
    if role == "review":
        require_design(man, args.unit, state, "be reviewed as code")
        require_unit_size(man, args.unit, state)
        require_builder_check(man, args.unit, state)
    recovery = loop_recovery(args.run_id, args.unit, state)
    if role in ("review", "repair") and loop in LOOP_HALTED:
        raise Operational(
            "LOOP_STOPPED",
            "%s is %s, so no %s is spawned now; %s" % (args.unit, loop, role, recovery),
            {"unit": args.unit, "loop_state": loop, "role": role},
        )
    if role == "takeover" and args.step is None:
        step = next_takeover_step(state)
        raise Operational(
            "REFUSED",
            "a takeover needs the step its model was resolved at; resolve it with %s, then "
            "re-run: plan-guard.py spawn --run-id %s --unit %s --role takeover --step %d"
            % (resolve_exceptional_command(step), args.run_id, args.unit, step),
            {"unit": args.unit, "role": role, "next_step": step},
        )
    if role == "takeover" and loop != LOOP_ESCALATE:
        raise Operational(
            "REFUSED",
            "%s is %s, not %s; a takeover follows only a blocking round that stopped the "
            "loop (a loop signal, the round cap included). %s"
            % (
                args.unit,
                loop,
                LOOP_ESCALATE,
                "Its recovery: " + recovery if loop in LOOP_HALTED else
                "Spawn a review instead: plan-guard.py spawn --run-id %s --unit %s --role review"
                % (args.run_id, args.unit),
            ),
            {"unit": args.unit, "loop_state": loop, "role": role},
        )
    if role == "verify" and not takeover_since_blocking(state):
        raise Operational(
            "REFUSED",
            "no takeover is registered for %s since its last blocking round, so there is "
            "nothing to verify; %s"
            % (
                args.unit,
                recovery if loop in LOOP_HALTED else
                "spawn a review instead: plan-guard.py spawn --run-id %s --unit %s --role review"
                % (args.run_id, args.unit),
            ),
            {"unit": args.unit, "loop_state": loop, "role": role},
        )
    if args.step is not None and args.step < 1:
        raise Operational("REFUSED", "--step must be 1 or more, got %d" % args.step)
    if role in ("takeover", "verify"):
        check_provider_note(man, args, state, role)
    cap, cap_source = review_round_cap(Path(man["repo"]))
    cap += state.get("reopened_after_round", 0)
    entry = {
        "role": role,
        "agent": args.agent,
        "step": args.step,
        "note": args.note,
        "at": now_ts(),
    }
    key = None
    if role in ROUND_ROLES:
        key = secrets.token_hex(16)
        entry.update({"key_sha": sha256_text(key), "used_findings": False, "used_verdict": False})
    state.setdefault("spawns", []).append(entry)
    touch_activity(state)
    save_manifest(man)
    counts = spawn_counts(state)
    rounds = counted_rounds(state)
    body = {
        "unit": args.unit,
        "role": role,
        "agent": args.agent,
        "step": args.step,
        "reviews": counts["review"],
        "verifies": counts["verify"],
        "repairs": counts["repair"],
        "takeovers": counts["takeover"],
        "rounds": rounds,
        "round_cap": cap,
        "cap_source": cap_source,
        "reviews_left": max(0, cap - rounds),
        "loop_state": loop,
    }
    if key:
        body["key"] = key
        body["note"] = (
            "give this key to the reviewer in its brief; it submits its own findings and "
            "verdict with it"
        )
    return "SPAWNED", body


def submission_path(run_id: str, unit: str, index: int, kind: str) -> Path:
    return run_dir(run_id) / SUBMISSIONS_DIR / ("%s-%d-%s.json" % (unit, index, kind))


def spawn_for_key(state, key: str):
    """(index, entry) of the review or verify spawn that holds this key, or (None, None)."""
    wanted = sha256_text(key or "")
    for index, entry in enumerate(state.get("spawns") or []):
        if entry.get("role") in ROUND_ROLES and entry.get("key_sha") == wanted:
            return index, entry
    return None, None


def read_submission(run_id: str, unit: str, index: int, entry, kind: str):
    """The stored submission of one spawn, checked against the hash recorded for it."""
    path = submission_path(run_id, unit, index, kind)
    try:
        data = read_secure(path)
    except TrustFailure:
        raise Operational(
            "REFUSED", "the %s submitted for %s spawn %d is not on disk: %s" % (kind, unit, index, path)
        )
    if sha256_bytes(data) != entry.get("%s_sha" % kind):
        raise TrustFailure("the %s submission %s no longer matches the hash recorded for it" % (kind, path))
    return json.loads(data.decode("utf-8"))


def cmd_submit(args):
    """A reviewer submits its own findings or verdict with the key `spawn` printed."""
    man = load_manifest(args.run_id)
    require_briefed(man, args.unit, "accepting a reviewer's submission")
    state = unit_state(man, args.unit)
    index, entry = spawn_for_key(state, args.key)
    if entry is None:
        wanted = sha256_text(args.key or "")
        for d_index, d_entry in enumerate(state.get("design_spawns") or []):
            if d_entry.get("key_sha") == wanted:
                return submit_design(man, args, state, d_index, d_entry)
    if entry is None:
        raise Operational(
            "REFUSED",
            "no review or verify agent of %s holds this key; the key comes from the SPAWNED "
            "output of plan-guard.py spawn --run-id %s --unit %s --role review"
            % (args.unit, args.run_id, args.unit),
            {"unit": args.unit},
        )
    if entry.get("retired"):
        raise Operational(
            "REFUSED",
            "%s spawn %d was retired (%s); its key submits nothing. A new review needs a new spawn"
            % (args.unit, index, entry["retired"].get("reason")),
            {"unit": args.unit, "spawn": index},
        )
    kind = args.kind
    if entry.get("used_%s" % kind):
        raise Operational(
            "REFUSED",
            "the key of %s spawn %d has already submitted its %s; a reviewer submits each "
            "kind once. A new review needs a new spawn: plan-guard.py spawn --run-id %s "
            "--unit %s --role review" % (args.unit, index, kind, args.run_id, args.unit),
            {"unit": args.unit, "spawn": index, "kind": kind},
        )
    path = Path(args.file)
    if not path.is_file():
        raise Operational("NOT_FOUND", "file does not exist: %s" % path)
    data = path.read_bytes()
    try:
        doc = json.loads(data.decode("utf-8"))
    except ValueError as exc:
        raise Operational("REFUSED", "not readable JSON: %s (%s)" % (path, exc))
    if kind == "findings":
        errors = validate_findings(doc, args.unit)
    else:
        errors = validate_verdict(doc, args.unit, man["plan_digest"])
    if errors:
        raise Operational(
            "REFUSED",
            "the submitted %s is rejected; fix the file and submit again: plan-guard.py submit "
            "--run-id %s --unit %s --key <its key> --kind %s --file %s"
            % (kind, args.run_id, args.unit, kind, args.file),
            {"errors": errors},
        )
    write_secure(submission_path(args.run_id, args.unit, index, kind), data)
    entry["%s_sha" % kind] = sha256_bytes(data)
    entry["used_%s" % kind] = True
    touch_activity(state)
    save_manifest(man)
    append_log(
        args.run_id, "note", "reviewer of %s (spawn %d) submitted its %s" % (args.unit, index, kind),
        unit=args.unit, because="sha256 %s" % entry["%s_sha" % kind][:12],
    )
    return "SUBMITTED", {"unit": args.unit, "kind": kind, "spawn": index}


def round_spawn_indexes(state) -> list:
    """The review and verify spawns of the round `findings` is about to record: the
    ones registered since the last recorded round."""
    rounds = state.get("review_rounds") or []
    mark = rounds[-1].get("spawn_mark", 0) if rounds else 0
    return [
        i for i, s in enumerate(state.get("spawns") or [])
        if i >= mark and s.get("role") in ROUND_ROLES
    ]


def _severity_rank(item) -> int:
    """A finding with no severity blocks, so it ranks as high."""
    severity = item.get("severity") or "high"
    return len(SEVERITIES) - SEVERITIES.index(severity)


def check_round_submissions(man, unit: str, state, merged) -> None:
    """The driver's merged round must hold everything the reviewers submitted, and may add."""
    run_id = man["run_id"]
    indexes = round_spawn_indexes(state)
    spawns = state.get("spawns") or []
    missing = [i for i in indexes if not spawns[i].get("used_findings") and not spawns[i].get("retired")]
    if missing:
        raise Operational(
            "REFUSED",
            "the reviewer of %s spawn%s %s has not submitted its findings; the reviewer submits "
            "them, the driver does not write them: plan-guard.py submit --run-id %s --unit %s "
            "--key <its key> --kind findings --file <json>"
            % (unit, "s" if len(missing) > 1 else "", ", ".join(str(i) for i in missing), run_id, unit),
            {"code": "missing_submissions", "unit": unit, "spawns": missing},
        )
    dropped, downgraded = [], []
    for index in indexes:
        if spawns[index].get("retired"):
            continue
        submitted = read_submission(run_id, unit, index, spawns[index], "findings")
        for item in submitted["findings"]:
            same = [
                m for m in merged
                if m.get("file") == item.get("file") and m.get("title") == item.get("title")
            ]
            label = "%s: %s" % (item.get("file") or "(no file)", item["title"])
            if not same:
                dropped.append(label)
            elif not any(
                _severity_rank(m) >= _severity_rank(item)
                and m.get("reachable") == item.get("reachable")
                and m.get("origin") == item.get("origin")
                for m in same
            ):
                downgraded.append(label)
    for code, found, what in (
        ("dropped", dropped, "left out of"),
        ("downgraded", downgraded, "lowered, or given another reachable/origin, in"),
    ):
        if found:
            raise Operational(
                "REFUSED",
                "the merged findings file %s a reviewer's finding (%s); keep every finding as "
                "submitted (same file and title, severity not lower, reachable and origin "
                "unchanged). The driver may add findings, never remove or soften one"
                % (what, "; ".join(found[:5])),
                {"code": code, "unit": unit, code: found},
            )


def design_review_on(man) -> bool:
    if "design" not in (man.get("gates") or ()):
        return False
    repo = Path(man["repo"])
    raw = (read_repo_config(repo).get(DESIGN_REVIEW_KEY) or "on").strip().lower()
    if raw not in BOOLEAN_SPELLINGS:
        raise Operational(
            "REFUSED", "%s in %s must be on or off, got %r" % (DESIGN_REVIEW_KEY, repo / CONFIG_REL, raw)
        )
    return BOOLEAN_SPELLINGS[raw]


def reviewed_plan(man):
    """Only lock/relock can supply this evidence. A review file on disk is insufficient."""
    return ("planning" in man.get("gates", ()) and bool(man.get("plan_check", {}).get("approval"))
            and (man.get("plan_reviews") or {}).get("plan_digest") == man["plan_digest"])


def design_scope(man, state):
    scope = state.get("design_scope") or {}
    if (reviewed_plan(man) and scope.get("plan_digest") == man["plan_digest"]
            and scope.get("packet_digest") == state.get("packet_digest")):
        return scope.get("mode")
    return None


def design_base(man, unit):
    repo = unit_repo(man, unit)
    return None if worktree_dirt(repo) else current_head(repo)


def previous_design(man, args):
    """Reuse only an independently cleared, identical decision on the same clean sources."""
    old = load_manifest(args.from_run, touch=False)
    prior = old.get("unit_state", {}).get(args.unit, {})
    if (args.mode != "focus" or not args.design_note or old["repo"] != man["repo"]
            or old["plan_digest"] != man["plan_digest"] or old.get("plan_reviews") != man["plan_reviews"]
            or not design_is_clear(prior) or design_scope(old, prior) != "focus"):
        raise Operational("REFUSED", "need a cleared focus review of the same unit and reviewed plan")
    check = prior["design_checks"][-1]
    source = prior["design_scope"]
    path = Path(args.design_note).resolve()
    if (not check.get("base") or check["base"] != design_base(man, args.unit)
            or source["anchor"] != args.anchor.strip() or source["reason"] != args.reason.strip()
            or not path.is_file() or sha256_bytes(path.read_bytes()) != check["digest"]):
        raise Operational("REFUSED", "source, decision or note changed; request focused review")
    return dict(run_id=args.from_run, digest=check["digest"], note=str(path), base=check["base"])


def cmd_design_scope(args):
    """Record the orchestrator's comparison of the packet with the implementation."""
    man = load_manifest(args.run_id)
    verify_plan_digest(man)
    require_briefed(man, args.unit, "selecting its design evidence")
    state = unit_state(man, args.unit)
    if not design_review_on(man) or not reviewed_plan(man) or not state.get("packet_digest"):
        raise Operational("REFUSED", "need a current packet and approved, reviewed plan; use the full design review")
    if state.get("design_checks") or state.get("design_spawns"):
        raise Operational("REFUSED", "a design review has started; preserve its findings and complete design-check")
    level = (state.get("rigor") or {}).get("level")
    body = man["units"][args.unit]["body"]
    reason, anchor = args.reason.strip(), args.anchor.strip()
    if not reason or len(anchor.split()) < 2 or anchor not in body:
        raise Operational("REFUSED", "cite an exact passage of this unit with --anchor and explain the comparison")
    if level not in ("normal", "critical"):
        raise Operational("REFUSED", "record normal or critical rigor before design-scope")
    explicit = re.search(r"(?im)^\s*\*\*(?:Review|Rigor|Design review):\*\*[^\n]*\b(?:security|critical|required)\b", body)
    if args.mode == "covered" and (level == "critical" or explicit or design_scope(man, state) == "focus"):
        raise Operational("REFUSED", "this unit requires focused independent review")
    scope = dict(mode=args.mode, anchor=anchor, reason=reason, plan_digest=man["plan_digest"],
                 packet_digest=state["packet_digest"], at=now_ts())
    if args.from_run:
        scope["prior"] = previous_design(man, args)
    state["design_scope"] = scope
    save_manifest(man)
    append_log(args.run_id, "decision", "%s design: %s (%s)" % (args.unit, args.mode, anchor),
               unit=args.unit, because=reason + ("; reused " + args.from_run if args.from_run else ""))
    if args.from_run:
        return "DESIGN_CLEAR", scope
    return ("DESIGN_COVERED" if args.mode == "covered" else "DESIGN_FOCUS"), scope


def design_is_clear(state) -> bool:
    checks = state.get("design_checks") or []
    return bool(checks) and not checks[-1].get("blocking") and (
        checks[-1]["spawn_mark"] == len(state.get("design_spawns") or []))


def require_design(man, unit: str, state, what: str) -> None:
    """Check independent findings before accepting a plan or trivial-unit exemption."""
    if not design_review_on(man):
        return
    if state.get("design_scope"):
        verify_plan_digest(man)
    if design_is_clear(state):
        last = state["design_checks"][-1]
        if last.get("plan_digest", man["plan_digest"]) != man["plan_digest"]:
            raise Operational("DESIGN_NOT_REVIEWED", "the design check was for a different plan")
        if last.get("bound"):
            note = Path(last["note"])
            if not note.is_file() or sha256_bytes(note.read_bytes()) != last["digest"]:
                raise Operational("DESIGN_NOT_REVIEWED", "restore the reviewed immutable note or review its replacement")
        return
    if not state.get("design_spawns") and not state.get("design_checks"):
        prior = (state.get("design_scope") or {}).get("prior")
        if prior and design_scope(man, state) == "focus":
            path = Path(prior["note"])
            if path.is_file() and sha256_bytes(path.read_bytes()) == prior["digest"]:
                return
        level = (state.get("rigor") or {}).get("level")
        if (level == "trivial" and not state.get("design_scope")) or (
                level == "normal" and design_scope(man, state) == "covered"):
            return
    checks = state.get("design_checks") or []
    raise Operational(
        "DESIGN_NOT_REVIEWED",
        "%s cannot %s: its design note %s. Register each design reviewer (plan-guard.py spawn "
        "--run-id %s --unit %s --role design), let them submit their findings on the note, then: "
        "plan-guard.py design-check --run-id %s --unit %s --note <path>. A trivial unit is exempt "
        "(plan-guard.py rigor)"
        % (
            unit, what,
            "still has %d blocking finding(s) from design check %d"
            % (len(checks[-1]["blocking"]), checks[-1]["round"]) if checks else "has not been reviewed",
            man["run_id"], unit, man["run_id"], unit,
        ),
        {"unit": unit, "design_checks": len(checks)},
    )


def cmd_design_decision(args):
    """Bind the owner's disposition to a stopped check and one corrected revision."""
    man = load_manifest(args.run_id)
    digest = verify_plan_digest(man)
    require_briefed(man, args.unit, "recording a design decision")
    state = unit_state(man, args.unit)
    checks = state.get("design_checks", [])
    if (len(checks) != 3 or not checks[-1]["blocking"] or state.get("design_decision")
            or checks[-1]["spawn_mark"] != len(state.get("design_spawns", []))
            or checks[-1].get("plan_digest") != digest or not state.get("packet_digest")):
        raise Operational("REFUSED", "need a stopped third design check on this plan with no previous owner decision")
    approval, resolution = args.approval.strip(), args.resolution.strip()
    before, after = Path(checks[-1]["note"]), Path(args.note).resolve()
    if not approval or not resolution:
        raise Operational("REFUSED", "record the owner's words and the specific corrections")
    if not before.is_file() or sha256_bytes(before.read_bytes()) != checks[-1]["digest"]:
        raise Operational("REFUSED", "restore the exact stopped note before recording a decision")
    data = after.read_bytes() if after.is_file() else b""
    if not data.strip() or sha256_bytes(data) == checks[-1]["digest"]:
        raise Operational("REFUSED", "provide a separate corrected design note")
    decision = dict(approval=approval, resolution=resolution, plan_digest=digest,
                    packet_digest=state["packet_digest"], before=checks[-1]["digest"],
                    note=str(after), digest=sha256_bytes(data), at=now_ts())
    state["design_decision"] = decision
    save_manifest(man)
    append_log(args.run_id, "decision", "owner authorised one targeted design verification: " + resolution,
               unit=args.unit, because=approval + " / corrected note " + decision["digest"])
    return "DESIGN_DECISION_RECORDED", decision


def require_owner_check(man, state, note, digest):
    decision = state.get("design_decision") or {}
    checks = state["design_checks"]
    if (len(checks) != 3 or not checks[-1]["blocking"] or not decision
            or decision["plan_digest"] != verify_plan_digest(man)
            or decision["packet_digest"] != state.get("packet_digest")
            or decision["before"] != checks[-1]["digest"]
            or decision["digest"] != digest or decision["note"] != str(Path(note).resolve())):
        raise Operational("DESIGN_STOPPED", "owner decision and its exact corrected revision required")


def spawn_design(man, args):
    """Register one reviewer of the unit's design note. Kept apart from the code review's
    spawns, whose order and marks count review rounds."""
    state = unit_state(man, args.unit)
    checks = state.get("design_checks") or []
    if len(checks) >= 3:
        if not state.get("design_decision") or len(checks) != 3:
            raise Operational("DESIGN_STOPPED", "automatic reviews stopped; bring unresolved decisions to the owner")
        if any(not entry.get("retired") for entry in state["design_spawns"][checks[-1]["spawn_mark"]:]):
            raise Operational("REFUSED", "owner verification already registered")
    if len(checks) == 2 and not (args.resolution or "").strip():
        raise Operational("DESIGN_ESCALATE", "driver must resolve the remaining findings and record --resolution for a final check")
    if design_scope(man, state) == "covered":
        raise Operational("REFUSED", "record the new issue with design-scope --mode focus first")
    note_digest = None
    if args.design_note or design_scope(man, state) == "focus" or len(checks) >= 2:
        if not args.design_note or not Path(args.design_note).is_file():
            raise Operational("REFUSED", "bind the review to the immutable --design-note file")
        note_digest = sha256_bytes(Path(args.design_note).read_bytes())
    if len(checks) == 3:
        require_owner_check(man, state, args.design_note, note_digest)
    if len(checks) == 2:
        append_log(args.run_id, "decision", "final design check of " + args.unit,
                   unit=args.unit, because=args.resolution.strip())
    key = secrets.token_hex(16)
    spawns = state.setdefault("design_spawns", [])
    spawns.append({"agent": args.agent, "note": args.note, "at": now_ts(),
                   "base": design_base(man, args.unit) if note_digest else None,
                   "key_sha": sha256_text(key), "used_findings": False, "note_digest": note_digest})
    touch_activity(state)
    save_manifest(man)
    body = {"unit": args.unit, "role": "design", "agent": args.agent, "key": key,
            "design_reviewers": len(spawns), "design_checks": len(state.get("design_checks") or []),
            "note": "give this key to the design reviewer in its brief; it submits its own findings with it"}
    body.update({name: count for name, count in zip(
        ("reviews", "verifies", "repairs", "takeovers"),
        (spawn_counts(state)[role] for role in ("review", "verify", "repair", "takeover")))})
    return "SPAWNED", body


def submit_design(man, args, state, index: int, entry):
    if entry.get("retired"):
        raise Operational("REFUSED", "retired design reviewer cannot submit")
    if args.kind != "findings":
        raise Operational("REFUSED", "a design reviewer submits findings only; the design check is the driver's")
    if entry.get("used_findings"):
        raise Operational(
            "REFUSED",
            "design reviewer %d of %s has already submitted; a new read of the note needs a new "
            "spawn: plan-guard.py spawn --run-id %s --unit %s --role design"
            % (index, args.unit, args.run_id, args.unit),
        )
    path = Path(args.file)
    if not path.is_file():
        raise Operational("NOT_FOUND", "file does not exist: %s" % path)
    data = path.read_bytes()
    try:
        doc = json.loads(data.decode("utf-8"))
    except ValueError as exc:
        raise Operational("REFUSED", "not readable JSON: %s (%s)" % (path, exc))
    errors = validate_findings(doc, args.unit)
    if errors:
        raise Operational("REFUSED", "the submitted findings are rejected; fix the file and submit again",
                          {"errors": errors})
    write_secure(submission_path(args.run_id, args.unit, index, "design"), data)
    entry["findings_sha"] = sha256_bytes(data)
    entry["used_findings"] = True
    touch_activity(state)
    save_manifest(man)
    append_log(
        args.run_id, "note", "design reviewer of %s (%d) submitted its findings" % (args.unit, index),
        unit=args.unit, because="sha256 %s" % entry["findings_sha"][:12],
    )
    return "SUBMITTED", {"unit": args.unit, "kind": "findings", "design_reviewer": index}


def cmd_design_check(args):
    """Record what the design reviewers found in a unit's note; building waits for a clear one."""
    man = load_manifest(args.run_id)
    require_briefed(man, args.unit, "checking its design note")
    state = unit_state(man, args.unit)
    note = Path(args.note)
    try:
        data = note.read_bytes()
    except OSError as exc:
        raise Operational("NOT_FOUND", "the design note %s is not readable (%s)" % (note, exc))
    if not data.strip():
        raise Operational("REFUSED", "the design note %s is empty" % note)
    spawns = state.get("design_spawns") or []
    checks = state.setdefault("design_checks", [])
    mark = checks[-1]["spawn_mark"] if checks else 0
    fresh = [i for i in range(mark, len(spawns)) if not spawns[i].get("retired")]
    if len(checks) >= 3:
        require_owner_check(man, state, note, sha256_bytes(data))
        if len(fresh) != 1 or spawns[fresh[0]].get("note_digest") != sha256_bytes(data):
            raise Operational("REFUSED", "need exactly one owner-authorised verification of this revision")
    if any(spawns[i].get("note_digest") not in (None, sha256_bytes(data)) for i in fresh):
        raise Operational("REFUSED", "check the exact design note the reviewers read before editing it")
    again = "plan-guard.py spawn --run-id %s --unit %s --role design" % (args.run_id, args.unit)
    # The first read is by several reviewers; a corrected note is checked by one.
    default = 1 if design_scope(man, state) == "focus" else DEFAULT_DESIGN_REVIEWERS
    need, _ = positive_int_conf(Path(man["repo"]), DESIGN_REVIEWERS_KEY, default)
    need = need if not checks else 1
    if len(fresh) < need:
        raise Operational(
            "REFUSED",
            "design check %d of %s needs %d reviewer(s) registered since the last check, and has "
            "%d; register each with: %s" % (len(checks) + 1, args.unit, need, len(fresh), again),
            {"unit": args.unit, "needed": need, "registered": len(fresh)},
        )
    missing = [i for i in fresh if not spawns[i].get("used_findings")]
    if missing:
        raise Operational(
            "REFUSED",
            "design reviewer(s) %s of %s have not submitted; the reviewer submits its findings, the "
            "driver does not write them: plan-guard.py submit --run-id %s --unit %s --key <its key> "
            "--kind findings --file <json>"
            % (", ".join(str(i) for i in missing), args.unit, args.run_id, args.unit),
            {"unit": args.unit, "design_reviewers": missing},
        )
    blocking, total = [], 0
    for index in fresh:
        path = submission_path(args.run_id, args.unit, index, "design")
        raw = read_secure(path)
        if sha256_bytes(raw) != spawns[index].get("findings_sha"):
            raise TrustFailure("the design submission %s no longer matches the hash recorded for it" % path)
        for item in json.loads(raw.decode("utf-8"))["findings"]:
            total += 1
            if finding_is_blocking(item):
                blocking.append("%s: %s" % (item.get("severity") or "unrated", item["title"]))
    base = design_base(man, args.unit) if design_scope(man, state) == "focus" else None
    record = {"round": len(checks) + 1, "note": str(note.resolve()), "digest": sha256_bytes(data),
              "base": base if all(spawns[i].get("base") == base for i in fresh) else None,
              "bound": all(spawns[i].get("note_digest") for i in fresh), "plan_digest": man["plan_digest"],
              "blocking": blocking, "findings": total, "reviewers": len(fresh),
              "spawn_mark": len(spawns), "at": now_ts()}
    checks.append(record)
    touch_activity(state)
    save_manifest(man)
    append_log(
        args.run_id, "decision",
        "design check %d of %s: %d blocking of %d finding(s) from %d reviewer(s)"
        % (record["round"], args.unit, len(blocking), total, len(fresh)),
        unit=args.unit, because="note %s sha256 %s" % (note, record["digest"][:12]),
    )
    body = {"unit": args.unit, "round": record["round"], "blocking": blocking, "findings": total}
    if blocking and len(checks) >= 2:
        if len(checks) == 2:
            body["next"] = "driver resolves remaining findings; one final targeted check with spawn --resolution"
            return "DESIGN_ESCALATE", body
        body["next"] = "stop automatic design review; bring the specific unresolved decisions to the owner"
        return "DESIGN_STOPPED", body
    if blocking:
        body["next"] = ("correct the note for each blocking finding, then have one reviewer read "
                        "the corrections (%s) and run design-check again" % again)
        return "DESIGN_FINDINGS", body
    body["next"] = "the builder may start; give it the note as it is now"
    return "DESIGN_CLEAR", body


def cmd_design_review(args):
    """Record the driver's state table as input for the takeover; the loop stays halted."""
    man = load_manifest(args.run_id)
    require_briefed(man, args.unit, "recording a design review")
    state = unit_state(man, args.unit)
    loop = loop_state(state)
    if loop != LOOP_ESCALATE or takeover_since_blocking(state):
        raise Operational(
            "REFUSED",
            "%s is %s; a state table is recorded only as input for a takeover that is still "
            "to be spawned (the loop stopped with route escalate)" % (args.unit, loop),
            {"unit": args.unit, "loop_state": loop},
        )
    reason = (args.reason or "").strip()
    if not reason:
        raise Operational("REFUSED", "--reason must say what the state table settled")
    table = Path(args.file)
    try:
        data = table.read_bytes()
    except OSError as exc:
        raise Operational(
            "REFUSED",
            "the state table %s is not readable (%s); write it, then re-run: plan-guard.py "
            "design-review --run-id %s --unit %s --file <path> --reason \"<text>\""
            % (table, exc, args.run_id, args.unit),
        )
    if not data.strip():
        raise Operational("REFUSED", "the state table %s is empty" % table)
    rounds = state.get("review_rounds") or []
    round_no = rounds[-1].get("round", len(rounds)) if rounds else 0
    state.setdefault("design_reviews", []).append(
        {
            "file": str(table.resolve()),
            "digest": sha256_bytes(data),
            "reason": reason,
            "round": round_no,
            "at": now_ts(),
        }
    )
    state["design_review_done_at_round"] = round_no
    touch_activity(state)
    save_manifest(man)
    append_log(
        args.run_id,
        "decision",
        "state table for the takeover of %s after round %d: %s" % (args.unit, round_no, table),
        unit=args.unit,
        because=reason,
    )
    return "DESIGN_REVIEW_RECORDED", {
        "unit": args.unit,
        "round": round_no,
        "loop_state": loop,
        "next": (
            "name this table in the takeover's brief, then spawn the takeover: %s"
            % loop_recovery(args.run_id, args.unit, state)
        ),
    }


def finding_path(item, repo) -> str:
    """The repo-relative path a finding names, without a :line suffix; "" when none."""
    path = (item.get("file") or "").strip()
    path = re.sub(r":\d+(-\d+)?$", "", path)
    root = str(repo).rstrip("/") + "/"
    if path.startswith(root):
        path = path[len(root):]
    return path[2:] if path.startswith("./") else path


def round_signals(rounds, round_no, cap, blocking_fps, fix_mow, flows, neighbor_fps, streak):
    """The loop signals of a round about to be recorded, in a stable order."""
    previous = rounds[-1] if rounds else {}
    signals = []
    if blocking_fps and round_no >= cap:
        signals.append("cap")
    previous_fix = previous.get("fix_mow", previous.get("fix_origin_blocking", 0)) if previous else 0
    if round_no >= 3 and fix_mow > 0 and fix_mow >= previous_fix:
        signals.append("fix-not-falling")
    earlier = set()
    for rnd in rounds[:-1]:
        earlier |= set(round_blocking(rnd))
    returned = sorted((set(blocking_fps) & earlier) - set(round_blocking(previous)))
    if returned:
        signals.append("returned")
    same_flows = sorted(set(flows) & set(previous.get("flows") or []))
    if same_flows:
        signals.append("same-flow")
    if neighbor_fps:
        signals.append("neighbor")
    # A blocking finding in three rounds in a row: a new builder repeated it too.
    if streak >= 2:
        signals.append("repeating")
    return signals, returned, same_flows


def cmd_findings(args):
    """Record one review round, gate it on severity, and say where the loop goes next.

    The round number is the larger of the recorded rounds plus one and the
    review/verify agents registered with `spawn`, so a round the driver did not
    record still counts. After each round the loop signals are computed: cap,
    fix-not-falling, returned, same-flow, neighbor (and repeating, for a
    blocking finding three rounds in a row). A blocking round climbs the
    ladder: with a signal (the cap included), LOOP_STOP route escalate (no
    review or repair is spawned until a takeover by a different provider is
    registered, then its verify review); a blocking verify round, LOOP_STOP
    route stop. Without a signal, a blocking finding repeated from the round before
    is REPEATING, route new-builder.
    """
    man = load_manifest(args.run_id)
    require_briefed(man, args.unit, "recording review findings")
    doc = read_json_file(Path(args.file))
    errors = validate_findings(doc, args.unit)
    if errors:
        raise Operational(
            "REFUSED",
            "review findings rejected; fix the file and re-run: plan-guard.py findings "
            "--run-id %s --unit %s --file %s" % (args.run_id, args.unit, args.file),
            {"errors": errors},
        )

    state = unit_state(man, args.unit)
    require_builder_check(man, args.unit, state)
    check_round_submissions(man, args.unit, state, doc["findings"])
    if not state.get("review_rounds") and (state.get("builder_check") or {}).get("ci"):
        submitted = {s.get("note") for s in state.get("spawns", []) if s.get("role") == "review"
                     and s.get("used_findings") and not s.get("retired")}
        if not {"review-round correctness", "review-round ci"} <= submitted:
            raise Operational("BUILDER_GAP", "inseparable tooling requires separate correctness and ci submissions")
    reviewed_sha = args.sha
    if state.get("assignment_id"):
        reviewed_sha = require_candidate_sha(man, state, args.unit, args.sha, "findings")

    # A finding in a file the unit neither declared nor claimed is not the unit's to
    # fix (its builder could not claim the file): it is the driver's repair item, and
    # it neither blocks this unit nor sets a loop signal. U8 once escalated at round 1
    # on the driver's own CI defect marked "neighbor".
    scope = unit_declared(man, args.unit) + own_claimed(man, args.unit)
    frepo = unit_repo(man, args.unit)
    outside = [
        item for item in doc["findings"]
        if finding_path(item, frepo) and not _covered_by_declared(finding_path(item, frepo), scope)
    ]
    for item in outside:
        append_log(
            args.run_id, "note",
            "finding outside %s's files, a driver repair item: %s (%s)"
            % (args.unit, item["title"], finding_path(item, frepo)),
            unit=args.unit,
            because="severity %s; not counted in the unit's round" % item.get("severity"),
        )

    # One entry per fingerprint: the same finding named twice is one finding,
    # and it blocks if any of its mentions does.
    entries = {}
    for item in doc["findings"]:
        if any(item is o for o in outside):
            continue
        fp = fingerprint_text(item["title"], item.get("file"))
        blocking = finding_is_blocking(item)
        entry = entries.get(fp)
        if entry is None:
            entry = entries[fp] = {
                "title": item["title"],
                "severity": item.get("severity"),
                "blocking": False,
                "fix": False,
                "fix_mow": False,
                "neighbor": False,
                "flows": set(),
            }
        if blocking and not entry["blocking"]:
            entry["title"], entry["severity"] = item["title"], item.get("severity")
        if blocking:
            entry["blocking"] = True
            if item.get("origin") == "fix":
                entry["fix"] = True
            if item.get("neighbor") is True:
                entry["neighbor"] = True
        if finding_is_medium_or_worse(item):
            if item.get("origin") == "fix":
                entry["fix_mow"] = True
            if item.get("flow"):
                entry["flows"].add(item["flow"].strip())
    current = sorted(entries)
    blocking_fps = [fp for fp in current if entries[fp]["blocking"]]
    nonblocking = [
        {"fingerprint": fp, "title": entries[fp]["title"], "severity": entries[fp]["severity"]}
        for fp in current
        if not entries[fp]["blocking"]
    ]
    fix_origin_blocking = sum(1 for fp in blocking_fps if entries[fp]["fix"])
    fix_mow = sum(1 for fp in current if entries[fp]["fix_mow"])
    flows = sorted(set().union(*[entries[fp]["flows"] for fp in current])) if current else []
    neighbor_fps = [fp for fp in blocking_fps if entries[fp]["neighbor"]]
    hints = []
    if any(item.get("severity") is None for item in doc["findings"]):
        hints.append(
            "at least one finding carried no severity, so it was treated as blocking; add "
            "severity (critical|high|medium|low) to every finding"
        )
    blocking_titles = [entries[fp]["title"] for fp in blocking_fps]

    # Read before anything is recorded: a typo in the config refuses the call
    # and leaves no half-recorded round behind.
    repo = Path(man["repo"])
    cap, cap_source = review_round_cap(repo) if blocking_fps else (None, None)
    if cap is not None:
        cap += state.get("reopened_after_round", 0)  # a reopened unit gets the cap again, from there

    rounds = state.setdefault("review_rounds", [])
    previous = rounds[-1] if rounds else {}
    repeated = sorted(set(round_blocking(previous)) & set(blocking_fps))
    streak = (previous.get("repeat_streak", 0) + 1) if repeated else 0
    spawns = state.get("spawns") or []
    round_no = max(
        len(rounds) + 1,
        previous.get("round", 0) + 1 if previous else 1,
        spawned_rounds(state),
    )
    registered = any(
        s.get("role") in ROUND_ROLES for s in spawns[previous.get("spawn_mark", 0):]
    )
    signals, returned, same_flows = (
        round_signals(rounds, round_no, cap, blocking_fps, fix_mow, flows, neighbor_fps, streak)
        if blocking_fps
        else ([], [], [])
    )
    loop = loop_state(state)
    takeover_verified = verified_takeover(state)
    rounds.append(
        {
            "round": round_no,
            "fingerprints": current,
            "repeated": repeated,
            "repeat_streak": streak,
            "blocking": blocking_fps,
            "nonblocking": nonblocking,
            "fix_origin_blocking": fix_origin_blocking,
            "fix_mow": fix_mow,
            "flows": flows,
            "signals": signals,
            "spawn_mark": len(spawns),
            "unregistered": not registered,
            "reviewed_sha": reviewed_sha,
        }
    )
    if reviewed_sha:
        state["reviewed_shas"].append(reviewed_sha)
    touch_activity(state)

    route = None
    if blocking_fps:
        if loop == LOOP_STOPPED:
            route = "stop"
        elif loop == LOOP_ESCALATE and takeover_verified:
            route = "stop"
            set_loop_state(state, LOOP_STOPPED, round_no, "verify round after the takeover is blocking")
        elif loop == LOOP_ESCALATE:
            route = "escalate"
        elif signals:
            route = "escalate"
            set_loop_state(state, LOOP_ESCALATE, round_no, "signals: %s" % ", ".join(signals))
    elif loop == LOOP_ESCALATE and takeover_verified:
        set_loop_state(state, LOOP_OPEN, round_no, "verify round after the takeover is not blocking")
    save_manifest(man)

    hint = "; ".join(hints) if hints else None
    base = {"unit": args.unit, "round": round_no}
    if outside:
        base["outside"] = [o["title"] for o in outside]
        base["outside_next"] = (
            "these name files outside %s's declared and claimed files: logged as driver repair "
            "items; fix each as a driver fix (fix-commit), or claim the file for this unit and "
            "record the round again if the unit caused it" % args.unit
        )
    if previous and previous.get("spawn_mark") == len(spawns):
        base["rerecord_hint"] = (
            "no agent was registered since round %d, so this may be the same review recorded "
            "again; if so: plan-guard.py strike-round --run-id %s --unit %s --reason \"<why>\""
            % (previous.get("round", 0), args.run_id, args.unit)
        )
    if not registered:
        base["unregistered"] = True
        base["spawn_hint"] = (
            "no review or verify agent was registered for this round; it is counted all the "
            "same. Register each one before it runs: plan-guard.py spawn --run-id %s --unit %s "
            "--role review" % (args.run_id, args.unit)
        )
    if not current:
        return "FINDINGS_CLEAR", dict(base, hint=hint) if hint else base
    if not blocking_fps:
        body = dict(
            base,
            nonblocking=[n["title"] for n in nonblocking],
            next=(
                "fix these in one batch and verify with build and the affected tests; no "
                "re-review is required. Anything you decline to fix is logged as accepted "
                "at verdict."
            ),
        )
        if hint:
            body["hint"] = hint
        return "FINDINGS_NONBLOCKING", body

    detail = dict(base, blocking=blocking_titles, blocking_count=len(blocking_fps))
    if hint:
        detail["hint"] = hint
    if route:
        raise_loop_stop(args, state, route, round_no, cap, cap_source, signals, detail,
                        [entries[fp]["title"] for fp in repeated],
                        [entries[fp]["title"] for fp in returned], same_flows)

    if repeated:
        append_log(
            args.run_id,
            "note",
            "review round %d on %s repeats %d blocking finding(s) from the round before"
            % (round_no, args.unit, len(repeated)),
            unit=args.unit,
            because="repeat streak %d; route new-builder" % streak,
        )
        detail.update(
            {
                "repeated": [entries[fp]["title"] for fp in repeated],
                "repeat_streak": streak,
                "route": "new-builder",
            }
        )
        raise Operational(
            "REPEATING",
            "review round %d on %s repeats %d blocking finding(s) from the round before: "
            "%s. That is repetition, not iteration — do not resume this unit's builder; "
            "spawn a new builder with the finding and the cause you traced."
            % (round_no, args.unit, len(repeated), "; ".join(entries[fp]["title"] for fp in repeated)),
            detail,
        )

    body = dict(base, count=len(current), blocking_count=len(blocking_fps))
    if hint:
        body["hint"] = hint
    return "FINDINGS_RECORDED", body


def raise_loop_stop(args, state, route, round_no, cap, cap_source, signals, detail,
                    repeated, returned, same_flows):
    """Log the stop and raise LOOP_STOP with the route's instructions."""
    titles = "; ".join(detail["blocking"])
    detail.update({"route": route, "signals": signals, "round_cap": cap, "cap_source": cap_source,
                   "loop_state": loop_state(state)})
    if repeated:
        detail["repeated"] = repeated
    if returned:
        detail["returned"] = returned
    if same_flows:
        detail["same_flow"] = same_flows
    recovery = loop_recovery(args.run_id, args.unit, state)
    if route == "escalate":
        step = next_takeover_step(state)
        detail.update({"step": step, "resolve": resolve_exceptional_command(step)})
        message = (
            "review round %d on %s has %d blocking finding(s) (%s) and the loop is not "
            "converging (%s). Stop reviewing and repairing: %s"
            % (round_no, args.unit, len(detail["blocking"]), titles, ", ".join(signals) or "still open", recovery)
        )
    else:
        detail["ask"] = "two lines for the user: what breaks, and what is proposed"
        message = (
            "review round %d on %s has %d blocking finding(s) after the takeover (%s). %s"
            % (round_no, args.unit, len(detail["blocking"]), titles, recovery)
        )
    append_log(
        args.run_id,
        "note",
        "review round %d on %s: LOOP_STOP; route %s" % (round_no, args.unit, route),
        unit=args.unit,
        because="signals: %s" % (", ".join(signals) or "none"),
    )
    raise Operational("LOOP_STOP", message, detail)


# ----------------------------------------------------------------- file claims
#
# A claim says "this unit is changing this file". It is held while the unit is
# open: briefed (it has a packet) and not yet committed with its Plan-Unit
# trailer. Claims are kept in the order they were made, and released claims
# stay on record with the time and reason, so the audit can ask who held a
# file when a commit landed.


def claim_path(raw, repo: Path) -> str:
    """A repo-relative, normalized path, or a refusal."""
    text = str(raw or "").strip().replace("\\", "/")
    if text and os.path.isabs(text):
        text = os.path.relpath(os.path.normpath(text), str(repo)).replace("\\", "/")
    norm = posixpath.normpath(text) if text else ""
    if norm in ("", ".", "..") or norm.startswith("../") or norm.startswith("/"):
        raise Operational(
            "REFUSED",
            "%r is not a path inside the repository %s; name files relative to it" % (raw, repo),
        )
    return norm


def open_claim_units(man) -> set:
    committed = committed_units(man)
    return {
        uid
        for uid, state in (man.get("unit_state") or {}).items()
        if state.get("packet_digest") and uid not in committed
    }


def active_claims(man) -> list:
    return [c for c in man.get("claims") or [] if not c.get("released_at")]


def claim_blockers(unit: str, path: str, open_units, claims) -> list:
    """Claims on an overlapping path, by other open units, made before this
    unit's own first claim on it. A later claim on a shared declared file
    waits behind the earlier one; it never blocks it."""
    out = []
    for claim in claims:
        if not files_overlap(claim["path"], path):
            continue
        if claim["unit"] == unit:
            break
        if claim["unit"] in open_units:
            out.append(claim)
    return out


def add_claim(man, unit: str, path: str, kind: str) -> bool:
    for claim in active_claims(man):
        if claim["unit"] == unit and claim["path"] == path:
            return False
    man.setdefault("claims", []).append({"path": path, "unit": unit, "kind": kind, "at": now_ts()})
    return True


MERGE_FREE_KEY = "MERGE_FREE_PATHS"


def merge_free_globs(man, unit: str) -> list:
    """Paths no claim ever blocks: lists every unit only adds to, and generated files, which are rebuilt at each merge.

    Each unit edits its own worktree, so a claim guards against a merge conflict, not a lost write. For an
    append-only list (a table list, a data map, an enum of error codes) or a file regenerated from its sources,
    that conflict is resolved at the merge, and a claim held by one open unit would stall every other one until it
    commits. MERGE_FREE_PATHS and GENERATED_PATHS in the repo config name them: comma-separated globs, an entry
    ending in "/" covering its whole folder.
    """
    # The unit's worktree and the run's main checkout: a worktree cut before the setting was added still honours it.
    repos = [unit_repo(man, unit)]
    if man.get("repo") and Path(man["repo"]) not in repos:
        repos.append(Path(man["repo"]))
    out = []
    for repo in repos:
        try:
            conf = read_repo_config(repo)
        except Operational:
            continue
        for key in (MERGE_FREE_KEY, "GENERATED_PATHS"):
            out.extend(g.strip() for g in (conf.get(key) or "").split(",") if g.strip() and g.strip() not in out)
    return out


def is_merge_free(path: str, globs) -> bool:
    path = path.replace("\\", "/").lstrip("/")
    for glob in globs:
        if glob.endswith("/") and path.startswith(glob):
            return True
        if fnmatch.fnmatch(path, glob):
            return True
    return False


def claim_conflicts(man, unit: str, paths) -> list:
    open_units = open_claim_units(man)
    claims = active_claims(man)
    free = merge_free_globs(man, unit)
    conflicts = []
    for path in paths:
        if is_merge_free(path, free):
            continue
        for claim in claim_blockers(unit, path, open_units, claims):
            conflicts.append(
                {"file": path, "unit": claim["unit"], "claimed": claim["path"], "claimed_at": claim["at"]}
            )
    return conflicts


def unit_parked(man, unit: str) -> bool:
    return bool(((man.get("unit_state") or {}).get(unit) or {}).get("parked"))


def area_rank(man, unit: str) -> int:
    for rank, area in enumerate(areas_of(man, scoped=False)):
        if area == unit_area(man, unit):
            return rank
    return 0


def yield_reason(man, holder: str, claimant: str):
    """Why holder's claim gives way to claimant's, or None.

    A parked unit (waiting on another unit's commit) never holds a file against a unit that is
    working: it merges onto that unit's commit when it resumes. A unit of a later area gives way
    to one of an earlier area, which commits first under area gating anyway."""
    if unit_parked(man, holder):
        return "%s is parked (%s) and merges onto %s's commit" % (
            holder, man["unit_state"][holder]["parked"].get("reason") or "waiting", claimant)
    if area_rank(man, holder) > area_rank(man, claimant):
        return "%s's area %s comes after %s's area %s; %s merges onto %s's commit" % (
            holder, unit_area(man, holder), claimant, unit_area(man, claimant), holder, claimant)
    return None


def take_yielding_claims(man, run_id: str, unit: str, paths) -> list:
    """Release, on the record, the claims of parked or later-area units that block unit on paths."""
    free = merge_free_globs(man, unit)
    taken = []
    for path in paths:
        if is_merge_free(path, free):
            continue
        for claim in claim_blockers(unit, path, open_claim_units(man), active_claims(man)):
            why = yield_reason(man, claim["unit"], unit)
            if not why:
                continue
            claim["released_at"] = now_ts()
            claim["release_reason"] = "taken by %s: %s" % (unit, why)
            taken.append({"file": path, "from": claim["unit"], "claimed": claim["path"], "because": why})
    for t in taken:
        append_log(
            run_id,
            "decision",
            "released the claim of %s on %s for %s" % (t["from"], t["claimed"], unit),
            unit=t["from"],
            because=t["because"],
        )
    return taken


def raise_claim_conflict(run_id: str, unit: str, conflicts, where: str) -> None:
    first = conflicts[0]
    raise Operational(
        "CLAIM_CONFLICT",
        "%s: %s is claimed by %s, which is still open (claimed %s); %s cannot take it. "
        "Let %s commit first, or have that claim released on the record: plan-guard.py "
        "claim --run-id %s --release --unit %s --file %s --reason \"<why>\""
        % (
            where,
            first["file"],
            first["unit"],
            first["claimed_at"],
            unit,
            first["unit"],
            run_id,
            first["unit"],
            first["claimed"],
        ),
        {"unit": unit, "conflicts": conflicts},
    )


def cmd_claim(args):
    """Claim files for an open unit, or release one of its claims with a reason."""
    man = load_manifest(args.run_id)
    require_briefed(man, args.unit, "claiming files for it")
    repo = unit_repo(man, args.unit)
    paths = []
    for raw in args.file:
        path = claim_path(raw, repo)
        if path not in paths:
            paths.append(path)
    state = unit_state(man, args.unit)
    if args.release:
        reason = (args.reason or "").strip()
        if not reason:
            raise Operational("REFUSED", "claim --release needs --reason, which is logged")
        released, missing = [], []
        for path in paths:
            hits = [c for c in active_claims(man) if c["unit"] == args.unit and c["path"] == path]
            for claim in hits:
                claim["released_at"] = now_ts()
                claim["release_reason"] = reason
            (released if hits else missing).append(path)
        if not released:
            raise Operational(
                "NOT_FOUND",
                "%s holds no claim on %s; list its claims with: plan-guard.py claims --run-id "
                "%s --unit %s" % (args.unit, ", ".join(missing), args.run_id, args.unit),
                {"unit": args.unit, "missing": missing},
            )
        touch_activity(state)
        save_manifest(man)
        append_log(
            args.run_id,
            "decision",
            "released the claim of %s on %s" % (args.unit, ", ".join(released)),
            unit=args.unit,
            because=reason,
        )
        return "CLAIM_RELEASED", {"unit": args.unit, "released": released, "missing": missing}
    require_design(man, args.unit, state, "claim files to build in")
    resumed = unpark(man, args.run_id, args.unit)
    taken = take_yielding_claims(man, args.run_id, args.unit, paths)
    conflicts = claim_conflicts(man, args.unit, paths)
    if conflicts:
        if taken or resumed:
            save_manifest(man)
        raise_claim_conflict(args.run_id, args.unit, conflicts, "claim refused")
    added = [path for path in paths if add_claim(man, args.unit, path, "explicit")]
    touch_activity(state)
    save_manifest(man)
    if added:
        append_log(
            args.run_id,
            "note",
            "%s claimed %s" % (args.unit, ", ".join(added)),
            unit=args.unit,
            because=args.reason,
        )
    return "CLAIMED", {"unit": args.unit, "files": paths, "added": added, "taken": taken}


def unpark(man, run_id: str, unit: str) -> bool:
    state = unit_state(man, unit)
    if not state.get("parked"):
        return False
    state.pop("parked")
    append_log(run_id, "note", "%s resumed" % unit, unit=unit)
    return True


def cmd_park(args):
    """Mark a unit as waiting on another unit's commit: its claims give way to working units."""
    man = load_manifest(args.run_id)
    require_briefed(man, args.unit, "parking it")
    state = unit_state(man, args.unit)
    if args.undo:
        resumed = unpark(man, args.run_id, args.unit)
        save_manifest(man)
        return "RESUMED", {"unit": args.unit, "was_parked": resumed}
    reason = (args.reason or "").strip()
    if not reason:
        raise Operational("REFUSED", "park needs --reason (what it waits on), which is logged")
    state["parked"] = {"at": now_ts(), "reason": reason}
    touch_activity(state)
    save_manifest(man)
    append_log(args.run_id, "note", "%s parked" % args.unit, unit=args.unit, because=reason)
    held = own_claimed(man, args.unit)
    return "PARKED", {"unit": args.unit, "reason": reason, "claims_that_give_way": held}


def cmd_claims(args):
    man = load_manifest(args.run_id)
    open_units = open_claim_units(man)
    rows = [
        dict(claim, open=claim["unit"] in open_units, parked=unit_parked(man, claim["unit"]))
        for claim in active_claims(man)
        if not args.unit or claim["unit"] == args.unit
    ]
    detail = {"run_id": args.run_id, "unit": args.unit, "claims": rows}
    fix = find_fix(man, args.unit)
    if fix:
        detail["covered"] = fix["paths"]
    elif args.unit:
        # What a commit of this unit may take: the same set the commit-msg hook checks.
        state = (man.get("unit_state") or {}).get(args.unit) or {}
        detail["declared"] = unit_declared(man, args.unit)
        detail["covered"] = sorted(
            set(detail["declared"] + own_claimed(man, args.unit) + list(state.get("auto_allowed") or {}))
        )
    return "CLAIMS", detail


def staged_paths(repo: Path) -> list:
    out = git(repo, "diff", "--cached", "--name-only", "--no-renames", "-z", "HEAD", check=False)
    return sorted(p for p in out.split("\0") if p)


def own_claimed(man, unit: str) -> list:
    return [c["path"] for c in active_claims(man) if c["unit"] == unit]


def staged_claim_refusal(man, unit: str, repo: Path, run_id: str, others_only: bool = False) -> bool:
    """The commit takes exactly the unit's files: nothing claimed by another
    open unit, and (unless others_only) nothing neither declared nor claimed."""
    staged = staged_paths(repo)
    if not staged:
        return False
    open_units = open_claim_units(man)
    claims = active_claims(man)
    free = merge_free_globs(man, unit)
    for path in staged:
        if is_merge_free(path, free):
            continue
        blockers = [c for c in claim_blockers(unit, path, open_units, claims) if not yield_reason(man, c["unit"], unit)]
        if blockers:
            sys.stderr.write(
                "plan-guard: %s is staged for %s but claimed by %s, which is still open "
                "(claimed %s). Unstage it, let %s commit first, or have that claim released "
                "on the record: plan-guard.py claim --run-id %s --release --unit %s --file %s "
                "--reason \"<why>\"\n"
                % (path, unit, blockers[0]["unit"], blockers[0]["at"], blockers[0]["unit"],
                   run_id, blockers[0]["unit"], blockers[0]["path"])
            )
            return True
    if others_only:
        return False
    state = (man.get("unit_state") or {}).get(unit) or {}
    covered = unit_declared(man, unit) + own_claimed(man, unit) + sorted(state.get("auto_allowed") or {})
    outside = [p for p in staged if not _covered_by_declared(p, covered)]
    if outside:
        sys.stderr.write(
            "plan-guard: %s is staged but neither declared for %s nor claimed by it; a "
            "commit takes exactly its unit's files. Unstage it, or claim it on the record: "
            "plan-guard.py claim --run-id %s --unit %s --file %s\n"
            % (", ".join(outside[:5]), unit, run_id, unit, outside[0])
        )
        return True
    return False


def commit_epoch(repo: Path, sha: str) -> float:
    out = git(repo, "show", "-s", "--format=%ct", sha, check=False).strip()
    return float(out) if out.isdigit() else 0.0


def claimed_by_other(man, repo: Path, per_unit) -> dict:
    """Committed files that another open unit held a claim on when the commit landed."""
    claims = man.get("claims") or []
    if not claims:
        return {}
    times = {u: [commit_epoch(repo, rec["sha"]) for rec in recs] for u, recs in per_unit.items()}
    first = {u: min(ts) for u, ts in times.items() if ts}
    found = {}
    for unit, recs in per_unit.items():
        for rec, when in zip(recs, times[unit]):
            live = [
                c
                for c in claims
                if ts_epoch(c["at"]) <= when
                and (not c.get("released_at") or ts_epoch(c["released_at"]) > when)
            ]
            holders = {c["unit"] for c in live if first.get(c["unit"], float("inf")) > when}
            free = merge_free_globs(man, unit)
            for path in commit_files(repo, rec["sha"]):
                if is_merge_free(path, free):
                    continue
                for claim in claim_blockers(unit, path, holders, live):
                    found.setdefault(unit, []).append(
                        {
                            "file": path,
                            "claimed_by": claim["unit"],
                            "claimed_at": claim["at"],
                            "sha": rec["sha"][:12],
                        }
                    )
                    break
    return found


# ----------------------------------------------------------------- work order


def unit_fan_out(man) -> dict:
    """How many units depend on each unit, directly and transitively."""
    units = man.get("units", {})
    dependents = {uid: set() for uid in units}
    for uid, info in units.items():
        for dep in info.get("dependencies") or []:
            if dep in dependents and dep != uid:
                dependents[dep].add(uid)
    fan = {}
    for uid in units:
        seen, stack = set(), list(dependents[uid])
        while stack:
            other = stack.pop()
            if other in seen or other == uid:
                continue
            seen.add(other)
            stack.extend(dependents.get(other, ()))
        fan[uid] = len(seen)
    return fan


def unit_work_state(state, committed: bool) -> str:
    if committed:
        return "committed"
    if state.get("commit_token") or unit_stage(state) == "certified":
        return "certified"
    if loop_state(state) != LOOP_OPEN:
        return "looping:%s" % loop_state(state)
    if unit_stage(state) != "pending":
        return "in-flight"
    return "pending"


def last_event_epoch(state):
    times = [ts_epoch(state.get(key)) for key in ("activity_ts", "last_event_ts") if state.get(key)]
    times = [t for t in times if t > 0]
    return max(times) if times else None


def needs_driver(word) -> bool:
    return word in DRIVER_WORDS or "REFUSED" in str(word or "")


def record_outcome(args, word: str) -> None:
    """Record the word a `findings`, `quality`, `verdict` or `result` call ended
    with (a refusal's too) on its unit, and equip-check's on the run, with the
    time, so `status --order` can name work that stopped and waits on the
    driver. A run or unit that does not exist has nothing to record it on; a
    manifest that cannot be read is said on stderr, never in place of the
    command's own word."""
    if args.command not in OUTCOME_COMMANDS and args.command != "equip-check":
        return
    run_id = getattr(args, "run_id", None)
    if not run_id or not manifest_path(run_id).exists():
        return
    try:
        man = load_manifest(run_id, touch=False)
        entry = {"command": args.command, "word": word, "ts": now_ts()}
        if args.command == "equip-check":
            man["equip_outcome"] = entry
        elif getattr(args, "unit", None) in man.get("units", {}):
            unit_state(man, args.unit)["last_outcome"] = entry
        else:
            return
        save_manifest(man)
    except (Operational, TrustFailure, OSError) as exc:
        sys.stderr.write("plan-guard: the outcome %s of %s was not recorded: %s\n" % (word, args.command, exc))


def waiting_alert(outcome, last_event, now: float, minutes: int, unit):
    """A waiting_on_driver alert for `outcome`, or None: the word needs the
    driver, nothing happened to the unit after it, and it is older than
    DRIVER_ALERT_MINUTES."""
    if not outcome or not needs_driver(outcome.get("word")):
        return None
    at = ts_epoch(outcome.get("ts"))
    if not at or (last_event is not None and last_event > at) or now - at <= minutes * 60:
        return None
    waited = int((now - at) // 60)
    return {
        "kind": "waiting_on_driver",
        "unit": unit,
        "command": outcome.get("command"),
        "word": outcome.get("word"),
        "since": epoch_iso(at),
        "waiting_minutes": waited,
        "text": "%s has waited %d minutes on the driver: `%s` ended with %s and nothing happened since"
        % (unit or "the run", waited, outcome.get("command"), outcome.get("word")),
    }


def status_order(man) -> dict:
    repo = Path(man["repo"])
    states = man.get("unit_state") or {}
    committed = committed_units(man)
    done = shipped_dependencies(man)
    fan = unit_fan_out(man)
    units = man.get("units", {})
    pending = [u for u in scoped_units(man) if u not in committed]
    pending.sort(key=lambda u: (-fan.get(u, 0), units.get(u, {}).get("order", 0)))
    minutes, minutes_source = idle_alert_minutes(repo)
    now = clock_epoch()
    rows, alerts = [], []
    for uid in pending:
        state = states.get(uid) or {}
        allowed = set((state.get("dependency_override") or {}).get("allowed") or [])
        waits = [
            dep
            for dep in units.get(uid, {}).get("dependencies") or []
            if dep != uid and dep not in done and not has_clean_verdict(man, dep) and dep not in allowed
        ]
        last = last_event_epoch(state)
        counts = spawn_counts(state)
        rows.append(
            {
                "unit": uid,
                "title": units.get(uid, {}).get("title"),
                "fan_out": fan.get(uid, 0),
                "state": unit_work_state(state, False),
                "waits_on": waits,
                "since": epoch_iso(last) if last else None,
                "worktree": state.get("worktree"),
                "reviews": counts["review"],
                "verifies": counts["verify"],
                "repairs": counts["repair"],
                "takeovers": counts["takeover"],
                "rounds": counted_rounds(state),
            }
        )
        if len(rows) <= 3 and not waits:
            # A unit nothing has happened to yet has been idle since the run began.
            reference = last if last else ts_epoch(man.get("created_ts"))
            if reference and now - reference > minutes * 60:
                alerts.append(
                    {
                        "unit": uid,
                        "since": epoch_iso(reference),
                        "idle_minutes": int((now - reference) // 60),
                    }
                )
    for alert in alerts:
        alert["kind"] = "idle"
    # Work that stopped on an outcome only the driver can act on, on any open
    # unit (not only the top three: a stopped unit far down the order waits too).
    waiting_minutes, waiting_source = driver_alert_minutes(repo)
    for row in rows:
        state = states.get(row["unit"]) or {}
        row["last_outcome"] = state.get("last_outcome")
        alert = waiting_alert(state.get("last_outcome"), last_event_epoch(state), now, waiting_minutes, row["unit"])
        if alert:
            alerts.append(alert)
    alert = waiting_alert(man.get("equip_outcome"), None, now, waiting_minutes, None)
    if alert:
        alerts.append(alert)
    leg_minutes, leg_source = long_leg_minutes(repo)
    job_alerts, notes = heavy_job_alerts(repo, leg_minutes)
    alerts.extend(job_alerts)
    return {
        "run_id": man["run_id"],
        "now": epoch_iso(now),
        "idle_alert_minutes": minutes,
        "idle_alert_source": minutes_source,
        "driver_alert_minutes": waiting_minutes,
        "driver_alert_source": waiting_source,
        "long_leg_minutes": leg_minutes,
        "long_leg_source": leg_source,
        "order": rows,
        "areas": [
            {
                "area": name,
                "units": len(members),
                "committed": len([u for u in members if u in committed]),
                "checkpoint": checkpoint_view(recorded_checkpoint(man, name)),
            }
            for name, members in areas_of(man).items()
        ],
        "alerts": alerts,
        "notes": notes,
        "equip": equip_view(man),
        "driver_fixes": fix_summaries(man),
    }


def cpu_command() -> list:
    """The `cpu` helper shipped beside this script, or the test-only stand-in."""
    override = os.environ.get(CPU_CMD_ENV)
    if override:
        return [override]
    return [str(Path(__file__).resolve().parent.parent / "tools" / "bin" / "cpu")]


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def cpu_status_doc(repo: Path):
    """(doc, note): the object `cpu status --json` prints, or None and why it
    could not be read. Run in the repository, so the helper reads the same
    `.plan-guard.conf` (CPU_POOL_DIR and the rest) as every other caller."""
    cmd = cpu_command() + ["status", "--json"]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(repo),
            capture_output=True,
            text=True,
            timeout=CPU_STATUS_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, "%s could not run (%s)" % (cmd[0], exc)
    if proc.returncode != 0:
        why = (proc.stderr.strip().splitlines() or ["no message"])[0]
        return None, "%s exited %d (%s)" % (" ".join(cmd), proc.returncode, why)
    try:
        doc = json.loads(proc.stdout)
    except ValueError:
        return None, "%s printed no JSON object" % " ".join(cmd)
    if not isinstance(doc, dict):
        return None, "%s printed no JSON object" % " ".join(cmd)
    return doc, None


def read_cpu_jobs(repo: Path):
    """(jobs, note): the token holders `cpu status --json` reports, or None and
    why they could not be read."""
    doc, note = cpu_status_doc(repo)
    if doc is None:
        return None, note
    cmd = cpu_command() + ["status", "--json"]
    if not isinstance(doc.get("jobs"), list):
        return None, "%s printed no \"jobs\" list" % " ".join(cmd)
    jobs = []
    for job in doc["jobs"]:
        if (
            isinstance(job, dict)
            and isinstance(job.get("label"), str)
            and isinstance(job.get("width"), int)
            and not isinstance(job.get("width"), bool)
            and job["width"] >= 1
            and _is_number(job.get("minutes"))
            and (job.get("cores_used") is None or _is_number(job.get("cores_used")))
        ):
            jobs.append(job)
        else:
            return None, "%s printed a job without label, width, minutes or cores_used: %s" % (
                " ".join(cmd),
                canonical(job)[:200],
            )
    return jobs, None


def heavy_job_alerts(repo: Path, leg_minutes: int):
    """(alerts, notes) for CPU jobs running longer than LONG_LEG_MINUTES or
    using more than OVER_WIDTH_FACTOR times the cores their tokens allow.

    A pool that cannot be read is never an error here: `status --order` is how
    the driver sees the run, and losing that view to a missing helper would
    cost more than one missing alert. It says so in one note instead."""
    jobs, note = read_cpu_jobs(repo)
    if jobs is None:
        return [], ["no long-leg alerts: %s" % note]
    alerts = []
    for job in jobs:
        cores = job.get("cores_used")
        facts = "width %d, cores used %s" % (
            job["width"],
            "%.2f" % cores if cores is not None else "unknown",
        )
        base = {
            "label": job["label"],
            "pid": job.get("pid"),
            "minutes": round(job["minutes"], 1),
            "width": job["width"],
            "cores_used": cores,
        }
        if job["minutes"] > leg_minutes:
            alerts.append(
                dict(
                    base,
                    kind="long_leg",
                    text="CPU job '%s' has run %.1f minutes, longer than %s=%d; %s"
                    % (job["label"], job["minutes"], LONG_LEG_KEY, leg_minutes, facts),
                )
            )
        if cores is not None and cores > OVER_WIDTH_FACTOR * job["width"]:
            alerts.append(
                dict(
                    base,
                    kind="over_width",
                    text="CPU job '%s' uses %.2f cores on %d token(s), more than %.1f times "
                    "its width, after %.1f minutes; its real width is about %d"
                    % (
                        job["label"],
                        cores,
                        job["width"],
                        OVER_WIDTH_FACTOR,
                        job["minutes"],
                        int(math.ceil(cores)),
                    ),
                )
            )
    return alerts, []


def _resolve_commit(man, state, sha):
    if not sha:
        return None
    wt = state.get("worktree")
    repo = Path(wt) if wt and Path(wt).is_dir() else Path(man["repo"])
    out = git(repo, "rev-parse", "--verify", "--quiet", sha + "^{commit}", check=False).strip()
    return out or None


def require_candidate_sha(man, state, unit: str, sha, what: str) -> str:
    """The one rule for every review input of an assigned unit: it names the
    unit's recorded current candidate, resolved to a full commit id."""
    candidate = state.get("candidate_sha")
    resolved = _resolve_commit(man, state, sha)
    if not candidate or resolved is None or resolved != (_resolve_commit(man, state, candidate) or candidate):
        raise Operational(
            "REFUSED",
            "%s is assigned: %s must name the unit's current candidate SHA (%s), not %s; "
            "review the current candidate, then re-run with --sha %s"
            % (unit, what, candidate or "none recorded yet", sha or "no --sha",
               candidate or "<candidate sha>"),
            {"unit": unit, "candidate_sha": candidate, "sha": sha},
        )
    return resolved


def check_reviewed_candidate(man, state, unit: str, sha) -> None:
    """An assigned unit is certified only at a SHA that is the unit worktree's
    HEAD, with a clean tree, while the unit is under review (KTD20)."""
    stage = unit_stage(state)
    if stage != "reviewing":
        raise Operational(
            "REFUSED",
            "%s is in stage %s; a verdict is recorded only while it is reviewing" % (unit, stage),
            {"unit": unit, "stage": stage},
        )
    if not unit_declared(man, unit):
        raise Operational(
            "REFUSED",
            "%s declares no files, so there is nothing a verdict could certify; declare its "
            "files in the plan and relock" % unit,
            {"unit": unit},
        )
    sha = require_candidate_sha(man, state, unit, sha, "the verdict")
    worktree = Path(state.get("worktree") or "")
    if not state.get("worktree") or not worktree.is_dir():
        raise Operational(
            "REFUSED",
            "%s has no worktree on disk at %s; the builder must create it first"
            % (unit, state.get("worktree")),
        )
    head = git(worktree, "rev-parse", "HEAD").strip()
    full = git(worktree, "rev-parse", "--verify", "--quiet", sha + "^{commit}", check=False).strip()
    if not full or full != head:
        raise Operational(
            "REFUSED",
            "the worktree for %s is at %s, not the reviewed %s; certify exactly the commit "
            "that was reviewed" % (unit, head[:12], sha),
            {"unit": unit, "worktree_head": head, "sha": sha},
        )
    dirt = worktree_dirt(worktree)
    if dirt:
        raise Operational(
            "REFUSED",
            "the worktree for %s is dirty (%s); commit or remove the change, or git-ignore "
            "it, then re-review" % (unit, "; ".join(dirt[:5])),
            {"unit": unit, "dirty": dirt},
        )


def snapshot_blobs_at(man, state, unit: str, sha: str) -> None:
    """The content baseline for an assigned unit, read from git at the reviewed
    SHA rather than from a working tree (KTD20)."""
    declared = sorted(set(unit_declared(man, unit)))
    assert_declared_paths_safe(unit, declared)
    repo = Path(state["worktree"])
    full = git(repo, "rev-parse", sha).strip()
    state["certified_sha"] = full
    if not declared:
        state["content_baseline"] = None
        state["certified_blobs"] = {}
        return
    baseline = {rel: _entry_at_commit(repo, full, rel) for rel in declared}
    state["content_baseline"] = baseline if any(baseline.values()) else None
    state["certified_blobs"] = blob_set_at(repo, full, declared)


def submitted_verdict(man, unit: str, file_arg):
    """The verdict a reviewer submitted: the latest one, or the one `--file` holds.

    The driver never writes a verdict. A file passed with --file must be, byte for
    byte, one a reviewer submitted for this unit.
    """
    run_id = man["run_id"]
    spawns = (man.get("unit_state", {}).get(unit) or {}).get("spawns") or []
    done = [i for i, s in enumerate(spawns) if s.get("role") in ROUND_ROLES and s.get("used_verdict")]
    recovery = (
        "the reviewer submits its verdict: plan-guard.py submit --run-id %s --unit %s --key <its key> "
        "--kind verdict --file <json>" % (run_id, unit)
    )
    if not done:
        raise Operational(
            "REFUSED", "no verdict was submitted for %s; %s" % (unit, recovery),
            {"code": "no_submitted_verdict", "unit": unit},
        )
    if not file_arg:
        index = done[-1]
        return read_submission(run_id, unit, index, spawns[index], "verdict")
    path = Path(file_arg)
    if not path.is_file():
        raise Operational("NOT_FOUND", "file does not exist: %s" % path)
    data = path.read_bytes()
    digest = sha256_bytes(data)
    if digest not in {spawns[i].get("verdict_sha") for i in done}:
        raise Operational(
            "REFUSED",
            "%s is not a verdict a reviewer of %s submitted; %s" % (file_arg, unit, recovery),
            {"code": "verdict_not_submitted", "unit": unit},
        )
    try:
        return json.loads(data.decode("utf-8"))
    except ValueError as exc:
        raise Operational("REFUSED", "not readable JSON: %s (%s)" % (path, exc))


def unit_content_fingerprint(man, unit: str) -> str:
    """One digest of the content of every file the unit declares or claims.

    Read from the unit's worktree when it has an assignment, else from the repo. A
    declared directory covers the files git lists under it (tracked, or untracked
    and not ignored); a path that is not there reads as absent.
    """
    state = (man.get("unit_state") or {}).get(unit) or {}
    root = unit_repo(man, unit)
    declared = sorted(set(unit_declared(man, unit)))
    assert_declared_paths_safe(unit, declared)
    entries = {}
    for rel in sorted(set(declared) | set(own_claimed(man, unit))):
        listed = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", rel, check=False)
        for path in sorted(p for p in listed.split("\0") if p) or [rel]:
            entries[path] = _entry_worktree(root, path)
    return sha256_text(canonical(entries))


def require_driver_read(man, unit: str) -> None:
    """The driver reads the final diff before a verdict (trivial rigor is exempt)."""
    state = (man.get("unit_state") or {}).get(unit) or {}
    if (state.get("rigor") or {}).get("level") == "trivial":
        return
    now = unit_content_fingerprint(man, unit)
    if any(r.get("fingerprint") == now for r in state.get("driver_reads") or []):
        return
    raise Operational(
        "REFUSED",
        "no read of the final diff of %s is recorded for the files as they are now; read the diff "
        "and record it: plan-guard.py read --run-id %s --unit %s --note \"<what you checked>\""
        % (unit, man["run_id"], unit),
        {"code": "read_missing", "unit": unit},
    )


def cmd_read(args):
    """The driver records that it read the unit's final diff, and what it checked."""
    man = load_manifest(args.run_id)
    require_briefed(man, args.unit, "recording a read of its diff")
    note = (args.note or "").strip()
    if len(note) < READ_NOTE_MIN_CHARS:
        raise Operational(
            "REFUSED",
            "the note has %d characters; at least %d are needed. Say what you checked in the "
            "diff: the data each statement reads, the states it handles, what you would refuse"
            % (len(note), READ_NOTE_MIN_CHARS),
            {"unit": args.unit, "length": len(note), "minimum": READ_NOTE_MIN_CHARS},
        )
    state = unit_state(man, args.unit)
    fingerprint = unit_content_fingerprint(man, args.unit)
    state.setdefault("driver_reads", []).append({"at": now_ts(), "note": note, "fingerprint": fingerprint})
    touch_activity(state)
    save_manifest(man)
    append_log(
        args.run_id, "note", "driver read the diff of %s: %s" % (args.unit, note),
        unit=args.unit, because="content fingerprint %s" % fingerprint[:12],
    )
    return "READ", {"unit": args.unit, "fingerprint": fingerprint, "reads": len(state["driver_reads"])}


def cmd_verdict(args):
    man = load_manifest(args.run_id)
    require_earlier_checkpoints(man, args.unit)

    # Checked before the file is even read, and for any verdict rather than
    # only a drifting one. "verdict returns an escalation word instead of
    # looping" has to include the conforming verdict: the reviewer that
    # drifted twice self-certifying on the third pass, with no packet it was
    # allowed to fetch, is the exact outcome the cap exists to interrupt.
    count = drift_count(man, args.unit)
    cap, cap_source = attempt_cap(Path(man["repo"]))
    if count >= cap:
        escalate(args.run_id, args.unit, count, cap, cap_source)

    # A review loop that stopped is not certified around: the design review,
    # the takeover and its verify review come first, and a stopped unit
    # leaves only by override.
    loop_view = (man.get("unit_state") or {}).get(args.unit) or {}
    if loop_state(loop_view) in LOOP_HALTED:
        raise Operational(
            "LOOP_STOPPED",
            "%s is %s, so no verdict is accepted; %s"
            % (args.unit, loop_state(loop_view), loop_recovery(args.run_id, args.unit, loop_view)),
            {"unit": args.unit, "loop_state": loop_state(loop_view)},
        )

    doc = submitted_verdict(man, args.unit, args.file)
    errors = validate_verdict(doc, args.unit, man["plan_digest"])
    if errors:
        raise Operational(
            "REFUSED",
            "conformance verdict rejected; the reviewer fixes its return and submits it again: "
            "plan-guard.py submit --run-id %s --unit %s --key <its key> --kind verdict --file <json>"
            % (args.run_id, args.unit),
            {"errors": errors},
        )
    require_driver_read(man, args.unit)

    # A conforming verdict is the last gate before a commit token, so it is
    # where the severity gate is enforced rather than merely advised. Checked
    # before any state is touched, and not for a drift verdict, which refuses
    # the commit on its own account.
    nonblocking_titles = []
    if doc["verdict"] == "conforms":
        prior_rounds = (man.get("unit_state", {}).get(args.unit) or {}).get("review_rounds") or []
        if not prior_rounds:
            raise Operational(
                "REFUSED",
                "no review round recorded for %s; record the reviewer's findings first: "
                "plan-guard.py findings --run-id %s --unit %s --file <json>"
                % (args.unit, args.run_id, args.unit),
                {"unit": args.unit},
            )
        last_round = prior_rounds[-1]
        open_blocking = round_blocking(last_round)
        if open_blocking:
            raise Operational(
                "REFUSED",
                "review round %s on %s still has %d blocking finding(s): %s. Fix them and "
                "record a new review round before the verdict: plan-guard.py findings "
                "--run-id %s --unit %s --file <json>"
                % (
                    last_round.get("round", len(prior_rounds)),
                    args.unit,
                    len(open_blocking),
                    "; ".join(open_blocking),
                    args.run_id,
                    args.unit,
                ),
                {"unit": args.unit, "blocking": open_blocking},
            )
        nonblocking_titles = [
            n.get("title") for n in (last_round.get("nonblocking") or []) if isinstance(n, dict)
        ]

    state = unit_state(man, args.unit)
    assigned = bool(state.get("assignment_id"))
    if assigned:
        check_reviewed_candidate(man, state, args.unit, args.sha)
    state["verdict"] = doc
    if assigned:
        snapshot_blobs_at(man, state, args.unit, args.sha)
    else:
        snapshot_content_baseline(man, state, args.unit)

    if doc["verdict"] == "drift":
        # The counter is incremented here, by the thing that observes the
        # drift, so that the loop cannot be restarted by asking for a lower
        # attempt number. It persists whether this round escalates or not.
        count += 1
        state["drift_count"] = count
        drift_fps = sorted(
            {fingerprint_text("extra: " + str(x)) for x in doc["extra_work"]}
            | {fingerprint_text("missing: " + str(x)) for x in doc["missing_work"]}
        )
        prior_fps = state.get("last_drift_fingerprints") or []
        repeating = bool(drift_fps) and bool(set(prior_fps) & set(drift_fps))
        state["last_drift_fingerprints"] = drift_fps
        if assigned:
            transition(man, args.unit, "fixing", "drift verdict")
        touch_activity(state)
        save_manifest(man)
        append_log(
            args.run_id,
            "drift",
            "conformance verdict: drift on %s (drift %d of %d)" % (args.unit, count, cap),
            unit=args.unit,
            because="extra=%d missing=%d" % (len(doc["extra_work"]), len(doc["missing_work"])),
        )
        if count >= cap:
            escalate(
                args.run_id,
                args.unit,
                count,
                cap,
                cap_source,
                {"extra_work": doc["extra_work"], "missing_work": doc["missing_work"]},
            )
        raise Operational(
            "VERDICT_DRIFT",
            "%s does not conform to its plan section; treat it like a Critical finding - "
            "root-fix and re-review, do not commit. Drift %d of %d before this unit "
            "escalates%s"
            % (
                args.unit,
                count,
                cap,
                "; it repeats the previous drift, so a new builder did not fix it - "
                "resolve the exceptional role or take the unit over"
                if repeating
                else "",
            ),
            {
                "unit": args.unit,
                "extra_work": doc["extra_work"],
                "missing_work": doc["missing_work"],
                "drift_count": count,
                "attempt_cap": cap,
                "repeating": repeating,
            },
        )

    quality_gate(man, state, args.unit, state.get("certified_sha") if assigned else None)
    payload = sha256_text(canonical(doc))
    if assigned:
        payload = sha256_text(canonical({"verdict": payload, "blobs": state["certified_blobs"]}))
    token = mint_token(
        args.run_id,
        args.unit,
        man["plan_digest"],
        state.get("packet_digest"),
        payload,
    )
    state["commit_token"] = token
    state["token_source"] = "verdict"
    state["verdict_source"] = "submitted"
    certify_stage(man, args.unit, "clean conformance verdict")
    touch_activity(state)
    save_manifest(man)
    write_secure(
        run_dir(args.run_id) / "verdicts" / ("%s.json" % args.unit),
        (canonical(doc) + "\n").encode("utf-8"),
    )
    body = {"unit": args.unit, "commit_token": token}
    if nonblocking_titles:
        append_log(
            args.run_id,
            "note",
            "accepted or batch-fixed %d non-blocking finding(s) at verdict: %s"
            % (len(nonblocking_titles), "; ".join(nonblocking_titles)),
            unit=args.unit,
            because="severity gate",
        )
        body["nonblocking_at_verdict"] = nonblocking_titles
    return "VERDICT_CLEAN", body


def abandon_flight(man, unit: str):
    """Drop an in-flight unit back to pending."""
    if unit not in (man.get("unit_state") or {}):
        raise Operational(
            "NOT_FOUND",
            "%s has no packet in this run; nothing is in flight." % unit,
            {"unit": unit},
        )
    state = unit_state(man, unit)
    if state.get("commit_token"):
        raise Operational(
            "REFUSED",
            "%s already has a commit token; release-flight will not unset it." % unit,
            {"unit": unit},
        )
    if unit_stage(state) in IN_FLIGHT_STAGES:
        transition(man, unit, "pending", "in-flight unit abandoned", reset=True)
    save_manifest(man)
    return "RELEASED", {"unit": unit, "in_flight": False}


def cmd_retire_spawn(args):
    """Retire a review or verify spawn that never submitted (its agent failed, or its provider refused the task), with
    a logged reason, so its round can be recorded from the reviewers that did run. The audit's log shows it."""
    reason = (args.reason or "").strip()
    if not reason:
        raise Operational("REFUSED", "retire-spawn needs --reason: why the reviewer never submitted, and what replaced it")
    man = load_manifest(args.run_id)
    state = unit_state(man, args.unit)
    spawns = state.get("design_spawns" if args.design else "spawns") or []
    label = "design" if args.design else "review or verify"
    if not 0 <= args.spawn < len(spawns) or (not args.design and spawns[args.spawn].get("role") not in ROUND_ROLES):
        raise Operational("NOT_FOUND", "%s has no %s spawn %d" % (args.unit, label, args.spawn),
                          {"unit": args.unit, "spawn": args.spawn})
    entry = spawns[args.spawn]
    if entry.get("used_findings") or entry.get("used_verdict"):
        raise Operational("REFUSED", "%s spawn %d has submitted; a reviewer that ran is never retired"
                          % (args.unit, args.spawn), {"unit": args.unit, "spawn": args.spawn})
    if entry.get("retired"):
        return "RETIRED", {"unit": args.unit, "spawn": args.spawn, "already": True}
    entry["retired"] = {"reason": reason, "at": now_ts()}
    save_manifest(man)
    append_log(args.run_id, "decision", "%s %s spawn %d retired without a submission" % (args.unit, label, args.spawn),
               unit=args.unit, because=reason)
    return "RETIRED", {"unit": args.unit, "spawn": args.spawn}


def cmd_release_flight(args):
    return abandon_flight(load_manifest(args.run_id), args.unit)


def candidate_spec(repo):
    """Read the command and hash the same snapshot, including setup and project settings."""
    path = repo / CONFIG_REL
    try:
        raw = path.read_bytes()
        conf = parse_repo_config(path, raw.decode("utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise Operational("REFUSED", "cannot read %s (%s)" % (path, exc))
    command = conf.get("CANDIDATE_CHECK_COMMAND", "").strip()
    if not command:
        return None
    return {"command": command, "setup": conf.get("CANDIDATE_SETUP", ""),
            "config_sha256": sha256_bytes(raw)}


def candidate_key(repo, spec):
    return {"tree": git(repo, "write-tree").strip(), "parent": git(repo, "rev-parse", "HEAD").strip(),
            "command_sha256": sha256_text(spec["command"]), "config_sha256": spec["config_sha256"]}


def clean_git_env(repo):
    env = os.environ.copy()
    for name in git(repo, "rev-parse", "--local-env-vars").splitlines():
        env.pop(name, None)
    return env


@contextlib.contextmanager
def detached_tree(repo, commit, env, prefix):
    def interrupted(signum, frame):
        raise Operational("REFUSED", "%s interrupted (signal %d)" % (prefix, signum))

    with tempfile.TemporaryDirectory(prefix="ship-" + prefix + "-", dir=env.get("TMPDIR")) as tmp:
        wt = Path(tmp).resolve() / "tree"
        previous = {s: signal.signal(s, interrupted) for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
        try:
            subprocess.run(["git", "worktree", "add", "-q", "--detach", str(wt), commit],
                           cwd=repo, env=env, check=True)
            yield wt
        finally:
            for s, handler in previous.items():
                signal.signal(s, handler)
            if (wt / ".git").exists():
                subprocess.run(["git", "worktree", "remove", "--force", str(wt)],
                               cwd=repo, env=env, check=True)


def check_step(command, cwd, env, output=sys.stderr):
    proc = subprocess.Popen(["sh", "-c", command], cwd=cwd, env=env, stdout=output,
                            stderr=subprocess.STDOUT, start_new_session=True)
    try:
        return proc.wait()
    except Operational:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        raise


def run_candidate(repo, commit, key, spec):
    env = clean_git_env(repo)
    env.update(CANDIDATE_BASE=key["parent"], CANDIDATE_TREE=key["tree"],
               CANDIDATE_COMMIT=commit, CANDIDATE_SOURCE=str(repo))
    with detached_tree(repo, commit, env, "candidate") as wt:
        test_budget(wt, "validate", commit, key["parent"])
        for step in ("setup", "command"):
            if spec[step]:
                rc = check_step(spec[step], wt, env)
                if rc:
                    raise Operational("REFUSED", "candidate %s failed (exit %d)" % (step, rc))


def test_budget(repo, action, rev="HEAD", *args, reason=None):
    """Project adapter shares one locked ledger with direct shell and CI runs."""
    conf = read_repo_config(repo)
    command = conf.get("REACCEPT_BUDGET_COMMAND")
    if not command and "REACCEPT_BUDGET_SECONDS" not in conf:
        return None
    if not command or not re.fullmatch(r"[1-9]\d*", conf.get("REACCEPT_BUDGET_SECONDS", "")):
        raise Operational("REFUSED", "configure REACCEPT_BUDGET_COMMAND and REACCEPT_BUDGET_SECONDS")
    env = clean_git_env(repo)
    if reason is not None:
        env["REACCEPT_OWNER_REASON"] = reason
    proc = subprocess.run([*shlex.split(command), action, rev, *args], cwd=repo, env=env,
                          text=True, stdout=subprocess.PIPE)
    if proc.returncode:
        raise Operational("REFUSED", "test budget %s refused" % action)
    if action in ("plan", "area-plan", "validate"):
        return True
    try:
        return json.loads(proc.stdout)
    except ValueError:
        raise Operational("REFUSED", "invalid test budget %s output" % action)


def reaccept_config(repo):
    conf = read_repo_config(repo)
    # A local edit must not erase the debt of the commit being checked.
    if not (conf.get("REACCEPT_LIST_COMMAND") or conf.get("REACCEPT_COMMAND")):
        committed = git(repo, "show", "HEAD:" + CONFIG_REL, check=False)
        if "REACCEPT_" in committed:
            conf = parse_repo_config(repo / CONFIG_REL, committed)
    listing = conf.get("REACCEPT_LIST_COMMAND", "").strip()
    command = conf.get("REACCEPT_COMMAND", "").strip()
    if bool(listing) != bool(command):
        raise Operational("REFUSED", "set both REACCEPT_LIST_COMMAND and REACCEPT_COMMAND")
    return listing, command, conf.get("REACCEPT_AREA_ENTRIES", "").split()


def full_at_run(repo):
    mode = read_repo_config(repo).get("REACCEPT_FULL_AT", "area")
    if mode not in ("area", "run"):
        raise Operational("REFUSED", "REACCEPT_FULL_AT must be run or area")
    return mode == "run"


def schedule_reaccept(owed, budget, area_entries, failures):
    """Prioritize failed checks, then changed direct inputs per second."""
    times = budget["expected_seconds"]
    counts = budget["direct_counts"]
    left = budget["remaining_seconds"]
    cap = budget["limit_seconds"]
    run, deferred, oversized = [], {}, []
    def priority(e):
        return (e not in failures, -counts[e] / times[e], times[e], e)
    for e in sorted(owed, key=priority):
        if e in area_entries and e not in failures:
            why = "reserved for full sweep"
        elif not counts[e] and e not in failures:
            why = "indirect input or missing baseline"
        elif times[e] > cap:
            oversized.append(e)
            continue
        elif times[e] <= left:
            run.append(e)
            left -= times[e]
            continue
        else:
            why = "remaining commit minutes exhausted"
        deferred[e] = {"minutes": round(times[e]/60, 2), "reason": why}
    return run, deferred, oversized


def active_area_passes(man, repo, rev):
    area = man.get("reaccept_area")
    if area and (full_at_run(repo) or area["checkpoint"] == len(man.get("checkpoints", []))):
        if subprocess.run(["git", "merge-base", "--is-ancestor", area["rev"], rev],
                          cwd=repo, env=clean_git_env(repo)).returncode == 0:
            return area
    return None


def reaccept_status(man, repo, listing, revision, area_entries=()):
    rev = git(repo, "rev-parse", "--verify", "--end-of-options", revision + "^{commit}").strip()
    env = clean_git_env(repo)

    def entries(base):
        proc = subprocess.run(["sh", "-c", listing], cwd=repo, text=True, stdout=subprocess.PIPE,
                              env=dict(env, REACCEPT_BASE=base, REACCEPT_REV=rev))
        if proc.returncode:
            raise Operational("REFUSED", "REACCEPT_LIST_COMMAND failed (exit %d)" % proc.returncode)
        return list(dict.fromkeys(e for e in proc.stdout.splitlines() if e.strip()))

    full = entries("")
    if not full:
        raise Operational("REFUSED", "REACCEPT_LIST_COMMAND returned an empty full list")
    unknown = sorted(set(area_entries) - set(full))
    if unknown:
        raise Operational("REFUSED", "REACCEPT_AREA_ENTRIES names unknown entries: " + ", ".join(unknown))
    # Check each distinct base once, newest results first. Never borrow a
    # sibling branch's pass, or look past a failure for an older green run.
    budget = test_budget(repo, "status", rev)
    affected = {rev: set()}
    last = dict.fromkeys(full)
    settled = set()
    owed = set(full)
    recorded = set()
    if budget is not None:
        owed.difference_update(budget["current"])
        # Older manifest-only passes use the project's conservative replay.
        recorded.update(budget["recorded"])
        for entry in budget.get("failed", []):
            if entry in last:
                last[entry] = {"exit": 1}
    for result in reversed(man.get("reaccept", [])):
        entry, base = result["entry"], result["rev"]
        if entry in settled or entry not in last:
            continue
        if entry in recorded and "reason" not in result:
            # Never revive an older waiver after another attempt.
            if last[entry] is None:
                last[entry] = result
            settled.add(entry)
            continue
        if entry not in owed:
            continue
        if base not in affected:
            rc = subprocess.run(["git", "merge-base", "--is-ancestor", base, rev],
                                cwd=repo, env=env).returncode
            if rc not in (0, 1):
                raise Operational("REFUSED", "could not check ancestry of " + base)
            affected[base] = None if rc else set(entries(base))
        if affected[base] is None:
            continue
        if last[entry] is None:
            last[entry] = result
        if result.get("exit", 0):
            settled.add(entry)
        elif entry not in affected[base]:
            owed.remove(entry)
    failures = {e for e in owed if (last[e] or {}).get("exit", 0)}
    status = {"rev": rev, "entries": full, "last": last}
    if budget is not None:
        status["tests"] = budget
    if budget and "direct_counts" in budget:
        # The full sweep settles indirect changes until this checkpoint. A
        # repair reopens a pass only when its own direct fingerprint changed.
        area = active_area_passes(man, repo, rev)
        if area:
            owed -= {e for e in owed - failures if area["passes"].get(e) == budget["direct_keys"][e]}
        # A quick pass must not promote extra work at the next token check.
        saved = man.get("reaccept_schedule", {})
        held = {e: note for e, note in saved.get("deferred", {}).items()
                if saved["rev"] == rev and e in owed and e not in failures}
        run, deferred, oversized = schedule_reaccept(owed - held.keys(), budget, area_entries, failures)
        deferred.update(held)
        costs = budget["expected_seconds"]
        status.update(deferred=deferred, oversized=oversized, scheduled=run,
                      full_at="step end" if full_at_run(repo) else "area end",
                      deferred_minutes=round(sum(costs[e] for e in deferred)/60, 2),
                      scheduled_minutes=round(sum(costs[e] for e in run)/60, 2))
        status["owed_at_commit"] = run + oversized + sorted(failures - set(run) - set(oversized))
    else:
        status["owed_at_commit"] = [e for e in full if e in owed and (e not in area_entries or e in failures)]
    status["owed"] = [e for e in full if e in owed]
    return status


def require_reaccept(man, repo, area=False):
    listing, _, area_entries = reaccept_config(repo)
    if not listing:
        return
    status = reaccept_status(man, repo, listing, "HEAD", area_entries)
    owed = status["owed" if area else "owed_at_commit"]
    if owed:
        sweep = " --step-end" if full_at_run(repo) else " --area"
        raise Operational("BLOCKED", "acceptance owed: %s. Run reaccept --run-id %s --rev %s%s"
                          % (", ".join(owed), man["run_id"], status["rev"], sweep if area else ""), status)


def record_reaccept(man, rev, entry, **detail):
    result = dict(detail, rev=rev, entry=entry, at=now_ts())
    man.setdefault("reaccept", []).append(result)
    save_manifest(man)
    if "reason" in result:
        append_log(man["run_id"], "decision", "waived acceptance of %s at %s" % (entry, rev),
                   because=result["reason"])
    return result


def cmd_reaccept(args):
    with run_lock(args.run_id):
        man = load_manifest(args.run_id)
        repo = Path(man.get("head_worktree") or man["repo"])
        # A registered unit may be on a different HEAD from the driver.
        current = _git_discovered(Path.cwd(), "rev-parse", "--show-toplevel").strip()
        if current and Path(current) in run_pointer_repos(man):
            repo = Path(current)
        listing, command, area_entries = reaccept_config(repo)
        if not listing:
            raise Operational("REFUSED", "reaccept is not configured")
        if (args.record or args.waive is not None) and not args.rev:
            raise Operational("REFUSED", "specify --rev for the recorded result")
        status = reaccept_status(man, repo, listing, args.rev or "HEAD", area_entries)
        rev = status["rev"]
        selected = [args.waive] if args.waive is not None else args.entry
        for entry in selected:
            if entry not in status["entries"]:
                raise Operational("REFUSED", "unknown acceptance entry: " + entry)
        if args.status:
            return "REACCEPT_STATUS", status
        if args.waive is not None:
            if not (args.reason or "").strip():
                raise Operational("REFUSED", "--waive needs --reason")
            return "WAIVED", record_reaccept(man, rev, args.waive, reason=args.reason)
        if args.record:
            if "tests" in status:
                raise Operational("REFUSED", "use the budgeted runner so time and input hashes are recorded")
            if len(selected) != 1 or args.exit is None or not args.log:
                raise Operational("REFUSED", "--record needs one --entry, --exit and --log")
            return "RECORDED", record_reaccept(man, rev, selected[0], exit=args.exit, log=args.log)
        if full_at_run(repo):
            # Legacy per-area driver calls must not start a full step sweep.
            args.area = args.step_end
            if args.step_end and set(man["units"]) - set(committed_units(man)):
                raise Operational("REFUSED", "finish all plan units before --step-end")
        elif args.step_end:
            raise Operational("REFUSED", "--step-end needs REACCEPT_FULL_AT=run")
        automatic = "scheduled" in status and not (args.area or args.all or selected)
        if automatic:
            man["reaccept_schedule"] = {"rev": rev, "deferred": status["deferred"]}
            save_manifest(man)
        if args.area and "scheduled" in status and not selected:
            area = active_area_passes(man, repo, rev)
            if not area:
                area = {"rev": rev, "checkpoint": len(man.get("checkpoints", [])), "passes": {}}
                man["reaccept_area"] = area
            for entry in set(status["entries"]) - set(status["owed"]):
                area["passes"][entry] = status["tests"]["direct_keys"][entry]
            save_manifest(man)
    # No run lock during setup or testing. Save each result against the
    # pinned revision, reloading the manifest under lock between entries.
    pending = status["entries" if args.all else "owed" if args.area or selected else "owed_at_commit"]
    if "tests" in status:
        print("tests " + json.dumps({k: status["tests"][k] for k in
                                    ("commit_minutes", "today_minutes", "slowest")}), file=sys.stderr)
    if automatic:
        pending = status["scheduled"]
        print("scheduled %.2f min, deferred %.2f min to %s" %
              (status["scheduled_minutes"], status["deferred_minutes"], status["full_at"]), file=sys.stderr)
        for e, detail in status["deferred"].items():
            print("DEFERRED %s %.2f min (%s)" % (e, detail["minutes"], detail["reason"]), file=sys.stderr)
        blocked = set(status["owed_at_commit"]) & status["deferred"].keys()
        if blocked:
            raise Operational("BLOCKED", "previous failure still owed, retry at the full sweep: " + ", ".join(sorted(blocked)))
        if status["oversized"] and not args.reason:
            details = ", ".join("%s %.2f min" % (e, status["tests"]["expected_seconds"][e]/60)
                                for e in status["oversized"])
            raise Operational("REFUSED", "split the oversized check or retry a failed full check at the sweep: " + details)
        pending = pending + status["oversized"]
    todo = [e for e in pending if not selected or e in selected]
    if "tests" in status:
        if not args.area and any(e in area_entries and not (status["last"][e] or {}).get("exit") for e in todo):
            raise Operational("REFUSED", "reserve full checks for the final sweep")
        if args.reason is not None and not args.reason.strip():
            raise Operational("REFUSED", "owner override needs a nonempty --reason")
        if todo:
            test_budget(repo, "area-plan" if args.area and "scheduled" in status else "plan", rev, *todo, reason=args.reason)
    if not todo:
        return 0
    env = clean_git_env(repo)
    env.pop("REACCEPT_AREA_REV", None)
    if args.area and "scheduled" in status:
        env["REACCEPT_AREA_REV"] = rev
        env["REACCEPT_SWEEP_ENTRIES"] = json.dumps(todo)
    if args.reason is not None:
        env["REACCEPT_OWNER_REASON"] = args.reason
    failed = False
    try:
        logs = Path(tempfile.mkdtemp(prefix="reaccept-", dir=run_dir(args.run_id))).resolve()
        env["REACCEPT_BATCH_DIR"] = str(logs)
        with detached_tree(repo, rev, env, "reaccept") as wt:
            try:
                if check_step(env.get("STANDALONE_SETUP", ""), wt, env):
                    raise Operational("REFUSED", "reaccept setup failed")
                for i, entry in enumerate(todo):
                    if automatic and i and not args.reason:
                        seconds = status["tests"]["expected_seconds"][entry]
                        if seconds > test_budget(repo, "summary", rev)["remaining_seconds"]:
                            print("DEFERRED %s %.2f min (previous check ran longer)" %
                                  (entry, seconds/60), file=sys.stderr)
                            continue
                    path = logs / ("%03d.log" % i)
                    started = time.monotonic()
                    with path.open("w") as log:
                        rc = check_step(command.replace("{entry}", shlex.quote(entry)), wt, env, log)
                    with run_lock(args.run_id):
                        latest = load_manifest(args.run_id)
                        if not rc and "scheduled" in status:
                            area = active_area_passes(latest, repo, rev)
                            if area:
                                area["passes"][entry] = status["tests"]["direct_keys"][entry]
                        record_reaccept(latest, rev, entry, exit=rc, log=str(path),
                                        seconds=round(time.monotonic() - started, 3))
                    print("%s %s %s" % ("FAIL" if rc else "ok", entry, path), flush=True)
                    failed |= rc != 0
            finally:
                if check_step(env.get("STANDALONE_RESTORE", ""), repo, env):
                    sys.stderr.write("reaccept restore failed\n")
                    failed = True
    except (OSError, subprocess.CalledProcessError) as exc:
        raise Operational("REFUSED", "reaccept failed (%s)" % exc)
    if "tests" in status:
        print("tests " + json.dumps(test_budget(repo, "summary", rev)), file=sys.stderr)
    return int(failed)


def candidate_record(man, unit):
    return find_fix(man, unit) or unit_state(man, unit)


def cmd_candidate_check(args):
    repo = repo_toplevel(Path.cwd())
    with run_lock(args.run_id):
        man = load_manifest(args.run_id)
        expected = unit_repo(man, args.unit)
        if find_fix(man, args.unit):
            expected = Path(man.get("head_worktree") or man["repo"])
        if repo != expected.resolve():
            raise Operational("REFUSED", "run ship-commit from %s" % expected)
        spec = candidate_spec(repo)
        if not spec:
            raise Operational("REFUSED", "candidate command missing, retry ship-commit")
        key = candidate_key(repo, spec)
        if git(repo, "show", "-s", "--format=%T %P", args.commit).split() != [key["tree"], key["parent"]]:
            raise Operational("REFUSED", "candidate tree or parent changed, retry ship-commit")
        if candidate_record(man, args.unit).get("candidate_pass") == key:
            return "CANDIDATE_REUSED", key
    try:
        run_candidate(repo, args.commit, key, spec)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise Operational("REFUSED", "candidate worktree check failed (%s)" % exc)
    with run_lock(args.run_id):
        man = load_manifest(args.run_id)
        if candidate_spec(repo) != spec or candidate_key(repo, spec) != key:
            raise Operational("REFUSED", "candidate changed while checking, retry ship-commit")
        candidate_record(man, args.unit)["candidate_pass"] = key
        save_manifest(man)
    return "CANDIDATE_PASSED", key


def cmd_commit_token(args):
    man = load_manifest(args.run_id)
    fix = find_fix(man, args.unit)
    if fix:
        if fix["committed_at"]:
            raise Operational("REFUSED", "%s was already committed" % args.unit)
        repo = Path(man.get("head_worktree") or man["repo"])
        return "TOKEN", {"unit": args.unit, "source": "fix", "commit_token": fix["token"],
                         "candidate_required": not fix.get("no_candidate") and bool(candidate_spec(repo))}
    state = man.get("unit_state", {}).get(args.unit, {})
    token = state.get("commit_token")
    if not token:
        raise Operational(
            "BLOCKED",
            "%s has no commit token yet; earn one with a clean conformance verdict "
            "(plan-guard.py verdict --run-id %s --unit %s --file <json>) or, if it must "
            "land uncertified, plan-guard.py override --run-id %s --unit %s --reason "
            "\"<why>\"" % (args.unit, args.run_id, args.unit, args.run_id, args.unit),
        )
    detail = {"unit": args.unit, "commit_token": token, "source": state.get("token_source")}
    if detail["source"] != "override":
        repo = unit_repo(man, args.unit)
        require_reaccept(man, repo)
        if candidate_spec(repo):
            detail["candidate_required"] = True
    return "TOKEN", detail


def cmd_reopen(args):
    """The owner's way back into a stopped unit: the loop opens again, the round cap
    counts from the last recorded round, and the reason (the owner's words) is logged.
    Only a stopped unit reopens; an escalation is resolved by its takeover, not here."""
    man = load_manifest(args.run_id)
    state = unit_state(man, args.unit)
    loop = loop_state(state)
    if loop != LOOP_STOPPED:
        raise Operational(
            "REFUSED",
            "%s is %s, not stopped: only a stopped unit reopens (an escalation goes to its "
            "takeover and verify review)" % (args.unit, loop),
            {"unit": args.unit, "loop_state": loop},
        )
    if len(args.reason.strip()) < 20:
        raise Operational(
            "REFUSED",
            "--reason must carry the owner's decision in their words (at least 20 characters)",
            {"unit": args.unit},
        )
    last = max([r.get("round", 0) for r in state.get("review_rounds") or []] or [0])
    state["reopened_after_round"] = last
    set_loop_state(state, LOOP_OPEN, last, "reopened: %s" % args.reason)
    touch_activity(state)
    save_manifest(man)
    append_log(args.run_id, "decision", "%s reopened after round %d" % (args.unit, last),
               unit=args.unit, because=args.reason)
    return "REOPENED", {
        "unit": args.unit,
        "after_round": last,
        "next": "repairs and reviews may be spawned again; the round cap counts from round %d" % last,
    }


def cmd_strike_round(args):
    """Strike a round that re-recorded the review before it. Two rounds with the
    same spawn mark had no review, verify, repair or takeover agent registered
    between them, so the second is the same review recorded again (a fixed key,
    a late lens), not a new round; counting it would fake a repeat signal. The
    struck round is kept under struck_rounds, a loop move it made is undone by a
    new loop move, and the reason is logged as a decision."""
    man = load_manifest(args.run_id)
    state = unit_state(man, args.unit)
    rounds = state.get("review_rounds") or []
    if len(rounds) < 2 or rounds[-1].get("spawn_mark") != rounds[-2].get("spawn_mark"):
        raise Operational(
            "REFUSED",
            "%s's last round is not a re-record: an agent was registered between it and the round "
            "before, or there is only one round. A round a registered agent reviewed stays counted"
            % args.unit,
            {"unit": args.unit, "rounds": len(rounds)},
        )
    missing = sorted(set(round_blocking(rounds[-2])) - set(rounds[-1].get("fingerprints") or []))
    if missing:
        raise Operational(
            "REFUSED",
            "%s's last round drops %d blocking finding(s) of the round before, so it is not the same "
            "review recorded again" % (args.unit, len(missing)),
            {"unit": args.unit, "dropped": len(missing)},
        )
    if len(args.reason.strip()) < 20:
        raise Operational("REFUSED", "--reason must say why the round is a re-record (at least 20 characters)",
                          {"unit": args.unit})
    struck = rounds.pop()
    struck["struck_because"] = args.reason
    struck["struck_at"] = now_ts()
    state.setdefault("struck_rounds", []).append(struck)
    sha = struck.get("reviewed_sha")
    shas = state.get("reviewed_shas") or []
    if sha and sha in shas:
        del shas[len(shas) - 1 - shas[::-1].index(sha)]
    history = state.get("loop_history") or []
    restored = None
    if history and history[-1].get("round") == struck.get("round"):
        restored = (history[-2].get("state") or LOOP_OPEN) if len(history) > 1 else LOOP_OPEN
        restored = LOOP_ESCALATE if restored == LOOP_LEGACY_DESIGN else restored
        set_loop_state(state, restored, rounds[-1].get("round"),
                       "round %s struck as a re-record: %s" % (struck.get("round"), args.reason))
    touch_activity(state)
    save_manifest(man)
    append_log(args.run_id, "decision", "%s round %s struck as a re-record of round %s"
               % (args.unit, struck.get("round"), rounds[-1].get("round")), unit=args.unit, because=args.reason)
    return "STRUCK", {
        "unit": args.unit,
        "round": struck.get("round"),
        "loop_state": loop_state(state),
        "restored": restored is not None,
        "next": "the next registered review or verify agent starts round %d" % (rounds[-1].get("round", 0) + 1),
    }


def cmd_override(args):
    man = load_manifest(args.run_id)
    require_earlier_checkpoints(man, args.unit)
    state = unit_state(man, args.unit)
    token = mint_token(
        args.run_id,
        args.unit,
        man["plan_digest"],
        state.get("packet_digest"),
        sha256_text("override:" + args.reason),
    )
    state["commit_token"] = token
    state["token_source"] = "override"
    state["verdict_source"] = "override"
    certify_stage(man, args.unit, "override: %s" % args.reason)
    record_bypass(state, args.reason)
    # An override skips the conformance verdict; it does not get to skip the
    # post-hoc content check as well. Without a baseline here the audit had
    # nothing to compare an overridden unit against and silently passed it.
    snapshot_content_baseline(man, state, args.unit)
    save_manifest(man)
    append_log(
        args.run_id,
        "override",
        "commit token minted for %s without a conformance verdict" % args.unit,
        unit=args.unit,
        because=args.reason,
    )
    return "OVERRIDDEN", {
        "unit": args.unit,
        "commit_token": token,
        "source": "override",
        "reason": args.reason,
    }


FIX_PUBLIC_KEYS = ("id", "reason", "paths", "units_touched", "proof_sha256", "at", "committed_at")


def fix_summaries(man) -> list:
    """The run's recorded driver fixes as `status` shows them: without the token."""
    return [{k: fix.get(k) for k in FIX_PUBLIC_KEYS} for fix in man.get("fixes") or []]


def find_fix(man, fix_id: str):
    for fix in man.get("fixes") or []:
        if fix.get("id") == fix_id:
            return fix
    return None


def read_fix_paths(paths_from: str, repo: Path) -> list:
    """The repo-relative paths listed one per line in `paths_from`, normalized
    and de-duplicated; a refusal for an unreadable or empty list, or a path
    outside the repository."""
    try:
        text = Path(paths_from).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise Operational("REFUSED", "--paths-from %s is not readable text (%s)" % (paths_from, exc))
    paths = []
    for line in text.splitlines():
        if not line.strip():
            continue
        path = claim_path(line.strip(), repo)
        if path not in paths:
            paths.append(path)
    if not paths:
        raise Operational(
            "REFUSED",
            "--paths-from %s lists no paths; name every file the fix commits, one per line, "
            "relative to the repository" % paths_from,
        )
    return paths


def units_touched_by(man, paths) -> list:
    """Open units whose declared files or active claims overlap any of `paths`."""
    committed = committed_units(man)
    touched = []
    for unit in scoped_units(man):
        if unit in committed:
            continue
        scope = unit_declared(man, unit) + own_claimed(man, unit)
        if any(files_overlap(p, s) for p in paths for s in scope):
            touched.append(unit)
    return touched


def cmd_fix_commit(args):
    """Record a driver fix that spans units and mint its one-time commit token.

    Without this a fix the driver had to make across units had no sanctioned
    path: it either went in under some unit's token, or outside the hook. Here
    it is a decision on the record, with the exact files it may commit, and the
    audit lists it to be read like an override."""
    man = load_manifest(args.run_id)
    repo = Path(man["repo"])
    reason = (args.reason or "").strip()
    if not reason:
        raise Operational("REFUSED", "--reason is empty; say why this fix cannot wait for a unit")
    paths = read_fix_paths(args.paths_from, repo)
    proof_digest = None
    if args.proof:
        try:
            proof_digest = sha256_bytes(Path(args.proof).read_bytes())
        except OSError as exc:
            raise Operational("REFUSED", "--proof %s is not readable (%s)" % (args.proof, exc))
    fixes = man.setdefault("fixes", [])
    fix_id = "FIX-%d" % (len(fixes) + 1)
    record = {
        "id": fix_id,
        "reason": reason,
        "paths": paths,
        "proof_sha256": proof_digest,
        "at": now_ts(),
        "units_touched": units_touched_by(man, paths),
        "committed_at": None,
    }
    if args.no_candidate is not None:
        if not args.no_candidate.strip():
            raise Operational("REFUSED", "--no-candidate needs a reason")
        record["no_candidate"] = args.no_candidate.strip()
    record["token"] = mint_token(
        args.run_id, fix_id, man["plan_digest"], None, sha256_text(canonical(record))
    )
    fixes.append(record)
    save_manifest(man)
    append_log(
        args.run_id,
        "decision",
        "driver fix %s recorded for %s; open units touched: %s"
        % (fix_id, ", ".join(paths), ", ".join(record["units_touched"]) or "none"),
        because=reason,
    )
    if record.get("no_candidate"):
        append_log(args.run_id, "decision", "%s skipped the candidate check" % fix_id,
                   because=record["no_candidate"])
    trailers = ["Plan-Unit: %s" % fix_id, "Ship-Token: %s" % record["token"]]
    return "FIX_TOKEN", {
        "fix": fix_id,
        "commit_token": record["token"],
        "trailers": trailers,
        "paths": paths,
        "units_touched": record["units_touched"],
        "proof_sha256": proof_digest,
    }, "ship-commit --run-id %s --unit %s --message-file <file>" % (args.run_id, fix_id)


def cmd_allow_dependency(args):
    """Satisfy the dependency gate for one unit, on the record.

    What `packet` used to advise was a `log --kind decision` call, which
    changes no state: the operator followed the printed recovery, re-ran
    packet, and hit the identical block. This is the recovery that actually
    recovers -- and, per KTD9, it is drift in the audit afterwards, because a
    deliberately out-of-order unit is an exception someone has to read.
    """
    man = load_manifest(args.run_id)
    verify_plan_digest(man)
    parsed = parse_plan(plan_abs(man).read_text(encoding="utf-8"))
    if args.unit not in parsed["units"]:
        raise Operational(
            "NOT_FOUND",
            "%s is not a unit in %s; known units: %s"
            % (args.unit, man["plan_rel"], ", ".join(sorted(parsed["units"])) or "none"),
        )

    done = shipped_dependencies(man)
    unmet = [
        dep
        for dep in parsed["units"][args.unit]["dependencies"]
        if dep != args.unit and dep not in done and not has_clean_verdict(man, dep)
    ]
    if not unmet:
        # Refused rather than recorded: a no-op allowance would put a drift
        # finding in the audit for an exception that never happened.
        raise Operational(
            "REFUSED",
            "%s has no unmet dependencies; nothing to allow" % args.unit,
            {"unit": args.unit, "dependencies": parsed["units"][args.unit]["dependencies"]},
        )

    state = unit_state(man, args.unit)
    prior = set((state.get("dependency_override") or {}).get("allowed") or [])
    allowed = sorted(prior | set(unmet))
    state["dependency_override"] = {
        "reason": args.reason,
        "at": now_ts(),
        "allowed": allowed,
    }
    record_bypass(state, args.reason, kind="dependency")
    save_manifest(man)
    append_log(
        args.run_id,
        "decision",
        "dependency gate satisfied for %s: %s" % (args.unit, ", ".join(sorted(unmet))),
        unit=args.unit,
        because=args.reason,
    )
    return "DEPENDENCY_ALLOWED", {
        "unit": args.unit,
        "allowed": allowed,
        "newly_allowed": sorted(unmet),
        "reason": args.reason,
    }


def cmd_log(args):
    load_manifest(args.run_id)
    if args.verify:
        entries = verify_log(args.run_id)
        return "LOG_VERIFIED", {"entries": len(entries)}
    if args.render:
        entries = verify_log(args.run_id)
        lines = ["# Decision log - %s" % args.run_id, ""]
        by_unit = {}
        for entry in entries:
            by_unit.setdefault(entry.get("unit") or "(run)", []).append(entry)
        for unit in sorted(by_unit):
            lines += ["## %s" % unit, ""]
            for entry in by_unit[unit]:
                line = "- **%s** (%s) %s" % (entry["kind"], entry["ts"], entry["text"])
                if entry.get("because"):
                    line += " - _because_ %s" % entry["because"]
                lines.append(line)
            lines.append("")
        return "LOG_RENDERED", {"entries": len(entries)}, "\n".join(lines).rstrip() + "\n"
    if not args.kind or not args.text:
        raise Operational(
            "REFUSED",
            "log needs --kind and --text (or --verify / --render); kinds: %s"
            % "|".join(LOG_KINDS),
        )
    if args.kind not in LOG_KINDS:
        raise Operational("REFUSED", "unknown --kind; allowed: %s" % "|".join(LOG_KINDS))
    entry = append_log(args.run_id, args.kind, args.text, unit=args.unit, because=args.because)
    return "LOGGED", {"seq": entry["seq"], "hash": entry["hash"], "kind": entry["kind"]}


def _covered_by_declared(path: str, declared) -> bool:
    for decl in declared:
        if path == decl:
            return True
        prefix = decl if decl.endswith("/") else decl + "/"
        if path.startswith(prefix):
            return True
    return False


def driver_fix_findings(man, repo: Path, per_fix) -> list:
    """Every recorded driver fix, with the commits in history that carry it
    (found from git, as unit commits are) and any committed file it did not
    record."""
    out = []
    for fix in man.get("fixes") or []:
        recs = per_fix.get(fix["id"]) or []
        committed_files = set()
        for rec in recs:
            committed_files.update(commit_files(repo, rec["sha"]))
        out.append(
            {
                "fix": fix["id"],
                "reason": fix.get("reason"),
                "paths": fix.get("paths"),
                "units_touched": fix.get("units_touched"),
                "proof_sha256": fix.get("proof_sha256"),
                "no_candidate": fix.get("no_candidate"),
                "commits": [rec["sha"][:12] for rec in recs],
                "files_not_recorded": sorted(committed_files - set(fix.get("paths") or [])),
            }
        )
    return out


def cmd_audit(args):
    man = load_manifest(args.run_id)
    repo = Path(man["repo"])
    findings = {"run_id": args.run_id, "advisory": []}

    worktree_digest = None
    plan_file = plan_abs(man)
    if plan_file.exists():
        worktree_digest = sha256_bytes(plan_file.read_bytes())
    findings["plan_digest_matches"] = worktree_digest == man["plan_digest"]

    planned = sorted(scoped_units(man), key=lambda u: man["units"][u]["order"])
    records = commit_records(repo, man.get("base_head"), history_ref(man))
    per_unit = {}
    per_fix = {}
    unattributed = []
    for rec in records:
        if rec["unit"]:
            per_unit.setdefault(rec["unit"], []).append(rec)
        elif rec.get("fix") and find_fix(man, rec["fix"]) is not None:
            per_fix.setdefault(rec["fix"], []).append(rec)
        else:
            # A FIX-<n> trailer no fix-commit recorded is no more accounted for
            # than a commit with no trailer at all.
            unattributed.append({"sha": rec["sha"][:12], "subject": rec["subject"]})
    driver_fixes = driver_fix_findings(man, repo, per_fix)
    overrides = test_budget(repo, "audit")
    if overrides:
        findings["test_budget_overrides"] = overrides
    waivers = [row for row in man.get("reaccept", []) if "reason" in row]
    if waivers:
        findings["reaccept_waivers"] = waivers

    committed = [u for u in planned if u in per_unit]
    extra_units = sorted(u for u in per_unit if u not in man.get("units", {}))
    uncertified = []
    unexpected, undelivered, uncertified_content = {}, {}, []
    auto_allowed_files = {}
    generated_globs = auto_allow_globs(repo)
    overridden, missing_baseline, dependency_overridden = [], [], []

    for unit in sorted(per_unit, key=lambda u: man.get("units", {}).get(u, {}).get("order", 10**6)):
        state = man.get("unit_state", {}).get(unit, {})
        if not state.get("commit_token"):
            uncertified.append(unit)
        declared = state.get("files_declared") or man.get("units", {}).get(unit, {}).get("files", [])
        touched = []
        for rec in per_unit[unit]:
            touched.extend(commit_files(repo, rec["sha"]))
        touched = sorted(set(touched))
        if declared:
            odd = []
            for p in touched:
                if _covered_by_declared(p, declared):
                    continue
                reason = auto_allow_reason(repo, man.get("base_head"), p, declared, generated_globs)
                if reason:
                    auto_allowed_files.setdefault(unit, {})[p] = reason
                else:
                    odd.append(p)
            missing = [
                d
                for d in declared
                if not any(t == d or t.startswith(d.rstrip("/") + "/") for t in touched)
            ]
            if odd:
                unexpected[unit] = odd
            if missing:
                undelivered[unit] = missing
        # Applies to every committed unit, whatever minted its token: an
        # override is exactly the case where a post-hoc check matters most.
        baseline = state.get("content_baseline")
        shas = [rec["sha"] for rec in per_unit[unit]]
        if state.get("assignment_id") and not unit_declared(man, unit):
            missing_baseline.append(unit)
        elif state.get("assignment_id") and state.get("certified_blobs") is not None:
            # The recorded blob set is the authority for an assigned unit; an
            # empty set is an observed certification (every declared file
            # deleted), not an absent one.
            if not certified_blobs_hold(man, unit, shas[-1]):
                uncertified_content.append(unit)
        elif not baseline:
            # None, or an empty mapping from a unit that declared no files:
            # either way nothing was recorded, so nothing can be checked.
            missing_baseline.append(unit)
        else:
            landed = {rel: _entry_at_commit(repo, shas[-1], rel) for rel in sorted(baseline)}
            if landed != baseline:
                uncertified_content.append(unit)

    # Bypasses are read from every unit's state, not only from the units that
    # landed. They are events in the run, and a bypass on a unit that was
    # never committed is exactly the case where the reason has to be visible:
    # the unit shows up as missing, which on its own says nothing about the
    # exception someone granted.
    for unit in sorted(man.get("unit_state", {})):
        for bypass in man["unit_state"][unit].get("bypasses") or []:
            entry = {
                "unit": unit,
                "reason": bypass.get("reason") or "(no reason recorded)",
                "at": bypass.get("at"),
            }
            # Records written before bypasses had a kind were all overrides.
            if (bypass.get("kind") or "override") == "dependency":
                dependency_overridden.append(entry)
            else:
                overridden.append(entry)

    others_claimed = claimed_by_other(man, repo, per_unit)
    verdict_source = {}
    for unit in sorted(man.get("unit_state") or {}):
        state = man["unit_state"][unit]
        source = state.get("verdict_source") or ("override" if state.get("token_source") == "override" else None)
        if source:
            verdict_source[unit] = source

    findings.update(
        {
            "verdict_source": verdict_source,
            "plan_check_skipped": (man.get("plan_check") or {}).get("skipped"),
            "claimed_by_other": others_claimed,
            "units_planned": planned,
            "units_committed": committed,
            "units_missing": [u for u in planned if u not in per_unit],
            "units_uncertified": uncertified,
            "units_not_in_plan": extra_units,
            "unexpected_files": unexpected,
            "auto_allowed_files": auto_allowed_files,
            "undelivered_files": undelivered,
            "unattributed_commits": unattributed,
            "uncertified_content": uncertified_content,
            "units_overridden": overridden,
            "dependencies_overridden": dependency_overridden,
            "driver_fixes": driver_fixes,
            "missing_content_baseline": missing_baseline,
            "head_on_remote": head_on_any_remote(repo),
        }
    )
    if driver_fixes:
        findings["advisory"].append(
            "driver_fixes counts as drift by design: a fix the driver committed across "
            "units was not reviewed as any unit's work, so its reason and paths have to be read"
        )
    if auto_allowed_files:
        findings["advisory"].append(
            "auto_allowed_files are new tests/fixtures beside declared code or configured "
            "generated files; read them, they were not separately declared"
        )
    if man.get("only_unit"):
        findings["out_of_scope"] = sorted(
            (u for u in man.get("units", {}) if u != man["only_unit"]),
            key=lambda u: man["units"][u]["order"],
        )
    if uncertified_content:
        findings["advisory"].append(
            "uncertified_content compares each reviewed file with the unit's LAST "
            "commit; content that was changed and changed back across several "
            "commits of one unit ends in the reviewed state and is not reported"
        )
    if overridden:
        findings["advisory"].append(
            "units_overridden counts as drift by design: an override is a deliberate "
            "exception and has to be read, not discovered"
        )
    if dependency_overridden:
        findings["advisory"].append(
            "dependencies_overridden counts as drift by design: a unit shipped ahead "
            "of what it depends on is a deliberate exception and has to be read"
        )
    if others_claimed:
        findings["advisory"].append(
            "claimed_by_other names committed files that another open unit had claimed "
            "when the commit landed; one unit's commit took another unit's work"
        )
    if findings["plan_check_skipped"]:
        findings["advisory"].append(
            "plan_check_skipped counts as drift by design: the plan was locked without its plan "
            "check (skipped because: %s)" % findings["plan_check_skipped"]
        )
    if missing_baseline:
        findings["advisory"].append(
            "missing_content_baseline means no record of what was reviewed exists for "
            "that unit, so the post-hoc content check could not run"
        )
    if findings["head_on_remote"]:
        findings["advisory"].append(
            "head_on_remote: this run's HEAD is already present on a remote; nothing "
            "here pushes, so a human did"
        )
    findings["equip"] = equip_view(man)
    if findings["equip"]["gate"] == "off":
        findings["advisory"].append("equip: " + findings["equip"]["note"])

    status_repo = Path(man["head_worktree"]) if man.get("teams") else repo
    dirty = bool(
        [
            ln
            for ln in git(status_repo, "status", "--porcelain", check=False).splitlines()
            if ln.strip()
        ]
    )
    findings["worktree_dirty"] = dirty
    findings["deferred_quality_owed"] = deferred_owed(man, sorted(man.get("unit_state", {})))

    drift = (
        not findings["plan_digest_matches"]
        or findings["units_missing"]
        or findings["units_uncertified"]
        or findings["units_not_in_plan"]
        or unexpected
        or undelivered
        or unattributed
        or uncertified_content
        or overridden
        or dependency_overridden
        or driver_fixes
        or waivers
        or missing_baseline
        or others_claimed
        or findings["plan_check_skipped"]
        or findings["deferred_quality_owed"]
    )
    if drift:
        raise Operational(
            "AUDIT_DRIFT",
            "audit found divergence between the plan and what landed; reconcile each "
            "finding, then re-run: plan-guard.py audit --run-id %s" % args.run_id,
            findings,
        )
    return "AUDIT_CLEAN", findings


# A citation is a CE skill path, optionally with a :line or :start-end suffix.
# Deliberately narrow: only the extensions CE's references actually use, so
# prose mentioning a skill by bare name is not mistaken for a file reference.
CITATION_RE = re.compile(
    r"\b(ce-[a-z0-9-]+/(?:[A-Za-z0-9._-]+/)*[A-Za-z0-9._-]+\.(?:md|json))"
    r"(?::(\d+)(?:-(\d+))?)?"
)


def cmd_check_citations(args):
    """Assert every CE path these skills cite resolves at the current pin.

    These skills cite CE as a read-at-this-step owner instead of restating
    what it says, which is only safe while the citations resolve. A pin bump
    that moves or renames a reference has to fail here, at review time, rather
    than mid-run when a skill sends a worker to read a file that is gone.
    Line numbers are checked too: a citation that still resolves to a file but
    points past its end is stale in the way that matters.
    """
    skills_dir = Path(args.skills).expanduser().resolve()
    if not skills_dir.is_dir():
        raise Operational("NOT_FOUND", "not a directory: %s" % skills_dir)
    if args.ce_root:
        ce_root = Path(args.ce_root).expanduser().resolve()
        if not (ce_root / "ce-work").is_dir():
            raise Operational(
                "BLOCKED",
                "no CE tree under %s; sync the pinned release there first: "
                "make ce-sync SKILL_ROOT=%s" % (ce_root, ce_root),
            )
    else:
        ce_root = ce_prerequisite(RESULT_SCHEMA_REL).parent.parent.parent

    files = sorted(p for p in skills_dir.glob("*/SKILL.md") if p.is_file())
    if not files:
        raise Operational("NOT_FOUND", "no */SKILL.md under %s" % skills_dir)

    checked, unresolved = 0, []
    for path in files:
        skill = path.parent.name
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for hit in CITATION_RE.finditer(line):
                rel, start, end = hit.group(1), hit.group(2), hit.group(3)
                checked += 1
                target = ce_root / rel
                if not target.exists():
                    unresolved.append(
                        {
                            "skill": skill,
                            "at": "%s:%d" % (path.name, lineno),
                            "citation": hit.group(0),
                            "problem": "no such file at the pin",
                        }
                    )
                    continue
                if not start:
                    continue
                total = len(target.read_text(encoding="utf-8", errors="replace").splitlines())
                highest = int(end or start)
                if highest > total:
                    unresolved.append(
                        {
                            "skill": skill,
                            "at": "%s:%d" % (path.name, lineno),
                            "citation": hit.group(0),
                            "problem": "cites line %d of a %d-line file" % (highest, total),
                        }
                    )

    body = {
        "ce_root": str(ce_root),
        "skills_checked": [p.parent.name for p in files],
        "citations_checked": checked,
        "unresolved": unresolved,
    }
    if unresolved:
        raise Operational(
            "REFUSED",
            "%d citation(s) do not resolve against the CE tree at the current pin; "
            "fix the citation or the pin, then re-run: plan-guard.py check-citations "
            "--skills %s" % (len(unresolved), skills_dir),
            body,
        )
    return "CITATIONS_OK", body


# Properties a CI workflow in this repository must hold. Each is a security
# decision, not a style preference, so each gets its own refusal.
#
#   pull_request_target runs with the base repo's secrets and a writable token
#   while checking out the fork's code, which turns a fork's workflow edit into
#   code execution against this repo.
#
#   A mutable tag can be repointed at new code after review; a commit SHA
#   cannot.
#
#   And R9: nothing in this repository pushes, publishes, or creates a remote.
# Searched anywhere on the line rather than anchored to the start, because YAML
# offers too many shapes for one anchor: a mapping key, a list item, a quoted
# key, and an inline flow sequence (`on: [pull_request, pull_request_target]`)
# are all the same trigger. This is the single most dangerous property a
# workflow in this repository could acquire, so the check is the broad one and
# a mention in a trailing comment gets flagged too.
WORKFLOW_FORBIDDEN_TRIGGER = re.compile(r"\bpull_request_target\b")
# Both shapes that grant a write scope: a named one (`contents: write`,
# `packages: write`) and the blanket `write-all`, which is the maximally
# permissive setting and would sail past a pattern anchored on "write".
WORKFLOW_WRITE_PERM = re.compile(r"^\s*[a-z-]+:\s*[\"']?(?:write|write-all)[\"']?\s*(?:#.*)?$")
WORKFLOW_USES = re.compile(r"^\s*(?:-\s*)?uses:\s*(\S+)")
WORKFLOW_PINNED = re.compile(r"@[0-9a-f]{40}$")
# Defence in depth, and deliberately not the load-bearing control. A blocklist
# of outward commands cannot be complete -- `gh api`, `scp`, `curl -X POST` and
# whatever ships next are all ways to send bytes somewhere. What actually
# enforces R9 in CI is the absence of credentials: `contents: read`, no
# secrets, and `persist-credentials: false`, so a push has nothing to push
# with. This catches the recognisable attempts early and legibly.
WORKFLOW_REMOTE_ACTION = re.compile(
    r"\b(?:git\s+push|git\s+remote\s+add|gh\s+pr\s+create|gh\s+release|npm\s+publish"
    r"|twine\s+upload|docker\s+push|cargo\s+publish|gh\s+workflow\s+run)\b"
)


def cmd_check_workflow(args):
    """Assert a CI workflow claims no write access and ships nothing outward.

    This lives here, and not as a shell scan inside the workflow itself,
    because a scanner that greps its own source matches its own patterns. The
    obvious fix -- marking the scanner's lines and stripping them -- trades a
    false positive for a hole: a real violation on a line that happens to
    carry the marker is silently unscanned. A separate file has neither
    problem, and the patterns become testable against fixtures.
    """
    path = Path(args.file).expanduser()
    if not path.exists():
        raise Operational("NOT_FOUND", "no workflow file at %s" % path)
    findings = []
    actions = []
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        # A YAML comment cannot trigger, grant a permission, or run a command.
        line = raw.split("#", 1)[0] if raw.lstrip().startswith("#") else raw
        if WORKFLOW_FORBIDDEN_TRIGGER.search(line):
            findings.append(
                {
                    "line": lineno,
                    "problem": "pull_request_target runs with this repository's token "
                    "against a fork's code",
                }
            )
        if WORKFLOW_WRITE_PERM.match(line):
            findings.append(
                {"line": lineno, "problem": "grants write permission: %s" % line.strip()}
            )
        hit = WORKFLOW_USES.match(line)
        if hit:
            action = hit.group(1).strip("\"'")
            actions.append(action)
            # A local action (./path) has no upstream to repoint.
            if not action.startswith("./") and not WORKFLOW_PINNED.search(action):
                findings.append(
                    {
                        "line": lineno,
                        "problem": "%s is not pinned to a 40-character commit SHA" % action,
                    }
                )
        outward = WORKFLOW_REMOTE_ACTION.search(line)
        if outward:
            findings.append(
                {"line": lineno, "problem": "sends work outward: %s" % outward.group(0)}
            )

    body = {"workflow": str(path), "actions": actions, "findings": findings}
    if findings:
        raise Operational(
            "REFUSED",
            "%s violates this repository's CI boundary in %d place(s); every job here "
            "is read-only and nothing pushes or publishes"
            % (path.name, len(findings)),
            body,
        )
    return "WORKFLOW_OK", body


TRIALS_FILE = "trials.json"


def metrics_dir(man) -> Path:
    """Where a project's measurements are kept across runs."""
    repo = Path(man["repo"])
    chosen = os.environ.get(METRICS_DIR_ENV) or read_repo_config(repo).get(METRICS_DIR_KEY, "").strip()
    if chosen:
        return Path(chosen).expanduser()
    # Every worktree of one project shares its record. A runs root someone chose (a test, a
    # durable disk) keeps its measurements with it.
    common = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").strip())
    chosen_root = os.environ.get("SHIP_LOOP_RUNS_ROOT")
    base = Path(chosen_root) / "_metrics" if chosen_root else Path.home() / ".local" / "state" / "ship-loop" / "metrics"
    return base / common.parent.name


def lines_added(repo: Path, shas, generated) -> int:
    total = 0
    for sha in shas:
        proc = subprocess.run(
            ["git", "-C", str(repo), "show", "--numstat", "--format=", sha], capture_output=True, text=True
        )
        for line in proc.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) == 3 and parts[0].isdigit() and not is_merge_free(parts[2], generated):
                total += int(parts[0])
    return total


def run_metrics(man) -> dict:
    """Per unit: what the first review found for its size, how long it took to come clean,
    and the test time the controller recorded. Read from the record, never from memory."""
    repo = Path(man["repo"])
    # Written lines only: a regenerated file says nothing about how much a reviewer had to read.
    generated = generated_globs(repo)
    shas = {}
    for rec in commit_records(repo, man.get("base_head"), history_ref(man)):
        if rec["unit"]:
            shas.setdefault(rec["unit"], []).append(rec["sha"])
    started, certified = {}, {}
    for entry in read_log(man["run_id"]):
        text = entry.get("text") or ""
        if text == "stage pending -> building":
            started.setdefault(entry.get("unit"), entry["ts"])
        elif text.endswith("-> certified"):
            # The last one: a reopened unit is clean when it is certified again.
            certified[entry.get("unit")] = entry["ts"]
    out = {}
    for unit in man.get("units") or {}:
        state = (man.get("unit_state") or {}).get(unit) or {}
        if unit not in started:
            continue
        rounds = state.get("review_rounds") or []
        checks = state.get("design_checks") or []
        first = len(round_blocking(rounds[0])) if rounds else None
        lines = lines_added(repo, shas[unit], generated) if unit in shas else None
        seconds = [
            (q.get("summary") or {}).get("seconds") for q in state.get("quality_rounds") or []
        ]
        seconds = [x for x in seconds if isinstance(x, (int, float))]
        done = certified.get(unit)
        out[unit] = {
            "title": state.get("title"),
            "stage": unit_stage(state),
            "started_at": started[unit],
            "certified_at": done,
            "design_blocking": len(checks[0]["blocking"]) if checks else None,
            "first_review_blocking": first,
            "review_rounds": len(rounds),
            "lines": lines,
            "planned_lines": (man["units"][unit] or {}).get("size"),
            "first_review_per_kloc": round(first * 1000.0 / lines, 1) if first is not None and lines else None,
            "hours_to_clean": round((ts_epoch(done) - ts_epoch(started[unit])) / 3600.0, 1) if done else None,
            "test_minutes": round(sum(seconds) / 60.0, 1) if seconds else None,
        }
    return out


def mean_of(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 1) if values else None


def record_metrics(man, rows=None) -> str:
    """Write this run's measurements beside the project's earlier runs; the path, or the error."""
    rows = run_metrics(man) if rows is None else rows
    try:
        folder = metrics_dir(man)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / ("%s.json" % man["run_id"])
        doc = {"run_id": man["run_id"], "repo": man["repo"], "recorded_at": now_ts(), "units": rows}
        if (man.get("skill") or {}).get("files") is not None:
            doc["skill"] = man["skill"]["files"]
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(str(tmp), str(path))
        return str(path)
    except (OSError, Operational) as exc:
        return "NOT RECORDED: %s" % exc


def measured_units(man, rows) -> list:
    """Every measured unit of this project, earlier runs first, then this run's."""
    found = {}
    folder = metrics_dir(man)
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        if path.name == TRIALS_FILE or path.stem == man["run_id"]:
            continue
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for unit, row in (doc.get("units") or {}).items():
            found[(doc.get("run_id") or path.stem, unit)] = row
    for unit, row in rows.items():
        found[(man["run_id"], unit)] = row
    return list(found.values())


def read_trials(man) -> list:
    path = metrics_dir(man) / TRIALS_FILE
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise Operational("REFUSED", "%s is not readable JSON; repair or remove it" % path)


def trial_verdict(trial, measured) -> dict:
    """KEEP or REVERT once enough units that started after the change have come clean.

    Before: the last units certified before the change. After: the first units started after
    it. A unit in flight when the change was made counts on neither side. Lower is better
    for every metric a trial may name.
    """
    metric, wanted, since = trial["metric"], trial["units"], trial["started_at"]
    before = sorted(
        (r for r in measured if r.get(metric) is not None and r.get("certified_at") and r["certified_at"] <= since),
        key=lambda r: r["certified_at"],
    )[-wanted:]
    after = sorted(
        (r for r in measured if r.get(metric) is not None and r.get("certified_at") and r["started_at"] > since),
        key=lambda r: r["certified_at"],
    )[:wanted]
    baseline, result = mean_of(r[metric] for r in before), mean_of(r[metric] for r in after)
    if len(after) < wanted:
        word = "RUNNING"
    elif baseline is None:
        word = "NO_BASELINE"
    else:
        word = "KEEP" if result < baseline else "REVERT"
    return dict(trial, verdict=word, baseline=baseline, baseline_units=len(before),
                result=result, measured_units=len(after))


def test_performance(man):
    states = man.get("unit_state", {})
    queue = deferred_owed(man, sorted(states))
    path = run_dir(man["run_id"]) / "mutation-attempts.jsonl"
    attempts, errors, repeat, packages, seen = 0, 0, 0, {}, set()
    sites, repeated_sites, executed = set(), 0, 0
    regressions = set()
    failure_stages = {}
    elapsed = 0
    for line in path.read_text().splitlines() if path.exists() else []:
        row = json.loads(line)
        if row["status"] == "refused":
            continue
        attempts += 1
        elapsed += row["seconds"]
        errors += row["status"] == "error"
        if row["status"] == "error":
            stage = row.get("failure_stage", "unknown")
            failure_stages[stage] = failure_stages.get(stage, 0) + 1
        repeat += row["key"] in seen and bool(row.get("packages") or row["status"] == "error")
        seen.add(row["key"])
        for site in row.get("executed_sites", []):
            executed += 1
            repeated_sites += site in sites
            sites.add(site)
        for package, counts in row.get("packages", {}).items():
            stats = packages.setdefault(package, dict(seconds=0, mutants=0))
            if stats["mutants"] >= 10 and counts["mutants"] >= 10 and stats["seconds"] and counts["seconds"]:
                if counts["mutants"] / counts["seconds"] < 0.8 * stats["mutants"] / stats["seconds"]:
                    regressions.add(package)
            stats["seconds"] += counts["seconds"]
            stats["mutants"] += counts["mutants"]
    for stats in packages.values():
        stats["mutants_per_minute"] = round(stats["mutants"] * 60 / stats["seconds"], 2) if stats["seconds"] else None
    return dict(queue=queue, mutation_attempts=attempts, mutation_minutes=round(elapsed/60, 2),
                error_percent=round(100*errors/attempts, 2) if attempts else None,
                failure_stages=failure_stages,
                retry_percent=round(100*repeat/attempts, 2) if attempts else None,
                repeated_site_percent=round(100*repeated_sites/executed, 2) if executed else None,
                slower_packages=sorted(regressions),
                packages=packages, forecast=man.get("test_forecast"))


def cmd_metrics(args):
    """The run's three numbers per unit, and the verdict of each process change on trial."""
    man = load_manifest(args.run_id)
    rows = run_metrics(man)
    body = {
        "test_performance": test_performance(man),
        "units": rows,
        "averages": {
            name: mean_of(row[name] for row in rows.values())
            for name in ("first_review_blocking",) + TRIAL_METRICS
        },
        "trials": [trial_verdict(t, measured_units(man, rows)) for t in read_trials(man)],
    }
    if args.record:
        body["recorded"] = record_metrics(man, rows)
    return "METRICS", body


def skill_update(man, files):
    return sha256_text(canonical([man["skill"]["files"], files]))


def cmd_trial(args):
    """Put one process change on trial: it is kept only if the next units measure better."""
    man = load_manifest(args.run_id)
    folder = metrics_dir(man)
    folder.mkdir(parents=True, exist_ok=True)
    # Sibling runs hold different run locks but share the same trial inventory.
    with _flock_file(folder / "trials.lock", "project trials", {"run_id": args.run_id}):
        return register_trial(man, args)


def save_trials(man, trials):
    path = metrics_dir(man) / TRIALS_FILE
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(trials, indent=1) + "\n", encoding="utf-8")
    os.replace(str(tmp), str(path))


def amend_testing(man, args, trials, trial, rows, measured):
    """One explicit update before any result, keeping the original cohort and baseline."""
    reason = args.amend_test_reason.strip()
    changed = skill_changes(man)
    if (len(reason) < 20 or args.fourth_reason or args.fifth_reason or not trial
            or args.metric != "test_minutes" or trial["metric"] != args.metric
            or args.units != trial["units"] or args.units < DEFAULT_TRIAL_UNITS
            or not trial.get("skill_update") or not changed):
        raise Operational("REFUSED", "identify the frozen testing trial, same sample and explicit owner decision")
    allowed = {"ship-loop/scripts/plan-guard.py", "ship-loop/tools/bin/ship-checks",
               "ship-loop/tools/bin/brief-fill", "ship-loop/SKILL.md", "ship-unit/SKILL.md",
               "ship-plan/SKILL.md"}
    if any(p not in allowed and not (p.startswith("ship-loop/references/") and p.endswith(".md"))
           for p in changed):
        raise Operational("REFUSED", "testing amendment includes unrelated files")
    files = skill_files()
    if files.keys() != man["skill"]["files"].keys():
        raise Operational("REFUSED", "testing amendment cannot add or remove skill files")
    update = skill_update(man, files)
    amendment = trial.get("amendment")
    details = dict(reason=reason, change=args.change.strip(), skill_update=update)
    verdict = trial_verdict(trial, measured)
    if args.join:
        if (not amendment or amendment["run_id"] == args.run_id or verdict["verdict"] != "RUNNING"
                or any(amendment[k] != v for k, v in details.items())):
            raise Operational("REFUSED", "join requires the exact active testing amendment")
    else:
        if (amendment or trial["run_id"] != args.run_id or verdict["measured_units"]
                or any(r.get("certified_at") and r.get("started_at", "") > trial["started_at"] for r in measured)):
            raise Operational("REFUSED", "only the originating run may amend once before any eligible certification")
        trial["amendment"] = dict(details, run_id=args.run_id, recorded_at=now_ts(),
                                  skill_files=changed)
        save_trials(man, trials)
    man["skill"] = {"files": files, "since": None}
    save_manifest(man)
    record_metrics(man, rows)
    action = "joined" if args.join else "recorded"
    append_log(args.run_id, "decision", action + " testing amendment: " + trial["name"],
               because=details["change"] + " Owner decision: " + reason)
    return ("TRIAL_JOINED" if args.join else "TRIAL_AMENDED"), trial_verdict(trial, measured)


def register_trial(man, args):
    name, change = args.name.strip(), args.change.strip()
    if not name or not change:
        raise Operational("REFUSED", "--name and --change must say what was changed")
    reason = args.fourth_reason
    fifth_reason = args.fifth_reason
    if fifth_reason is not None and (not fifth_reason.strip() or reason is not None):
        raise Operational("REFUSED", "give only the explicit owner decision for this fifth trial")
    if reason is not None and not reason.strip():
        raise Operational("REFUSED", "state the owner decision for a fourth trial")
    rows = run_metrics(man)
    measured = measured_units(man, rows)
    trials = read_trials(man)
    existing = next((t for t in trials if t["name"] == name), None)
    if args.amend_test_reason is not None:
        return amend_testing(man, args, trials, existing, rows, measured)
    if args.join:
        files = skill_files()
        if (not existing or existing.get("amendment") or trial_verdict(existing, measured)["verdict"] != "RUNNING"
                or existing["run_id"] == args.run_id or existing["metric"] != args.metric
                or existing["units"] != args.units or existing["change"] != change
                or existing.get("fourth_reason") != reason
                or existing.get("fifth_reason") != fifth_reason
                or not skill_changes(man)
                or existing.get("skill_update") != skill_update(man, files)):
            raise Operational("REFUSED", "join requires the same active project trial and exact skill update")
        man["skill"] = {"files": files, "since": None}
        save_manifest(man)
        record_metrics(man, rows)
        append_log(args.run_id, "decision", "joined process trial: " + name, because=change)
        return "TRIAL_JOINED", trial_verdict(existing, measured)
    if existing:
        raise Operational("REFUSED", "a trial named %r is already on record" % name)
    active = [t for t in trials if trial_verdict(t, measured)["verdict"] == "RUNNING"]
    running = [t["name"] for t in active]
    fourth = (len(active) == 3 and reason and args.units >= DEFAULT_TRIAL_UNITS
              and all(t["metric"] != args.metric and not t.get("fourth_reason") for t in active))
    fifth = (len(active) == 4 and fifth_reason and args.units >= DEFAULT_TRIAL_UNITS
             and args.metric == "first_review_per_kloc" and any(t.get("fourth_reason") for t in active)
             and all(t["metric"] != args.metric and not t.get("fifth_reason") for t in active))
    if len(active) >= 3 and not (fourth or fifth):
        raise Operational(
            "TRIAL_LIMIT",
            "process trial limit reached (%s). Wait for a verdict: plan-guard.py metrics --run-id %s"
            % (", ".join(running), args.run_id),
            {"running": running},
        )
    trial = {"name": name, "change": change, "metric": args.metric, "units": args.units,
             "started_at": now_ts(), "run_id": args.run_id}
    if reason is not None:
        if not fourth:
            raise Operational("REFUSED", "--fourth-reason applies only to a fourth trial")
        trial["fourth_reason"] = reason
    if fifth_reason is not None:
        if not fifth:
            raise Operational("REFUSED", "--fifth-reason applies only to a fifth trial")
        trial["fifth_reason"] = fifth_reason
    changed = skill_changes(man)
    if changed:
        # The trial is what lets a changed skill go on: from here the run is held to the new one.
        trial["skill_files"] = changed
        files = skill_files()
        trial["skill_update"] = skill_update(man, files)
        man["skill"] = {"files": files, "since": None}
        save_manifest(man)
    record_metrics(man, rows)
    save_trials(man, trials + [trial])
    append_log(args.run_id, "decision", "process change on trial: %s (%s over the next %d units)"
               % (name, args.metric, args.units), because=change + (" Owner decision: " + (reason or fifth_reason) if reason or fifth_reason else ""))
    return "TRIAL_STARTED", trial_verdict(trial, measured)


def cmd_status(args):
    if args.workload:
        return "WORKLOAD", workload(load_manifest(args.run_id, touch=False))
    man = load_manifest(args.run_id)
    repo = Path(man.get("head_worktree") or man["repo"])
    summary = test_budget(repo, "summary")
    tests = {"tests": summary} if summary is not None else {}
    tests["test_performance"] = test_performance(man)
    if summary is not None:
        listing, _, fixed = reaccept_config(repo)
        if listing:
            debt = reaccept_status(man, repo, listing, "HEAD", fixed)
            tests.update({k: debt[k] for k in ("deferred", "deferred_minutes", "full_at") if k in debt})
            # Basic budget adapters report spend without per-entry forecasts.
            costs = debt.get("tests", {}).get("expected_seconds")
            if isinstance(costs, dict) and all(e in costs for e in debt["owed"]):
                tests["remaining_serial_minutes"] = round(sum(costs[e] for e in debt["owed"]) / 60, 2)
    if args.order:
        if sync_committed_stages(man):
            save_manifest(man)
        return "STATUS", dict(status_order(man), **tests)
    body = {
        **tests,
        "run_id": man["run_id"],
        "repo": man["repo"],
        "plan_rel": man["plan_rel"],
        "plan_digest": man["plan_digest"],
        "base_head": man.get("base_head"),
    }
    states = man.get("unit_state", {})
    if sync_committed_stages(man):
        save_manifest(man)
    body["limits"] = run_limits(Path(man["repo"]))
    if args.unit:
        body["unit"] = args.unit
        body["state"] = states.get(args.unit, {})
    else:
        drifts = {uid: drift_count(man, uid) for uid in man.get("units", {})}
        body["units"] = {
            uid: {
                "title": info.get("title"),
                "area": info.get("area") or DEFAULT_AREA,
                "dependencies": info.get("dependencies"),
                "has_packet": bool(states.get(uid, {}).get("packet_digest")),
                "has_result": bool(states.get(uid, {}).get("result")),
                "verdict": (states.get(uid, {}).get("verdict") or {}).get("verdict"),
                "token_source": states.get(uid, {}).get("token_source"),
                "drift_count": drifts[uid],
                "review_rounds": len(states.get(uid, {}).get("review_rounds") or []),
                "rounds_counted": counted_rounds(states.get(uid, {})),
                "spawns": spawn_counts(states.get(uid, {})),
                "loop_state": loop_state(states.get(uid, {})),
                "design_review_done_at_round": states.get(uid, {}).get("design_review_done_at_round"),
                "last_outcome": states.get(uid, {}).get("last_outcome"),
                # The attempt `packet` will accept next, so a driver never has
                # to guess it back from the refusal.
                "next_attempt": drifts[uid] + 1,
            }
            for uid, info in sorted(
                man.get("units", {}).items(), key=lambda kv: kv[1]["order"]
            )
        }
        for uid, view in body["units"].items():
            state = states.get(uid, {})
            view["stage"] = unit_stage(state)
            if view["stage"] not in TERMINAL_STAGES:
                for key in OWNER_VIEW_KEYS:
                    view[key] = state.get(key)
        body["in_flight"] = sorted(uid for uid, state in states.items() if is_in_flight(state))
    body["equip"] = equip_view(man)
    body["driver_fixes"] = fix_summaries(man)
    body["gates"] = man.get("gates") or []
    body["skill_changed"] = skill_changes(man)
    return "STATUS", body


HOOK_MARKER = "# installed by ship-loop plan-guard"

# Embedded rather than read from a sibling file: the hook is a short shim whose
# only install-time content is two absolute paths (this script and the runs
# root), so shipping it as a string constant keeps the controller
# self-contained - there is nothing external for a broken or missing sibling
# file to fail to find at install time.
#
# The runs root is written in because the hook finds the active run through
# SHIP_LOOP_RUNS_ROOT: a commit made from a shell without that variable used to
# look under the default root, find no run, and pass ungated. The committer's
# own value still wins when it is set.
COMMIT_MSG_HOOK_SHIM = """#!/bin/sh
# installed by ship-loop plan-guard
#
# Rejects a commit with no earned "Plan-Unit:"/"Ship-Token:" trailer pair
# while a plan-guard run is active for this repository. Exits 0 silently
# when no run is active, so ordinary commits are never affected.
#
# Remove with: plan-guard.py release --run-id <id>
#
# Use that command rather than deleting this file: one hook serves every
# working tree sharing this git directory, and release is what checks whether
# another run still needs it before removing it.
if [ -z "${SHIP_LOOP_RUNS_ROOT:-}" ]; then
  SHIP_LOOP_RUNS_ROOT=@RUNS_ROOT@
fi
export SHIP_LOOP_RUNS_ROOT
PY=$(command -v python3 2>/dev/null || echo /usr/bin/python3)
exec "$PY" @PLAN_GUARD@ hook-check --msg-file "$1"
"""


def sh_quote(text: str) -> str:
    """`text` as one POSIX sh word: single-quoted, any single quote spliced in."""
    return "'" + text.replace("'", "'\\''") + "'"


def hook_body() -> str:
    values = {
        "PLAN_GUARD": sh_quote(str(Path(__file__).resolve())),
        "RUNS_ROOT": sh_quote(os.path.abspath(str(runs_root()))),
    }
    return re.sub(r"@(PLAN_GUARD|RUNS_ROOT)@", lambda m: values[m.group(1)], COMMIT_MSG_HOOK_SHIM)


def installed_hook_root(hook_path: Path):
    """The runs root a marked hook was installed for, or None.

    None when the hook is absent, is not ours, or carries no embedded root (an older
    hook: it belongs to whichever runs root is current, as before).
    """
    try:
        text = hook_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    if HOOK_MARKER not in text:
        return None
    match = re.search(r"^[ \t]*SHIP_LOOP_RUNS_ROOT=(.+)$", text, re.M)
    if not match:
        return None
    try:
        words = shlex.split(match.group(1))
    except ValueError:
        return None
    if len(words) != 1 or not os.path.isabs(words[0]):
        return None
    return Path(words[0])


def foreign_hook_root(hook_path: Path):
    """The runs root a hook serves when it is not this call's and still exists, else None.

    Runs of another runs root are invisible to this call, so a hook armed for that root
    is not this call's to remove or redirect. A root directory that is gone has no runs
    that could need the hook: it is stale and stays removable.
    """
    root = installed_hook_root(hook_path)
    if root is None:
        return None
    if os.path.realpath(str(root)) == os.path.realpath(str(runs_root())):
        return None
    return root if root.is_dir() else None


def foreign_release_command(root, repo) -> str:
    return "SHIP_LOOP_RUNS_ROOT=%s %s release --all --repo %s" % (
        sh_quote(str(root)), sh_quote(str(Path(__file__).resolve())), sh_quote(str(repo)))


def hook_target(man) -> Path:
    common = git(Path(man["repo"]), "rev-parse", "--git-common-dir", check=False).strip()
    if not common:
        common = ".git"
    base = Path(common)
    if not base.is_absolute():
        base = Path(man["repo"]) / base
    return base / "hooks" / "commit-msg"


def cmd_install_hook(args):
    man = load_manifest(args.run_id)
    touch_active_run(run_pointer_repos(man)[0], args.run_id, create=True)
    target = hook_target(man)
    secure_dir_parent = target.parent
    secure_dir_parent.mkdir(parents=True, exist_ok=True)
    body = hook_body()

    backup = target.parent / "commit-msg.pre-ship-loop"
    foreign = foreign_hook_root(target)
    if foreign is not None and not args.force:
        raise Operational(
            "REFUSED",
            "the commit-msg hook (%s) serves the runs root %s, whose runs would lose their gate "
            "if it were rewritten for this one. Release them from that root first: %s; or re-run "
            "with --force to take the hook over anyway"
            % (target, foreign, foreign_release_command(foreign, man["repo"])),
            {"hook": str(target), "runs_root": str(foreign)},
        )
    if target.exists():
        existing = target.read_text(encoding="utf-8", errors="replace")
        if HOOK_MARKER not in existing:
            if backup.exists() and not args.force:
                raise Operational(
                    "REFUSED",
                    "a pre-existing commit-msg hook is already backed up at %s; re-run "
                    "with --force to overwrite that backup" % backup,
                )
            backup.write_text(existing, encoding="utf-8")
            os.chmod(backup, 0o755)
    target.write_text(body, encoding="utf-8")
    os.chmod(target, 0o755)
    return "HOOK_INSTALLED", {
        "hook": str(target),
        "backup": str(backup) if backup.exists() else None,
    }


def cmd_uninstall_hook(args):
    man = load_manifest(args.run_id)
    with pointer_lock(Path(man["repo"])):
        return _uninstall_hook_locked(args, man)


def _uninstall_hook_locked(args, man):
    target = hook_target(man)
    backup = target.parent / "commit-msg.pre-ship-loop"
    repo = Path(man["repo"])

    # Refuse while another run is still registered against this same hook
    # file. One hook serves every working tree sharing a git directory, so
    # removing it here used to leave those runs registered but ungated -- it
    # even reported the survivor in still_active while disarming it. release
    # makes the same decision per hook file and is the command to use.
    # Read the records we are about to rely on BEFORE touching anything. The
    # raw active_records call below fails closed on an unreadable pointer, and
    # when that raise happened after the hook was already unlinked the command
    # reported failure while the gate was gone.
    records = [rec for rec in active_records(repo) if rec["run_id"] != args.run_id]

    foreign = foreign_hook_root(target)
    if foreign is not None:
        raise Operational(
            "REFUSED",
            "the commit-msg hook (%s) serves the runs root %s; runs there are invisible to "
            "this call, and removing the hook would leave them ungated. Release them from "
            "that root: %s" % (target, foreign, foreign_release_command(foreign, repo)),
            {"hook": str(target), "runs_root": str(foreign)},
        )

    all_ids, unreadable_pointers = _scan_active_run_ids()
    if unreadable_pointers:
        raise Operational(
            "REFUSED",
            "cannot tell whether another run still needs this hook: %s could not be "
            "read. Fix or clear it, or use: plan-guard.py release --all --reset-pointer "
            "--repo <path>" % ", ".join(unreadable_pointers),
            {"unreadable_pointers": unreadable_pointers},
        )
    others = []
    for run_id in sorted(all_ids):
        if run_id == args.run_id:
            continue
        try:
            other = load_manifest(run_id, touch=False)
        except (Operational, TrustFailure):
            others.append(run_id)          # unresolvable: assume it counts
            continue
        if other.get("repo") and hook_target(other) == target:
            others.append(run_id)
    if others:
        raise Operational(
            "REFUSED",
            "%s is still active against the same hook (%s); removing it would leave "
            "those runs registered but ungated. Clear them first, or use: "
            "plan-guard.py release --run-id %s"
            % (", ".join(others), target, args.run_id),
            {"still_active": others, "hook": str(target)},
        )

    removed = False
    if target.exists() and HOOK_MARKER in target.read_text(encoding="utf-8", errors="replace"):
        target.unlink()
        removed = True
    restored = False
    if removed and backup.exists():
        backup.replace(target)
        os.chmod(target, 0o755)
        restored = True
    set_active_records(repo, records)
    for extra in run_pointer_repos(man):
        if extra == repo:
            continue
        with pointer_lock(extra):
            set_active_records(
                extra, [rec for rec in active_records(extra) if rec["run_id"] != args.run_id]
            )
    ids = [rec["run_id"] for rec in records]
    return "HOOK_REMOVED", {
        "hook": str(target),
        "removed": removed,
        "restored_backup": restored,
        "still_active": ids,
    }


def _remove_worktree(repo: Path, path: Path, removed: list, kept: list, failures: list, label: str):
    if not path.is_dir():
        return True
    proc = subprocess.run(
        ["git", "-C", str(repo), "worktree", "remove", str(path)], capture_output=True, text=True
    )
    if proc.returncode != 0 and not worktree_dirt(path):
        # Everything left is a root-level tool artifact or ignored: expendable.
        proc = subprocess.run(
            ["git", "-C", str(repo), "worktree", "remove", "--force", str(path)],
            capture_output=True, text=True,
        )
    if proc.returncode == 0:
        removed.append({"worktree": str(path), "for": label})
        return True
    reason = proc.stderr.strip() or "git worktree remove failed"
    (kept if worktree_dirt(path) else failures).append(
        {"worktree": str(path), "for": label, "reason": reason}
    )
    return False


def _unintegrated(repo: Path, tip: str, base: str):
    """(commits on `tip` that `base` lacks, None), or (None, why) when git cannot
    say. Callers that delete must treat the second form as "keep"."""
    for rev in (tip, base):
        proc = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", rev + "^{commit}"],
            capture_output=True, text=True,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None, "%s is not a commit%s" % (rev, (": " + proc.stderr.strip()) if proc.stderr.strip() else "")
    proc = subprocess.run(
        ["git", "-C", str(repo), "rev-list", "--count", "%s..%s" % (base, tip)],
        capture_output=True, text=True,
    )
    out = proc.stdout.strip()
    if proc.returncode != 0 or not out.isdigit():
        return None, proc.stderr.strip() or "git rev-list gave no count"
    return int(out), None


def _head_reference(man, repo: Path) -> str:
    """What unit branches are compared against: the run head while it exists,
    else the SHA recorded when release retired it."""
    head = man.get("run_head_branch") or ""
    exists = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", "refs/heads/" + head],
        capture_output=True,
    ).returncode == 0
    if not exists and man.get("retired_run_head_sha"):
        return man["retired_run_head_sha"]
    return head


def cleanup_git_side(man, everything: bool = False) -> dict:
    """Remove worktrees and merged branches. Never raises: whatever could not
    be done is reported.

    By default only integrated units are considered. With `everything` (the run
    is ending) every unit is, and a unit's worktree and branch go only when it
    is clean (artifacts aside) and holds no commit the run head lacks.
    """
    removed, kept, failures = [], [], []
    repo = Path(man["repo"])
    head = _head_reference(man, repo)
    for uid, state in sorted((man.get("unit_state") or {}).items()):
        integrated = unit_stage(state) == "integrated"
        if not integrated and not everything:
            continue
        try:
            wt = Path(state["worktree"]) if state.get("worktree") else None
            branch = state.get("branch")
            exists = bool(branch) and bool(git(
                repo, "rev-parse", "--verify", "--quiet", "refs/heads/" + branch, check=False
            ).strip())
            tip = branch if exists else None
            if tip is None and wt and wt.is_dir():
                tip = git(wt, "rev-parse", "HEAD", check=False).strip() or None
                if not tip:
                    kept.append({"worktree": str(wt), "for": uid, "reason": "unknown: cannot read its HEAD"})
                    continue
            ahead, why = _unintegrated(repo, tip, head) if tip else (0, None)
            if ahead is None:
                reason = "unknown: %s" % why
                if wt and wt.is_dir():
                    kept.append({"worktree": str(wt), "for": uid, "reason": reason})
                if exists:
                    kept.append({"branch": branch, "for": uid, "reason": reason})
                continue
            if everything:
                dirt = worktree_dirt(wt) if wt and wt.is_dir() else []
                if ahead or dirt:
                    reason = ("unintegrated_commits: %d" % ahead) if ahead else ("dirty: " + "; ".join(dirt[:5]))
                    if wt and wt.is_dir():
                        kept.append({"worktree": str(wt), "for": uid, "reason": reason})
                    if exists:
                        kept.append({"branch": branch, "for": uid, "reason": reason})
                    continue
            gone = True
            if wt:
                gone = _remove_worktree(repo, wt, removed, kept, failures, uid)
            if exists:
                if not gone:
                    kept.append({"branch": branch, "for": uid, "reason": "its worktree is still present"})
                elif ahead:
                    kept.append({"branch": branch, "for": uid, "reason": "unintegrated_commits: %d" % ahead})
                else:
                    proc = subprocess.run(
                        ["git", "-C", str(repo), "branch", "-D", branch], capture_output=True, text=True
                    )
                    if proc.returncode == 0:
                        removed.append({"branch": branch, "for": uid})
                    else:
                        failures.append({"branch": branch, "for": uid, "reason": proc.stderr.strip()})
        except Exception as exc:  # reported, never raised
            failures.append({"unit": uid, "reason": str(exc)})
    return {"removed": removed, "kept": kept, "failures": failures}


def _fast_forward_operator(man, repo: Path):
    """(True, None) when the operator's branch was fast-forwarded, else (False, why)."""
    units = man.get("unit_state") or {}
    pending = [u for u in scoped_units(man) if unit_stage(units.get(u) or {}) != "integrated"]
    if pending:
        return False, "units not integrated: %s" % ", ".join(pending)
    original = man.get("original_branch")
    current = git(repo, "symbolic-ref", "--short", "-q", "HEAD", check=False).strip()
    if not original or current != original:
        return False, "the main checkout is on %s, not %s" % (current or "a detached HEAD", original)
    dirt = [ln for ln in git(repo, "status", "--porcelain", check=False).splitlines() if ln.strip()]
    if dirt:
        return False, "the main checkout has uncommitted or untracked files: %s" % "; ".join(dirt[:3])
    proc = subprocess.run(
        ["git", "-C", str(repo), "merge", "--ff-only", man["run_head_branch"]],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        return False, "fast-forward refused: %s" % proc.stderr.strip()
    return True, None


def teams_release(man) -> dict:
    """The git side of releasing a Teams run. Never raises."""
    out = {"cleanup": None, "run_head_branch": man.get("run_head_branch"),
           "operator_branch_fast_forwarded": False, "failures": []}
    try:
        out["cleanup"] = cleanup_git_side(man, everything=True)
        out["failures"].extend(out["cleanup"]["failures"])
        repo = Path(man["repo"])
        head = man["run_head_branch"]
        head_alive = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", "refs/heads/" + head],
            capture_output=True,
        ).returncode == 0
        ok, why = _fast_forward_operator(man, repo) if head_alive else (False, None)
        out["operator_branch_fast_forwarded"] = ok
        retire = ok
        if not head_alive:
            out["head_removed"] = True
        elif not ok:
            out["head_kept"] = why
            original = man.get("original_branch")
            if original:
                ahead, reason = _unintegrated(repo, head, original)
                if ahead == 0:
                    retire = True
                elif ahead is None:
                    out["head_kept"] = "%s; unknown: %s" % (out["head_kept"], reason)
        if retire:
            removed, kept, failures = [], [], []
            final = git(repo, "rev-parse", "--verify", "--quiet", head + "^{commit}", check=False).strip()
            if not final:
                out["head_kept"] = "cannot resolve the run head commit"
            elif _remove_worktree(repo, Path(man["head_worktree"]), removed, kept, failures, "head"):
                man["retired_run_head_sha"] = final
                subprocess.run(
                    ["git", "-C", str(repo), "branch", "-D", head], capture_output=True, text=True
                )
                out["head_removed"] = True
                out.pop("head_kept", None)
                try:
                    worktrees_dir(repo, man["run_id"]).rmdir()
                except OSError:
                    pass
            else:
                out["head_kept"] = "head worktree removal failed"
            out["failures"].extend(failures + kept)
    except Exception as exc:  # reported, never raised
        out["failures"].append({"reason": str(exc)})
    return out


BRIEF_SKILL_SECTIONS = (
    "# No stubs, no shortcuts, no future-pass deferrals",
    "# Test discipline",
)
REPORT_KINDS = ("candidate", "review", "integrate-ready", "failure")
REPORT_ROLES = ("builder", "reviewer")
INFO_ACTIONS = ("arm-watchdog", "settle", "escalate")
WATCHDOG_MARGIN_SECONDS = 60


def ts_epoch(ts) -> float:
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except (TypeError, ValueError):
        return 0.0


def epoch_iso(epoch) -> str:
    return datetime.fromtimestamp(float(epoch), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def escalate_unit(man, unit: str, because: str) -> None:
    """Walk the shortest legal path to `escalated` and record why."""
    state = unit_state(man, unit)
    start = unit_stage(state)
    if start == "escalated":
        return
    paths = {start: [start]}
    queue = [start]
    while queue:
        node = queue.pop(0)
        for nxt in TRANSITIONS.get(node, ()):
            if nxt not in paths:
                paths[nxt] = paths[node] + [nxt]
                queue.append(nxt)
    if "escalated" not in paths:
        append_log(man["run_id"], "note", "%s cannot escalate from %s" % (unit, start), unit=unit, because=because)
        return
    for stage in paths["escalated"][1:]:
        transition(man, unit, stage, because)
    state["escalation_reason"] = because


REMOVAL_RUNNER_KEYS = ("removable", "kept", "flagged", "exempt", "unreached", "elapsed_seconds", "overrun_seconds")


def lift_removal_data(doc) -> None:
    """Accept the removal runner's leg as it prints it: its summary sits at the top level,
    so lift it into `data`, and give it the empty findings the runner does not print."""
    legs = doc.get("legs") if isinstance(doc, dict) else None
    if not isinstance(legs, list) or not all(isinstance(leg, dict) for leg in legs):
        return
    for leg in legs:
        if leg.get("kind") == "removal":
            if "data" not in leg:
                lifted = {k: leg[k] for k in REMOVAL_RUNNER_KEYS if k in leg}
                if lifted:
                    leg["data"] = lifted
            leg.setdefault("findings", [])


QUALITY_KINDS = ("mutation", "dry", "crap", "removal", "acceptance")
ADVISORY_KINDS = ("dry", "removal")
QUALITY_STATUSES = ("ran", "partial", "skipped", "restored", "pass", "fail")
PASS_FAIL_KINDS = ("acceptance",)


def _is_count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


DRY_CLASSES = ("test-test", "production")


def _valid_dry_span(span) -> bool:
    return (isinstance(span, dict) and isinstance(span.get("file"), str) and span["file"]
            and all(isinstance(span.get(k), int) and not isinstance(span.get(k), bool) for k in ("start", "end"))
            and 1 <= span["start"] <= span["end"])


def _valid_dry_pair(pair) -> bool:
    return (isinstance(pair, dict) and pair.get("class") in DRY_CLASSES
            and _valid_dry_span(pair.get("a")) and _valid_dry_span(pair.get("b"))
            and isinstance(pair.get("score"), (int, float)) and not isinstance(pair.get("score"), bool)
            and 0 <= pair["score"] <= 1)


def _validate_leg_data(i: int, kind, data: dict) -> list:
    """The shapes of the raw runner results the controller applies thresholds to."""
    errors = []
    if kind == "mutation":
        if "killed" in data and not _is_count(data["killed"]):
            errors.append("legs[%d].data.killed must be a non-negative integer" % i)
        for key in ("survived", "uncovered"):
            sites = data.get(key, [])
            if not isinstance(sites, list) or not all(
                isinstance(s, dict) and isinstance(s.get("file"), str) and s["file"]
                and isinstance(s.get("line"), int) and not isinstance(s.get("line"), bool)
                and isinstance(s.get("description"), str) and s["description"]
                for s in sites
            ):
                errors.append("legs[%d].data.%s must be a list of {file, line, description}" % (i, key))
        unreached = data.get("unreached", [])
        if not isinstance(unreached, list) or not all(isinstance(s, str) for s in unreached):
            errors.append("legs[%d].data.unreached must be a list of site strings" % i)
        overrun = data.get("overrun_seconds")
        if overrun is not None and (isinstance(overrun, bool) or not isinstance(overrun, (int, float)) or overrun < 0):
            errors.append("legs[%d].data.overrun_seconds must be a non-negative number" % i)
    elif kind == "dry":
        pairs = data.get("pairs", [])
        if not isinstance(pairs, list) or not all(_valid_dry_pair(p) for p in pairs):
            errors.append(
                "legs[%d].data.pairs must be a list of {class: test-test|production, a: {file, start, end}, "
                "b: {file, start, end}, score: 0..1}" % i)
    elif kind == "removal":
        for key in ("removable", "unreached"):
            ids = data.get(key, [])
            if not isinstance(ids, list) or not all(isinstance(s, str) and s for s in ids):
                errors.append("legs[%d].data.%s must be a list of test ids" % (i, key))
        for key, field in (("kept", "lost"), ("flagged", "reason"), ("exempt", "reason")):
            items = data.get(key, [])
            if not isinstance(items, list) or not all(
                isinstance(s, dict) and isinstance(s.get("candidate"), str) and s["candidate"]
                and (key == "kept" and isinstance(s.get(field), list) or key != "kept" and isinstance(s.get(field), str))
                for s in items
            ):
                errors.append("legs[%d].data.%s must be a list of {candidate, %s}" % (i, key, field))
    elif kind == "acceptance":
        exit_code = data.get("exit_code")
        if exit_code is not None and (isinstance(exit_code, bool) or not isinstance(exit_code, int)):
            errors.append("legs[%d].data.exit_code must be an integer or null" % i)
        if "output_tail" in data and not isinstance(data["output_tail"], str):
            errors.append("legs[%d].data.output_tail must be text" % i)
    elif kind == "crap":
        funcs = data.get("functions", [])
        if not isinstance(funcs, list) or not all(
            isinstance(f, dict) and isinstance(f.get("file"), str) and f["file"]
            and isinstance(f.get("name"), str) and f["name"] and _is_count(f.get("complexity"))
            and (f.get("score") is None
                 or (isinstance(f["score"], (int, float)) and not isinstance(f["score"], bool) and f["score"] >= 0))
            for f in funcs
        ):
            errors.append("legs[%d].data.functions must be a list of {file, name, complexity, score|null}" % i)
    return errors


def validate_quality(doc, require_sha: bool = True) -> list:
    if not isinstance(doc, dict):
        return ["quality file must be a JSON object"]
    errors = []
    if require_sha and (not isinstance(doc.get("sha"), str) or not doc.get("sha")):
        errors.append("sha: non-empty string required")
    elif not require_sha and doc.get("sha") is not None and not isinstance(doc.get("sha"), str):
        errors.append("sha must be a string")
    equivalents = doc.get("equivalents", [])
    if not isinstance(equivalents, list) or not all(
        isinstance(e, dict) and isinstance(e.get("site"), str) and e["site"].strip()
        and isinstance(e.get("reason"), str) and e["reason"].strip()
        for e in equivalents
    ):
        errors.append("equivalents must be a list of {site: \"file:line original -> mutant\", reason}")
    legs = doc.get("legs")
    if not isinstance(legs, list) or not legs:
        return errors + ["legs: non-empty list required (one entry per leg; status skipped with a reason when a leg cannot run)"]
    for i, leg in enumerate(legs):
        if not isinstance(leg, dict):
            errors.append("legs[%d]: object required" % i)
            continue
        if leg.get("kind") not in QUALITY_KINDS:
            errors.append("legs[%d].kind must be one of %s" % (i, "|".join(QUALITY_KINDS)))
        if leg.get("status") not in QUALITY_STATUSES:
            errors.append("legs[%d].status must be one of %s" % (i, "|".join(QUALITY_STATUSES)))
        elif leg["status"] in ("pass", "fail") and leg.get("kind") not in PASS_FAIL_KINDS:
            errors.append("legs[%d].status %s belongs to the %s leg only" % (i, leg["status"], "|".join(PASS_FAIL_KINDS)))
        if leg.get("reason") is not None and not isinstance(leg.get("reason"), str):
            errors.append("legs[%d].reason must be a string or null" % i)
        elif leg.get("status") == "skipped" and not (leg.get("reason") or "").strip():
            errors.append("legs[%d]: a skipped leg needs a non-empty reason" % i)
        if "data" in leg and not isinstance(leg["data"], dict):
            errors.append("legs[%d].data must be an object" % i)
        elif isinstance(leg.get("data"), dict):
            errors += _validate_leg_data(i, leg.get("kind"), leg["data"])
        items = leg.get("findings")
        if not isinstance(items, list):
            errors.append("legs[%d].findings must be a list" % i)
            continue
        for j, item in enumerate(items):
            if not isinstance(item, dict) or not isinstance(item.get("title"), str) or not item["title"].strip():
                errors.append("legs[%d].findings[%d] needs a non-empty title" % (i, j))
            elif item.get("severity") not in SEVERITIES:
                errors.append("legs[%d].findings[%d].severity must be one of %s" % (i, j, ", ".join(SEVERITIES)))
            elif item.get("file") is not None and not isinstance(item.get("file"), str):
                errors.append("legs[%d].findings[%d].file must be a string" % (i, j))
            elif leg.get("kind") in ADVISORY_KINDS and finding_is_blocking(item):
                errors.append("legs[%d].findings[%d]: a %s leg's findings are low; %s never gates"
                              % (i, j, leg["kind"], leg["kind"]))
    return errors


def _norm_site(text) -> str:
    return " ".join(str(text).split())


def _finding(severity: str, title: str, file=None, key=None, **extra) -> dict:
    item = {"severity": severity, "title": title, "file": file, "key": key or title}
    item.update(extra)
    return item


def _site_list(sites, limit: int = 5) -> str:
    shown = "; ".join(sites[:limit])
    return shown + ("; and %d more" % (len(sites) - limit) if len(sites) > limit else "")


def _judge_mutation(leg, rigor: str, threshold: int, declared: dict):
    """(status, reason, findings, summary) for one mutation leg carrying raw data."""
    data = leg["data"]
    killed = data.get("killed", 0)
    survivors = [dict(s, uncovered=False) for s in data.get("survived", [])] + [
        dict(s, uncovered=True) for s in data.get("uncovered", [])
    ]
    unreached = data.get("unreached", [])
    reached = killed + len(survivors)
    if rigor == "trivial":
        return "skipped", "rigor is trivial: mutation is skipped", [], {}
    if reached == 0:
        return "skipped", "no mutation sites were reached", [], {
            "unreached": list(unreached), "overrun_seconds": data.get("overrun_seconds")}
    live, equivalent = [], []
    for s in survivors:
        s["site"] = _norm_site("%s:%d %s" % (s["file"], s["line"], s["description"]))
    names = Counter(s["site"] for s in survivors)
    for s in survivors:
        # a declared equivalent names one mutant: a name two survivors share cannot tell which, so it excuses neither
        (equivalent if s["site"] in declared and names[s["site"]] == 1 else live).append(s)
    shared = sorted(site for site, n in names.items() if n > 1 and site in declared)
    effective = reached - len(equivalent)
    rate = round(100.0 * killed / effective, 1) if effective else 100.0
    summary = {
        "rigor": rigor, "killed": killed, "survivors": [s["site"] for s in live],
        "equivalents": [s["site"] for s in equivalent], "reached": reached,
        "kill_rate": rate, "unreached": list(unreached), "overrun_seconds": data.get("overrun_seconds"),
    }
    for key in ("skipped_arid", "skipped_per_line_cap"):
        if key in data:
            summary[key] = data[key]
    findings = []
    for site in shared:
        findings.append(_finding(
            "high", "Equivalent declared for a site %d surviving mutants share: %s. It cannot say which one is equivalent, "
            "so it excuses none; the mutation adapter must name each mutant apart" % (names[site], site),
            site.split(":", 1)[0], key="mutant name shared: " + site))
    if rigor == "critical":
        for s in live:
            findings.append(_finding(
                "high", "Surviving mutant%s: %s" % (" (no test covers it)" if s["uncovered"] else "", s["site"]),
                s["file"], key="mutant: " + s["site"]))
        if leg["status"] == "partial" and not live and unreached:
            # time box: every reached site is killed or declared equivalent and the rest is listed, so the gap is recorded, not blocking
            findings.append(_finding(
                "low",
                "%d sites not measured in the time box: %s" % (len(unreached), _site_list(unreached)),
                key="mutation sites not measured"))
        elif leg["status"] == "partial":
            findings.append(_finding(
                "high",
                "Partial mutation run under critical rigor: %d site(s) not reached%s. Narrow the test "
                "command or raise the budget; lowering the rigor is a logged decision for the Lead"
                % (len(unreached), (": " + _site_list(unreached)) if unreached else ""),
                key="mutation partial run"))
    elif live and killed * 100 < threshold * effective:
        # Below the threshold under normal rigor it is reported, not blocking: only critical code is held to it.
        findings.append(_finding(
            "low",
            "Mutation kill rate %s%% is below the %d%% threshold; %d survivor(s): %s"
            % (rate, threshold, len(live), _site_list([s["site"] for s in live])),
            key="mutation kill rate below threshold"))
    return leg["status"], leg.get("reason"), findings, summary


def _span_text(span) -> str:
    return "%s:%d-%d" % (span["file"], span["start"], span["end"])


def _judge_dry(leg, threshold: float):
    """(status, reason, findings, summary) for one dry leg carrying raw pairs (KTD25).
    A pair is a candidate, never a gate: every finding is low."""
    pairs = [p for p in leg["data"].get("pairs", []) if p["score"] >= threshold]
    findings, removal_candidates = [], []
    for pair in pairs:
        a, b = _span_text(pair["a"]), _span_text(pair["b"])
        key = "dry %s: %s ~ %s" % (pair["class"], a, b)
        if pair["class"] == "test-test":
            removal_candidates.append({"a": a, "b": b, "score": pair["score"]})
            findings.append(_finding(
                "low", "Near-duplicate tests (score %s): %s and %s; run the removal check on one, or extract a shared "
                "fixture" % (pair["score"], a, b), pair["a"]["file"], key=key))
        else:
            findings.append(_finding(
                "low", "New code duplicates existing code (score %s): %s and %s; reuse the helper or record why not"
                % (pair["score"], a, b), pair["a"]["file"], key=key))
    if any(f["severity"] != "low" for f in findings):
        raise RuntimeError("a dry finding must never block")
    summary = {"pairs": len(pairs), "test_pairs": len(removal_candidates),
               "production_pairs": len(pairs) - len(removal_candidates), "threshold": threshold,
               "removal_candidates": removal_candidates}
    return leg["status"], leg.get("reason"), findings, summary


def _judge_removal(leg):
    """(status, reason, findings, summary) for one removal leg (KTD7). It is informational:
    a candidate the check could not decide is low severity, and the verdicts are recorded."""
    data = leg["data"]
    findings = []
    for item in data.get("flagged", []):
        findings.append(_finding(
            "low", "Removal check could not decide %s: %s; keep it or settle it by hand" % (item["candidate"], item["reason"]),
            key="removal flagged: %s" % item["candidate"]))
    for ident in data.get("unreached", []):
        findings.append(_finding(
            "low", "Removal check did not reach %s within its budget; keep it" % ident, key="removal unreached: %s" % ident))
    summary = {"removable": list(data.get("removable", [])), "kept": [k["candidate"] for k in data.get("kept", [])],
               "exempt": [e["candidate"] for e in data.get("exempt", [])],
               "flagged": [f["candidate"] for f in data.get("flagged", [])], "unreached": list(data.get("unreached", []))}
    return leg["status"], leg.get("reason"), findings, summary


def _judge_crap(leg, threshold: int, fix_max: int, rigor=None):
    """A breach blocks under critical rigor and is reported (low) otherwise."""
    functions = leg["data"].get("functions", [])
    if not functions:
        return "skipped", "no changed functions were scored", [], {}
    findings, breaches = [], 0
    for f in functions:
        where = "%s:%s" % (f["file"], f["name"])
        if f.get("score") is None:
            findings.append(_finding(
                "low", "CRAP score is N/A for %s (complexity %d); coverage could not be attributed" % (where, f["complexity"]),
                f["file"], key="crap n/a: " + where))
        elif f["score"] > threshold:
            breaches += 1
            fix = ("simplify or split the function; adding tests also qualifies because its complexity is at or below %d" % fix_max
                   if f["complexity"] <= fix_max else "simplify or split the function; tests alone cannot bring it down")
            findings.append(_finding(
                "high" if rigor == "critical" else "low", "CRAP score %s exceeds %d for %s (complexity %d): %s" % (f["score"], threshold, where, f["complexity"], fix),
                f["file"], key="crap: " + where))
    return leg["status"], leg.get("reason"), findings, {"functions": len(functions), "breaches": breaches, "threshold": threshold}


def _tail_lines(text, count: int) -> str:
    lines = [ln for ln in str(text or "").splitlines() if ln.strip()]
    return " / ".join(lines[-count:])


def _judge_acceptance(leg, rigor, repo: Path):
    """(status, reason, findings, summary) for the acceptance leg: the project's own command
    ran the unit's real entry points on realistic data. Failing it blocks; not having one
    blocks too, unless the unit is trivial or the project states why it has none."""
    data = leg.get("data") or {}
    status, reason = leg["status"], leg.get("reason")
    summary = {"command": data.get("command"), "exit_code": data.get("exit_code"), "seconds": data.get("seconds")}
    failed = status == "fail" or (status == "pass" and data.get("exit_code") not in (None, 0))
    if failed:
        code = data.get("exit_code")
        how = "exit %s" % code if code is not None else (reason or "no exit code")
        return "fail", reason, [_finding(
            "high", "acceptance failed (%s): %s" % (how, _tail_lines(data.get("output_tail"), 5) or "no output"),
            key="acceptance")], summary
    if status == "skipped":
        excused = rigor == "trivial" or (read_repo_config(repo).get(ACCEPTANCE_GAP_KEY) or "").strip()
        return "skipped", reason, [_finding(
            "low" if excused else "high",
            "acceptance did not run (%s): set %s in %s to a command that runs the unit's real entry "
            "points on realistic data and checks the project's budgets%s"
            % (reason, ACCEPTANCE_COMMAND_KEY, CONFIG_REL,
               "" if excused else "; or, if this project has none, state why as %s" % ACCEPTANCE_GAP_KEY),
            key="acceptance gap")], summary
    return status, reason, [], summary


# A mutation leg skipped for one of these reasons did not measure the code: the
# tooling was missing, not the need. Units measured before an adapter existed
# recorded "unsupported language" and were accepted as skipped.
MUTATION_GAP_RE = re.compile(
    r"unsupported language|adapter cannot run|is not installed|coverage tooling missing", re.I)
MUTATION_GAP_KEY = "MUTATION_GAP_REASON"


def mutation_gap(kind, status, reason, rigor, repo: Path):
    """A blocking finding (low under normal rigor: reported, not blocking) for a mutation
    leg skipped for missing tooling, unless the unit is trivial or the project states
    MUTATION_GAP_REASON; else None."""
    if kind != "mutation" or status != "skipped" or (rigor or {}).get("level") == "trivial":
        return None
    if not MUTATION_GAP_RE.search(reason or ""):
        return None
    if (read_repo_config(repo).get(MUTATION_GAP_KEY) or "").strip():
        return None
    return _finding(
        "low" if (rigor or {}).get("level") == "normal" else "high",
        "mutation did not run (%s): the changed code is not mutation-tested. Install the tool or add a "
        "mutation adapter for the language, then measure again; or, if this project cannot be "
        "mutation-tested, state why as %s in %s" % (reason, MUTATION_GAP_KEY, CONFIG_REL),
        key="mutation gap: " + (reason or ""))


def quality_limits(repo: Path) -> dict:
    """Every quality bar, read together so a bad spelling anywhere refuses first."""
    return {
        KILL_THRESHOLD_KEY: kill_threshold(repo)[0],
        MUTATION_BUDGET_KEY: mutation_budget(repo)[0],
        QUALITY_ROUNDS_KEY: quality_cap(repo)[0],
        CRAP_KEY: crap_threshold(repo)[0],
        CRAP_FIX_KEY: crap_fix_complexity(repo)[0],
        DRY_KEY: dry_threshold(repo)[0],
    }


def apply_quality(man, unit: str, state, sha, doc):
    """Judge one quality file and record one round per leg, at one SHA.

    The single home of KTD2: ingest's candidate report and the `quality`
    command both land here. Returns (word, detail); the caller saves the
    manifest and routes the unit. Nothing is recorded when a bar is
    misspelled or a mutation leg needs a rigor nobody recorded.
    """
    repo = Path(man["repo"])
    limits = quality_limits(repo)
    rigor = state.get("rigor")
    declared = {_norm_site(e["site"]): e["reason"] for e in doc.get("equivalents", [])}
    judged = []
    for leg in doc["legs"]:
        kind = leg["kind"]
        if kind == "mutation" and "data" in leg and not rigor:
            raise Operational(
                "NOT_FOUND",
                "no rigor is recorded for %s; mutation results are judged against it: plan-guard.py rigor "
                "--run-id %s --unit %s --level critical|normal|trivial --reason \"<why>\""
                % (unit, man["run_id"], unit),
                {"unit": unit, "missing": "rigor"},
            )
        status, reason, findings, summary = leg["status"], leg.get("reason"), leg["findings"], {}
        if kind == "mutation" and (("data" in leg) or (rigor or {}).get("level") == "trivial"):
            if (rigor or {}).get("level") == "trivial" and "data" not in leg:
                status, reason, findings = "skipped", "rigor is trivial: mutation is skipped", []
            else:
                status, reason, findings, summary = _judge_mutation(
                    leg, rigor["level"], limits[KILL_THRESHOLD_KEY], declared)
        elif kind == "dry" and "data" in leg:
            status, reason, findings, summary = _judge_dry(leg, limits[DRY_KEY])
        elif kind == "removal" and "data" in leg:
            status, reason, findings, summary = _judge_removal(leg)
        elif kind == "crap" and "data" in leg:
            status, reason, findings, summary = _judge_crap(
                leg, limits[CRAP_KEY], limits[CRAP_FIX_KEY], (rigor or {}).get("level"))
        elif kind == "acceptance":
            status, reason, findings, summary = _judge_acceptance(leg, (rigor or {}).get("level"), repo)
        if status == "skipped" and leg["status"] != "skipped":
            findings = []
        gap = mutation_gap(kind, status, reason, rigor, repo)
        if gap:
            findings = [gap]
        judged.append((kind, status, reason, findings, summary))

    cap = limits[QUALITY_ROUNDS_KEY]
    rounds = state.setdefault("quality_rounds", [])
    summaries, blocking, residual, skipped = [], [], [], []
    escalate = repeating = False
    for kind, status, reason, findings, summary in judged:
        same = [r for r in rounds if r["kind"] == kind]
        previous = same[-1] if same else {}
        block = [f for f in findings if finding_is_blocking(f)]
        fps = sorted({fingerprint_text(f.get("key") or f["title"], f.get("file")) for f in block})
        repeated = sorted(set(previous.get("fingerprints") or []) & set(fps))
        streak = (previous.get("repeat_streak", 0) + 1) if repeated else 0
        round_no = len(same) + 1
        rounds.append({
            "kind": kind, "sha": sha, "status": status, "reason": reason, "round": round_no,
            "findings": [{k: v for k, v in f.items()} for f in findings],
            "fingerprints": fps, "repeated": repeated, "repeat_streak": streak, "summary": summary,
            "removal_candidates": summary.get("removal_candidates", []),
        })
        blocking += [dict(f, kind=kind) for f in block]
        residual += [{"kind": kind, "severity": f["severity"], "title": f["title"], "file": f.get("file")}
                     for f in findings if not finding_is_blocking(f)]
        if status == "skipped":
            skipped.append({"kind": kind, "reason": reason})
        escalate = escalate or (bool(block) and round_no > cap)
        repeating = repeating or bool(repeated)
        summaries.append({"kind": kind, "round": round_no, "status": status, "reason": reason,
                          "blocking": len(block), "summary": summary})
    for site, why in declared.items():
        matched = any(site in (s.get("summary") or {}).get("equivalents", []) for s in summaries)
        append_log(
            man["run_id"], "decision", "equivalent mutant declared on %s: %s" % (unit, site),
            unit=unit, because="%s (%s)" % (why, "matched a survivor" if matched else "matched no survivor in this run"))
    if blocking:
        word = "ESCALATE" if escalate else ("REPEATING" if repeating else "QUALITY_FINDINGS")
    elif all(s["status"] == "skipped" for s in summaries):
        word = "QUALITY_SKIPPED"
    else:
        word = "QUALITY_CLEAR"
    detail = {"unit": unit, "sha": sha, "rounds": summaries, "blocking": [
        {"kind": f["kind"], "severity": f["severity"], "title": f["title"], "file": f.get("file")} for f in blocking],
        "residual": residual, "skipped": skipped, "quality_cap": cap}
    return word, detail


def route_quality(man, unit: str, state, sha, word: str, blocking: list) -> None:
    """On the Teams tier a candidate with a blocking quality finding goes straight back to
    its builder as a fix; no reviewer is spent on it (KTD33)."""
    if not blocking:
        return
    _fix_context(
        state, "quality", sha=sha,
        findings=[{"kind": f["kind"], "severity": f["severity"], "title": f["title"], "file": f.get("file")}
                  for f in blocking],
    )
    if unit_stage(state) == "candidate":
        transition(man, unit, "fixing", "quality round has %d blocking finding(s)" % len(blocking))
    if word == "ESCALATE":
        escalate_unit(man, unit, "quality rounds past the cap")


def cmd_rigor(args):
    man = load_manifest(args.run_id)
    if args.unit not in man.get("units", {}):
        raise Operational(
            "NOT_FOUND",
            "%s is not a unit in %s; known units: %s"
            % (args.unit, man["plan_rel"], ", ".join(sorted(man.get("units", {}))) or "none"),
        )
    if args.level not in RIGOR_LEVELS:
        raise Operational("REFUSED", "rigor must be one of %s, got %r" % (", ".join(RIGOR_LEVELS), args.level))
    if not (args.reason or "").strip():
        raise Operational("REFUSED", "rigor needs --reason: the logged reason is how the choice gets challenged")
    state = unit_state(man, args.unit)
    previous = (state.get("rigor") or {}).get("level")
    state["rigor"] = {"level": args.level, "reason": args.reason.strip(), "ts": now_ts()}
    save_manifest(man)
    append_log(
        args.run_id, "decision", "rigor of %s is %s" % (args.unit, args.level),
        unit=args.unit,
        because=args.reason.strip() + ("; was %s" % previous if previous and previous != args.level else ""),
    )
    return "RIGOR_RECORDED", {"unit": args.unit, "level": args.level, "previous": previous}


def require_equip(repo: Path):
    return boolean_conf(repo, REQUIRE_EQUIP_KEY, DEFAULT_REQUIRE_EQUIP)


def driver_alert_minutes(repo: Path):
    return positive_int_conf(repo, DRIVER_ALERT_KEY, DEFAULT_DRIVER_ALERT_MINUTES)


def tool_setting(repo: Path, key: str) -> str:
    """A setting the `tools/bin` helpers read: the environment wins, even when
    set to empty, else .plan-guard.conf (the rule of tools/bin/_conf.sh)."""
    if key in os.environ:
        return os.environ[key].strip()
    return (read_repo_config(repo).get(key) or "").strip()


def cpu_pool_dir(repo: Path) -> Path:
    """The pool directory `tools/bin/cpu` uses when run in `repo`."""
    configured = tool_setting(repo, CPU_POOL_DIR_KEY)
    if configured:
        return Path(configured)
    return Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp") / ("ship-cpu-%d" % os.getuid())


def quality_run_command() -> list:
    """The `quality-run.py` shipped beside this script, or the test-only stand-in."""
    override = os.environ.get(QUALITY_CMD_ENV)
    if override:
        return [override]
    return [sys.executable, str(Path(__file__).resolve().parent / "quality-run.py")]


def _leg_errors(leg) -> list:
    if not isinstance(leg, dict):
        return ["a leg is not an object"]
    errors = []
    if not isinstance(leg.get("leg"), str) or not leg["leg"]:
        errors.append("a leg has no name")
    for key in ("template", "command"):
        if leg.get(key) is not None and not isinstance(leg.get(key), str):
            errors.append("leg %s: %s is neither text nor null" % (leg.get("leg"), key))
    for key in ("source", "why"):
        if not isinstance(leg.get(key), str):
            errors.append("leg %s: %s is not text" % (leg.get("leg"), key))
    if leg.get("selection") not in LEG_SELECTIONS:
        errors.append("leg %s: selection %r is not one of %s" % (leg.get("leg"), leg.get("selection"), ", ".join(LEG_SELECTIONS)))
    return errors


def read_quality_commands(man, samples):
    """(doc, None) from `quality-run.py commands` for the run's repo and plan,
    or (None, why it could not be read)."""
    repo = Path(man["repo"])
    cmd = quality_run_command() + ["commands", "--repo", str(repo), "--plan", str(plan_abs(man))]
    for sample in samples:
        cmd += ["--sample", sample]
    shown = " ".join(shlex.quote(part) for part in cmd)
    try:
        proc = subprocess.run(
            cmd, cwd=str(repo), capture_output=True, text=True,
            timeout=QUALITY_COMMANDS_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, "%s could not run (%s)" % (shown, exc)
    lines = proc.stdout.splitlines()
    if proc.returncode != 0 or not lines or lines[0].strip() != "COMMANDS":
        why = (proc.stderr.strip().splitlines() or lines or ["no message"])[-1]
        return None, "%s exited %d with %r instead of COMMANDS (%s)" % (
            shown, proc.returncode, (lines or [""])[0][:80], why[:300])
    try:
        doc = json.loads(lines[1]) if len(lines) > 1 else None
    except ValueError:
        doc = None
    if not isinstance(doc, dict) or not isinstance(doc.get("legs"), list) or not doc["legs"]:
        return None, "%s printed no JSON object with a non-empty \"legs\" list after COMMANDS" % shown
    errors = [e for leg in doc["legs"] for e in _leg_errors(leg)]
    if not re.match(r"^[0-9a-f]{64}$", str(doc.get("settings_digest") or "")):
        errors.append("settings_digest is not a sha256 hex digest")
    if errors:
        return None, "%s printed a malformed answer: %s" % (shown, "; ".join(errors[:4]))
    return doc, None


def _leg_line(leg) -> str:
    return "%s: %s   [selection %s, source %s]" % (
        leg["leg"], leg["command"] if leg["command"] is not None else "(no command)",
        leg["selection"], leg["source"])


def narrow_leg_fix(leg) -> str:
    key, placeholder = LEG_TEMPLATE_KEYS.get(leg["leg"], ("the leg's test command key", "{file}"))
    return ("set %s in %s to a command that runs only the tests related to %s, or write %s=<why this "
            "project must run the whole suite> there" % (key, CONFIG_REL, placeholder, WHOLE_SUITE_REASON_KEY))


def measure_leg_cores(man, command: str, budget: int):
    """(cores_used, None) of one run of `command` under `cpu run --width 1`, read
    back from the pool's jobs.tsv, or (None, why it could not be measured)."""
    repo = Path(man["repo"])
    label = "%s %s %s" % (EQUIP_LABEL, man["run_id"], secrets.token_hex(4))
    logs = secure_dir(run_dir(man["run_id"]) / "equip")
    log = logs / ("measure-%s.log" % label.rsplit(" ", 1)[-1])
    cmd = cpu_command() + ["run", "--width", "1", "--label", label, "--", "bash", "-c", command]
    try:
        with open(str(log), "wb") as out:
            proc = subprocess.Popen(cmd, cwd=str(repo), stdout=out, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, start_new_session=True)
            try:
                rc = proc.wait(timeout=budget)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait()
                return None, "the mutation leg's command did not end within %ds (%s); its output is in %s" % (
                    budget, MUTATION_BUDGET_KEY, log)
    except OSError as exc:
        return None, "%s could not run (%s)" % (cmd[0], exc)
    if rc != 0:
        return None, ("the mutation leg's command exited %d on the unchanged tree; it must pass before it can "
                      "judge mutants. Its output is in %s" % (rc, log))
    jobs = cpu_pool_dir(repo) / "jobs.tsv"
    cores = None
    try:
        for row in jobs.read_text(encoding="utf-8").splitlines():
            cols = row.split("\t")
            if len(cols) >= 6 and cols[0] == label:
                cores = cols[5]
    except OSError as exc:
        return None, "%s could not be read (%s)" % (jobs, exc)
    try:
        return float(cores), None
    except (TypeError, ValueError):
        return None, "%s holds no cores_used for the job labelled %r" % (jobs, label)


def pinning_problems(repo: Path, affinity: str) -> list:
    """With CPU_AFFINITY set, the `cpu` pool must be pinned to it (`cpu status
    --json` "affinity"); otherwise every heavy job may take the whole machine."""
    if not affinity:
        return []
    status, note = cpu_status_doc(repo)
    if status is None:
        return ["%s=%s is set but the CPU pool could not be read: %s" % (CPU_AFFINITY_KEY, affinity, note)]
    pool = status.get("affinity")
    if not isinstance(pool, str):
        return ["%s=%s is set but `cpu status --json` reports no \"affinity\"; update tools/bin/cpu"
                % (CPU_AFFINITY_KEY, affinity)]
    if pool.strip() != affinity:
        return ["%s=%s is set but the CPU pool is %s; while no job holds tokens, recreate it pinned: "
                "CPU_AFFINITY=%s tools/bin/cpu reset"
                % (CPU_AFFINITY_KEY, affinity, "pinned to %s" % pool.strip() if pool.strip() else "not pinned",
                   shlex.quote(affinity))]
    return []


def cmd_equip_check(args):
    """Print the real command of every heavy quality leg, judge its test
    selection, the CPU pinning and (with --measure) its real width, and record
    the result for the `quality` gate."""
    man = load_manifest(args.run_id)
    repo = Path(man["repo"])
    samples = list(args.sample)
    missing = [s for s in samples if not (repo / s).is_file()]
    if missing:
        raise Operational(
            "REFUSED",
            "--sample must name files of %s (a file the unit changes); not found: %s" % (repo, ", ".join(missing)),
            {"missing": missing},
        )
    whole_reason = (read_repo_config(repo).get(WHOLE_SUITE_REASON_KEY) or "").strip()
    recovery = "plan-guard.py equip-check --run-id %s %s%s" % (
        args.run_id, " ".join("--sample " + shlex.quote(s) for s in samples), " --measure" if args.measure else "")
    doc, why = read_quality_commands(man, samples)
    if doc is None:
        raise Operational(
            "EQUIP_REFUSED",
            "the quality legs' commands could not be read: %s; fix it, then re-run: %s" % (why, recovery),
            {"problems": [why]},
        )
    legs = [{k: leg[k] for k in ("leg", "template", "command", "source", "selection", "why")} for leg in doc["legs"]]
    problems, accepted = [], []
    for leg in legs:
        if leg["selection"] in NARROW_SELECTIONS:
            continue
        if whole_reason:
            accepted.append(leg["leg"])
            continue
        problems.append(
            "the %s leg runs %s (selection %s: %s); %s"
            % (leg["leg"], leg["command"] if leg["command"] is not None else "its tool's default",
               leg["selection"], leg["why"], narrow_leg_fix(leg))
        )
    affinity = tool_setting(repo, CPU_AFFINITY_KEY)
    problems += pinning_problems(repo, affinity)
    measured = None
    if args.measure:
        mutation = next((leg for leg in legs if leg["leg"] == "mutation"), None)
        if problems:
            problems.append("--measure did not run: the problems above come first")
        elif mutation is None or not mutation["command"]:
            problems.append("--measure needs the mutation leg's command, and `quality-run.py commands` printed none")
        else:
            measured, why = measure_leg_cores(man, mutation["command"], mutation_budget(repo)[0])
            if why:
                problems.append(why)
            elif measured > OVER_WIDTH_FACTOR:
                problems.append(
                    "the test command uses %.2f cores on 1 token (more than %.1f): lower its workers with "
                    "SHIP_INNER_WORKERS or count them in the job width; its real width is about %d"
                    % (measured, OVER_WIDTH_FACTOR, int(math.ceil(measured))))
    acceptance = (read_repo_config(repo).get(ACCEPTANCE_COMMAND_KEY) or "").strip() or None
    detail = {"legs": legs, "settings_digest": doc["settings_digest"], "samples": samples,
              "affinity": affinity or None, "measured_cores": measured, "whole_suite_accepted": accepted,
              "acceptance": acceptance}
    lines = "\n".join(
        [_leg_line(leg) for leg in legs]
        + ["acceptance: %s" % (acceptance or "(missing: %s is not set in %s)" % (ACCEPTANCE_COMMAND_KEY, CONFIG_REL))]
    )
    if problems:
        detail["problems"] = problems
        raise Operational(
            "EQUIP_REFUSED",
            "equip-check refused:\n  %s\nthe legs as they will run:\n  %s\nfix each, then re-run: %s"
            % ("\n  ".join(problems), lines.replace("\n", "\n  "), recovery),
            detail,
        )
    for name in accepted:
        leg = next(leg for leg in legs if leg["leg"] == name)
        append_log(args.run_id, "decision", "whole-suite %s leg accepted: %s" % (name, leg["command"] or "its tool's default"),
                   because="%s in %s: %s" % (WHOLE_SUITE_REASON_KEY, CONFIG_REL, whole_reason))
    man["equip"] = dict(detail, ts=now_ts())
    save_manifest(man)
    append_log(args.run_id, "note", "equip-check passed: %s" % "; ".join(_leg_line(leg) for leg in legs),
               because="settings digest %s" % doc["settings_digest"][:12])
    return "EQUIP_OK", detail, lines


def equip_view(man) -> dict:
    """What status and audit say about the equip gate."""
    on, source = require_equip(Path(man["repo"]))
    record = man.get("equip") or {}
    view = {"gate": "on" if on else "off", "gate_source": source,
            "recorded_ts": record.get("ts"), "settings_digest": record.get("settings_digest"),
            "measured_cores": record.get("measured_cores")}
    if not on:
        view["note"] = ("%s=0 in %s: the equip gate is off; `quality` records rounds without an equip-check"
                        % (REQUIRE_EQUIP_KEY, CONFIG_REL))
    return view


def equip_gate(man, unit: str) -> None:
    """REQUIRE_EQUIP (default on): `quality` records nothing until equip-check
    passed for the run and the leg settings have not changed since."""
    repo = Path(man["repo"])
    if not require_equip(repo)[0]:
        return
    record = man.get("equip")
    samples = (record or {}).get("samples") or unit_declared(man, unit)[:1] or ["<a file the unit changes>"]
    recovery = "plan-guard.py equip-check --run-id %s %s --measure" % (
        man["run_id"], " ".join("--sample " + shlex.quote(s) for s in samples))
    if not record:
        raise Operational(
            "EQUIP_REQUIRED",
            "no equip-check is recorded for run %s: the real command of each heavy quality leg has not been "
            "printed and judged; run: %s (or set %s=0 in %s to turn the gate off)"
            % (man["run_id"], recovery, REQUIRE_EQUIP_KEY, CONFIG_REL),
            {"unit": unit, "recovery": recovery},
        )
    doc, why = read_quality_commands(man, record.get("samples") or [])
    if doc is None:
        raise Operational(
            "EQUIP_REQUIRED",
            "the quality legs' commands could not be read to compare them with the equip-check of %s: %s; fix it, "
            "then run: %s" % (record.get("ts"), why, recovery),
            {"unit": unit, "recovery": recovery},
        )
    if doc["settings_digest"] != record.get("settings_digest"):
        raise Operational(
            "EQUIP_REQUIRED",
            "the quality leg settings changed since the equip-check of %s (settings digest %s, now %s); run it "
            "again: %s" % (record.get("ts"), str(record.get("settings_digest"))[:12], doc["settings_digest"][:12], recovery),
            {"unit": unit, "recovery": recovery, "recorded_digest": record.get("settings_digest"),
             "current_digest": doc["settings_digest"]},
        )
    # The equip-check judged its samples; this unit's own files may be of another
    # language or package, whose default runs the whole suite. Judge them too.
    own = [p for p in unit_declared(man, unit) if (repo / p).is_file()]
    if own and not (read_repo_config(repo).get(WHOLE_SUITE_REASON_KEY) or "").strip():
        unit_doc, why = read_quality_commands(man, own)
        if unit_doc is None:
            raise Operational(
                "EQUIP_REQUIRED",
                "the quality legs' commands for %s's files could not be read: %s; fix it, then run: %s"
                % (unit, why, recovery),
                {"unit": unit, "recovery": recovery},
            )
        broad = [leg for leg in unit_doc["legs"] if leg["selection"] not in NARROW_SELECTIONS]
        if broad:
            raise Operational(
                "EQUIP_REQUIRED",
                "for %s's own files, %s; %s"
                % (unit, "; ".join("%s would run %s (%s)" % (leg["leg"], leg["command"] or "the tool's default",
                                                             leg["selection"]) for leg in broad),
                   narrow_leg_fix(broad[0])),
                {"unit": unit, "legs": [_leg_line(leg) for leg in broad]},
            )


def cmd_quality(args):
    """Record quality rounds for a unit's SHA; gate on blocking findings as `findings` does.

    Words: QUALITY_CLEAR, QUALITY_SKIPPED (no leg evaluated the code, R36),
    QUALITY_FINDINGS, REPEATING (same-kind blocking findings repeat the previous round of
    that kind), ESCALATE (a blocking round beyond MAX_QUALITY_ROUNDS), EQUIP_REQUIRED (no
    equip-check for the run, or the leg settings changed since; see equip_gate).
    """
    man = load_manifest(args.run_id)
    if args.unit not in (man.get("unit_state") or {}) and args.unit not in man.get("units", {}):
        raise Operational("NOT_FOUND", "%s is not a unit in %s" % (args.unit, man["plan_rel"]))
    state = unit_state(man, args.unit)
    equip_gate(man, args.unit)
    if not state.get("rigor"):
        raise Operational(
            "NOT_FOUND",
            "no rigor is recorded for %s; record it first: plan-guard.py rigor --run-id %s --unit %s "
            "--level critical|normal|trivial --reason \"<why>\"" % (args.unit, args.run_id, args.unit),
            {"unit": args.unit, "missing": "rigor"},
        )
    doc = read_json_file(Path(args.file))
    lift_removal_data(doc)
    errors = validate_quality(doc, require_sha=False)
    if errors:
        raise Operational(
            "REFUSED",
            "quality file rejected; fix it and re-run: plan-guard.py quality --run-id %s --unit %s --sha %s --file %s"
            % (args.run_id, args.unit, args.sha, args.file),
            {"errors": errors},
        )
    sha = args.sha
    if man.get("teams"):
        stage = unit_stage(state)
        if stage != "candidate":
            raise Operational(
                "REFUSED",
                "%s is in stage %s; quality results are recorded while the unit is a candidate" % (args.unit, stage),
                {"unit": args.unit, "stage": stage},
            )
        sha = require_candidate_sha(man, state, args.unit, args.sha, "the quality round")
    if doc.get("sha") and sha and not (doc["sha"].startswith(sha) or sha.startswith(doc["sha"])):
        raise Operational(
            "REFUSED",
            "the quality file measured %s, not %s" % (doc["sha"][:12], sha[:12]),
            {"unit": args.unit, "sha": sha, "file_sha": doc["sha"]},
        )
    word, detail = apply_quality(man, args.unit, state, sha, doc)
    if man.get("teams"):
        route_quality(man, args.unit, state, sha, word, detail["blocking"])
    save_manifest(man)
    if word == "ESCALATE":
        append_log(
            args.run_id, "note",
            "quality round on %s still has %d blocking finding(s) beyond the cap of %d"
            % (args.unit, len(detail["blocking"]), detail["quality_cap"]),
            unit=args.unit, because="quality round cap (%s)" % QUALITY_ROUNDS_KEY,
        )
        raise Operational(
            "ESCALATE",
            "%s still has %d blocking quality finding(s) beyond %d rounds (%s in %s); stop looping. Take the "
            "unit over, or record a decision for the finding and raise the cap"
            % (args.unit, len(detail["blocking"]), detail["quality_cap"], QUALITY_ROUNDS_KEY, CONFIG_REL),
            detail,
        )
    if word == "REPEATING":
        raise Operational(
            "REPEATING",
            "a quality round on %s repeats blocking finding(s) from the previous round of its kind; that is "
            "repetition, not iteration: do not resume the builder with the same instruction" % args.unit,
            detail,
        )
    return word, detail


def deferred_legs(repo: Path) -> set:
    raw = read_repo_config(repo).get(DEFERRED_KEY, DEFAULT_DEFERRED)
    return {k.strip() for k in raw.split(",") if k.strip()}


def deferred_problem(state, kind: str):
    """Why a deferred leg is still owed: no round, or its last round (at any sha) still blocks."""
    rounds = [r for r in state.get("quality_rounds") or [] if r["kind"] == kind]
    if not rounds:
        return "no %s round is recorded" % kind
    if rounds[-1].get("fingerprints"):
        return "the last %s round still has blocking findings" % kind
    return None


def deferred_owed(man, units) -> list:
    """Units certified while a deferred leg was owed, and what each still owes."""
    owed = []
    for unit in units:
        state = man.get("unit_state", {}).get(unit, {})
        for kind in state.get("deferred_quality") or []:
            why = deferred_problem(state, kind)
            if why:
                owed.append("%s: %s" % (unit, why))
    return owed


def quality_gate(man, state, unit: str, sha) -> None:
    """QUALITY_HARD_GATE=on (KTD9): a verdict is refused until the last review
    round and the last round of every quality kind are free of blocking findings, and each
    applicable leg has a recorded round, whatever its status."""
    repo = Path(man["repo"])
    if not hard_gate(repo)[0]:
        return
    rigor = (state.get("rigor") or {}).get("level")
    if not rigor:
        raise Operational(
            "NOT_FOUND",
            "%s is true in %s and no rigor is recorded for %s: plan-guard.py rigor --run-id %s --unit %s "
            "--level critical|normal|trivial --reason \"<why>\"" % (HARD_GATE_KEY, CONFIG_REL, unit, man["run_id"], unit),
            {"unit": unit, "missing": "rigor"},
        )
    problems = []
    reviews = state.get("review_rounds") or []
    if reviews and round_blocking(reviews[-1]):
        problems.append("the last review round still has blocking findings")
    rounds = [r for r in state.get("quality_rounds") or [] if not sha or r.get("sha") == sha]
    applicable = ["dry", "crap"] if rigor == "trivial" else ["mutation", "dry", "crap", "acceptance"]
    deferred = deferred_legs(repo)
    for kind in applicable:
        if kind not in deferred and not [r for r in rounds if r["kind"] == kind]:
            problems.append("no %s quality round is recorded%s" % (kind, " at " + sha[:12] if sha else ""))
    for kind in sorted({r["kind"] for r in rounds} - deferred):
        if [r for r in rounds if r["kind"] == kind][-1].get("fingerprints"):
            problems.append("the last %s quality round still has blocking findings" % kind)
    owed = sorted(k for k in deferred & set(applicable) if deferred_problem(state, k))
    if owed:
        state["deferred_quality"] = owed  # the area checkpoint waits for these
    else:
        state.pop("deferred_quality", None)
    if problems:
        raise Operational(
            "REFUSED",
            "%s=on: %s cannot be certified: %s" % (HARD_GATE_KEY, unit, "; ".join(problems)),
            {"unit": unit, "problems": problems},
        )


def _fix_context(state, kind: str, **fields) -> None:
    state["fix_context"] = dict(kind=kind, **fields)


def _norm(path: str) -> str:
    return path.replace("\\", "/").strip("/")


def files_overlap(a: str, b: str) -> bool:
    a, b = _norm(a), _norm(b)
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


REPORT_SCHEMAS = {
    "candidate": '"payloads": {"result": "<path to the CE implementation-result JSON>", "quality": "<path to the quality file below>"}  (sha = your branch tip; commit first, leave the worktree clean)',
    "review": '"payloads": {"findings": "<path to {\\"unit\\": ..., \\"findings\\": [...]}>", "verdict": "<path to the conformance verdict JSON; required when nothing blocks>"}  (sha = the candidate sha you reviewed)',
    "integrate-ready": '"payloads": {"verification": "<path to {\\"commands\\": [...], \\"passed\\": true|false, \\"output_tail\\": \\"...\\"}>"}  (sha = your rebased commit)',
    "failure": '"payloads": {"reason": "<what stopped you>"}  (sha = your last commit, or null)',
}


NEAR_DUPLICATE_RE = re.compile(r"near-duplicate", re.IGNORECASE)


def cmd_release(args):
    """Clear a run's lock and hook without needing a loadable manifest.

    A finished, crashed, or standalone run must never leave a lock that
    blocks unrelated commits, so this works even when the run's manifest is
    gone or corrupt: it falls back to --repo (or the cwd's git toplevel) to
    find the hook to remove.
    """
    if args.all and args.run_id:
        raise Operational(
            "REFUSED",
            "pass either --run-id <id> or --all, not both; to clear one run use: "
            "plan-guard.py release --run-id <id>",
        )
    if not args.all and not args.run_id:
        raise Operational(
            "REFUSED",
            "release needs --run-id <id> or --all; check what is active with: "
            "plan-guard.py status --run-id <id>, or clear everything for this "
            "repository with: plan-guard.py release --all --repo <path>",
        )
    if args.run_id and not RUN_ID_RE.match(args.run_id):
        raise Operational(
            "REFUSED",
            "invalid --run-id (allowed: A-Za-z0-9._- up to 128); list what is active "
            "with: plan-guard.py release --all --repo <path>",
        )

    cwd_repo = repo_toplevel(Path(args.repo).resolve() if args.repo else Path.cwd())

    pointer_reset = []
    if args.all:
        with pointer_lock(cwd_repo):
            run_ids = sorted({rec["run_id"] for rec in safe_active_records(
                cwd_repo, pointer_reset, allow_reset=args.reset_pointer)})
    else:
        run_ids = [args.run_id]

    # Every run this call writes is locked before any pointer is, in sorted
    # order, so the run-then-pointer order holds. main already holds the lock
    # of an explicit --run-id.
    with contextlib.ExitStack() as held:
        if args.all:
            for run_id in run_ids:
                held.enter_context(run_lock(run_id))
        teams_reports = {}
        for run_id in run_ids:
            try:
                man = load_manifest(run_id, touch=False)
            except (Operational, TrustFailure):
                continue
            if man.get("teams"):
                teams_reports[run_id] = teams_release(man)
                if man.get("retired_run_head_sha"):
                    save_manifest(man)
        outcome = _release_locked(args, cwd_repo, run_ids, pointer_reset)
        if teams_reports:
            outcome[1]["teams"] = teams_reports
        return outcome


def _release_locked(args, cwd_repo, run_ids, pointer_reset):
    # Clear each named run from BOTH the pointer we were aimed at and the one
    # its own manifest names. Those can differ -- a mismatched --repo, or a
    # linked worktree -- and clearing only one of them left a phantom record
    # that reported success while the repository stayed gated with no recovery.
    targets = {}          # repo toplevel -> run ids to clear from its pointer
    for run_id in run_ids:
        targets.setdefault(cwd_repo, set()).add(run_id)
        try:
            # No heartbeat: this record is about to be removed.
            man = load_manifest(run_id, touch=False)
        except (Operational, TrustFailure):
            man = None
        if man and man.get("repo"):
            targets.setdefault(Path(man["repo"]), set()).add(run_id)
            for extra in run_pointer_repos(man):
                targets.setdefault(extra, set()).add(run_id)

    # Pointer first, hook second. The reverse order left a window in which the
    # hook was gone while a record still claimed the run was active: a
    # repository that looks gated and is not.
    for repo_path, ids in sorted(targets.items(), key=lambda kv: str(kv[0])):
        with pointer_lock(repo_path):
            remaining = [
                rec for rec in safe_active_records(
                    repo_path, pointer_reset, allow_reset=args.reset_pointer)
                if rec["run_id"] not in ids
            ]
            set_active_records(repo_path, remaining)

    # Hook removal is decided per HOOK FILE, not per repository. The pointer is
    # keyed on the repo toplevel while the hook lives under the git common dir,
    # and in a linked worktree those differ -- so a survivor check keyed on the
    # repo could not see a run registered against the same hook from another
    # working tree, and deleted a live gate while reporting a clean release.
    hooks = {}            # hook path -> repo toplevel that reaches it
    for repo_path in targets:
        hooks.setdefault(hook_target({"repo": str(repo_path)}), repo_path)
    # Always consider the hook for the repository we were aimed at, even when
    # nothing was cleared from its pointer. That is what cleans up the mirror
    # state -- a hook left installed with no run registered against it -- and
    # it makes still_active report a run registered from another working tree
    # instead of silently doing nothing.
    hooks.setdefault(hook_target({"repo": str(cwd_repo)}), cwd_repo)

    all_ids, unreadable_pointers = _scan_active_run_ids()
    still_active = {}
    if unreadable_pointers:
        # Cannot know who these register, so every hook in play stays. The
        # pointers we did clear already un-gate their repositories; an
        # installed hook with no records is inert, so keeping it costs
        # nothing and disarming it could cost a live gate.
        for hook_path in hooks:
            still_active.setdefault(str(hook_path), []).append("<unreadable-pointer>")
    for run_id in sorted(all_ids):
        if run_id in run_ids:
            continue
        try:
            man = load_manifest(run_id, touch=False)
        except (Operational, TrustFailure):
            # A run we cannot resolve might be registered against any of these
            # hooks, so keep every one of them. Refusing to disarm on
            # incomplete information is the safe direction.
            for hook_path in hooks:
                still_active.setdefault(str(hook_path), []).append(run_id)
            continue
        if not man.get("repo"):
            continue
        hook_path = hook_target({"repo": man["repo"]})
        if hook_path in hooks:
            still_active.setdefault(str(hook_path), []).append(run_id)

    # A hook armed for another runs root serves runs this call cannot see: keep it.
    foreign_hooks = {}
    for hook_path, hook_repo in hooks.items():
        root = foreign_hook_root(hook_path)
        if root is not None:
            foreign_hooks[str(hook_path)] = (str(root), hook_repo)
            still_active.setdefault(str(hook_path), []).append("<runs root %s>" % root)

    hook_removed = False
    backup_restored = False
    for hook_path in hooks:
        if str(hook_path) in still_active:
            continue
        backup = hook_path.parent / "commit-msg.pre-ship-loop"
        if hook_path.exists() and HOOK_MARKER in hook_path.read_text(
            encoding="utf-8", errors="replace"
        ):
            hook_path.unlink()
            hook_removed = True
            if backup.exists():
                backup.replace(hook_path)
                os.chmod(hook_path, 0o755)
                backup_restored = True

    for run_id in run_ids:
        mark_run_collectable(run_id)
    prune_collectable_state()

    out = {
        "cleared_run_ids": run_ids,
        "hook_removed": hook_removed,
        "backup_restored": backup_restored,
        "still_active": {k: sorted(set(v)) for k, v in still_active.items()},
        "foreign_hooks": {k: root for k, (root, _) in foreign_hooks.items()},
        "pointer_reset": sorted(set(pointer_reset)),
    }
    if foreign_hooks:
        out["note"] = (
            "kept: a hook armed for another runs root keeps those runs gated; release them "
            "from that root: "
            + "; ".join(foreign_release_command(root, hook_repo) for root, hook_repo in foreign_hooks.values())
        )
    return "RELEASED", out


def cmd_hook_check(args):
    """Called by the commit-msg hook. Silent and exit 0 when no run is active."""
    try:
        repo = repo_toplevel(Path.cwd())
    except Operational:
        return 0
    # TTL only. This is the one caller where reaping can only ever turn the
    # gate off, so it must not honour the dead-pid accelerator -- see
    # reap_stale_runs.
    ids = reap_stale_runs(repo, allow_pid_reap=False)
    if not ids:
        return refuse_unregistered_worktree(repo, args.msg_file)
    if len(ids) > 1:
        sys.stderr.write(
            "plan-guard: %d active runs for this repository (%s); clear all but one "
            "with: plan-guard.py release --run-id <id>\n"
            "plan-guard: use release, not uninstall-hook: one hook file is shared by every "
            "worktree of the repository and gates the worktrees of the active runs, so "
            "removing it would leave the remaining run active but "
            "ungated, and release also works when a run's manifest is unreadable.\n"
            % (len(ids), ", ".join(ids))
        )
        return 1
    run_id = ids[0]
    try:
        # The run lock is taken before load_manifest's heartbeat takes the
        # pointer lock, the same order every other command uses. No deadlock:
        # a plan-guard command never runs `git commit` while holding a lock,
        # so a hook can only wait on a command that is itself running to
        # completion; past the wait limit the commit fails closed with BUSY.
        with run_lock(run_id):
            man = load_manifest(run_id)
    except (Operational, TrustFailure) as exc:
        sys.stderr.write("plan-guard: active run '%s' is unusable: %s\n" % (run_id, exc))
        return 1

    message = Path(args.msg_file).read_text(encoding="utf-8", errors="replace")
    units = TRAILER_UNIT_RE.findall(message)
    tokens = TRAILER_TOKEN_RE.findall(message)
    candidates = TRAILER_CANDIDATE_RE.findall(message)
    fixes = TRAILER_FIX_RE.findall(message)
    mapped = unit_for_worktree(man, repo)
    if candidates:
        return check_candidate_commit(
            man, run_id, mapped, candidates[-1], bool(units or tokens or fixes), repo
        )
    if fixes:
        if units:
            sys.stderr.write(
                "plan-guard: this commit names both a unit (%s) and a driver fix (%s); a "
                "commit carries exactly one Plan-Unit trailer\n" % (units[-1], fixes[-1])
            )
            return 1
        return check_fix_commit(run_id, fixes[-1], tokens, mapped, repo)
    if not units or not tokens:
        sys.stderr.write(
            "plan-guard: run '%s' is active, so this commit needs both trailers:\n"
            "    Plan-Unit: <U-ID>\n    Ship-Token: <token>\n"
            "%sEarn a token with a clean conformance verdict:\n"
            "    plan-guard.py verdict --run-id %s --unit <U-ID> --file <json>\n"
            "or record a deliberate exception:\n"
            "    plan-guard.py override --run-id %s --unit <U-ID> --reason \"<why>\"\n"
            "or, for a driver fix that spans units:\n"
            "    plan-guard.py fix-commit --run-id %s --reason \"<why>\" --paths-from <file>\n"
            % (
                run_id,
                "    (or, in the worktree registered for a building unit: Ship-Candidate: <U-ID>)\n"
                if mapped
                else "",
                run_id,
                run_id,
                run_id,
            )
        )
        return 1
    unit, token = units[-1], tokens[-1]
    if mapped is not None and unit != mapped:
        sys.stderr.write(
            "plan-guard: this worktree belongs to %s; a Plan-Unit/Ship-Token commit here must "
            "name %s, not %s. Another unit's token authorizes nothing in this worktree\n"
            % (mapped, mapped, unit)
        )
        return 1
    if mapped is not None and staged_outside_declared(man, mapped, repo, run_id):
        return 1
    expected = man.get("unit_state", {}).get(unit, {}).get("commit_token")
    if not expected:
        sys.stderr.write(
            "plan-guard: %s has no commit token in run '%s'; earn one with:\n"
            "    plan-guard.py verdict --run-id %s --unit %s --file <json>\n"
            % (unit, run_id, run_id, unit)
        )
        return 1
    if token != expected:
        sys.stderr.write(
            "plan-guard: Ship-Token does not match the token issued for %s; read the "
            "current one with:\n    plan-guard.py commit-token --run-id %s --unit %s\n"
            % (unit, run_id, unit)
        )
        return 1
    if staged_claim_refusal(man, unit, repo, run_id):
        return 1
    state = man["unit_state"][unit]
    if state.get("token_source") != "override":
        require_reaccept(man, repo)
        if candidate_refused(repo, state, run_id, unit):
            return 1
    return check_staged_blobs(man, run_id, unit, repo)


def candidate_refused(repo, state, run_id, unit):
    spec = candidate_spec(repo)
    # A manual commit can leave an edited or deleted config out of its index.
    # That must not switch off the check the proposed tree still requires.
    if not spec:
        indexed = git(repo, "show", ":" + CONFIG_REL, check=False)
        if parse_repo_config(repo / CONFIG_REL, indexed).get("CANDIDATE_CHECK_COMMAND", "").strip():
            sys.stderr.write("plan-guard: restore the indexed candidate command and run ship-commit\n")
            return True
    if spec and state.get("candidate_pass") != candidate_key(repo, spec):
        sys.stderr.write("plan-guard: no matching candidate pass for %s. Run ship-commit "
                         "--run-id %s --unit %s --message-file <file>\n" % (unit, run_id, unit))
        return True
    return False


def check_fix_commit(run_id: str, fix_id: str, tokens, mapped, repo: Path) -> int:
    """Accept a `Plan-Unit: FIX-<n>` commit only with that fix's token, used
    once, staging exactly the paths `fix-commit` recorded."""
    if mapped is not None:
        sys.stderr.write(
            "plan-guard: this worktree belongs to %s; a driver fix (%s) spans units, so it is "
            "committed outside any unit's worktree\n" % (mapped, fix_id)
        )
        return 1
    if not tokens:
        sys.stderr.write(
            "plan-guard: Plan-Unit: %s needs its Ship-Token; print a fix's token with:\n"
            "    plan-guard.py fix-commit --run-id %s --reason \"<why>\" --paths-from <file>\n"
            % (fix_id, run_id)
        )
        return 1
    try:
        with run_lock(run_id):
            man = load_manifest(run_id)
            fix = find_fix(man, fix_id)
            if fix is None:
                sys.stderr.write(
                    "plan-guard: run '%s' has no driver fix %s on record; record one with:\n"
                    "    plan-guard.py fix-commit --run-id %s --reason \"<why>\" --paths-from <file>\n"
                    % (run_id, fix_id, run_id)
                )
                return 1
            if tokens[-1] != fix.get("token"):
                sys.stderr.write(
                    "plan-guard: Ship-Token does not match the token recorded for %s\n" % fix_id
                )
                return 1
            if fix.get("committed_at"):
                sys.stderr.write(
                    "plan-guard: the token of %s was already used by a commit at %s; a fix "
                    "token commits once. Record the further change as a new fix: "
                    "plan-guard.py fix-commit --run-id %s ...\n"
                    % (fix_id, fix["committed_at"], run_id)
                )
                return 1
            staged = set(staged_paths(repo))
            recorded = set(fix.get("paths") or [])
            missing = sorted(recorded - staged)
            extra = sorted(staged - recorded)
            if missing or extra:
                sys.stderr.write(
                    "plan-guard: %s commits exactly the paths it recorded (%s);%s%s\n"
                    % (
                        fix_id,
                        ", ".join(sorted(recorded)),
                        " staged but not recorded: %s;" % ", ".join(extra) if extra else "",
                        " recorded but not staged: %s;" % ", ".join(missing) if missing else "",
                    )
                )
                return 1
            if not fix.get("no_candidate") and candidate_refused(repo, fix, run_id, fix_id):
                return 1
            fix["committed_at"] = now_ts()
            save_manifest(man)
    except (Operational, TrustFailure) as exc:
        sys.stderr.write("plan-guard: active run '%s' is unusable: %s\n" % (run_id, exc))
        return 1
    return 0


def staged_outside_declared(man, unit: str, repo: Path, run_id: str) -> bool:
    """Refuse (and say so) when anything staged against HEAD, deletions and both
    sides of a rename included, is outside the unit's declared files."""
    declared = unit_declared(man, unit)
    if not declared:
        sys.stderr.write(
            "plan-guard: %s declares no files, so no commit in its worktree can be certified "
            "or accepted as a candidate; declare its files in the plan and relock\n" % unit
        )
        return True
    covered = declared + own_claimed(man, unit)
    outside = [p for p in staged_paths(repo) if not _covered_by_declared(p, covered)]
    if outside:
        sys.stderr.write(
            "plan-guard: %s is staged but outside the files declared for %s (%s); a unit "
            "commits only its declared files, or files it claimed on the record: "
            "plan-guard.py claim --run-id %s --unit %s --file %s\n"
            % (", ".join(outside[:5]), unit, ", ".join(declared), run_id, unit, outside[0])
        )
        return True
    return False


def check_candidate_commit(
    man, run_id: str, mapped, unit: str, has_token: bool, repo: Path
) -> int:
    """Accept a `Ship-Candidate:` commit only in the unit's own registered
    worktree while the unit is being built or fixed (KTD21)."""
    if has_token:
        sys.stderr.write(
            "plan-guard: a Ship-Candidate commit carries no Plan-Unit or Ship-Token; only "
            "the certified commit does\n"
        )
        return 1
    if mapped is None:
        sys.stderr.write(
            "plan-guard: Ship-Candidate is accepted only in a worktree registered for a unit "
            "of run '%s'; this checkout is not one. Commit in the unit's assigned worktree, "
            "or earn a token with plan-guard.py verdict\n" % run_id
        )
        return 1
    stage = unit_stage((man.get("unit_state") or {}).get(mapped))
    if unit != mapped or stage not in ("building", "fixing"):
        sys.stderr.write(
            "plan-guard: Ship-Candidate: %s refused in the worktree of %s (stage %s); a "
            "candidate commit names the worktree's own unit while it is building or fixing\n"
            % (unit, mapped, stage)
        )
        return 1
    if staged_outside_declared(man, mapped, repo, run_id):
        return 1
    if staged_claim_refusal(man, mapped, repo, run_id, others_only=True):
        return 1
    return 0


def check_staged_baseline(man, run_id: str, unit: str, repo: Path) -> int:
    """A driven unit in its own worktree (no assignment): each declared file the
    verdict saw must be staged with the same mode and content, here or, after a
    cherry-pick, in the main checkout. Declared directories are left to audit."""
    baseline = (man.get("unit_state") or {}).get(unit, {}).get("content_baseline") or {}
    for path, seen in sorted(baseline.items()):
        if seen is None:
            continue
        staged = staged_blob_set(repo, [path]).get(path)
        if staged != seen:
            sys.stderr.write(
                "plan-guard: %s differs from what the verdict of %s saw (staged %s, reviewed "
                "%s); the token covers the reviewed content only. Re-review, then: "
                "plan-guard.py verdict --run-id %s --unit %s --file <json>\n"
                % (path, unit, staged or "absent", seen, run_id, unit)
            )
            return 1
    return 0


def check_staged_blobs(man, run_id: str, unit: str, repo: Path) -> int:
    """For an assigned unit, the staged declared files must be the certified
    blob set; refuse on the first difference, naming the file (KTD20)."""
    state = (man.get("unit_state") or {}).get(unit) or {}
    if not state.get("assignment_id"):
        return check_staged_baseline(man, run_id, unit, repo) if state.get("worktree") else 0
    if not unit_declared(man, unit):
        sys.stderr.write(
            "plan-guard: %s declares no files, so its token certifies nothing; declare its "
            "files in the plan and relock\n" % unit
        )
        return 1
    if state.get("certified_blobs") is None:
        return 0
    staged = staged_blob_set(repo, unit_declared(man, unit))
    certified = state["certified_blobs"]
    for path in sorted(set(staged) | set(certified)):
        if staged.get(path) != certified.get(path):
            sys.stderr.write(
                "plan-guard: %s differs from what the verdict certified for %s (staged %s, "
                "certified %s); the token covers the reviewed content only. Re-review the "
                "changed content, then: plan-guard.py verdict --run-id %s --unit %s --sha "
                "<sha> --file <json>\n"
                % (path, unit, staged.get(path) or "absent", certified.get(path) or "absent",
                   run_id, unit)
            )
            return 1
    return 0


def refuse_unregistered_worktree(repo: Path, msg_file: str) -> int:
    """A Ship-Candidate commit in a checkout no run registered is refused while a
    run is active against the same repository (a unit builder committed in the
    wrong place). Any other commit there is not the run's own, so it passes:
    unregistered linked worktrees, the main checkout, and unrelated repositories."""
    common = git_common_dir(repo)
    git_dir = _git_discovered(repo, "rev-parse", "--absolute-git-dir").strip()
    if not common or not git_dir:
        return 0
    message = Path(msg_file).read_text(encoding="utf-8", errors="replace")
    if not TRAILER_CANDIDATE_RE.search(message):
        return 0
    try:
        active_ids, _unreadable = _scan_active_run_ids()
    except (OSError, TrustFailure):
        return 0
    for other in sorted(active_ids):
        try:
            other_man = load_manifest(other, touch=False)
        except (Operational, TrustFailure):
            continue
        if other_man.get("repo") and git_common_dir(Path(other_man["repo"])) == common:
            sys.stderr.write(
                "plan-guard: run '%s' is active for this repository and this checkout "
                "is not registered for it, so the commit is refused. Commit in a worktree "
                "assigned with plan-guard.py assign, or release the run: plan-guard.py "
                "release --run-id %s\n" % (other, other)
            )
            return 1
    return 0


# ------------------------------------------------------------------- plumbing


def build_parser():
    parser = argparse.ArgumentParser(prog="plan-guard.py", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("preflight", help="read-only plan checks, coverage and cuts before review")
    p.add_argument("--plan", required=True)
    p.add_argument("--reviews", help="validate final review evidence without starting a build")
    p.add_argument("--test-template", action="store_true", help="print empty test plan JSON")
    p.add_argument("--test-plan", help="validate test design and forecast final wait from JSON")
    p.set_defaults(func=cmd_preflight)

    p = sub.add_parser("lock", help="hash and lock a plan for a run")
    p.add_argument("--reviews", help="specialist review JSON for the final plan")
    p.add_argument("--run-id", required=True)
    p.add_argument("--plan", required=True)
    p.add_argument("--repo")
    p.add_argument("--teams", action="store_true", help="run on the Teams tier: cut ship/<run-id>/head into its own worktree")
    p.add_argument("--only", help="with --teams: scope the run to this one unit (standalone ship-unit)")
    p.add_argument("--plan-check", help="the plan check, written against the user's request: a file with the headings %s" % ", ".join("## " + h for h in PLAN_CHECK_HEADINGS))
    p.add_argument("--approval", help="optional: the user's own words, quoted, when the user approved the plan check")
    p.add_argument("--delegation", choices=("native", "t3"), help="how agents are spawned: t3 makes a takeover and its verify review prove they ran on a provider other than the author's (default native); kept for the run")
    p.add_argument("--no-plan-check", metavar="REASON", help="lock without a plan check; the reason is logged and audit reports it as drift")
    p.set_defaults(func=cmd_lock)

    checkpoint_help = (
        "record that a finished area (every unit of it committed or removed by a relock) was tested "
        "end to end: the report file, and with CHECKPOINT=user the user's words; with CHECKPOINT=area "
        "or user, packet refuses the next area until it is recorded"
    )
    p = sub.add_parser("checkpoint", help=checkpoint_help, description=checkpoint_help)
    p.add_argument("--run-id", required=True)
    p.add_argument("--area", required=True)
    p.add_argument("--report", required=True, help="the end-to-end test report of the area (at least %d non-blank characters)" % CHECKPOINT_REPORT_MIN_CHARS)
    p.add_argument("--approval", help="the user's own words, quoted; required with CHECKPOINT=user")
    p.set_defaults(func=cmd_checkpoint)

    p = sub.add_parser("packet", help="extract one unit's brief verbatim from the plan")
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--attempt", type=int, default=1)
    p.add_argument("--wave", action="store_true")
    p.add_argument("--worktree", help="a linked worktree of the run's repository, on its own branch, that holds this unit")
    p.set_defaults(func=cmd_packet)

    findings_help = (
        "record one review round: FINDINGS_CLEAR, FINDINGS_NONBLOCKING or "
        "FINDINGS_RECORDED, or refuse with LOOP_STOP (route escalate: a takeover by a "
        "different provider, then stop) or REPEATING (route new-builder). Optional finding "
        "fields: flow (the user-visible flow or state machine), neighbor (true when "
        "the previous repair broke the code next to it)"
    )
    p = sub.add_parser("findings", help=findings_help, description=findings_help)
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--file", required=True)
    p.add_argument("--sha", help="the candidate SHA reviewed; required for an assigned unit")
    p.set_defaults(func=cmd_findings)

    spawn_help = (
        "register a review, repair, takeover or verify agent before it runs, or a design "
        "reviewer before the build (--role design, counted apart); prints "
        "SPAWNED with the counts and the reviews left before the round cap, or refuses "
        "with LOOP_STOPPED / REFUSED and the recovery"
    )
    p = sub.add_parser("spawn", help=spawn_help, description=spawn_help)
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--role", required=True, choices=SPAWN_ROLES + ("design",))
    p.add_argument("--agent", help="the spawned agent's id")
    p.add_argument("--step", type=int, help="the step the exceptional role was resolved at; required for a takeover")
    p.add_argument("--design-note", help="immutable input to a design review")
    p.add_argument("--resolution", help="driver's decision for a final targeted design check")
    p.add_argument("--note")
    p.set_defaults(func=cmd_spawn)

    p = sub.add_parser("design-scope", help="reuse a reviewed unit or focus its independent design review")
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--mode", choices=("covered", "focus"), required=True)
    p.add_argument("--anchor", required=True, help="exact passage from the locked unit")
    p.add_argument("--from-run", help="reuse a cleared focus review of identical inputs")
    p.add_argument("--design-note", help="copy of that immutable note in the new run")
    p.add_argument("--reason", required=True, help="matching checks or the specific unresolved decision")
    p.set_defaults(func=cmd_design_scope)

    design_help = (
        "record the state table the driver wrote as optional input for a takeover (after "
        "LOOP_STOP route escalate, before the takeover is spawned); logs a decision, the "
        "loop stays halted"
    )
    p = sub.add_parser("design-decision", help="record owner disposition after DESIGN_STOPPED, without clearing review")
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--approval", required=True, help="owner's words authorising the corrections and one check")
    p.add_argument("--resolution", required=True, help="specific changes to verify")
    p.add_argument("--note", required=True, help="new immutable corrected revision")
    p.set_defaults(func=cmd_design_decision)

    check_help = (
        "record what the design reviewers (spawn --role design) submitted on a unit's design note: "
        "DESIGN_CLEAR opens building, DESIGN_FINDINGS names what the note must settle first"
    )
    p = sub.add_parser("design-check", help=check_help, description=check_help)
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--note", required=True, help="the design note the reviewers read")
    p.set_defaults(func=cmd_design_check)

    size_help = "let one unit be reviewed above UNIT_MAX_LINES x 1.5, with the reason logged as a decision"
    p = sub.add_parser("size-accept", help=size_help, description=size_help)
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--reason", required=True, help="why the unit cannot be split")
    p.set_defaults(func=cmd_size_accept)

    p = sub.add_parser("design-review", help=design_help, description=design_help)
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--file", required=True, help="the state table")
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_design_review)

    claim_help = (
        "claim files for an open unit (CLAIMED, or CLAIM_CONFLICT naming the open unit "
        "that holds one), or with --release drop one of its claims, logging --reason"
    )
    p = sub.add_parser("claim", help=claim_help, description=claim_help)
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--file", required=True, action="append", help="repo-relative path; repeatable")
    p.add_argument("--release", action="store_true")
    p.add_argument("--reason", help="required with --release, and logged")
    p.set_defaults(func=cmd_claim)

    park_help = (
        "mark a unit as waiting on another unit's commit (PARKED); its claims then give way to any "
        "working unit that needs the file, released on the record. --undo, or the unit's next claim "
        "or result, resumes it"
    )
    p = sub.add_parser("park", help=park_help, description=park_help)
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--reason", help="what it waits on; required unless --undo")
    p.add_argument("--undo", action="store_true")
    p.set_defaults(func=cmd_park)

    p = sub.add_parser("claims", help="list the claims held, and whether their unit is still open")
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit")
    p.set_defaults(func=cmd_claims)

    p = sub.add_parser("rigor", help="record a unit's rigor (critical, normal, trivial) and log the reason as a decision")
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--level", required=True, choices=RIGOR_LEVELS)
    p.add_argument("--reason", help="why this rigor; required, and logged")
    p.set_defaults(func=cmd_rigor)

    p = sub.add_parser("quality", help="record quality rounds (one per leg) for a unit's SHA; QUALITY_CLEAR/SKIPPED/FINDINGS, REPEATING, ESCALATE past MAX_QUALITY_ROUNDS")
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--sha", required=True, help="the candidate SHA the legs measured")
    p.add_argument("--file", required=True)
    p.set_defaults(func=cmd_quality)

    equip_help = (
        "print the real command of every heavy quality leg (from quality-run.py commands, bound to the "
        "samples) and judge it: EQUIP_REFUSED for a leg that runs the whole suite or an unknown selection "
        "(unless WHOLE_SUITE_REASON is in .plan-guard.conf, logged as a decision), for a CPU pool not "
        "pinned to CPU_AFFINITY when that is set, and with --measure for a mutation command that uses "
        "over 1.5 cores under `cpu run --width 1`; EQUIP_OK records it for the `quality` gate "
        "(REQUIRE_EQUIP). PLAN_GUARD_QUALITY_CMD replaces quality-run.py, for tests only"
    )
    p = sub.add_parser("equip-check", help=equip_help, description=equip_help)
    p.add_argument("--run-id", required=True)
    p.add_argument("--sample", action="append", required=True,
                   help="a repo file the unit changes; repeat for more (the first binds {file})")
    p.add_argument("--measure", action="store_true",
                   help="run the mutation leg's command once and measure the cores it uses")
    p.set_defaults(func=cmd_equip_check)

    p = sub.add_parser("retire-spawn", help="retire a reviewer that never submitted, with a logged reason")
    p.add_argument("--design", action="store_true", help="index into design reviewers instead of code reviewers")
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--spawn", type=int, required=True)
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_retire_spawn)

    p = sub.add_parser("release-flight", help="alias of recover without --assignment: abandon an in-flight unit so another may be briefed")
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.set_defaults(func=cmd_release_flight)

    p = sub.add_parser("relock", help="record a deliberate mid-run plan change")
    p.add_argument("--reviews", help="updated review evidence for a changed plan")
    p.add_argument("--run-id", required=True)
    p.add_argument("--acknowledge", required=True)
    p.set_defaults(func=cmd_relock)

    p = sub.add_parser("builder-check", help="list builder obligations or validate the combined evidence before review")
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--file", help="JSON with checks, reuse, regressions and equipment")
    p.set_defaults(func=cmd_builder_check)

    p = sub.add_parser("result", help="validate a worker's implementation result")
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--file", required=True)
    p.set_defaults(func=cmd_result)

    submit_help = "a reviewer submits its own findings or verdict; the driver never writes them"
    p = sub.add_parser("submit", help=submit_help, description=submit_help)
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--key", required=True, help="the key `spawn` printed for this review or verify agent")
    p.add_argument("--kind", required=True, choices=SUBMISSION_KINDS)
    p.add_argument("--file", required=True)
    p.set_defaults(func=cmd_submit)

    read_help = (
        "the driver records that it read a unit's final diff (the files it declares and claims, "
        "as they are now) and what it checked; verdict refuses without it unless rigor is trivial"
    )
    p = sub.add_parser("read", help=read_help, description=read_help)
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--note", required=True, help="at least %d characters: what you checked in the diff" % READ_NOTE_MIN_CHARS)
    p.set_defaults(func=cmd_read)

    verdict_help = (
        "validate a conformance verdict and mint a token; the verdict is the one a reviewer "
        "submitted (plan-guard.py submit), the latest unless --file names another submitted one"
    )
    p = sub.add_parser("verdict", help=verdict_help, description=verdict_help)
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--file", help="a verdict file a reviewer submitted, byte for byte")
    p.add_argument("--sha", help="the reviewed SHA; required for an assigned unit")
    p.set_defaults(func=cmd_verdict)

    p = sub.add_parser("commit-token", help="print the token issued for a unit")
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.set_defaults(func=cmd_commit_token)

    p = sub.add_parser("candidate-check", help="internal: check ship-commit's temporary index")
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--commit", required=True)
    p.set_defaults(func=cmd_candidate_check)

    p = sub.add_parser(
        "strike-round",
        help="strike the last round when it re-recorded the round before (no agent registered between them)",
    )
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_strike_round)

    p = sub.add_parser("reopen", help="reopen a stopped unit on the owner's decision, logging why")
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_reopen)

    p = sub.add_parser("override", help="mint a token without a verdict, logging why")
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_override)

    p = sub.add_parser(
        "allow-dependency", help="unblock one unit's dependency gate, logging why"
    )
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit", required=True)
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_allow_dependency)

    p = sub.add_parser("log", help="append to / verify / render the decision log")
    p.add_argument("--run-id", required=True)
    p.add_argument("--kind")
    p.add_argument("--text")
    p.add_argument("--unit")
    p.add_argument("--because")
    p.add_argument("--verify", action="store_true")
    p.add_argument("--render", action="store_true")
    p.set_defaults(func=cmd_log)

    p = sub.add_parser("audit", help="mechanical plan-vs-git drift report")
    p.add_argument("--run-id", required=True)
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser(
        "check-citations", help="assert every CE path the skills cite resolves at the pin"
    )
    p.add_argument("--skills", required=True, help="directory holding <skill>/SKILL.md")
    p.add_argument("--ce-root", help="directory holding the synced ce-* trees")
    p.set_defaults(func=cmd_check_citations)

    p = sub.add_parser(
        "check-workflow", help="assert a CI workflow is read-only and ships nothing outward"
    )
    p.add_argument("--file", required=True)
    p.set_defaults(func=cmd_check_workflow)

    metrics_help = (
        "per unit: blocking findings of the first review per 1000 lines, hours from start to "
        "certified, recorded test minutes; and KEEP, REVERT or RUNNING for each process change on trial"
    )
    p = sub.add_parser("metrics", help=metrics_help, description=metrics_help)
    p.add_argument("--run-id", required=True)
    p.add_argument("--record", action="store_true", help="also write them to the project's metrics folder")
    p.set_defaults(func=cmd_metrics)

    trial_help = (
        "put a process change (a skill, brief, check or config change) on trial: metrics says KEEP "
        "or REVERT once that many units started after it have come clean"
    )
    p = sub.add_parser("trial", help=trial_help, description=trial_help)
    p.add_argument("--fourth-reason", help="owner decision for one extra trial on a distinct metric, minimum three units")
    p.add_argument("--fifth-reason", help="explicit owner decision for a distinct first_review_per_kloc trial over 3+ units")
    p.add_argument("--amend-test-reason", help="owner decision to amend the same testing trial once before results")
    p.add_argument("--join", action="store_true", help="apply the same project trial to another frozen run")
    p.add_argument("--run-id", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--change", required=True, help="what was changed, and where")
    p.add_argument("--metric", required=True, choices=TRIAL_METRICS)
    p.add_argument("--units", type=int, default=DEFAULT_TRIAL_UNITS)
    p.set_defaults(func=cmd_trial)

    p = sub.add_parser("status", help="dump run state")
    p.add_argument("--run-id", required=True)
    p.add_argument("--unit")
    p.add_argument("--workload", action="store_true",
                   help="show tooling and in-flight size against estimates without invoking project checks")
    p.add_argument(
        "--order",
        action="store_true",
        help="the uncommitted units by fan-out (dependents, transitive), most first, with "
        "state, waits_on, since, spawn counts, and alerts for idle top units "
        "(IDLE_ALERT_MINUTES; PLAN_GUARD_NOW fixes the clock) and for CPU jobs of "
        "tools/bin/cpu running past LONG_LEG_MINUTES or using over 1.5 times their width "
        "(PLAN_GUARD_CPU_CMD replaces that command, for tests only), and waiting_on_driver "
        "alerts for units whose last findings/quality/verdict/result outcome (or the run's "
        "last equip-check) needs the driver and has had no later event for DRIVER_ALERT_MINUTES",
    )
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("reaccept", help="list or record acceptance owed at a revision")
    p.add_argument("--run-id", required=True)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--status", action="store_true")
    mode.add_argument("--record", action="store_true")
    mode.add_argument("--waive", metavar="ENTRY")
    mode.add_argument("--run", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--rev")
    p.add_argument("--entry", action="append", default=[])
    p.add_argument("--all", action="store_true")
    p.add_argument("--area", action="store_true", help="area checkpoint checks per REACCEPT_FULL_AT")
    p.add_argument("--step-end", action="store_true", help="settle outstanding checks at the last checkpoint")
    p.add_argument("--exit", type=int)
    p.add_argument("--log")
    p.add_argument("--reason")
    p.set_defaults(func=cmd_reaccept)

    fix_help = (
        "record a driver fix that spans units (reason, exact paths, optional proof digest), "
        "log it as a decision, and print FIX_TOKEN with the trailers "
        "'Plan-Unit: FIX-<n>' and 'Ship-Token: <token>'; the token commits once, exactly "
        "those paths, and the audit lists the fix under driver_fixes"
    )
    p = sub.add_parser("fix-commit", help=fix_help, description=fix_help)
    p.add_argument("--run-id", required=True)
    p.add_argument("--reason", required=True)
    p.add_argument(
        "--paths-from",
        required=True,
        help="file listing the repo-relative paths the fix commits, one per line",
    )
    p.add_argument("--proof", help="file whose sha256 is recorded (e.g. a fresh-build check's output)")
    p.add_argument("--no-candidate", metavar="WHY", help="skip the candidate check for this emergency fix")
    p.set_defaults(func=cmd_fix_commit)

    p = sub.add_parser("install-hook", help="install the commit-msg gate")
    p.add_argument("--run-id", required=True)
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_install_hook)

    p = sub.add_parser("uninstall-hook", help="remove the commit-msg gate")
    p.add_argument("--run-id", required=True)
    p.set_defaults(func=cmd_uninstall_hook)

    p = sub.add_parser(
        "release", help="clear a run's lock and hook, without needing its manifest"
    )
    p.add_argument("--run-id")
    p.add_argument("--all", action="store_true")
    p.add_argument("--repo")
    p.add_argument(
        "--reset-pointer",
        action="store_true",
        help="delete an unreadable active-runs pointer, discarding EVERY run it registers",
    )
    p.set_defaults(func=cmd_release)

    p = sub.add_parser("hook-check", help="internal: called by the commit-msg hook")
    p.add_argument("--msg-file", required=True)
    p.set_defaults(func=cmd_hook_check)

    return parser


def main(argv) -> int:
    args = build_parser().parse_args(argv)
    try:
        run_id = getattr(args, "run_id", None)
        locked = (
            run_id
            and RUN_ID_RE.match(run_id)
            and args.command not in UNLOCKED_COMMANDS
        )
        with run_lock(run_id, create=args.command == "lock") if locked else contextlib.nullcontext():
            try:
                outcome = args.func(args)
            except Operational as exc:
                if locked:
                    record_outcome(args, exc.word)
                raise
            if locked and not isinstance(outcome, int):
                record_outcome(args, outcome[0])
    except Operational as exc:
        print(exc.word)
        if exc.detail is not None:
            print(canonical(exc.detail))
        sys.stderr.write("plan-guard: %s\n" % exc)
        return 1
    except TrustFailure as exc:
        print("UNREADABLE")
        sys.stderr.write("plan-guard: %s\n" % exc)
        return 4
    if isinstance(outcome, int):
        return outcome
    word, body = outcome[0], outcome[1]
    print(word)
    print(canonical(body))
    if len(outcome) > 2 and outcome[2]:
        print(outcome[2], end="" if str(outcome[2]).endswith("\n") else "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
