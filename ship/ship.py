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

import plan as plans
from checkout import BROKEN, CHECK_FAILED, REFUSED, Refused, discard_checkout, git, is_checkout, remove_checkout, top_of
from record import Run, append, in_use, locked, open_runs, private_dir, read_settings, state_dir, write_file

HERE = Path(__file__).resolve()


def versions_dir():
    return Path.home() / ".local/share/ship"


def own_version():
    """The folder this version was installed in, or `dev` when it runs from a source checkout."""
    folder = HERE.parent.parent
    return folder.name if folder.parent == versions_dir().resolve() else "dev"


def result(message, next=None, details=(), code=0, **fields):
    """What a command answers. `details` are extra lines for people; with --json the fields say the same."""
    return {"message": message, "next": next, "details": list(details), "code": code, "fields": fields}


def choose_run(name):
    if name:
        return Run(name)
    runs = open_runs(top_of(Path.cwd()))
    if not runs:
        raise Refused("No run is open in this repository.", "ship start PLAN", BROKEN)
    if len(runs) > 1:
        listed = "; ".join("%s (branch %s)" % (run.id, run.branch) for run in runs)
        raise Refused(
            "Several runs are open in this repository: %s. Name yours." % listed, "ship --run RUN status", BROKEN, runs=[r.id for r in runs]
        )
    return runs[0]


def require_open(run):
    if run.closed is not None:
        raise Refused("Run %s is closed: %s." % (run.id, run.closed), "ship start %s" % shlex.quote(run.plan_path), BROKEN)


def require_order(plan, path, fixed):
    if plan.problems:
        raise Refused("%s cannot be built in order. %s" % (path, " ".join(plan.problems)), fixed, REFUSED, problems=plan.problems)


def check_plan(run):
    return shlex.join(["ship", "plan", str(Path(run.repo) / run.plan_path)])


def buildable_run(name):
    run = choose_run(name)
    require_open(run)
    require_order(run.plan, run.plan_path, check_plan(run))
    return run


# ship plan


def cmd_plan(args):
    path = Path(args.plan)
    again = shlex.join(["ship", "plan", args.plan])
    try:
        plan = plans.parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as error:
        raise Refused("The plan %s cannot be read: %s." % (path, error), again, BROKEN) from None
    require_order(plan, path, again)
    units = plan.units.values()
    large = {u.id: u.size for u in units if (u.size or 0) > plans.PLANNED_LINES}
    unsized = [u.id for u in units if u.size is None]
    no_area = [u.id for u in units if not u.area]
    details = []
    if large:
        listed = ", ".join("%s (%d)" % item for item in large.items())
        details.append("Planned above %d lines, split them if you can: %s" % (plans.PLANNED_LINES, listed))
    if unsized:
        details.append("Without a planned size: " + ", ".join(unsized))
    if no_area:
        details.append("Without an area, so checked only at the end of the step: " + ", ".join(no_area))
    return result(
        "%d units in %d areas can be built in order." % (len(units), len(plan.areas())),
        shlex.join(["ship", "start", args.plan]),
        details,
        units=list(plan.units),
        areas=plan.areas(),
        over_size=large,
        unsized=unsized,
        without_area=no_area,
    )


# ship start


