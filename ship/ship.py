#!/usr/bin/env python3
"""ship: build a plan unit by unit. CONTRACT.md beside this file says what each command promises."""

import argparse
import json
import math
import os
import re
import shlex
import signal
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import commit
import pictures
import plan as plans
import review
import version as versions
from checkout import BROKEN, CHECK_FAILED, REFUSED, Refused, change_in, checkouts, git, replay, remove_checkout, result, snapshot, top_of, tree_of
from record import Run, append, command_line, locked, open_runs, private_dir, read_settings, state_dir, write_file

HERE = Path(__file__).resolve()
ROOT = HERE.parent.parent  # the folder of this version, with its instructions


def versions_dir():
    return Path.home() / ".local/share/ship"


def own_version():
    """The folder this version was installed in, or `dev` when it runs from a source checkout."""
    return ROOT.name if ROOT.parent == versions_dir().resolve() else "dev"


def installed():
    return sorted(tool.parent.parent.name for tool in versions_dir().glob("*/ship/ship.py"))


def choose_run(args):
    if args.run:
        return Run(args.run)
    runs = open_runs(top_of(Path.cwd()))
    if not runs:
        why = "No run is open in this repository. Open one with `ship start` and the path of the plan.\nInstructions: %s" % ROOT
        raise Refused(why, code=BROKEN, instructions=str(ROOT))
    if len(runs) > 1:
        commands = [run.command(*args.argv) for run in runs]
        listed = "".join("\nBranch %s, in %s:\n  %s" % (run.branch, run.repo, c) for c, run in zip(commands, runs))
        raise Refused("Several runs are open in this repository. Use the line of yours:" + listed, code=BROKEN, commands=commands)
    return runs[0]


def current_run(args, run=None):
    """The run as the record has it now. A run keeps its version, so a call made with another one is handed over to that."""
    run = Run(run.id) if run else choose_run(args)
    if run.version != own_version() and args.function is not cmd_upgrade:
        if run.version not in installed():
            others = "".join("\n  " + run.command("upgrade", v) for v in installed())
            raise Refused("Run %s uses version %s, which is not installed. Install it, or move the run:%s" % (run.id, run.version, others), code=BROKEN)
        os.execv(sys.executable, [sys.executable, str(versions_dir() / run.version / "ship/ship.py"), *sys.argv[1:]])
    return run


def open_run(args, run=None):
    run = current_run(args, run)
    if run.closed is not None:
        raise Refused("Run %s is closed: %s." % (run.id, run.closed), run.command("status"), BROKEN)
    return run


def buildable_run(args, run=None):
    run = open_run(args, run)
    require_order(run.plan, run.plan_path, check_plan(run))
    return run


def alone(run):
    """The run's one lock. Whatever opens units, or closes or upgrades the run, does it in here, on a new view of the run."""
    return locked(run.dir / "run.lock", "Another command is opening a unit, closing or upgrading this run.")


def require_order(plan, path, fixed):
    if plan.problems:
        raise Refused("%s cannot be built in order. %s" % (path, " ".join(plan.problems)), fixed, REFUSED, problems=plan.problems)


def check_plan(run):
    return command_line("plan", value=str(Path(run.repo) / run.plan_path))


def cmd_plan(args):
    path = Path(args.plan)
    try:
        plan = plans.parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as error:
        raise Refused("The plan %s cannot be read: %s. Give the path of a plan file." % (path, error), code=BROKEN) from None
    require_order(plan, path, command_line("plan", value=args.plan))
    units = plan.units.values()
    large = {u.id: u.size for u in units if (u.size or 0) > plans.PLANNED_LINES}
    no_area = [u.id for u in units if not u.area]
    listed = ", ".join("%s (%d)" % item for item in large.items())
    details = ["Planned above %d lines, split them if you can: %s" % (plans.PLANNED_LINES, listed)] if large else []
    details += ["Without an area, so checked only at the end of the step: " + ", ".join(no_area)] if no_area else []
    facts = {"units": list(plan.units), "areas": plan.areas(), "over_size": large, "without_area": no_area}
    return result("%d units in %d areas can be built in order." % (len(units), len(plan.areas())), command_line("start", value=args.plan), details, **facts)


