#!/usr/bin/env python3
"""mutator with at most QUALITY_RUN_MAX_PER_LINE mutants per source line.

mutator's CLI selects whole lines (--lines), never one site of a line, so quality-run starts the pinned
tool through this file when MUTATION_MAX_PER_LINE is set. It only filters the site list the tool's engine
reads (read-only use of its modules; the installed files are untouched). Run with the tool venv's python.
"""
import os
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


def main() -> int:
    cap = int(os.environ["QUALITY_RUN_MAX_PER_LINE"])
    from mutator import cli, engine
    original = engine.sites_in_file
    engine.sites_in_file = lambda *a, **k: keep_sites(original(*a, **k), cap)
    sys.argv[0] = "mutator"
    return cli.main()


if __name__ == "__main__":
    sys.exit(main())