def cmd_start(args):
    repo = top_of(Path.cwd())
    plan = Path(args.plan).resolve()
    if not plan.is_relative_to(repo.resolve()):
        raise Refused("The plan %s is not in this checkout (%s)." % (plan, repo), code=BROKEN)
    try:
        branch = args.branch or read_settings((repo / "ship.toml").read_text(encoding="utf-8"))["branch"]
    except FileNotFoundError:
        raise Refused("%s has no ship.toml. Write one (CONTRACT.md, section 2) and commit it." % repo, code=BROKEN) from None
    tip = git(repo, "rev-parse", "--verify", "--quiet", "refs/heads/" + branch, check=False)
    if not tip:
        raise Refused("There is no branch %s here. Name the build branch with --branch or in ship.toml." % branch, code=BROKEN)
    base = git(repo, "rev-parse", "--verify", "--quiet", (args.base or tip) + "^{commit}", check=False)
    if not base or git(repo, "merge-base", "--is-ancestor", base, tip, check=False) is None:
        raise Refused("%s is not a commit in the history of %s, so it cannot be the run's start." % (args.base, branch), code=BROKEN)
    runs = private_dir(private_dir(state_dir()) / "runs")
    with locked(runs / "start.lock", "Another run is being started."):
        for run in open_runs(repo):
            if run.branch == branch:
                raise Refused("Run %s is already open on %s." % (run.id, branch), run.command("status"), BROKEN, run=run.id)
        name = "%s-%s" % (re.sub(r"[^\w.-]+", "-", branch), datetime.now(timezone.utc).strftime("%Y%m%d"))
        names = [name] + ["%s-%d" % (name, n) for n in range(2, 1000)]
        run_id = next(n for n in names if not (runs / n).exists())
        plan_path = plan.relative_to(repo.resolve()).as_posix()
        event = {"event": "run_started", "version": own_version(), "repo": str(repo), "branch": branch, "base": base, "plan": plan_path}
        checked = {path: git(repo, "show", "%s:%s" % (tip, path), check=False) for path in ("ship.toml", plan_path)}
        for path, text in checked.items():
            if text is None:
                raise Refused("%s is not committed on %s. Commit it there, then start again." % (path, branch), code=BROKEN)
        read_settings(checked["ship.toml"])
        require_order(plans.parse(checked[plan_path]), plan_path, shlex.join(["ship", "plan", args.plan]))
        append(private_dir(runs / run_id) / "record.jsonl", event)
    run = Run(run_id)
    return result(
        "Run %s is open on %s, from %s. %d of %d units are committed." % (run.id, branch, base[:10], len(run.done), len(run.plan.units)),
        run.command("next"),
        run=run.id,
        branch=branch,
        base=base,
        version=run.version,
        done=list(run.done),
    )


# ship next


def cmd_next(args):
    run = buildable_run(args.run)
    return open_unit(run, args.unit) if args.unit else list_units(run)


def list_units(run):
    can_start, limit = run.can_start(), run.settings["open_units"]
    started = run.open.keys() | run.set_aside.keys() | run.done.keys()
    waiting = {u: run.why_not(u) for u in run.plan.units if u not in started and u not in can_start}
    full = len(run.open) >= limit
    details = ["%s  %s  [%s]" % (u, run.plan.units[u].title, run.plan.units[u].area or "no area") for u in can_start]
    details += ["", "Open:"] + ["%s  in %s" % (u, e["checkout"]) for u, e in run.open.items()] if run.open else []
    details += ["", "Set aside:"] + ["%s  %s" % (u, e["reason"]) for u, e in run.set_aside.items()] if run.set_aside else []
    details += ["", "Not yet:"] + ["%s  %s" % item for item in waiting.items()] if waiting else []
    message = "%d units can start." % len(can_start)
    if full:
        message = "%d units are open, the most ship.toml allows. When one is finished, %d can start." % (len(run.open), len(can_start))
    return result(
        message + stale_plan(run),
        run.command("next", can_start[0]) if can_start and not full else run.command("status"),
        details,
        can_start=[] if full else can_start,
        ready=can_start,
        open=list(run.open),
        set_aside=list(run.set_aside),
        waiting=waiting,
        done=list(run.done),
    )


def open_unit(run, unit):
    if unit not in run.plan.units:
        raise Refused("%s has no unit %s on %s." % (run.plan_path, unit, run.branch), run.command("next"), BROKEN)
    # One opening at a time, so two agents cannot pass the limit or prepare the same checkout.
    with locked(run.dir / "open.lock", "Another unit of this run is being opened."):
        run = Run(run.id)
        require_open(run)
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
    return result(
        "%s is open in %s." % (unit, last["checkout"]),
        "cd %s" % shlex.quote(last["checkout"]),
        unit_brief(run, unit),
        unit=unit,
        title=run.plan.units[unit].title,
        checkout=last["checkout"],
        base=last["base"],
        text=run.plan.units[unit].text,
        requirements={r: run.plan.definitions.get(r) for r in run.plan.units[unit].requirements},
        design_review=run.plan.units[unit].design_review or None,
    )