def cmd_start(args):
    repo = top_of(Path.cwd())
    plan = Path(args.plan).resolve()
    if not plan.is_relative_to(repo.resolve()):
        raise Refused("The plan %s is not in this checkout (%s). Go to the checkout it is in." % (plan, repo), code=BROKEN)
    plan_path = plan.relative_to(repo.resolve()).as_posix()
    runs = private_dir(private_dir(state_dir()) / "runs")
    with locked(runs / "start.lock", "Another run is being started."):
        try:
            branch = args.branch or read_settings((repo / "ship.toml").read_text(encoding="utf-8", errors="replace"))["branch"]
        except FileNotFoundError:
            raise Refused("%s has no ship.toml. Write one (CONTRACT.md, section 2) and commit it." % repo, code=BROKEN) from None
        tip = git(repo, "rev-parse", "--verify", "--quiet", "refs/heads/" + branch, check=False)
        if not tip:
            raise Refused("There is no branch %s here. Name the build branch with --branch or in ship.toml." % branch, code=BROKEN)
        base = git(repo, "rev-parse", "--verify", "--quiet", (args.base or tip) + "^{commit}", check=False)
        if not base or git(repo, "merge-base", "--is-ancestor", base, tip, check=False) is None:
            raise Refused("%s is not in the history of %s. Give --base a commit that is." % (args.base, branch), code=BROKEN)
        for run in open_runs(repo):
            if run.branch == branch:
                raise Refused("Run %s is already open on %s." % (run.id, branch), run.command("status"), BROKEN, run=run.id)
        checked = {path: git(repo, "show", "%s:%s" % (tip, path), check=False) for path in ("ship.toml", plan_path)}
        for path, text in checked.items():
            if text is None:
                raise Refused("%s is not committed on %s. Commit it there, then start again." % (path, branch), code=BROKEN)
        read_settings(checked["ship.toml"])
        require_order(plans.parse(checked[plan_path]), plan_path, command_line("plan", value=args.plan))
        name = "%s-%s" % (re.sub(r"[^\w.-]+", "-", branch).strip("-") or "run", datetime.now(timezone.utc).strftime("%Y%m%d"))
        run_id = next(n for n in [name] + ["%s-%d" % (name, i) for i in range(2, 1000)] if not (runs / n).exists())
        event = {"event": "run_started", "version": own_version(), "repo": str(repo), "branch": branch, "base": base, "plan": plan_path}
        append(private_dir(runs / run_id) / "record.jsonl", event)
    run = Run(run_id)
    warning = commit.restore_hook(repo)
    message = "Run %s is open on %s, from %s, with %d units." % (run.id, branch, base[:10], len(run.plan.units))
    facts = {"run": run.id, "branch": branch, "base": base, "version": run.version, "done": list(run.done)}
    return result(message, run.command("next"), warning.splitlines(), **facts)


def list_units(args, run):
    can_start, units = run.can_start(), run.plan.units
    begun = run.open.keys() | run.set_aside.keys() | run.done.keys() | set(can_start)
    waiting = {u: run.why_not(u) for u in units if u not in begun}
    room = max(0, run.settings["open_units"] - len(run.open))
    details = ["%s  %s  [%s]" % (u, units[u].title, units[u].area or "no area") for u in can_start]
    details += ["", "Open:"] + ["%s  in %s" % (u, e["checkout"]) for u, e in run.open.items()] if run.open else []
    details += ["", "Set aside:"] + ["%s  %s" % (u, e["reason"]) for u, e in run.set_aside.items()] if run.set_aside else []
    details += ["", "Not yet:"] + ["%s  %s" % item for item in waiting.items()] if waiting else []
    message = "%d units can start." % len(can_start)
    if not room:
        message = "%d units are open, the most ship.toml allows. When one is finished, %d can start." % (len(run.open), len(can_start))
    resume = {u: e["seq"] for u, e in run.set_aside.items() if e.get("after_area") and u in units and not run.why_not(u)}
    parked = {u: e for u, e in run.set_aside.items() if e.get("owner_wait")}
    waiting_owner = {(e["unit"], e["writer"]): e["owner_wait"] for e in run.of("exit_chosen") if e.get("owner_wait")}
    ready = [e for e in run.events if e["event"] == "owner_repair" or
             e["event"] == "owner_answer" and e["choice"] != "Set aside"]
    answered = {(e.get("unit"), e["writer"]): e["question"] for e in ready}
    resume_owner = {u: {"writer": e["writer"], "wait": answered[key]} for u, e in (parked | run.open).items()
                    if (key := (u, e.get("writer"))) in answered and answered[key] == waiting_owner.get(key)
                    and u in units and not run.why_not(u)}
    sessions, claimed = {}, set()
    for u in [*can_start, *resume]:
        name, session = run.predecessor(u)
        sessions[u] = session if name not in claimed else None
        claimed.add(name)
    facts = {"can_start": can_start, "resume": resume, "room": room, "open": list(run.open), "set_aside": list(run.set_aside),
             "waiting": waiting, "done": list(run.done), "disk_low": run.disk_low(), "parked": list(parked),
             "resume_owner": resume_owner,
             "builders": {u: {"size": units[u].size, "model": units[u].builder, "pictures": units[u].pictures,
                              "continuation": sessions[u]}
                          for u in [*can_start, *resume]}}
    next = run.command("next", can_start[0]) if can_start and room else run.command("status")
    return result(message, next, details, **facts)


