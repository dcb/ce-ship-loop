#!/usr/bin/env python3
"""Play recorded run histories (section 6 of the contract) through a driver and compare each step.

A driver is any object with `do(action, inputs) -> outcome`. `outcome` is a dict holding `code` and, for the steps
that expect them, `kind`, `offered` and `next`. The meaning of the inputs and outcomes is in README.md.
"""

import argparse
import json
import sys
from pathlib import Path

ACTIONS = ("open", "edit", "review", "submit", "exit", "commit", "rebase", "check", "area", "lose_reviewer")
EXPECT = ("code", "kind", "offered", "next")


def load(path):
    history = json.loads(Path(path).read_text())
    for key in ("name", "why", "steps"):
        if not history.get(key):
            raise ValueError(f"{path}: no `{key}`")
    for number, step in enumerate(history["steps"], 1):
        where = f"{path}: step {number}"
        if set(step) - {"do", "with", "expect"} or step.get("do") not in ACTIONS:
            raise ValueError(f"{where}: a step is `do` (one of {', '.join(ACTIONS)}), `with` and `expect`")
        expect = step.get("expect", {})
        if set(expect) - set(EXPECT) or expect.get("code") not in (0, 1, 2, 3):
            raise ValueError(f"{where}: `expect` holds a `code` of 0 to 3 and only {', '.join(EXPECT)}")
    return history


def play(history, driver):
    """Return None when every step came out as expected, else what the first differing step did."""
    for number, step in enumerate(history["steps"], 1):
        got = driver.do(step["do"], dict(step.get("with", {})))
        for key, want in step["expect"].items():
            have = got.get(key)
            if key == "offered" and have is not None:
                want, have = sorted(want), sorted(have)
            if have != want:
                return f"{history['name']} step {number} ({step['do']}): {key} is {have!r}, expected {want!r}"
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description="Check the form of recorded histories.")
    parser.add_argument("folder", nargs="?", type=Path, default=Path.home() / ".local/share/ship-evals/cases/histories")
    folder = parser.parse_args(argv).folder
    paths = sorted(folder.glob("*.json"))
    if not paths:
        print(f"no histories in {folder}", file=sys.stderr)
        return 1
    for path in paths:
        try:
            history = load(path)
        except (OSError, ValueError) as error:
            print(error, file=sys.stderr)
            return 1
        print(f"{history['name']}: {len(history['steps'])} steps")
    return 0


if __name__ == "__main__":
    sys.exit(main())
