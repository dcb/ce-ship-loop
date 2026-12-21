"""The run record, and the progress computed from it and from the branch (CONTRACT.md, sections 2 and 3)."""

import contextlib
import fcntl
import json
import os
import re
import shlex
import sys
import tempfile
import tomllib
from datetime import datetime, timezone
from functools import cached_property
from pathlib import Path

import plan as plans
from checkout import BROKEN, Refused, add_checkout, commits, discard_checkout, git, repository_of, run_command

REQUIRED = {"branch": str, "check": str, "check_area": str, "check_step": str}
OPTIONAL = {"setup": "", "checkouts": "../checkouts", "tmp": "", "open_units": 4, "check_minutes": 10, "specialists": {}}
SPECIALISTS = ("database", "usability", "security")


def state_dir():
    return Path(os.environ.get("SHIP_STATE") or Path.home() / ".local/state/ship")


def private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def write_file(path, text):
    """Write a file only its owner can read, all of it or nothing."""
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    try:
        with open(handle, "w", encoding="utf-8") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


@contextlib.contextmanager
def locked(path, busy, instead=None):
    """Hold a lock that ends with this process, however it ends. `busy` says what the other command is doing.

    With `instead`, a command to give, a held lock is refused. Without it, it is waited for."""
    with open(path, "a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if instead:
                raise Refused(busy, instead, BROKEN) from None
            print(busy + " Waiting for it.", file=sys.stderr, flush=True)
            fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def in_use(path):
    # shortcut: for a moment this holds the lock itself, so a check started then is refused once. Repeating it works.
    if not path.exists():
        return False
    with open(path) as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def read_events(path):
    """Every complete entry. Only the last line can be cut short, by a crash, and it is ignored."""
    try:
        lines = path.read_bytes().split(b"\n")
    except FileNotFoundError:
        return []
    events = []
    for number, line in enumerate(lines):
        try:
            if line:
                events.append(json.loads(line))
        except ValueError:
            if number < len(lines) - 1:
                raise Refused("Line %d of %s is damaged. Restore the file from a copy." % (number + 1, path), code=BROKEN) from None
    return events


def append(path, *events):
    """Add entries to a record in one write, and return them as written."""
    with open(path, "a+b", opener=lambda name, flags: os.open(name, flags, 0o600)) as record:
        fcntl.flock(record, fcntl.LOCK_EX)
        known = read_events(path)
        record.seek(0)
        content = record.read()
        cut = content.rpartition(b"\n")[2]
        if cut:  # a crash left the last line without its end: keep it if it was read as an entry, drop it if not
            if len(known) == content.count(b"\n") + 1:
                record.write(b"\n")
            else:
                record.truncate(len(content) - len(cut))
        seq = known[-1]["seq"] if known else 0
        at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        written = [{"seq": seq + n, "at": at, **event} for n, event in enumerate(events, 1)]
        record.write(b"".join(json.dumps(event, ensure_ascii=False).encode() + b"\n" for event in written))
        record.flush()
        os.fsync(record.fileno())
    return written


def read_settings(text):
    try:
        given = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise Refused("ship.toml cannot be read: %s." % error, code=BROKEN) from None
    wrong = ["it lacks `%s`" % key for key in REQUIRED if key not in given]
    for key, value in given.items():
        expected = REQUIRED.get(key) or type(OPTIONAL.get(key))
        if key not in REQUIRED and key not in OPTIONAL:
            wrong.append("`%s` is not a setting" % key)
        elif type(value) is not expected or (expected is int and value < 1) or (key in REQUIRED and not value.strip()):
            wrong.append("`%s` must be a %s" % (key, {str: "text", int: "number above 0", dict: "table"}[expected]))
    specialists = given.get("specialists")
    for role, patterns in specialists.items() if isinstance(specialists, dict) else ():
        if role not in SPECIALISTS:
            wrong.append("`%s` is not a specialist (%s)" % (role, ", ".join(SPECIALISTS)))
        elif not isinstance(patterns, list) or not all(isinstance(p, str) for p in patterns):
            wrong.append("`%s` must be a list of path patterns" % role)
    if wrong:
        raise Refused("ship.toml is not right: %s." % "; ".join(wrong), code=BROKEN)
    return {**OPTIONAL, **given}


class Run:
    """One run as it stands now. Make a new one after waiting for a lock."""

    def __init__(self, id):
        self.id = id
        self.dir = state_dir() / "runs" / id
        self.path = self.dir / "record.jsonl"
        self.events = read_events(self.path) if re.fullmatch(r"[\w.-]+", id) else []
        if not self.events:
            raise Refused("There is no run '%s'." % id, "ship status", BROKEN)
        start = self.events[0]
        self.repo, self.branch, self.base, self.plan_path = (start[k] for k in ("repo", "branch", "base", "plan"))
        self.version = next((e["to"] for e in reversed(self.events) if e["event"] == "upgraded"), start["version"])
        self.closed = next((e["reason"] for e in self.events if e["event"] == "run_closed"), None)

    def record(self, *events):
        self.events += append(self.path, *events)

    def command(self, *words):
        return shlex.join(["ship", "--run", self.id, *words])

    # What the branch holds. Everything is read at one commit, so other units can land meanwhile.

    @cached_property
    def tip(self):
        tip = git(self.repo, "rev-parse", "--verify", "--quiet", "refs/heads/" + self.branch, check=False)
        if not tip:
            raise Refused("%s has no branch %s, which run %s builds on." % (self.repo, self.branch, self.id), code=BROKEN)
        return tip

    def _committed(self, path):
        text = git(self.repo, "show", "%s:%s" % (self.tip, path), check=False)
        if text is None:
            raise Refused("%s is not committed on %s. Commit it there." % (path, self.branch), code=BROKEN)
        return text

    @cached_property
    def settings(self):
        return read_settings(self._committed("ship.toml"))

    @cached_property
    def plan(self):
        return plans.parse(self._committed(self.plan_path))

    @cached_property
    def commits(self):
        return commits(self.repo, self.base, self.tip)

    def position(self, sha):
        """Where a commit stands after the run's base; -1 if it is not there."""
        return next((n for n, c in enumerate(self.commits) if c["sha"] == sha), -1)

    @cached_property
    def done(self):
        """Finished units and their commits."""
        return {u: c["sha"] for c in self.commits for u in c["units"] if u in self.plan.units}

    @cached_property
    def contracts(self):
        return {u: c["sha"] for c in self.commits for u in c["contracts"] if u in self.plan.units}

    # Units

    def of(self, event, **values):
        return [e for e in self.events if e["event"] == event and all(e.get(k) == v for k, v in values.items())]

    def _where(self, set_aside):
        last = {}
        for e in self.events:
            if e["event"] == "unit_opened" or (e["event"] == "exit_chosen" and e["exit"] == "set-aside"):
                last[e["unit"]] = e
        return {
            u: e for u, e in last.items() if (e["event"] == "exit_chosen") is set_aside and u in self.plan.units and u not in self.done
        }

    @property
    def open(self):
        return self._where(set_aside=False)

    @property
    def set_aside(self):
        return self._where(set_aside=True)

    def why_not(self, unit):
        """Why a unit cannot start yet, or None."""
        ready = self.done.keys() | self.contracts.keys()
        waiting = [d for d in self.plan.units[unit].dependencies if d not in ready]
        if waiting:
            return "waits for %s to be committed" % ", ".join(waiting)
        areas = {self.plan.units[d].area for d in self.plan.needs(unit)} - {self.plan.units[unit].area}
        failed = [a for a in self.plan.areas() if a in areas and self.area_state(a) == "failed"]
        if failed:
            return "waits for area %s to pass its check, which failed" % ", ".join(failed)
        return None

    def can_start(self):
        return [u for u in self.plan.units if u not in self.done and u not in self._begun() and not self.why_not(u)]

    def _begun(self):
        return self.open.keys() | self.set_aside.keys()

    def findings(self, unit):
        """The unit's findings that no later review has closed, each with its id."""
        found = {}
        for e in self.of("review_submitted", unit=unit):
            result = json.loads((self.dir / e["result"]).read_text(encoding="utf-8"))
            for answer in result.get("earlier", []):
                if answer["id"] in found:
                    found[answer["id"]]["closed"] = answer["closed"]
            for n, finding in enumerate(result["findings"], 1):
                id = "R%s-%s-%d" % (e["review"], e["role"], n)
                found[id] = {"id": id, **finding, "closed": False}
        return [f for f in found.values() if not f["closed"]]

    # Checks

    def _last_check(self, event, **values):
        return next(reversed(self.of(event, **values)), None)

    def area_state(self, area):
        """building, due, passed or failed. A pass counts until another unit of the area is committed."""
        members = self.plan.areas()[area]
        last = self._last_check("area_checked", area=area)
        if last and not last["ok"]:
            return "failed"
        if any(u not in self.done for u in members):
            return "building"
        newest = max(self.position(self.done[u]) for u in members)
        return "passed" if last and self.position(last["commit"]) >= newest else "due"

    def unrepaired(self, area=None):
        """The log of the failed check of an area or the step, while nothing that could repair it is committed."""
        last = self._last_check("area_checked", area=area) if area else self._last_check("step_checked")
        if not last or last["ok"]:
            return None
        members = self.plan.areas()[area] if area else self.plan.units
        since = self.commits[self.position(last["commit"]) + 1 :]
        if any(set(members) & set(c["units"]) for c in since):
            return None
        return self.dir / next(e["log"] for e in reversed(self.of("check_run", ok=False)) if e["seq"] < last["seq"])

    def postponed(self, area=None):
        """Passed checks whose postponed tests have not run since: of an area and the lead's commits, or all of them."""
        covered = {seq for e in self.of("check_run", ok=True) for seq in e.get("covers", [])}
        committed = {"unit": self.done, "contract": self.contracts}
        latest = {}
        for e in self.of("check_run", ok=True):
            if e["scope"] == "lead":
                latest[e["seq"]] = e
            elif e["scope"] in committed and e["unit"] in committed[e["scope"]]:
                if area is None or self.plan.units[e["unit"]].area == area:
                    latest[e["scope"], e["unit"]] = e  # a later check of the same unit replaces the earlier one
        return [e for e in latest.values() if e["postponed"] and e["seq"] not in covered]

    def minutes(self, unit=None):
        """Minutes of recorded checks, of one unit or all."""
        checks = self.of("check_run") if unit is None else self.of("check_run", unit=unit)
        return round(sum(e["seconds"] for e in checks) / 60, 1)

    # Files, commands and checkouts of the run

    def new_file(self, folder, name, suffix):
        """An empty file with a name not used before, as a path relative to the run's folder."""
        private_dir(self.dir / folder)
        name = re.sub(r"[^\w.-]+", "-", name)
        for n in range(1, 10**6):
            path = Path(folder) / ("%s-%d%s" % (name, n, suffix))
            with contextlib.suppress(FileExistsError):
                os.close(os.open(self.dir / path, os.O_CREAT | os.O_EXCL, 0o600))
                return str(path)

    def execute(self, setting, cwd, log, **variables):
        """Run one of the project's commands. Returns whether it passed and the seconds it took."""
        if self.settings["tmp"]:
            Path(self.settings["tmp"]).mkdir(parents=True, exist_ok=True)
            variables["TMPDIR"] = self.settings["tmp"]
        command = self.settings[setting]
        print("Running `%s`. Output: %s" % (command, self.dir / log), file=sys.stderr, flush=True)
        code, seconds = run_command(command, cwd, self.dir / log, variables)
        if code in (126, 127):
            raise Refused("`%s` (`%s` in ship.toml) could not be run.\n%s" % (command, setting, self.tail(log)), code=BROKEN)
        return code == 0, seconds

    def tail(self, log, lines=15):
        with open(self.dir / log, "rb") as output:
            output.seek(max(0, os.path.getsize(output.name) - 8000))
            end = output.read().decode(errors="replace").splitlines()[-lines:]
        return "\n".join(["Log: %s" % (self.dir / log), *("  " + line for line in end)])

    def checkout_path(self, name):
        return (Path(self.repo) / self.settings["checkouts"]).resolve() / ("%s-%s" % (self.id, name))

    def prepare_checkout(self, name, log, retry):
        """A new checkout at the branch tip with the project's setup done."""
        path = self.checkout_path(name)
        try:
            add_checkout(self.repo, path, self.tip)
            if self.settings["setup"] and not self.execute("setup", path, log, SHIP_SOURCE=self.repo)[0]:
                raise Refused("The project's setup failed in a new checkout, which is removed again.\n" + self.tail(log), retry, BROKEN)
        except BaseException:
            with contextlib.suppress(Refused, OSError):  # a retry removes what is left, or says why it cannot
                discard_checkout(self.repo, path)
            raise
        return path


def open_runs(repo):
    """The open runs of the repository that this checkout belongs to."""
    here, found = repository_of(repo), []
    for record in sorted((state_dir() / "runs").glob("*/record.jsonl")):
        if read_events(record):  # an empty record is a start that was interrupted
            run = Run(record.parent.name)
            if run.closed is None and here and repository_of(run.repo) == here:
                found.append(run)
    return found
