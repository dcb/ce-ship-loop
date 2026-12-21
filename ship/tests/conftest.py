import json
import os
import subprocess
import sys
from pathlib import Path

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
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("SHIP_", "GIT_"))}
        self.env |= {"SHIP_STATE": str(self.state), "HOME": str(root), "PYTHONDONTWRITEBYTECODE": "1"}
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
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def finish(self, unit, trailer="Plan-Unit"):
        self.made = getattr(self, "made", 0) + 1  # so that every commit has a tree of its own
        (self.repo / "bread").write_text(str(self.made))
        return self.commit("%s: done\n\n%s: %s\n\nCo-Authored-By: Someone <someone@example.com>" % (unit, trailer, unit))

    def command(self, *args):
        return [sys.executable, str(SHIP / "ship.py"), *args]

    def ship(self, *args, code=0, cwd=None):
        done = subprocess.run(self.command("--json", *args), cwd=cwd or self.repo, env=self.env, capture_output=True, text=True)
        assert done.returncode == code, done.stdout + done.stderr
        return json.loads(done.stdout)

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