def unit_brief(run, unit):
    """Everything the plan says to the unit's builder."""
    planned = run.plan.units[unit]
    lines = ["Started from commit %s." % run.open[unit]["base"][:10]]
    if planned.design_review:
        lines.append("The plan names a design review for this unit. It comes before the build.")
    only_contract = [d for d in planned.dependencies if d not in run.done and d in run.contracts]
    if only_contract:
        lines.append("Only the contract is committed so far of: " + ", ".join(only_contract))
    lines += ["", planned.text]
    if planned.requirements:
        lines += ["", "Requirements it cites", ""]
        lines += [run.plan.definitions.get(r) or "- %s: not described in this plan." % r for r in planned.requirements]
    return lines


def remove_finished(run):
    """Remove the checkouts of units that are no longer open. Returns those kept because they hold work: {path: why}."""
    paths = {e["checkout"] for e in run.of("unit_opened")} - {e["checkout"] for e in run.open.values()}
    reasons = {path: remove_checkout(run.repo, path, run.branch) for path in sorted(paths)}
    return {path: why for path, why in reasons.items() if why}


def stale_plan(run):
    """The lead edits the plan in its own checkout; until that is committed, ship does not see it."""
    if git(run.repo, "symbolic-ref", "--short", "HEAD", check=False) != run.branch:
        return ""
    if git(run.repo, "diff", "--quiet", run.tip, "--", run.plan_path, check=False) is not None:
        return ""
    return " The plan in %s has changes that are not committed, and ship reads only the committed plan." % run.repo


# ship area


def cmd_area(args):
    if bool(args.area) == args.step:
        raise Refused("Name one area, or give --step for the end of the step.", "ship area --help", BROKEN)
    run = buildable_run(args.run)
    with locked(run.dir / "check.lock", "An area or step check of this run is already running.", run.command("status")):
        run = Run(run.id)
        require_open(run)
        return run_check(run, None if args.step else args.area)


def run_check(run, area):
    """The check of one area, or of the step when area is None."""
    if area is None:
        left = [u for u in run.plan.units if u not in run.done]
        if left:
            why = "The step is not finished: %s not committed. Finish them or take them out of the plan." % ", ".join(left)
            raise Refused(why, run.command("next"), BROKEN, left=left)
        name, setting, first = "the step", "check_step", run.base
        event, variables, again = {"event": "step_checked"}, {}, run.command("area", "--step")
    else:
        if area not in run.plan.areas():
            raise Refused("The plan has no area '%s'. It has: %s." % (area, ", ".join(run.plan.areas())), run.command("status"), BROKEN)
        members = set(run.plan.areas()[area])
        first = next((c["parent"] for c in run.commits if members & {*c["units"], *c["contracts"]}), None)
        if first is None:
            raise Refused("Nothing of area %s is committed yet." % area, run.command("next"), BROKEN)
        name, setting = "area " + area, "check_area"
        event, variables, again = {"event": "area_checked", "area": area}, {"SHIP_AREA": area}, run.command("area", area)
    checks = run.postponed(area)
    lines = list(dict.fromkeys(line for check in checks for line in check["postponed"]))
    given = run.dir / run.new_file("postponed", name, ".txt")
    write_file(given, "".join(line + "\n" for line in lines))
    log = run.new_file("logs", name, ".log")
    path = run.prepare_checkout("check", log, again)
    try:
        ok, seconds = run.execute(setting, path, log, SHIP_BASE=first, SHIP_POSTPONED_IN=given, **variables)
        tree = git(run.repo, "rev-parse", run.tip + "^{tree}")
        check = {"event": "check_run", "scope": "area" if area else "step", "tree": tree, "ok": ok, "seconds": seconds}
        check |= {"postponed": lines, "covers": [c["seq"] for c in checks], "log": log}
        overtaken = Run(run.id).tip != run.tip
        closing = [{"event": "run_closed", "reason": "the step check passed"}] if ok and not area and not overtaken else []
        run.record(check, {**event, "ok": ok, "seconds": seconds, "commit": run.tip}, *closing)
    finally:
        try:
            discard_checkout(run.repo, path)
        except (Refused, OSError) as error:
            print("The checkout %s could not be removed: %s" % (path, error), file=sys.stderr)
    fields = {"area": area, "passed": ok, "seconds": seconds, "log": str(run.dir / log), "postponed": lines}
    if not ok:
        fix = "Add a unit%s to the plan that fixes it, commit it, then check again." % (" in " + name if area else "")
        wait = " Units outside the area that depend on it wait." if area else ""
        return result("The check of %s failed.%s %s" % (name, wait, fix), again, [run.tail(log)], CHECK_FAILED, **fields)
    if closing:
        kept = remove_finished(run)
        return result("The check of the step passed and run %s is closed." % run.id, None, kept_lines(kept), kept=kept, **fields)
    late = " Commits landed while it ran, so the run stays open for another step check." if area is None else ""
    return result("The check of %s passed.%s" % (name, late), run.command("status"), **fields)


