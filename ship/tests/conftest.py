import contextlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

SHIP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SHIP))

PLAN = """# Bakery

## Requirements

- **R1. Orders** are kept.
  - Exit: one order survives a restart.
- **R2. Prices** are shown.

## Units

### U1. Store an order

**Area:** orders
**Dependencies:** S1U4
**Size:** 300 lines
**Requirements:** R1, R9
**Critical:** no order is lost.

Write the table.

### U2. List orders

- **Area:** orders
- **Dependencies:** U1

### U3. Show prices

**Area:** shop
**Dependencies:** U1
**Requirements:** R2

### U4. Print a menu

**Area:** print
**Dependencies:** none
"""

SETTINGS = {"branch": "main", "check": "true", "check_area": "true", "check_step": "true", "checkouts": "../units"}


class Project:
    """A throwaway repository driven only through the command line."""

    def __init__(self, root):
        self.root, self.repo, self.state = root, root / "bakery", root / "state"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("SHIP_", "GIT_", "PYTHONDONT"))}
        self.env |= {"SHIP_STATE": str(self.state), "HOME": str(root), "PYTHONPYCACHEPREFIX": str(root.parent / "pycache")}
        self.env |= {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.fsync", "GIT_CONFIG_VALUE_0": "none"}  # half the time went there
        for who in ("AUTHOR", "COMMITTER"):
            self.env |= {"GIT_%s_NAME" % who: "Baker", "GIT_%s_EMAIL" % who: "baker@example.com"}
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.settings()
        self.commit("start", {"plan.md": PLAN})

    def git(self, *args, cwd=None):
        done = subprocess.run(["git", *args], cwd=cwd or self.repo, env=self.env, capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        return done.stdout.strip()

    def settings(self, **changes):
        values = {**SETTINGS, **changes}
        (self.repo / "ship.toml").write_text("".join("%s = %s\n" % (k, json.dumps(v)) for k, v in values.items()))

    def commit(self, message, files=None):
        for name, text in (files or {}).items():
            (self.repo / name).write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "--no-verify", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def finish(self, unit, trailer="Plan-Unit"):
        self.made = getattr(self, "made", 0) + 1  # so that every commit has a tree of its own
        (self.repo / "bread").write_text(str(self.made))
        return self.commit("%s: done\n\n%s: %s\n\nCo-Authored-By: Someone <someone@example.com>" % (unit, trailer, unit))

    def command(self, *args):
        return [sys.executable, str(SHIP / "ship.py"), *args]

    def ship(self, *args, code=0, cwd=None):
        """A call with --json, in this process because starting Python would take most of the time. `command` is for a call of its own."""
        import ship

        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.dict(os.environ, self.env, clear=True), contextlib.chdir(cwd or self.repo), mock.patch("os.fsync"),
            mock.patch("os.execv", side_effect=AssertionError("handed over to another version")),
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err),
        ):
            returned = ship.main(["--json", *args])
        assert returned == code, out.getvalue() + err.getvalue()
        return json.loads(out.getvalue())

    def start(self, *args):
        self.run = self.ship("start", "plan.md", *args)["run"]
        self.record = self.state / "runs" / self.run / "record.jsonl"
        return self.run

    def events(self, event=None):
        found = [json.loads(line) for line in self.record.read_text().splitlines()]
        return [e for e in found if event in (None, e["event"])]

    def install(self, version):
        """A stand-in for an installed version that says how it was called."""
        folder = self.root / ".local/share/ship" / version / "ship"
        folder.mkdir(parents=True)
        (folder / "ship.py").write_text("import sys; print(%r, *sys.argv[1:])" % version)

    # The way of a unit through review and commit

    def open(self, unit="U1", **files):
        """Open a unit and write these files in its checkout."""
        self.path = Path(self.ship("next", unit)["checkout"])
        self.write(**(files or {unit + "_py": "bake()\n"}))
        return self.path

    def write(self, **files):
        for name, text in files.items():
            path = self.path / name.replace("__", "/").replace("_py", ".py")
            path.parent.mkdir(exist_ok=True)
            path.write_text(text)

    def submit(self, reviewer, *blocks, earlier=(), code=0, **more):
        """Hand in a result with one finding for each of `blocks`, the way a reviewer does."""
        one = {"title": "too salty", "where": "U1.py:1", "failure": "eating it, one is thirsty", "fix": "less salt", "from_fix": False}
        given = {"read": ["U1.py"], "findings": [{**one, "blocks": b} for b in blocks], "earlier": list(earlier), **more}
        path = self.root / "result.json"
        path.write_text(json.dumps(given))
        return self.ship("--run", self.run, "submit", "--key", reviewer["key"], str(path), code=code, cwd=self.root)

    def review(self, unit="U1", *blocks, closed=(), still=(), args=()):
        """Ask for the next review and hand in every result; the lead reviewer's holds the findings."""
        asked = self.ship("review", unit, *args)
        answers = [{"id": id, "closed": id in closed, "why": "tasted it"} for id in (*closed, *still)]
        for reviewer in asked["reviewers"]:
            lead = reviewer["role"] == "lead"
            self.submit(reviewer, *(blocks if lead else ()), earlier=answers if lead else ())
        return asked

    def message(self, text="Bake it\n\nCo-Authored-By: Someone <someone@example.com>\n"):
        path = self.root / "message"
        path.write_text(text)
        return str(path)

    def land(self, unit="U1", *args, code=0, **more):
        return self.ship("commit", unit, "--message-file", self.message(), *args, code=code, **more)

    def lead(self, *paths, code=0, text="Note it\n"):
        return self.ship("commit", "--lead", "--reason", "the owner decided", "--message-file", self.message(text), "--", *paths, code=code)

    def tree(self):
        """The tree a commit of everything in the checkout would have."""
        self.git("add", "-A")
        return self.git("write-tree")

    def checked(self, tree, *lines, unit=None, scope="unit", ok=True, parent="HEAD"):
        """What the second half records when a commit check passed and postponed tests. `HEAD~`: the commit is already there."""
        check = {"event": "check_run", "scope": scope, "parent": self.git("rev-parse", parent), "tree": tree, "ok": ok}
        self.append(check | {"seconds": 90, "postponed": list(lines), "log": "l"} | ({"unit": unit} if unit else {}))

    def append(self, *events):
        import record

        return record.append(self.record, *events)


@pytest.fixture
def project(tmp_path):
    return Project(tmp_path)


@pytest.fixture
def every_edit_is_read(monkeypatch):
    """The edits of the tests are far below the size from which a late edit is read."""
    import review

    monkeypatch.setattr(review, "SMALL", -1)