def open_unit(args, run):
    with alone(run) as lock:
        run = buildable_run(args, run)
        unit, run.lock = args.unit, lock
        if args.owner_repair:
            run.require_writer(unit, args.writer)
            parked = run.set_aside.get(unit, {})
            if not parked.get("owner_wait"):
                return result("The unit is already out of the picture wait.", parked=False)
            if ((parked["writer"], parked["owner_wait"]) != (args.writer, args.owner_repair)
                    or parked.get("abandon_reviews") or not review.blocking(run, unit)):
                raise Refused("This picture wait cannot be ended for repairs.", code=BROKEN)
            key = {"unit": unit, "writer": args.writer, "question": args.owner_repair}
            if not run.of("owner_repair", **key):
                run.record({"event": "owner_repair", **key})
            return result("The unit can resume for repairs.", parked=True)
        if args.owner_answer:
            try:
                answer = json.loads(Path(args.owner_answer).read_text(encoding="utf-8"))
                question, choice = answer["question"], answer["choice"]
                if not args.writer or choice not in ("Approve", "Answer", "Set aside") or not isinstance(question, str) or not question.strip():
                    raise ValueError("the answer needs a writer, question and valid choice")
                if choice == "Answer" and (not isinstance(answer.get("reason"), str) or not answer["reason"].strip()):
                    raise ValueError("Answer needs the owner's words")
                if saved := answer.get("pictures"):
                    root = pictures.picture_root(run, args.writer)
                    files = pictures.picture_files(root, saved["folder"], saved["show"], True)
                    if not 1 <= len(files) <= 5 or saved["digests"].keys() != files.keys():
                        raise ValueError("the answer must belong to the shown pictures")
            except (AttributeError, KeyError, TypeError, ValueError) as error:
                raise Refused("Invalid owner answer: %s." % error, code=BROKEN) from None
            run.require_writer(unit, args.writer)
            parked = run.set_aside.get(unit, {})
            if parked.get("owner_wait") and (parked["writer"], parked["owner_wait"]) != (args.writer, answer["question"]):
                raise Refused("The answer does not belong to this unit's pending question.", code=BROKEN)
            key = {"unit": unit, "writer": args.writer, "question": answer["question"]}
            if not run.of("owner_answer", **key):
                if unit and not parked.get("owner_wait") and run.open.get(unit, {}).get("writer") != args.writer:
                    raise Refused("This workflow no longer holds the unit for an owner answer.", code=BROKEN)
                run.record({**answer, **key, "event": "owner_answer"})
            return result("Recorded the owner's answer.", parked=bool(parked.get("owner_wait")))
        if unit not in run.plan.units:
            raise Refused("%s has no unit %s on %s." % (run.plan_path, unit, run.branch), run.command("next"), BROKEN)
        if unit in run.done:
            raise Refused("%s is already committed (%s)." % (unit, run.done[unit][:10]), run.command("next"), BROKEN)
        run.require_writer(unit, args.writer)
        parked = run.set_aside.get(unit, {})
        stopped = bool(args.builder_stopped and args.builder_stopped.strip() and not args.writer)
        if stopped and parked.get("reason", "").startswith("Builder may still be active."):
            run.record({"event": "exit_chosen", "unit": unit, "exit": "set-aside", "reason": args.builder_stopped.strip(),
                        "builder_stopped": True, "abandon_reviews": True})
        elif parked.get("reason", "").startswith("Builder may still be active.") or (args.builder_stopped is not None
                and not (stopped and parked.get("builder_stopped") and parked["reason"] == args.builder_stopped.strip())):
            raise Refused("The earlier builder may still be active. Keep this checkout for the coordinator.", occupied=True)
        if parked.get("owner_wait") and parked["writer"] != args.writer:
            raise Refused("This unit is waiting for its owner's decision.", occupied=True)
        if args.writer and run.of("opening_ended", unit=unit, writer=args.writer):
            raise Refused("This workflow has already ended.", code=BROKEN)
        if args.builder_reused is not None:
            if not args.writer or unit not in run.open:
                raise Refused("Only the workflow holding an open unit may record its builder.", code=BROKEN)
            reused = args.builder_reused == "yes"
            if not run.of("builder_started", unit=unit, writer=args.writer, reused=reused):
                run.record({"event": "builder_started", "unit": unit, "writer": args.writer, "reused": reused})
            return result("Recorded the %s builder for %s." % ("reused" if reused else "fresh", unit))
        if unit not in run.open:
            why = run.why_not(unit)
            if why:
                raise Refused("%s %s." % (unit, why), run.command("next"), unit=unit, why=why, deferred=True)
            if len(run.open) >= run.settings["open_units"]:
                listed = ", ".join(run.open)
                raise Refused("%d units are open, the most ship.toml allows: %s." % (len(run.open), listed), run.command("status"), deferred=True)
            if run.disk_low() and not parked.get("owner_wait"):
                raise Refused("Free disk space on the checkout filesystem before opening more units.", disk_low=True)
            remove_finished(run)
        last = next(reversed(run.of("unit_opened", unit=unit)), None)
        if not last or Path(last["checkout"]) not in checkouts(run.repo) or not Path(last["checkout"]).is_dir():
            log = run.new_file("logs", "setup-" + unit, ".log")
            path = (run.predecessor(unit)[1] or {}).get("checkout") if args.continue_builder else None
            reuse = Path(path) if path and not os.path.lexists(path) and Path(path) not in checkouts(run.repo) else None
            last = {"checkout": str(run.prepare_checkout(unit, log, run.command("next", unit), path=reuse)), "base": run.tip}
        if last != run.open.get(unit):  # new, made again, or back from being set aside with its work
            event = {"event": "unit_opened", "unit": unit, "checkout": last["checkout"], "base": last["base"]}
            run.record(event | ({"writer": args.writer} if args.writer else {}))
    planned, path = run.plan.units[unit], last["checkout"]
    set_aside = run.of("exit_chosen", unit=unit, exit="set-aside")
    facts = {"unit": unit, "title": planned.title, "checkout": path, "base": last["base"], "text": planned.text, "instructions": str(ROOT),
             "contract_only": planned.contract_only, "pictures": planned.pictures, "aside": set_aside[-1]["reason"] if set_aside else None}
    facts |= {"requirements": {r: run.plan.definitions.get(r) for r in planned.requirements},
              "core_first": planned.core_first, "core_last": review.core_status(run, unit)}
    return result("%s is open in %s." % (unit, path), "cd %s" % shlex.quote(path), unit_brief(run, unit), **facts)


