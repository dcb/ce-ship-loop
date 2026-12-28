"""The run record, and the progress computed from it and from the branch (CONTRACT.md, sections 2 and 3)."""

import contextlib
import fcntl
import json
import os
import re
import secrets
import shutil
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
OPTIONAL = {"setup": "", "checkouts": "../checkouts", "tmp": "", "open_units": 4, "check_minutes": 10,
            "check_review": "", "check_beside": "", "beside_minutes": 10, "max_lines": 1500, "min_free_mb": 0,
            "builder_settings": "", "contract": [], "specialists": {}}
SPECIALISTS = ("database", "usability", "security")


def state_dir():
    return Path(os.environ.get("SHIP_STATE") or Path.home() / ".local/state/ship").absolute()


def command_line(*words, value=None):
    """A command to copy. A value that begins with a dash would be read as an option without the `--`."""
    dashes = ["--"] if value and value.startswith("-") else []
    return shlex.join(["ship", *words, *dashes, *([value] if value else [])])


def private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def write_file(path, text, mode=0o600):
    """Write a file, all of it or nothing. Without a mode only its owner can read it."""
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    try:
        with open(handle, "w", encoding="utf-8") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
            os.fchmod(out.fileno(), mode)
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


@contextlib.contextmanager
def locked(path, busy, instead=None, who=""):
    """Hold a lock that ends with this process and the project command it gave the lock to, however they end.

    `busy` says what the other command is doing. With `instead`, a command to give, a held lock is refused. Without it, it is
    waited for. `who` goes into the file, and begins the sentence for the one that waits."""
    if who:
        busy = (path.read_text(encoding="utf-8") if path.exists() else who) + busy
    busy += " (`fuser -v %s` shows its processes.)" % shlex.quote(str(path))
    with open(path, "a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if instead:
                raise Refused(busy, instead, BROKEN) from None
            print(busy + " Waiting for it.", file=sys.stderr, flush=True)
            fcntl.flock(handle, fcntl.LOCK_EX)
        handle.truncate(0)
        handle.write(who)
        handle.flush()
        yield handle


def read_events(path):
    """Every complete entry. What follows the last line end was cut short by a crash, and is ignored."""
    try:
        lines = path.read_bytes().split(b"\n")[:-1]
    except FileNotFoundError:
        return []
    events = []
    for number, line in enumerate(lines, 1):
        try:
            events.append(json.loads(line))
        except ValueError:
            raise Refused("Line %d of %s is damaged. Restore the file from a copy." % (number, path), code=BROKEN) from None
    return events


def append(path, *events):
    """Add entries to a record in one write, and return them as written."""
    with open(path, "a+b", opener=lambda name, flags: os.open(name, flags, 0o600)) as record:
        fcntl.flock(record, fcntl.LOCK_EX)
        known = read_events(path)
        record.seek(0)
        record.truncate(record.read().rfind(b"\n") + 1)  # drops what a crash cut short
        seq = known[-1]["seq"] if known else 0
        at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        written = [{"seq": seq + n, "at": at, **event} for n, event in enumerate(events, 1)]
        record.write(b"".join(json.dumps(event, ensure_ascii=False).encode() + b"\n" for event in written))
        record.flush()
        os.fsync(record.fileno())
    return written


def read_settings(text):
    try:
        if "\ufffd" in text:  # what git() and errors="replace" make of it
            raise ValueError("it is not UTF-8 text")
        given = tomllib.loads(text)
    except ValueError as error:
        raise Refused("ship.toml cannot be read: %s. Correct it and commit it on the build branch." % error, code=BROKEN) from None
    wrong = ["it lacks `%s`" % key for key in REQUIRED if key not in given]
    for key, value in given.items():
        expected = REQUIRED.get(key) or type(OPTIONAL.get(key))
        if key not in REQUIRED and key not in OPTIONAL:
            wrong.append("`%s` is not a setting" % key)
        elif type(value) is not expected or (expected is int and value < (key != "min_free_mb")) or (key in REQUIRED and not value.strip()):
            wrong.append("`%s` must be a %s" % (key, {str: "text", int: "number above 0", dict: "table", list: "list of path patterns"}[expected]))
    specialists = given.get("specialists")
    specialists = specialists if isinstance(specialists, dict) else {}
    wrong += ["`%s` is not a specialist (%s)" % (role, ", ".join(SPECIALISTS)) for role in specialists if role not in SPECIALISTS]
    for name, patterns in [*specialists.items(), ("contract", given.get("contract", []))]:
        if not isinstance(patterns, list) or not all(isinstance(p, str) for p in patterns):
            wrong.append("`%s` must be a list of path patterns" % name)
    if wrong:
        raise Refused("ship.toml is not right: %s. Correct it and commit it on the build branch." % "; ".join(wrong), code=BROKEN)
    return {**OPTIONAL, "beside_minutes": given.get("check_minutes", OPTIONAL["check_minutes"]), **given}


class Run:
    """One run as it stands now. Make a new one after waiting for a lock."""

    lock = None  # the lock this command holds, for the project commands it runs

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

    def command(self, *words, value=None):
        return command_line("--run", self.id, *words, value=value)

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
        """Finished units and their commits, also those no longer in the plan. One that is nothing but a contract is finished with it."""
        only = {u for u, planned in self.plan.units.items() if planned.contract_only}
        return {u: c["sha"] for c in self.commits for u in [*c["units"], *only.intersection(c["contracts"])]}

    @cached_property
    def contracts(self):
        return {u: c["sha"] for c in self.commits for u in c["contracts"]}

    # Units

    def of(self, event, **values):
        return [e for e in self.events if e["event"] == event and all(e.get(k) == v for k, v in values.items())]

    def _where(self, set_aside):
        last = {}
        for e in self.events:
            if e["event"] == "unit_opened" or (e["event"] == "exit_chosen" and e["exit"] == "set-aside"):
                last[e["unit"]] = e
        return {u: e for u, e in last.items() if (e["event"] == "exit_chosen") is set_aside and u not in self.done}

    @property
    def open(self):
        """Units being built, by the record: one that is gone from the plan is still open."""
        return self._where(set_aside=False)

    @property
    def set_aside(self):
        return self._where(set_aside=True)

    def require_writer(self, unit, writer):
        if unit in self.open and self.open[unit].get("writer") != writer:
            raise Refused("%s already has a writer. Let it finish or set it aside before taking over." % unit,
                          self.command("status", unit), occupied=True)

    def checkout(self, unit):
        opened = self.of("unit_opened", unit=unit)
        return opened[-1]["checkout"] if opened else None

    def builder_reused(self, unit):
        opened = self.of("unit_opened", unit=unit)
        if opened and (writer := opened[-1].get("writer")):
            started = self.of("builder_started", unit=unit, writer=writer)
            if started:
                return any(e["reused"] for e in started)

    def why_not(self, unit):
        """A missing dependency. The failed check of an area holds only the units that its repair names, and the end of the step."""
        waiting = self.missing(unit)
        return "waits for %s to be committed" % ", ".join(waiting) if waiting else None

    def missing(self, unit):
        ready = self.done.keys() | self.contracts.keys()
        return [d for d in self.plan.units[unit].dependencies if d not in ready]

    def predecessor(self, unit):
        """The committed unit whose builder can go on with this one, and that builder's session: the unit the plan names, or else
        the newest of the same area that this one builds on. A checkout that another unit took since has no builder left."""
        planned, units = self.plan.units[unit], self.plan.units
        near = [d for d in planned.dependencies if d in units and planned.area and units[d].area == planned.area]
        names = [planned.continues] if planned.continues else sorted((d for d in near if d in self.done), key=lambda d: -self.position(self.done[d]))
        sessions = {e["unit"]: e["session"] for e in self.of("builder_session") if self.done.get(e["unit"]) == e["commit"]}
        holder = {e["checkout"]: e["unit"] for e in self.of("unit_opened")}
        for name in names:
            if name in sessions and holder.get(path := self.checkout(name)) == name:
                return name, sessions[name] | {"checkout": path}
        return None, None

    def can_start(self):
        begun = self.done.keys() | self.open.keys() | self.set_aside.keys()
        return [u for u in self.plan.units if u not in begun and not self.why_not(u)]

    def findings(self, unit):
        """The unit's findings that no later review has closed, each with its id."""
        found = {}
        for e in self.of("review_submitted", unit=unit):
            result = json.loads((self.dir / e["result"]).read_text(encoding="utf-8"))
            for answer in result.get("earlier", []):
                if answer["id"] in found:
                    found[answer["id"]]["closed"] = answer["closed"]
            for n, finding in enumerate(result["findings"], e.get("offset", 0) + 1):
                id = "R%s-%s-%d" % (e["review"], e["role"], n)
                # The tool's own fields come last: a reviewer may have written an `id` too.
                found[id] = {**finding, "id": id, "review": e["review"], "closed": False}
        return [f for f in found.values() if not f["closed"]]

    def says(self, unit):
        """What the plan says about a unit: its text and the requirements it cites."""
        planned = self.plan.units[unit]
        lines = ["", "Requirements it cites", ""] if planned.requirements else []
        return [planned.text, *lines, *(self.plan.definitions.get(r) or "- %s: not described in this plan." % r for r in planned.requirements)]

    # Checks

    def last_check(self, area=None):
        """The latest check of an area, or of the step."""
        return next(reversed(self.of("check_run", **{"scope": "area", "area": area} if area else {"scope": "step"})), None)

    def areas(self):
        """The plan's areas with their units, and any gone from the plan whose last check failed."""
        checked = {e["area"] for e in self.of("check_run", scope="area")}
        planned = self.plan.areas()
        return planned | {a: [] for a in sorted(checked - planned.keys()) if not self.last_check(a)["ok"]}

    def area_state(self, area):
        """building, due, passed or failed. A pass counts until another unit of the area is committed."""
        members = self.areas()[area]
        last = self.last_check(area)
        if last and not last["ok"]:
            return "failed"
        if any(u not in self.done for u in members):
            return "building"
        newest = max(self.position(self.done[u]) for u in members)
        return "passed" if last and self.position(last["commit"]) >= newest else "due"

    def unrepaired(self, area=None):
        """The log of the failed check of an area or the step, while no unit that could repair it is committed."""
        last = self.last_check(area)
        if not last or last["ok"]:
            return None
        members = self.areas()[area] if area else self.plan.units
        since = self.commits[self.position(last["commit"]) + 1 :]
        return None if any(set(members) & set(c["units"]) for c in since) else self.dir / last["log"]

    def why_no_step(self):
        """Why the step cannot be checked yet, or None."""
        left = [u for u in self.plan.units if u not in self.done] + [u for u in self.open if u not in self.plan.units]
        if left:
            return "%s not committed" % ", ".join(left)
        waiting = [a for a in self.areas() if self.area_state(a) != "passed"]
        return "the check of area %s has not passed" % ", ".join(waiting) if waiting else None

    def postponed(self, area=None):
        """Checks of commits on the branch whose postponed tests have not run since: of an area and the lead, or all of them."""
        covered = {seq for e in self.of("check_run", ok=True) for seq in e.get("covers", [])}
        committed = {(c["parent"], c["tree"]) for c in self.commits}  # a revert brings an earlier tree back
        in_area = {None, *self.plan.areas().get(area, [])}  # a lead commit has no unit, so the next area check takes it
        owed = {}
        for e in self.of("check_run", ok=True):
            if e["scope"] in ("unit", "contract", "lead") and (area is None or e.get("unit") in in_area):
                owed[e["parent"], e["tree"]] = e  # a repeated check for the same commit replaces the earlier one
        return [e for commit, e in owed.items() if commit in committed and e["postponed"] and e["seq"] not in covered]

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

    def execute(self, setting, cwd, log, limit=None, **variables):
        """Return whether a project command passed, its seconds and whether it timed out."""
        variables["SHIP_STATE"] = state_dir()
        if self.settings["tmp"]:
            variables["TMPDIR"] = Path(self.repo, self.settings["tmp"]).resolve()
            variables["TMPDIR"].mkdir(parents=True, exist_ok=True)
        command = self.settings[setting]
        print("Running `%s`. Output: %s" % (command, self.dir / log), file=sys.stderr, flush=True)
        code, seconds = run_command(command, cwd, self.dir / log, variables, self.lock, limit)
        if code in (126, 127):
            raise Refused("`%s` (`%s` in ship.toml) could not be run.\n%s" % (command, setting, self.tail(log)), code=BROKEN)
        return code == 0, seconds, code is None

    def tail(self, log, lines=15):
        with open(self.dir / log, "rb") as output:
            output.seek(max(0, os.path.getsize(output.name) - 8000))
            end = output.read().decode(errors="replace").splitlines()[-lines:]
        return "\n".join(["Log: %s" % (self.dir / log), *("  " + line for line in end)])

    def disk_low(self):
        path = Path(self.repo, self.settings["checkouts"]).resolve()
        mount = next(p for p in (path, *path.parents) if p.is_dir())
        return shutil.disk_usage(mount).free < self.settings["min_free_mb"] * 1024**2

    def prepare_checkout(self, purpose, log, retry, commit=None, path=None):
        """A new checkout with the project's setup done, at the branch tip or another commit. For a unit, a `check` or the `lead`."""
        name = "%s-%s-%s" % (self.id, purpose, secrets.token_hex(8))
        path = path or Path(self.repo, self.settings["checkouts"]).resolve() / name
        self.record({"event": "checkout_added", "checkout": str(path), "for": purpose})
        try:
            add_checkout(self.repo, path, commit or self.tip, self.lock)
            if self.settings["setup"] and not self.execute("setup", path, log, SHIP_SOURCE=self.repo)[0]:
                raise Refused("The project's setup failed in a new checkout, which is removed again.\n" + self.tail(log), retry, BROKEN)
            if purpose.startswith("U") and (settings := self.settings["builder_settings"]):
                target = path / ".claude/settings.local.json"
                if target.parent.is_symlink() or git(path, "check-ignore", "--", str(target), check=False) is None:
                    raise Refused("The builder settings destination must be ignored and in the unit checkout.", code=BROKEN)
                source = Path(self.repo, settings).read_text(encoding="utf-8")
                try:
                    configured = json.loads(source)
                except ValueError:
                    configured = None
                if not isinstance(configured, dict):
                    raise Refused("The builder settings must be a JSON object.", code=BROKEN)
                write_file(private_dir(target.parent) / target.name, source)
        except BaseException:
            self.discard(path)
            raise
        return path

    def discard(self, path):
        try:
            discard_checkout(self.repo, path)
        except (Refused, OSError) as error:  # it blocks nothing, because the next attempt has its own path
            print("The checkout %s could not be removed: %s" % (path, error), file=sys.stderr)

    def discard_interrupted(self, purpose):
        """Remove what killed attempts left. The caller holds the lock they ran under."""
        latest = {e["checkout"]: e for e in self.events if e["event"] in ("checkout_added", "unit_opened")}
        for e in latest.values():
            kind = e.get("for", "")
            if e["event"] == "checkout_added" and purpose == (kind if kind in ("check", "lead") or kind.startswith("beside-") else "unit") and Path(e["checkout"]).exists():
                self.discard(e["checkout"])


def open_runs(repo):
    """The open runs of the repository that this checkout belongs to."""
    here, found = repository_of(repo), []
    for record in sorted((state_dir() / "runs").glob("*/record.jsonl")):
        if read_events(record):  # an empty record is a start that was interrupted
            run = Run(record.parent.name)
            if run.closed is None and here and repository_of(run.repo) == here:
                found.append(run)
    return found
