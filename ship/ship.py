#!/usr/bin/env python3
"""ship: build a plan unit by unit. CONTRACT.md beside this file says what each command promises."""

import argparse
import json
import os
import re
import shlex
import signal
import sys
from datetime import datetime, timezone
from pathlib import Path

import commit
import plan as plans
import review
import version as versions
from checkout import BROKEN, CHECK_FAILED, REFUSED, Refused, git, is_checkout, remove_checkout, result, top_of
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
            others = "" if run.open else "".join("\n  " + run.command("upgrade", v) for v in installed())
            cure = "Install it, or move the run:" + others if others else "Install it."
            raise Refused("Run %s uses version %s, which is not installed. %s" % (run.id, run.version, cure), code=BROKEN)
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


# ship plan


def cmd_plan(args):
    path = Path(args.plan)
    again = command_line("plan", value=args.plan)
    try:
        plan = plans.parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as error:
        raise Refused("The plan %s cannot be read: %s. Give the path of a plan file." % (path, error), code=BROKEN) from None
    require_order(plan, path, again)
    units = plan.units.values()
    large = {u.id: u.size for u in units if (u.size or 0) > plans.PLANNED_LINES}
    no_area = [u.id for u in units if not u.area]
    details = []
    if large:
        listed = ", ".join("%s (%d)" % item for item in large.items())
        details.append("Planned above %d lines, split them if you can: %s" % (plans.PLANNED_LINES, listed))
    if no_area:
        details.append("Without an area, so checked only at the end of the step: " + ", ".join(no_area))
    message = "%d units in %d areas can be built in order." % (len(units), len(plan.areas()))
    facts = {"units": list(plan.units), "areas": plan.areas(), "over_size": large, "without_area": no_area}
    return result(message, command_line("start", value=args.plan), details, **facts)


# ship start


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
    done = len(run.done.keys() & run.plan.units)
    message = "Run %s is open on %s, from %s. %d of %d units are committed." % (run.id, branch, base[:10], done, len(run.plan.units))
    facts = {"run": run.id, "branch": branch, "base": base, "version": run.version, "done": list(run.done)}
    return result(message, run.command("next"), warning.splitlines(), **facts)


# ship next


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
    facts = {"can_start": can_start, "room": room, "open": list(run.open), "set_aside": list(run.set_aside), "waiting": waiting, "done": list(run.done)}
    next = run.command("next", can_start[0]) if can_start and room else run.command("status")
    return result(message, next, details, **facts)


def open_unit(args, run):
    unit = args.unit
    with alone(run) as lock:
        run = buildable_run(args, run)
        run.lock = lock
        if unit not in run.plan.units:
            raise Refused("%s has no unit %s on %s." % (run.plan_path, unit, run.branch), run.command("next"), BROKEN)
        if unit in run.done:
            raise Refused("%s is already committed (%s)." % (unit, run.done[unit][:10]), run.command("next"), BROKEN)
        if unit not in run.open:
            why = run.why_not(unit)
            if why:
                raise Refused("%s %s." % (unit, why), run.command("next"), unit=unit, why=why)
            if len(run.open) >= run.settings["open_units"]:
                listed = ", ".join(run.open)
                raise Refused("%d units are open, the most ship.toml allows: %s." % (len(run.open), listed), run.command("status"))
            remove_finished(run)
        last = next(reversed(run.of("unit_opened", unit=unit)), None)
        if not last or not is_checkout(run.repo, last["checkout"]) or not Path(last["checkout"]).is_dir():
            log = run.new_file("logs", "setup-" + unit, ".log")
            last = {"checkout": str(run.prepare_checkout(unit, log, run.command("next", unit))), "base": run.tip}
        if last != run.open.get(unit):  # new, made again, or back from being set aside with its work
            run.record({"event": "unit_opened", "unit": unit, "checkout": last["checkout"], "base": last["base"]})
    planned, path = run.plan.units[unit], last["checkout"]
    facts = {"unit": unit, "title": planned.title, "checkout": path, "base": last["base"], "text": planned.text}
    facts |= {"requirements": {r: run.plan.definitions.get(r) for r in planned.requirements}, "design_review": planned.design_review or None}
    return result("%s is open in %s." % (unit, path), "cd %s" % shlex.quote(path), unit_brief(run, unit), **facts)