def unit_brief(run, unit):
    """Everything the plan says to the unit's builder."""
    planned = run.plan.units[unit]
    lines = ["Its checkout is %(checkout)s, started from commit %(base)s." % run.open[unit]] if unit in run.open else []
    lines.append("After the unit's commit that checkout is deleted, with every file that git ignores. Commit what must last.")
    only_contract = [d for d in planned.dependencies if d not in run.done and d in run.contracts]
    if only_contract:
        lines.append("Only the contract is committed so far of: " + ", ".join(only_contract))
    return [*lines, "", *run.says(unit)]


def remove_finished(run):
    """Remove the checkouts of units that are no longer open. Returns those kept because they hold work: {path: why}."""
    run.discard_interrupted("unit")
    kept = run.open.keys() | {u for u, e in run.set_aside.items() if e.get("abandon_reviews") or e.get("owner_wait")}
    paths = {e["checkout"] for e in run.of("unit_opened")} - {run.checkout(u) for u in kept}
    reasons = {path: remove_checkout(run.repo, path, run.branch) for path in sorted(paths)}
    return {path: why for path, why in reasons.items() if why}


def cmd_area(args):
    if bool(args.area) == args.step:
        raise Refused("Name one area, or give --step for the end of the step.", "ship area --help", BROKEN)
    run = buildable_run(args)
    with locked(run.dir / "check.lock", "An area or step check of this run is already running.", run.command("status")) as lock:
        run = buildable_run(args, run)
        run.lock = lock
        return run_check(run, None if args.step else args.area)


def cmd_check_review(args):
    run = buildable_run(args)
    run.require_writer(args.unit, args.writer)
    path = review.checkout_of(run, args.unit)
    change = change_in(path, run.tip)
    tree = tree_of(run.repo, change)
    counted = git(run.repo, "--attr-source=" + change, "diff", "--numstat", change + "^", change, "--", *review.WRITTEN)
    lines = sum(int(n) for row in counted.splitlines() if (n := row.split("\t")[0]).isdigit())
    integrated, conflicts = replay(run.repo, change, run.tip)
    planned = run.plan.units[args.unit]
    sensitive = bool(re.search(r"^\W*(Data|Contract first)\W*:", planned.text, re.M | re.I) or
                     re.search(r"\b(database|security)\b", planned.review, re.I) or
                     any(git(run.repo, "diff", "--name-only", change + "^", change, "--", ":(top,glob)" + pattern)
                         for pattern in run.settings["contract"]))
    moved = bool((args.sync or run.settings["check_beside"]) and not conflicts and tree != integrated and commit.move_on(run, path, change, integrated))
    if moved:
        tree = integrated
        change = change_in(path, run.tip)
    pictures_changed = moved
    if args.sync and args.tree:
        paths = review.specialist_paths(run, "usability") or [":(top,literal)" + p for p in review.names(run.repo, change + "^", change)]
        picture_base = git(run.repo, "merge-base", args.tree, run.tip)
        pictures_changed = bool(paths and review.names(run.repo, picture_base, change + "^", *paths))
    git(path, "update-ref", "refs/worktree/ship/checked", change)
    fields = {"tree": tree, "integrated": integrated if not conflicts else "", "lines": lines,
              "moved": moved, "pictures_changed": pictures_changed, "max_lines": run.settings["max_lines"],
              "sensitive": sensitive, "beside": bool(run.settings["check_beside"] and not conflicts),
              "beside_minutes": run.settings["beside_minutes"]}
    if lines > fields["max_lines"]:
        return result("%s has %s written lines. Split it before review." % (args.unit, lines), code=REFUSED, **fields)
    if run.settings["check_review"]:
        log = run.new_file("logs", "before-review-" + args.unit, ".log")
        limit = run.settings["check_minutes"] * 60
        ok, seconds, _ = run.execute("check_review", path, log, limit, SHIP_BASE=change + "^", SHIP_UNIT=args.unit)
        run.record({"event": "check_run", "scope": "review", "unit": args.unit, "tree": tree,
                    "ok": ok and snapshot(path) == tree, "seconds": seconds, "postponed": [], "log": log})
        if not run.events[-1]["ok"]:
            return result("The check before review failed or changed files. See %s." % (run.dir / log), code=CHECK_FAILED, **fields)
    return result("Ready for review.", **fields)


