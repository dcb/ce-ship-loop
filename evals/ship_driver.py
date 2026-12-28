#!/usr/bin/env python3
"""Play recorded histories (replay_run.py) against the real `ship`, each in a throwaway repository.

    python3 evals/ship_driver.py [--tool SHIP.PY] [HISTORY.json ...]
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import replay_run

TOOL = Path(__file__).resolve().parent.parent / "ship/ship.py"
DEFAULT = Path.home() / ".local/share/ship-evals/cases/histories"


class ShipDriver:
    """One history: one repository, one run and one unit below `root`."""

    def __init__(self, root, tool=TOOL):
        self.root, self.tool, self.repo, self.edits = Path(root), tool, Path(root) / "repo", 0
        self.failing = self.root / "failing"  # while it exists, the project's check fails
        self.keys, self.replaced = {}, {}
        kept = {k: v for k, v in os.environ.items() if not k.startswith(("SHIP_", "GIT_"))}
        self.env = kept | {"HOME": str(root), "SHIP_STATE": str(self.root / "state")}
        self.env |= {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.fsync", "GIT_CONFIG_VALUE_0": "none"}  # quicker, and nothing here has to last
        for who in ("AUTHOR", "COMMITTER"):
            self.env |= {"GIT_%s_NAME" % who: "Replay", "GIT_%s_EMAIL" % who: "replay@example.com"}

    def do(self, action, inputs):
        return getattr(self, action)(**inputs)

    def git(self, *args):
        subprocess.run(["git", "-C", self.repo, *args], env=self.env, check=True, capture_output=True)

    def ship(self, *args):
        """Run a command. `next` becomes the name of the step that moves on, as the histories give it.

        A refused commit gives no command for a review, which is the lead's, but the kind that is due or the exits."""
        done = subprocess.run([sys.executable, self.tool, "--json", *args], cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.answer = answer = json.loads(done.stdout)
        said = (answer["next"] or "").split()
        steps = [name for name in ("review", "commit", "area") if name in said]
        steps = ["exit"] if answer.get("offered") else ["review"] if done.returncode == 1 and answer.get("kind") else steps
        outcome = {"code": done.returncode, "next": steps[0] if steps else None}
        return outcome | {k: answer[k] for k in ("kind", "offered") if k in answer}

    def open(self, unit, specialists=()):
        self.unit = unit
        self.paths = ["code.txt", *("%s/part.txt" % role for role in specialists)]
        settings = {"branch": "main", "check": "test ! -e '%s'" % self.failing, "check_area": "true", "check_step": "true"}
        lines = ["%s = %s" % (k, json.dumps(v)) for k, v in settings.items()]
        lines += ["[specialists]", *('%s = ["%s/**"]' % (role, role) for role in specialists)]
        self.repo.mkdir()
        (self.repo / "ship.toml").write_text("\n".join(lines) + "\n")
        (self.repo / "plan.md").write_text("### %s. Replayed unit\n\n**Area:** replay\n**Critical:** it is fresh.\n\nBuild it.\n" % unit)
        self.git("init", "-q", "-b", "main")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "start")
        self.ship("start", "plan.md")
        outcome = self.ship("next", unit)
        self.checkout = Path(self.answer["checkout"])
        return outcome

    def edit(self, what):
        self.edits += 1
        for path in self.paths if what == "build" else self.paths[:1]:
            (self.checkout / path).parent.mkdir(exist_ok=True)
            change = "%s %d\n" % (what, self.edits)
            # A change in the recorded post-review edit cases needs a new review, even with Ship's small-edit allowance.
            (self.checkout / path).write_text(change * (101 if what == "after-clean" else 1))
        return {"code": 0}

    def review(self, replace=None):
        outcome = self.ship("review", self.unit, *(["--replace", replace] if replace else []))
        for reviewer in self.answer.get("reviewers", []):
            self.replaced[reviewer["role"]] = self.keys.get(reviewer["role"])
            self.keys[reviewer["role"]] = reviewer["key"]
        return outcome

    def submit(self, role, blocking=0, still_open=0, noted=0, key="current"):
        self.ship("status")
        found = [f["id"] for unit in self.answer["units"] for f in unit["blocking"]] if role == "lead" else []
        one = {"title": "replayed", "where": "code.txt:1", "failure": "as recorded", "fix": "as recorded", "from_fix": False}
        result = {
            "read": self.paths,
            "findings": [{**one, "blocks": "requirement"}] * blocking + [{**one, "blocks": None}] * noted,
            "earlier": [{"id": id, "closed": n >= still_open, "why": "as recorded"} for n, id in enumerate(found)],
        }
        file = self.root / "result.json"
        file.write_text(json.dumps(result))
        return self.ship("submit", "--key", (self.replaced if key == "replaced" else self.keys)[role], str(file))

    def lose_reviewer(self, role):
        return {"code": 0}  # it never hands in, so nothing happens

    def exit(self, exit, reason):
        return self.ship("review", self.unit, "--exit", exit, "--reason", reason)

    def check(self, ok):
        self.failing.unlink(missing_ok=True) if ok else self.failing.touch()
        return {"code": 0}

    def commit(self):
        message = self.root / "message"
        message.write_text("Replayed\n")
        return self.ship("commit", self.unit, "--message-file", str(message))

    def rebase(self):
        self.edits += 1
        (self.repo / "other.txt").write_text("%d\n" % self.edits)
        self.git("add", "other.txt")
        self.git("commit", "-q", "--no-verify", "-m", "another unit")
        return {"code": 0}

    def area(self, area):
        return self.ship("area", area)


def play(path, tool=TOOL):
    with tempfile.TemporaryDirectory(prefix="ship-history-") as root:
        return replay_run.play(replay_run.load(path), ShipDriver(root, tool))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Play recorded histories against the real ship.")
    parser.add_argument("--tool", type=Path, default=TOOL, help="the ship.py to judge")
    parser.add_argument("histories", nargs="*", type=Path)
    args = parser.parse_args(argv)
    paths = args.histories or sorted(DEFAULT.glob("*.json"))
    differences = {path.stem: play(path, args.tool.resolve()) for path in paths}
    for name, difference in differences.items():
        print("%s: %s" % (name, difference or "as expected"))
    return 1 if any(differences.values()) or not paths else 0


if __name__ == "__main__":
    sys.exit(main())