def unit_brief(run, unit):
    """Everything the plan says to the unit's builder."""
    planned = run.plan.units[unit]
    lines = ["Its checkout is %(checkout)s, started from commit %(base)s." % run.open[unit]] if unit in run.open else []
    lines.append("After the unit's commit that checkout is deleted, with every file that git ignores. Commit what must last.")
    if planned.design_review:
        lines.append("The plan names a design review for this unit. It comes before the build.")
    only_contract = [d for d in planned.dependencies if d not in run.done and d in run.contracts]
    if only_contract:
        lines.append("Only the contract is committed so far of: " + ", ".join(only_contract))
    return [*lines, "", *run.says(unit)]


def remove_finished(run):
    """Remove the checkouts of units that are no longer open. Returns those kept because they hold work: {path: why}."""
    run.discard_interrupted("unit")
    paths = {e["checkout"] for e in run.of("unit_opened")} - {e["checkout"] for e in run.open.values()}
    reasons = {path: remove_checkout(run.repo, path, run.branch) for path in sorted(paths)}
    return {path: why for path, why in reasons.items() if why}


# ship area


def cmd_area(args):
    if bool(args.area) == args.step:
        raise Refused("Name one area, or give --step for the end of the step.", "ship area --help", BROKEN)
    run = buildable_run(args)
    with locked(run.dir / "check.lock", "An area or step check of this run is already running.", run.command("status")) as lock:
        run = buildable_run(args, run)
        run.lock = lock
        return run_check(run, None if args.step else args.area)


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
        ok, seconds = run.execute(setting, path, log, SHIP_BASE=first, SHIP_POSTPONED_IN=given, **variables)
        check = {"event": "check_run", "scope": "area" if area else "step", "area": area, "commit": run.tip}
        check |= {"tree": git(run.repo, "rev-parse", run.tip + "^{tree}"), "ok": ok, "seconds": seconds}
        check |= {"postponed": lines, "covers": [c["seq"] for c in checks], "log": log}
        if area or not ok:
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
        fix = "Add a unit%s to the plan that fixes it and commit it. Then check again: %s" % (" in " + name if area else "", again)
        wait = " Units outside the area that depend on it wait." if area else ""
        return result("The check of %s failed.%s %s" % (name, wait, fix), run.command("status"), [run.tail(log)], CHECK_FAILED, **fields)
    if closed:
        return result("The check of the step passed and run %s is closed." % run.id, None, ["Kept %s: %s." % item for item in kept.items()], kept=kept, **fields)
    late = "" if area else " Something was committed or changed while it ran, so the run stays as it is."
    return result("The check of %s passed.%s" % (name, late), run.command("status"), **fields)


# ship status


def cmd_status(args):
    run = current_run(args)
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
    if edited:
        details.append("Changed since the installation: %s. Install %s again: it restores them or says what to do" % (", ".join(edited), run.version))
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
    return result(
        message + (" Closed: %s." % run.closed if run.closed is not None else ""),
        next((command for _, command in steps if command), None),
        details,
        **{"run": run.id, "plan": run.plan_path, "branch": run.branch, "version": run.version, "base": run.base, "closed": run.closed},
        **{"problems": plan.problems, "done": run.done, "contracts": run.contracts, "units": units, "areas": states},
        **{"postponed": postponed, "minutes": run.minutes(), "instructions": str(ROOT), "edited": edited},
        to_do=[{"what": text, "command": command} for text, command in steps],
    )


def about(run, unit):
    """What the record says about a unit that was opened."""
    event = run.open.get(unit) or run.set_aside.get(unit) or {}
    opened, findings = run.of("unit_opened", unit=unit), run.findings(unit)
    blocking = [f for f in findings if f["blocks"]]
    entry = {"unit": unit, "title": run.plan.units[unit].title if unit in run.plan.units else "(no longer in the plan)"}
    entry |= {"state": "set aside" if unit in run.set_aside else "open", "since": event.get("at"), "reason": event.get("reason")}
    entry |= {"checkout": opened[-1]["checkout"] if opened else None, "minutes": run.minutes(unit)}
    return entry | {"blocking": blocking, "other_findings": len(findings) - len(blocking)}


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
    return result("%s %s." % (unit, what), None, [*text, *details], **entry, findings=found, text="\n".join(text))