def cmd_review(args):
    if args.beside:
        return commit.check_beside(args, buildable_run)
    if args.pictures:
        return pictures.changed(args, buildable_run(args))
    return cmd_check_review(args) if args.check else review.ask(args, open_run if args.writer and args.exit == "set-aside" else buildable_run)


def run_check(run, area):
    """The check of one area, or of the step when area is None."""
    if area is None:
        if run.why_no_step():
            raise Refused("The step is not finished: %s." % run.why_no_step(), run.command("status"))
        name, setting, first, variables, again = "the step", "check_step", run.base, {}, run.command("area", "--step")
    else:
        if area not in run.plan.areas():
            raise Refused("The plan has no area '%s'. It has: %s." % (area, ", ".join(run.plan.areas())), run.command("status"), BROKEN)
        members = set(run.plan.areas()[area])
        first = next((c["parent"] for c in run.commits if members & {*c["units"], *c["contracts"]}), None)
        if first is None:
            raise Refused("Nothing of area %s is committed yet." % area, run.command("next"), BROKEN)
        name, setting, variables, again = "area " + area, "check_area", {"SHIP_AREA": area}, run.command("area", value=area)
    checks = run.postponed(area)
    lines = list(dict.fromkeys(line for check in checks for line in check["postponed"]))
    given = run.dir / run.new_file("postponed", name, ".txt")
    write_file(given, "".join(line + "\n" for line in lines))
    log = run.new_file("logs", name, ".log")
    run.discard_interrupted("check")
    path = run.prepare_checkout("check", log, again)
    closed, kept = False, {}
    try:
        ok, seconds, _ = run.execute(setting, path, log, SHIP_BASE=first, SHIP_POSTPONED_IN=given, **variables)
        check = {"event": "check_run", "scope": "area" if area else "step", "area": area, "commit": run.tip}
        check |= {"tree": git(run.repo, "rev-parse", run.tip + "^{tree}"), "ok": ok, "seconds": seconds}
        check |= {"postponed": lines, "covers": [c["seq"] for c in checks], "log": log}
        if area:
            with locked(run.dir / "land.lock", "A commit is landing before the area result can be recorded."):
                Run(run.id).record(check)
        elif not ok:
            run.record(check)
        else:
            with alone(run):
                now = Run(run.id)
                closed = now.closed is None and (now.tip, now.version) == (run.tip, run.version) and not now.why_no_step()
                now.record(check, *([{"event": "run_closed", "reason": "the step check passed"}] if closed else []))
                kept = remove_finished(now) if closed else {}
    finally:
        run.discard(path)
    fields = {"area": area, "passed": ok, "seconds": seconds, "log": str(run.dir / log), "postponed": lines}
    if not ok:
        wait = " Units outside the area that depend on it wait. Add a unit in that area" if area else " Add a unit"
        fix = " to the plan that fixes it and commit it. Then check again: %s" % again
        return result("The check of %s failed.%s%s" % (name, wait, fix), run.command("status"), [run.tail(log)], CHECK_FAILED, **fields)
    if closed:
        return result("The check of the step passed and run %s is closed." % run.id, None, ["Kept %s: %s." % item for item in kept.items()], kept=kept, **fields)
    late = "" if area else " Something was committed or changed while it ran, so the run stays as it is."
    return result("The check of %s passed.%s" % (name, late), run.command("status"), **fields)


