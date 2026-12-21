#!/usr/bin/env python3
"""mutator with at most QUALITY_RUN_MAX_PER_LINE mutants per source line.

mutator's CLI selects whole lines (--lines), never one site of a line, so quality-run starts the pinned
tool through this file when MUTATION_MAX_PER_LINE is set. It adapts site selection and timed test verdicts
without changing the installed tool. Run with the tool venv's python.
"""
import math
import json
import os
import tempfile
from functools import partial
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


def go_additions(source, sites):
    """Use a separator fault for proven string joins, and subtraction for numeric addition."""
    import re
    from dataclasses import replace
    from mutator.functions import mutation_id
    from mutator.crapper_link import ensure_crapper

    if not any(s.original == "+" and s.mutant == "-" for s in sites):
        return sites
    _, tree = ensure_crapper().languages.treesitter.parse(source, "go")
    root = tree.root_node
    literals = {"interpreted_string_literal", "raw_string_literal"}
    constants = set()
    for declaration in root.named_children:
        if declaration.type != "const_declaration":
            continue
        for spec in declaration.named_children:
            name = spec.child_by_field_name("name")
            value = spec.child_by_field_name("value")
            if name and value and value.named_child_count == 1 and value.named_children[0].type in literals:
                constants.add(name.text)

    def is_string(node):
        while node and node.type == "parenthesized_expression":
            node = node.named_children[0]
        if not node:
            return False
        if node.type in literals:
            return True
        if node.type != "identifier" or node.text not in constants:
            return False
        # Avoid applying a package constant's type to a locally shadowed identifier.
        owner = node.parent
        while owner and owner.type not in ("function_declaration", "method_declaration"):
            owner = owner.parent
        return bool(owner and len(re.findall(rb"\b" + re.escape(node.text) + rb"\b", owner.text)) == 1)

    result = []
    for site in sites:
        if site.original == "+" and site.mutant == "-":
            expr = root.descendant_for_byte_range(site.start, site.end).parent
            if expr and expr.type == "binary_expression" and any(
                    is_string(expr.child_by_field_name(side)) for side in ("left", "right")):
                replacement = '+ "!" +'
                site = replace(site, mutant=replacement, category="string",
                               mutation_id=mutation_id(site.file, site.namespace, site.form_id, site.start,
                                                       site.end, site.original, replacement))
        result.append(site)
    return result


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


def outer_timeout(seconds):
    """Allow compilation and one watchdog interval per wave of queued timed Go tests."""
    workers = max(1, int(os.environ.get("SHIP_CPU_WIDTH", "1")))
    lanes = max(1, int(os.environ.get("SHIP_TEST_LANES", "1")))
    # The timed adapter allows 60s for an unmeasured test. Keep its own
    # watchdog and the enclosing quality-run wall budget independent.
    return max(seconds, 30 + 60 * math.ceil(workers / lanes))


def checked_execute(original, directory, site, root, relative, source, runner, command, cwd, timeout, file_key):
    """The pinned engine treats every nonzero exit as a kill. Keep timeouts unresolved."""
    class CheckedRunner:
        def run(self, cmd, workdir, seconds):
            result = runner.run(cmd, workdir, outer_timeout(seconds))
            reason = None
            if result.timed_out:
                reason = "outer timeout"
            elif result.code and "MUTATION_INCONCLUSIVE" in result.output:
                reason = result.output.split("MUTATION_INCONCLUSIVE")[-1].strip()[:200]
            if reason:
                row = dict(file=file_key, line=site.line, description=site.description, reason=reason)
                print("SHIP_UNRESOLVED " + json.dumps(row), flush=True)
                if os.environ.get("SHIP_TEST_EVENTS"):
                    with open(os.environ["SHIP_TEST_EVENTS"], "a") as out:
                        out.write(json.dumps(dict(unresolved=row)) + "\n")
                # The engine only supports a binary verdict. Leave this site open for review.
                from dataclasses import replace
                return replace(result, code=0, timed_out=False)
            return result
    return original(directory, site, root, relative, source, CheckedRunner(), command, cwd, timeout, file_key)


def check_worker(run_mutants, root, source, original, sites, max_workers,
                 runner, command, cwd, timeout, file_key, outcomes):
    """Prove the Python command works in the worker layout before scoring any site."""
    if sites and source.suffix == ".py":
        from mutator import workers

        relative = source.resolve().relative_to(root.resolve()).as_posix()
        # A root baseline can pass while a linked launcher refuses its worker.
        # Discard the probe's side effects before the real workers are built.
        base = workers.new_run_dir(root)
        try:
            worker, = workers.create_workers(base, root, relative, original, 1)
            result = runner.run(command, workers.mapped_cwd(worker, root, cwd), timeout)
            if result.timed_out or result.code:
                reason = "timeout" if result.timed_out else f"exit {result.code}"
                print(f"FAIL unmutated Python worker for {file_key} ({reason})", file=sys.stderr)
                raise SystemExit(2)
        finally:
            workers.delete_tree(base)
    return run_mutants(root, source, original, sites, max_workers, runner, command,
                       cwd, timeout, file_key, outcomes)


def main() -> int:
    cap = int(os.environ["QUALITY_RUN_MAX_PER_LINE"])
    from mutator import cli, engine
    engine.run_mutants = partial(check_worker, engine.run_mutants)
    if os.environ.get("SHIP_PACKAGE_BASELINES") in ("refresh", "reuse") and hasattr(engine, "_remember_baseline"):
        engine._remember_baseline = partial(time_baseline, engine._remember_baseline)
    if os.environ.get("SHIP_TEST_TIMING") == "1":
        from mutator import workers
        workers._execute = partial(checked_execute, workers._execute)
    original = engine.sites_in_file
    def select(source, path, root, file_key):
        sites = keep_sites(original(source, path, root, file_key), cap)
        return go_additions(source, sites) if path.suffix == ".go" else sites

    engine.sites_in_file = select
    sys.argv[0] = "mutator"
    return cli.main()


if __name__ == "__main__":
    sys.exit(main())