def what_next(run, states):
    """What the lead can do now, most urgent first: (sentence, command or None)."""
    if run.closed is not None:
        return []
    if run.plan.problems:
        return [(problem, check_plan(run)) for problem in run.plan.problems]
    steps = []
    for unit in [u for u in run.open if u not in run.plan.units]:
        steps.append(("%s is open but no longer in the plan. Put it back in the plan or set it aside" % unit, review.way_command(run, unit, "set-aside")))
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
    for unit in [u for u in run.open if u in run.plan.units]:
        what, hint, command = review.progress(run, unit)
        steps.append(("%s %s%s" % (unit, what, hint), command))
    for unit, path in {e["unit"]: e["checkout"] for e in run.of("unit_opened")}.items():
        if unit in run.done and Path(path).exists():
            steps.append(("%s is committed but its checkout still exists. Opening the next unit removes it if it holds no work: %s" % (unit, path), None))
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
        unfinished = list(run.open)
        run.record({"event": "run_closed", "reason": args.close})
        kept = remove_finished(run)
    kept |= {e["checkout"]: "%s was not finished" % unit for unit, e in run.open.items()}
    return result("Run %s is closed." % run.id, None, ["Kept %s: %s." % item for item in kept.items()], run=run.id, unfinished=unfinished, kept=kept)


# ship upgrade


def cmd_upgrade(args):
    run = current_run(args)
    if args.version not in installed():
        raise Refused("Version %s is not installed. Installed: %s." % (args.version, ", ".join(installed()) or "none"), code=BROKEN)
    with alone(run):
        run = open_run(args, run)
        if run.open:
            why = "%s still open. The rules cannot change halfway through a unit." % ", ".join(run.open)
            raise Refused(why, run.command("status"), open=list(run.open))
        if run.version != args.version:
            run.record({"event": "upgraded", "from": run.version, "to": args.version})
    return result("Run %s uses version %s." % (run.id, args.version), run.command("status"), run=run.id, version=args.version)


# The command line


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refused(message[:1].upper() + message[1:] + ".", self.prog + " --help", BROKEN)


def parser():
    top = Parser(prog="ship", description="Build a plan unit by unit, with every step on the record.")
    top.add_argument("--run", help="the run to use; needed only when several are open in this repository")
    top.add_argument("--json", action="store_true", help="print one JSON object")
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
    unit = add("next", lambda args: (open_unit if args.unit else list_units)(args, buildable_run(args)), "list what can start, or open a unit")
    unit.add_argument("unit", metavar="UNIT", nargs="?", help="make this unit's checkout and print its plan text")
    asked = add("review", lambda args: review.ask(args, buildable_run), "write the briefs and keys for the review a unit needs, or choose a way out")
    asked.add_argument("unit", metavar="UNIT")
    asked.add_argument("--contract", action="store_true", help="review only the unit's contract, before the rest is built")
    asked.add_argument("--replace", metavar="ROLE", help="ask again for a reviewer that is gone; its key stops counting")
    asked.add_argument("--exit", choices=review.WAYS, help="what happens when the fix checks are used up")
    asked.add_argument("--reason", help="why, for the record; with --exit")
    submitted = add("submit", lambda args: review.submit(args, open_run), "hand in a reviewer's own result")
    submitted.add_argument("--key", required=True, help="the key this reviewer was given")
    submitted.add_argument("file", metavar="FILE", help="the result, CONTRACT.md section 4")
    committed = add("commit", lambda args: commit.commit(args, open_run if args.lead else buildable_run), "rebase, check and commit a unit, its contract, or files of the lead")
    committed.add_argument("what", metavar="UNIT|PATH", nargs="*")
    committed.add_argument("--message-file", metavar="FILE", required=True)
    committed.add_argument("--contract", action="store_true", help="commit only the unit's contract; the unit stays open")
    committed.add_argument("--lead", action="store_true", help="commit named plan, status or process files")
    committed.add_argument("--reason", help="why, with --lead")
    area = add("area", cmd_area, "run the check of a finished area, or of the step")
    area.add_argument("area", metavar="AREA", nargs="?")
    area.add_argument("--step", action="store_true", help="the end-of-step check; when it passes the run is closed")
    status = add("status", cmd_status, "show progress and what to do next").add_mutually_exclusive_group()
    status.add_argument("unit", metavar="UNIT", nargs="?", help="show this unit in full: state, findings, plan text; changes nothing")
    status.add_argument("--close", metavar="REASON", help="end a run that will not be finished")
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