def cmd_status(args):
    run = current_run(args)
    if args.unit_times:
        return record_unit_times(args, run)
    if args.close is not None:
        return close(args, run)
    if args.unit:
        return one_unit(args, run)
    plan, areas = run.plan, run.areas()
    states = {area: run.area_state(area) for area in areas}
    postponed = list(dict.fromkeys(line for check in run.postponed() for line in check["postponed"]))
    steps = what_next(run, states)
    edited = [] if own_version() == "dev" else versions.edited(ROOT)
    details = ["Plan %s, version %s, start commit %s" % (run.plan_path, run.version, run.base[:10]), "Instructions: %s" % ROOT]
    details += commit.restore_hook(run.repo).splitlines() if run.closed is None else []
    fix = "Changed since the installation: %s. Install %s again: it restores them or says what to do"
    details += [fix % (", ".join(edited), run.version)] if edited else []
    details += ["", "To do:"] + ["- %s%s" % (text, "  ->  " + command if command else "") for text, command in steps] if steps else []
    details += ["", "Areas:"] if areas else []
    for area, members in areas.items():
        checked = "" if states[area] == "building" else ", check " + states[area]
        details.append("  %s: %d of %d committed%s" % (area, len(run.done.keys() & members), len(members), checked))
    units = []
    for heading, group in (("Open units:", run.open), ("Set aside:", run.set_aside)):
        details += ["", heading] if group else []
        for unit in group:
            entry = about(run, unit)
            units.append(entry)
            details.append("  %(unit)s %(title)s, %(state)s since %(since)s, %(minutes)s test minutes, in %(checkout)s" % entry)
            details += ["    Reason: " + entry["reason"]] if entry["reason"] else []
            details += ["    %(id)s %(title)s (%(where)s)" % f for f in entry["blocking"]]
    details += ["", "Postponed tests, still to run:"] + ["  " + line for line in postponed] if postponed else []
    progress = (run.id, run.branch, len(run.done.keys() & plan.units), len(plan.units), len(run.open), run.minutes())
    message = "Run %s on %s: %d of %d units committed, %d open, %s test minutes." % progress
    repairs = [c["repair"] for c in run.commits if "repair" in c]
    return result(
        message + (" Closed: %s." % run.closed if run.closed is not None else ""),
        next((command for _, command in steps if command), None),
        details,
        **{"run": run.id, "plan": run.plan_path, "branch": run.branch, "version": run.version, "workflow_protocol": 1,
           "base": run.base, "closed": run.closed},
        **{"problems": plan.problems, "done": run.done, "contracts": run.contracts, "units": units, "areas": states},
        **{"postponed": postponed, "minutes": run.minutes(), "instructions": str(ROOT), "edited": edited,
           "step_ready": not run.why_no_step(), "repairs": dict(Counter(area for area, _ in repairs)),
           "repair_pending": [area for area, units in repairs if set(units) - run.done.keys()],
           "area_revisions": {a: max((run.done[u] for u in us if u in run.done), key=run.position, default=run.base)
                              for a, us in (areas | {"": plan.units}).items()},
           "tip": run.tip},
        to_do=[{"what": text, "command": command} for text, command in steps],
    )


def about(run, unit):
    """What the record says about a unit that was opened."""
    event = run.open.get(unit) or run.set_aside.get(unit) or {}
    opened, findings = run.of("unit_opened", unit=unit), run.findings(unit)
    blocking = [f for f in findings if f["blocks"]]
    entry = {"unit": unit, "title": run.plan.units[unit].title if unit in run.plan.units else "(no longer in the plan)"}
    entry |= {"state": "set aside" if unit in run.set_aside else "open", "since": event.get("at"), "reason": event.get("reason")}
    if event.get("writer"):
        entry["writer"] = event["writer"]
    if (reused := run.builder_reused(unit)) is not None:
        entry["builder_reused"] = reused
    entry |= {"checkout": opened[-1]["checkout"] if opened else None, "minutes": run.minutes(unit)}
    return entry | {"blocking": blocking, "other_findings": len(findings) - len(blocking)}


def record_unit_times(args, run):
    minutes = json.loads(Path(args.unit_times).read_text(encoding="utf-8"))
    if not args.unit or not args.writer or not isinstance(minutes, dict) or set(minutes) != {"build", "review", "beside", "owner", "core"}:
        raise Refused("Unit times need a unit, workflow writer and the phase times.", code=BROKEN)
    if any(type(n) not in (int, float) or not math.isfinite(n) or n < 0 for n in minutes.values()):
        raise Refused("Unit times must be finite nonnegative minutes.", code=BROKEN)
    with locked(run.dir / "unit-times.lock", "Another workflow is recording its unit times."):
        run = current_run(args)
        key = {"unit": args.unit, "writer": args.writer}
        if run.of("unit_opened", **key) and not run.of("unit_times", **key):
            run.record({"event": "unit_times", **key, "minutes": minutes, "core_answers": [e["answer"] for e in run.of("core_reviewed", **key)]})
    return result("Unit times recorded.")