def kept_lines(kept):
    return ["Kept %s: %s." % item for item in kept.items()]


# ship status


def cmd_status(args):
    run = choose_run(args.run)
    if args.close is not None:
        return close(run, args.close)
    plan, areas = run.plan, run.plan.areas()
    states = {area: run.area_state(area) for area in areas}
    postponed = list(dict.fromkeys(line for check in run.postponed() for line in check["postponed"]))
    steps = what_next(run, states)
    details = ["Plan %s, version %s, start commit %s" % (run.plan_path, run.version, run.base[:10])]
    details += ["", "To do:"] + ["- %s%s" % (text, "  ->  " + command if command else "") for text, command in steps] if steps else []
    details += ["", "Areas:"] if areas else []
    for area, members in areas.items():
        details.append("  %s: %d of %d committed%s" % (area, len(run.done.keys() & members), len(members), AREA_STATES[states[area]]))
    units = []
    for heading, group in (("Open units:", run.open), ("Set aside:", run.set_aside)):
        details += ["", heading] if group else []
        for unit, event in group.items():
            opened = run.of("unit_opened", unit=unit)
            findings = run.findings(unit)
            blocking = [f for f in findings if f["blocks"]]
            entry = {
                "unit": unit,
                "title": plan.units[unit].title,
                "state": "open" if event["event"] == "unit_opened" else "set aside",
                "checkout": opened[-1]["checkout"] if opened else None,
                "since": event["at"],
                "minutes": run.minutes(unit),
                "blocking": blocking,
                "other_findings": len(findings) - len(blocking),
            }
            units.append(entry)
            details.append("  %(unit)s %(title)s, %(state)s since %(since)s, %(minutes)s test minutes, in %(checkout)s" % entry)
            details += ["    %s %s (%s)" % (f["id"], f["title"], f["where"]) for f in blocking]
    details += ["", "Postponed tests, still to run:"] + ["  " + line for line in postponed] if postponed else []
    progress = (run.id, run.branch, len(run.done), len(plan.units), len(run.open), run.minutes())
    message = "Run %s on %s: %d of %d units committed, %d open, %s test minutes." % progress
    return result(
        message + (" Closed: %s." % run.closed if run.closed is not None else stale_plan(run)),
        next((command for _, command in steps if command), None),
        details,
        run=run.id,
        plan=run.plan_path,
        branch=run.branch,
        version=run.version,
        base=run.base,
        closed=run.closed,
        problems=plan.problems,
        done=run.done,
        contracts=run.contracts,
        units=units,
        areas=states,
        postponed=postponed,
        minutes=run.minutes(),
        to_do=[{"what": text, "command": command} for text, command in steps],
    )


AREA_STATES = {"building": "", "due": ", check due", "passed": ", check passed", "failed": ", CHECK FAILED"}


