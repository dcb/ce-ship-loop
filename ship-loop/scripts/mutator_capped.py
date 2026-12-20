#!/usr/bin/env python3
"""mutator with at most QUALITY_RUN_MAX_PER_LINE mutants per source line.

mutator's CLI selects whole lines (--lines), never one site of a line, so quality-run starts the pinned
tool through this file when MUTATION_MAX_PER_LINE is set. It only filters the site list the tool's engine
reads (read-only use of its modules; the installed files are untouched). Run with the tool venv's python.
"""
import math
import os
import tempfile
from pathlib import Path
import sys

LOGIC = {"comparison", "equality", "logical"}


def rank(site) -> int:
    """Boundary and logic operators (relational, equality, &&/||, negation) before arithmetic and constants."""
    return 0 if site.category in LOGIC or site.original == "!" else 1


def keep_sites(sites: list, cap: int) -> list:
    """At most `cap` sites per line: the best-ranked, then the first in the line. Stable across runs."""
    by_line = {}
    for site in sites:
        by_line.setdefault(site.line, []).append(site)
    keep = set()
    for group in by_line.values():
        for site in sorted(group, key=lambda s: (rank(s), s.start, s.original, s.mutant))[:cap]:
            keep.add(id(site))
    return [s for s in sites if id(s) in keep]


def time_baseline(original, baselines, cache_key, runner, command, cwd):
    """Credit reused green packages for timeout calibration only, never wall-time accounting."""
    if cache_key in baselines:
        return
    with tempfile.TemporaryDirectory() as folder:
        record = Path(folder) / "baseline-seconds"
        os.environ["SHIP_BASELINE_CREDIT"] = str(record)
        try:
            original(baselines, cache_key, runner, command, cwd)
        finally:
            os.environ.pop("SHIP_BASELINE_CREDIT", None)
        passed, seconds, tail = baselines[cache_key]
        if passed and record.exists():
            credits = [float(line) for line in record.read_text().splitlines()]
            if not all(math.isfinite(x) and 0 < x <= 3600 for x in credits):
                raise ValueError("invalid package baseline duration")
            baselines[cache_key] = (passed, seconds + sum(credits), tail)


def main() -> int:
    cap = int(os.environ["QUALITY_RUN_MAX_PER_LINE"])
    from mutator import cli, engine
    if os.environ.get("SHIP_PACKAGE_BASELINES") in ("refresh", "reuse") and hasattr(engine, "_remember_baseline"):
        from functools import partial
        engine._remember_baseline = partial(time_baseline, engine._remember_baseline)
    original = engine.sites_in_file
    engine.sites_in_file = lambda *a, **k: keep_sites(original(*a, **k), cap)
    sys.argv[0] = "mutator"
    return cli.main()


if __name__ == "__main__":
    sys.exit(main())