def one_unit(args, run):
    """One unit in full, for its builder. Changes nothing."""
    unit, entry = args.unit, about(run, args.unit)
    if unit not in run.plan.units and not entry["checkout"]:
        raise Refused("%s has no unit %s." % (run.plan_path, unit), run.command("status"), BROKEN)
    if unit in run.done:
        entry["state"], what = "committed", "is committed (%s)" % run.done[unit][:10]
    elif entry["state"] == "set aside":
        what = "is set aside: %s. Only the lead takes it up again" % entry["reason"]
    elif unit in run.open:
        what = review.progress(run, unit)[0]
    else:
        entry["state"], what = "not started", run.why_not(unit) or "can start"
    found = run.findings(unit)
    text = unit_brief(run, unit) if unit in run.plan.units else []
    details = ["", "## Open findings", "", *map(review.describe, found)] if found else []
    pending = {r.number: r.waiting for contract in (False, True) for r in review.rounds(run, unit, contract) if r.waiting}
    offered = review.after_blocking(run, unit)[1] if entry["blocking"] and not pending else []
    return result("%s %s." % (unit, what), None, [*text, *details], **entry, findings=found, text="\n".join(text),
                  pending=pending, offered=offered, contract_blocking=review.blocking(run, unit, contract=True), workflow_protocol=1)


def what_next(run, states):
    """What the lead can do now, most urgent first: (sentence, command or None)."""
    if run.closed is not None:
        return []
    if run.plan.problems:
        return [(problem, check_plan(run)) for problem in run.plan.problems]
    steps = []
    for unit in run.open:
        what, hint, command = review.progress(run, unit)
        steps.append(("%s %s%s" % (unit, what, hint), command))
    for area, state in states.items():
        log = run.unrepaired(area)
        if log:
            cure = "Add a unit in that area" if area in run.plan.areas() else "It is no longer in the plan. Put it back with a unit"
            steps.append(("Area %s failed its check. %s that fixes it. Log: %s" % (area, cure, log), None))
        elif state in ("failed", "due"):
            steps.append(("Check area %s%s" % (area, " again" if state == "failed" else ""), run.command("area", value=area)))
    room = run.settings["open_units"] - len(run.open)
    can_start = run.can_start()
    if can_start and room > 0:
        steps.append(("Start up to %d of: %s" % (room, ", ".join(can_start)), run.command("next", can_start[0])))
    if not run.why_no_step():
        log = run.unrepaired()
        repair = ("The step check failed. Add a unit to the plan that fixes it. Log: %s" % log, None)
        steps.append(repair if log else ("Every unit is committed and every area passed. Check the step", run.command("area", "--step")))
    elif not steps:
        steps.append(("Nothing can start: every unit left needs one that was set aside. Tell the owner", None))
    return steps


def close(args, run):
    if not args.close.strip():
        raise Refused("Say after --close why the run ends.", code=BROKEN)
    with alone(run):
        run = open_run(args, run)
        if any(e.get("writer") for e in run.open.values()):
            raise Refused("Cancel or finish the active workflows before closing this run.")
        run.record({"event": "run_closed", "reason": args.close})
        kept = remove_finished(run)
    kept |= {e["checkout"]: "%s was not finished" % unit for unit, e in run.open.items()}
    return result("Run %s is closed." % run.id, None, ["Kept %s: %s." % item for item in kept.items()], run=run.id, unfinished=list(run.open), kept=kept)


def cmd_upgrade(args):
    run = current_run(args)
    if args.version not in installed():
        raise Refused("Version %s is not installed. Installed: %s." % (args.version, ", ".join(installed()) or "none"), code=BROKEN)
    with alone(run):
        run = open_run(args, run)
        if run.version != args.version:
            run.record({"event": "upgraded", "from": run.version, "to": args.version})
    return result("Run %s uses version %s." % (run.id, args.version), run.command("status"), run=run.id, version=args.version)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refused(message[:1].upper() + message[1:] + ".", self.prog + " --help", BROKEN)