def what_next(run, states):
    """What the lead can do now, most urgent first: (sentence, command or None)."""
    if run.closed is not None:
        return []
    if run.plan.problems:
        return [(problem, check_plan(run)) for problem in run.plan.problems]
    steps, checking = [], in_use(run.dir / "check.lock")
    if checking:
        steps.append(("An area or step check is running. Wait for it", None))
    for area, state in states.items():
        log = run.unrepaired(area)
        if log:
            steps.append(("Area %s failed its check. Add a unit in that area that fixes it. Log: %s" % (area, log), None))
        elif state in ("failed", "due") and not checking:
            steps.append(("Check area %s%s" % (area, " again" if state == "failed" else ""), run.command("area", area)))
    room = run.settings["open_units"] - len(run.open)
    can_start = run.can_start()
    if can_start and room > 0:
        steps.append(("Start up to %d of: %s" % (room, ", ".join(can_start)), run.command("next", can_start[0])))
    for unit in run.open:
        steps.append(("%s is open. If its builder is gone, give a new one this text" % unit, run.command("next", unit)))
    for unit, path in {e["unit"]: e["checkout"] for e in run.of("unit_opened")}.items():
        if unit in run.done and Path(path).exists():
            steps.append(("%s is committed but its checkout still exists. Opening the next unit removes it if it holds no work: %s" % (unit, path), None))
    if len(run.done) == len(run.plan.units) and not checking:
        log = run.unrepaired()
        if log:
            steps.append(("The step check failed. Add a unit to the plan that fixes it. Log: %s" % log, None))
        else:
            steps.append(("Every unit is committed. Check the step", run.command("area", "--step")))
    elif not steps:
        steps.append(("Nothing can start: every unit left needs one that was set aside. Tell the owner", None))
    return steps


def close(run, reason):
    require_open(run)
    if not reason.strip():
        raise Refused("Say why the run ends.", run.command("status", "--close", "REASON"), BROKEN)
    unfinished = list(run.open)
    run.record({"event": "run_closed", "reason": reason})
    kept = remove_finished(run)
    kept |= {e["checkout"]: "%s was not finished" % unit for unit, e in run.open.items()}
    return result("Run %s is closed." % run.id, None, kept_lines(kept), run=run.id, unfinished=unfinished, kept=kept)


# ship upgrade


def cmd_upgrade(args):
    run = choose_run(args.run)
    require_open(run)
    if not re.fullmatch(r"\w[\w.-]*", args.version) or not (versions_dir() / args.version / "ship/ship.py").is_file():
        found = sorted(p.parent.parent.name for p in versions_dir().glob("*/ship/ship.py"))
        raise Refused("Version %s is not installed. Installed: %s." % (args.version, ", ".join(found) or "none"), code=BROKEN, installed=found)
    with locked(run.dir / "open.lock", "A unit of this run is being opened."):
        run = Run(run.id)
        if run.open:
            why = "%s still open. The rules cannot change halfway through a unit." % ", ".join(run.open)
            raise Refused(why, run.command("status"), open=list(run.open))
        before = run.version
        if before != args.version:
            run.record({"event": "upgraded", "from": before, "to": args.version})
    return result("Run %s uses version %s (before: %s)." % (run.id, args.version, before), run.command("status"), run=run.id, version=args.version)


def hand_over(args, argv):
    """A run keeps the version it started with, whichever version was called."""
    if args.command in ("plan", "start", "upgrade"):
        return
    run = choose_run(args.run)
    if run.version == own_version():
        return
    tool = versions_dir() / run.version / "ship/ship.py"
    if not tool.is_file():
        raise Refused(
            "Run %s uses version %s, which is not installed." % (run.id, run.version), run.command("upgrade", own_version()), BROKEN
        )
    os.execv(sys.executable, [sys.executable, str(tool), *argv])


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
    unit = add("next", cmd_next, "list what can start, or open a unit")
    unit.add_argument("unit", metavar="UNIT", nargs="?", help="make this unit's checkout and print its plan text")
    area = add("area", cmd_area, "run the check of a finished area, or of the step")
    area.add_argument("area", metavar="AREA", nargs="?")
    area.add_argument("--step", action="store_true", help="the end-of-step check; when it passes the run is closed")
    status = add("status", cmd_status, "show progress and what to do next")
    status.add_argument("--close", metavar="REASON", help="end a run that will not be finished")
    add("upgrade", cmd_upgrade, "move the run to another installed version").add_argument("version", metavar="VERSION")
    return top


def main(argv):
    try:
        args = parser().parse_args(argv)
        hand_over(args, argv)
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
