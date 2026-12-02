"""Duplication adapter: jscpd, for the languages dryer does not read (PHP, JavaScript, CoffeeScript).

quality-run.py loads every module in this directory. An adapter provides NAME,
language_of(path), is_test(path), problem(tools), command(...), and read_report(...);
adding a tool is adding a module, with no change to the runner or plan-guard.

PHP and JavaScript functions are compared by structure (jscpd's scored `similar`
pairs) and every language by exact token sequence. CoffeeScript gets the exact
comparison only.

Python 3.9, standard library only.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

NAME = "jscpd"
EXTENSIONS = {
    ".php": "php", ".phtml": "php", ".js": "javascript", ".mjs": "javascript",
    ".cjs": "javascript", ".jsx": "jsx", ".coffee": "coffeescript",
}
IGNORE = "**/node_modules/**,**/vendor/**,**/.git/**,**/*.min.js"
MIN_TOKENS, MIN_LINES = 50, 5
TEST_DIRS = {"test", "tests", "__tests__", "spec", "specs"}


def language_of(path: str):
    p = Path(path)
    if {"node_modules", "vendor"} & set(p.parts) or p.name.endswith(".min.js"):
        return None
    return EXTENSIONS.get(p.suffix)


def is_test(path: str) -> bool:
    p = Path(path)
    stem = p.name[: -len(p.suffix)] if p.suffix else p.name
    return (bool(TEST_DIRS & set(p.parts[:-1])) or stem.endswith((".test", ".spec", "_test", "_spec"))
            or stem.startswith("test_") or (p.suffix == ".php" and stem.endswith("Test")))


def executable(tools: Path) -> Path:
    return tools / "jscpd" / "jscpd"


def problem(tools: Path):
    exe = executable(tools)
    if os.access(str(exe), os.X_OK):
        return None
    return "jscpd is not installed at %s; run ship-loop/tools/scripts/jscpd-sync.py" % exe


def command(tools: Path, threshold: float, out: Path) -> list:
    # An explicit empty config: a project's .jscpd.json must not decide what is measured.
    config = out / "config.json"
    config.write_text("{}\n", encoding="utf-8")
    return [str(executable(tools)), "--config", str(config), "--format", ",".join(sorted(set(EXTENSIONS.values()))),
            "--formats-exts", "php:php,phtml;javascript:js,mjs,cjs",
            "--ignore", IGNORE, "--min-tokens", str(MIN_TOKENS), "--min-lines", str(MIN_LINES),
            "--similarity=%r" % threshold, "--reporters", "json,edn", "--output", str(out), "--no-colors", "."]


def _name(value: str) -> str:
    return value[2:] if value.startswith("./") else value


def _records(path: Path):
    """One candidate's EDN text at a time: a whole-tree report can run to hundreds of megabytes."""
    record = []
    with open(str(path), encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if line.lstrip().startswith("{:score"):
                if record:
                    yield "".join(record)
                record = [line]
            elif record:
                record.append(line)
    if record:
        yield "".join(record)


def _overlap(a: dict, b: dict) -> bool:
    return (a[":file"] == b[":file"] and a[":start-line"] <= b[":end-line"]
            and b[":start-line"] <= a[":end-line"])


def read_report(out: Path, files: list, read_edn) -> dict:
    """The candidates with a side in `files`, in dryer's report shape. Raises ValueError or
    KeyError on a report this adapter does not understand."""
    edn, exact = out / "jscpd-report.edn", out / "jscpd-report.json"
    if not edn.is_file() or not exact.is_file():
        raise ValueError("jscpd wrote no report")
    wanted = set(files)
    needles = ['"%s"' % f.replace("\\", "\\\\").replace('"', '\\"') for f in files]
    found = []
    for text in _records(edn):
        if not any(n in text for n in needles):
            continue
        item = read_edn(text)
        if {item[":left"][":file"], item[":right"][":file"]} & wanted:
            found.append(item)
    with open(str(exact), encoding="utf-8") as handle:
        clones = json.load(handle)["duplicates"]
    for clone in clones:
        if clone.get("kind") != "exact":
            continue
        left, right = ({":file": _name(clone[k]["name"]), ":start-line": clone[k]["start"],
                        ":end-line": clone[k]["end"]} for k in ("firstFile", "secondFile"))
        if not {left[":file"], right[":file"]} & wanted:
            continue
        if any((_overlap(left, f[":left"]) and _overlap(right, f[":right"]))
               or (_overlap(left, f[":right"]) and _overlap(right, f[":left"])) for f in found):
            continue
        found.append({":score": 1.0, ":left": left, ":right": right})
    return {":candidates": found}