def parser():
    top = Parser(prog="ship", description="Build a plan unit by unit, with every step on the record.")
    top.add_argument("--run", help="the run to use; needed only when several are open in this repository")
    top.add_argument("--json", action="store_true", help="print one JSON object")
    top.add_argument("--writer", help="the workflow that holds this unit's checkout")
    commands = top.add_subparsers(dest="command", required=True, metavar="COMMAND", parser_class=Parser)

    def add(name, function, text):
        command = commands.add_parser(name, help=text, description=text)
        command.set_defaults(function=function)
        return command

    add("plan", cmd_plan, "check that a plan can be built in order").add_argument("plan", metavar="PLAN")
    start = add("start", cmd_start, "open a run on a plan")
    start.add_argument("plan", metavar="PLAN")
    start.add_argument("--branch", help="the build branch; default: `branch` in ship.toml")
    start.add_argument("--base", metavar="COMMIT", help="where the run starts; units committed after it count as done; default: the branch tip")
    unit = add("next", lambda args: (open_unit if args.unit or args.builder_reused or args.owner_answer else list_units)(args, buildable_run(args)),
               "list what can start, or open a unit")
    unit.add_argument("unit", metavar="UNIT", nargs="?", help="make this unit's checkout and print its plan text")
    unit.add_argument("--builder-reused", choices=("yes", "no"), help="record the active workflow's builder")
    unit.add_argument("--continue-builder", action="store_true", help="reuse the predecessor's freed checkout path")
    unit.add_argument("--owner-answer", help="record the authenticated answer from this workflow")
    unit.add_argument("--owner-repair", help="resume a parked picture unit with new blocking findings")
    unit.add_argument("--builder-stopped", metavar="REASON", help="confirm the previous builder has stopped and retake its checkout")
    asked = add("review", cmd_review, "check a unit, write its review briefs and keys, or choose a way out")
    asked.add_argument("unit", metavar="UNIT")
    asked.add_argument("--check", action="store_true", help="check the unit's size and run the project's quick check")
    asked.add_argument("--core", nargs="?", const="", metavar="FILE", help="show the core snapshot or record its answer from FILE")
    asked.add_argument("--beside", action="store_true", help="run the wide check on the checked review tree")
    asked.add_argument("--pictures", metavar="FILE", help="compare selected pictures with the previous selection")
    asked.add_argument("--sync", action="store_true", help="with --check, move a conflict-free change onto the integration tip")
    asked.add_argument("--contract", action="store_true", help="review only the unit's contract, before the rest is built")
    asked.add_argument("--replace", metavar="ROLE", help="ask again for a reviewer that is gone; its key stops counting")
    asked.add_argument("--exit", choices=review.WAYS, help="what happens when the fix checks are used up")
    asked.add_argument("--reason", help="why, for the record; with --exit")
    asked.add_argument("--after-area", action="store_true", help="offer this set-aside unit again when its area dependency passes")
    asked.add_argument("--owner-wait", help="park the unit for the current workflow while its owner decides")
    asked.add_argument("--keep-review", action="store_true", help="park after concurrent review work, unless the owner already answered")
    asked.add_argument("--ticket", help="identify a workflow request for a review")
    asked.add_argument("--tree", help="only ask for this checked tree")
    submitted = add("submit", lambda args: review.submit(args, open_run), "hand in a reviewer's own result")
    credentials = submitted.add_mutually_exclusive_group(required=True)
    credentials.add_argument("--key", help="the key this reviewer was given")
    credentials.add_argument("--key-file", help="read the review key from its private file")
    submitted.add_argument("file", metavar="FILE", help="the result, CONTRACT.md section 4")
    committed = add("commit", lambda args: commit.commit(args, open_run if args.lead else buildable_run), "rebase, check and commit a unit, its contract, or files of the lead")
    committed.add_argument("what", metavar="UNIT|PATH", nargs="*")
    committed.add_argument("--message-file", metavar="FILE", required=True)
    committed.add_argument("--contract", action="store_true", help="commit only the unit's contract; the unit stays open")
    committed.add_argument("--lead", action="store_true", help="commit named plan, status or process files")
    committed.add_argument("--reason", help="why, with --lead")
    committed.add_argument("--review-tree", help="only commit this checked worktree")
    committed.add_argument("--pictured-tree", help="only land this approved integrated tree")
    committed.add_argument("--builder-session", nargs=3, metavar=("THREAD", "MODEL", "ROUNDS"), help="record a short builder session")
    committed.add_argument("--plan-edit", help="apply the exact before and after text in this JSON file to the plan")
    committed.add_argument("--plan-unit", help="the unit a plan decision may change while open")
    committed.add_argument("--repair-area", help="add repairs in this area, or an empty string for the step")
    area = add("area", cmd_area, "run the check of a finished area, or of the step")
    area.add_argument("area", metavar="AREA", nargs="?")
    area.add_argument("--step", action="store_true", help="the end-of-step check; when it passes the run is closed")
    status = add("status", cmd_status, "show progress and what to do next")
    target = status.add_mutually_exclusive_group()
    target.add_argument("unit", metavar="UNIT", nargs="?", help="show this unit in full: state, findings, plan text")
    target.add_argument("--close", metavar="REASON", help="end a run that will not be finished")
    status.add_argument("--unit-times", metavar="FILE", help="record phase times for this workflow's unit")
    add("upgrade", cmd_upgrade, "move the run to another installed version").add_argument("version", metavar="VERSION")
    return top


def main(argv):
    try:
        args = parser().parse_args(argv)
        args.argv = argv
        answer = args.function(args)
    except Refused as refusal:
        answer = result(refusal.message, refusal.next, code=refusal.code, **refusal.fields)
    except OSError as error:
        answer = result("The system refused: %s." % error, code=BROKEN)
    code = answer["code"]
    if "--json" in argv:
        fields = {"ok": code == 0, "code": code, "message": answer["message"], "next": answer["next"], **answer["fields"]}
        print(json.dumps(fields, ensure_ascii=False, indent=2))
        return code
    lines = [answer["message"], *answer["details"]] + (["Next: " + answer["next"]] if answer["next"] else [])
    print("\n".join(lines), file=sys.stderr if code in (REFUSED, BROKEN) else sys.stdout)
    return code


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # so that a stopped command still ends its check and cleans up
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(130)
