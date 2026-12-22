"""`ship commit`: put a change on the branch once its review and its check allow it, and the commit hook (CONTRACT.md, section 7)."""

import os
import re
import shlex
import sys
import time
from pathlib import Path

import plan as plans
from checkout import (BROKEN, CHECK_FAILED, NO_HOOKS, WRITTEN, Refused, as_commit, change_in, checkout_on, git, names, replay, repository_of,
                      result, snapshot, stand_on, top_of, tree_of, tree_with)
from record import locked, open_runs, read_settings, state_dir, write_file
from review import checkout_of, need, rounds

HERE = Path(__file__).resolve().parent
OLD_TOOL = b"# installed by ship-loop plan-guard"  # in its hook, which is replaced for good, as the tool is
PLAIN_COMMIT = 9  # the hook's exit code for a commit it refuses


def commit(args, look):
    run = look(args)
    if not args.what or args.lead != bool(args.reason) or (args.contract if args.lead else len(args.what) > 1):
        raise Refused("Name one unit, or give --lead with --reason and the files.", "ship commit --help", BROKEN)
    who = "A commit of the lead" if args.lead else "The contract of " * args.contract + args.what[0]
    with locked(run.dir / "land.lock", " is being committed.", who=who) as lock:
        run = look(args, run)
        run.lock = lock
        print(restore_hook(run.repo), end="", file=sys.stderr)
        settle(run)
        run.discard_interrupted("lead")
        return (commit_lead if args.lead else commit_unit)(args, run, look)


def commit_unit(args, run, look):
    unit, scope = args.what[0], "contract" if args.contract else "unit"
    again = run.command("commit", unit, *["--contract"] * args.contract, "--message-file", args.message_file)
    if unit in run.done and not args.contract:
        return landed(run, unit, run.done[unit], scope)  # by a try that was killed after its commit
    message = read_message(args.message_file, "Plan-Contract: " + unit if args.contract else "Plan-Unit: " + unit)
    path = require_ready(run, unit)
    now = change_in(path, run.tip)
    tree, conflicts = replay(run.repo, now, run.tip)
    if tree == tree_of(run.repo, run.tip):
        if args.contract and unit in run.contracts:
            return landed(run, unit, run.contracts[unit], scope)
        why = "%s holds nothing that %s does not have. If the work of %s came there with another commit, the lead " \
              "takes the unit out of the plan and then sets it aside. Tell the lead."
        raise Refused(why % (path, run.branch, unit))
    kind, why, fields = need(run, unit, now, args.contract)
    if why:  # what to do about it is the lead's, so the builder gets no command: it would show it a reviewer's key
        raise Refused(why + ". Tell the lead.", kind=kind, **{k: v for k, v in fields.items() if k != "commands"})
    if conflicts:
        stand_on(path, now)
        here = "git -C %s " % shlex.quote(str(path))
        why = "%s and what was committed meanwhile both change %s. Its work is saved as commit %s. The command below puts both sides into the files. "
        why += "Resolve them, `git add` them, and commit again. The lead reviewer then reads how you did it."
        next = "%scheckout -q --detach %s && %scherry-pick --no-commit %s" % (here, run.tip, here, now)
        raise Refused(why % (unit, ", ".join(conflicts), now[:10]), next, conflicts=conflicts)
    require_sound(run, tree)
    require_no_collision(run, unit, tree)
    if git(path, "rev-parse", now + "^") != run.tip:
        stand_on(path, now)
        moved = as_commit(path, tree, run.tip, "work in progress\n")
        git(path, *NO_HOOKS, "checkout", "--quiet", "--detach", "--no-overwrite-ignore", moved, lock=run.lock)
        git(path, "reset", "--quiet", "--soft", run.tip)
    check = check_tree(run, scope, unit, path, tree)
    if not check["ok"]:
        return failed(run, check, unit, again)
    require_ready(look(args, run), unit)  # it may have been set aside, or an area have failed, while the check ran
    sha = as_commit(run.repo, tree, run.tip, message)
    land(run, sha, again)
    run = look(args, run)
    settle(run)
    return landed(run, unit, sha, scope)


def commit_lead(args, run, look):
    repo, again = Path(run.repo), run.command("commit", "--lead", "--reason", args.reason, "--message-file", args.message_file, "--", *args.what)
    message = read_message(args.message_file, "Plan-Lead: yes", "Plan-Reason: " + " ".join(args.reason.split()))
    paths = []
    for given in map(Path, args.what):
        path = given.parent.resolve() / given.name
        if not path.is_relative_to(repo) or (path.is_dir() and not path.is_symlink()):
            raise Refused("%s is not a file in %s. Name each file, not a folder." % (given, repo), code=BROKEN)
        paths.append(path.relative_to(repo).as_posix())
    tree = tree_with(repo, run.tip, *paths)
    changed = names(repo, run.tip, tree)
    if not changed:
        raise Refused("These files are the same on %s already: %s." % (run.branch, ", ".join(paths)), run.command("status"))
    run.settings = require_sound(run, tree)  # the new ones, so that a wrong check command can be repaired
    sha = as_commit(repo, tree, run.tip, message)
    if changed != [run.plan_path]:  # a plan has nothing to test, and a branch that fails its check is repaired by planning a unit
        path = run.prepare_checkout("lead", run.new_file("logs", "setup-lead", ".log"), again, sha)  # other edits may lie in the lead's
        try:
            check = check_tree(run, "lead", None, path, tree)
        finally:
            run.discard(path)
        if not check["ok"]:
            return failed(run, check, "the commit", again)
    look(args, run)
    land(run, sha, again, paths if checkout_on(repo, run.branch) == repo else [])
    settle(look(args, run))
    return result("Committed %d files on %s (%s)." % (len(changed), run.branch, sha[:10]), run.command("status"), commit=sha, files=changed)


def read_message(path, *trailers):
    """The commit message. Only ship says which unit a commit finishes, so such lines of others are taken out."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"^Plan-(Unit|Contract|Lead|Reason):.*$", "", text, flags=re.M).strip()
    if not text:
        raise Refused("The message in %s is empty. Say there what changed and why." % path, code=BROKEN)
    options = [word for trailer in trailers for word in ("--trailer", trailer)]
    text = git(".", "interpret-trailers", "--no-divider", "--if-missing", "add", *options, text=text + "\n") + "\n"
    if not {*trailers} <= {*text.splitlines()}:
        why = "git's settings for trailers change the lines %s. `git config --get-regexp ^trailer` shows them."
        raise Refused(why % ", ".join(trailers), code=BROKEN)
    return text


def require_ready(run, unit):
    """Where a unit is built, if it is open and no area it depends on has failed its check."""
    path, why = checkout_of(run, unit), run.why_not(unit)
    if why:
        raise Refused("%s cannot be committed yet: it %s." % (unit, why), run.command("status"), why=why)
    return path


def require_sound(run, tree):
    """No commit may leave settings or a plan that ship cannot read, because then no other could repair it. Returns the settings."""
    problems = plans.parse(git(run.repo, "show", "%s:%s" % (tree, run.plan_path), check=False) or "").problems
    if problems:
        raise Refused("With this commit %s could not be built in order. %s" % (run.plan_path, " ".join(problems)), problems=problems)
    return read_settings(git(run.repo, "show", tree + ":ship.toml", check=False) or "")


def held_and_edited(run, home, commit):
    """Of the files a commit changes, those that the branch's checkout holds as the commit does, and those that were edited there.

    An update of git that was cut short leaves some of the first kind, and missing files. Those hold nothing that could be lost."""
    there = tree_with(home, commit)
    unlike, moved = {*names(home, commit, there)}, {*names(home, run.tip, there)}
    changed = names(home, run.tip, commit)
    return [n for n in changed if n not in unlike], [n for n in changed if n in unlike & moved and os.path.lexists(home / n)]


def require_no_collision(run, unit, tree):
    """The checkout of the build branch moves along with a commit. Edits there must not be in the way."""
    home = checkout_on(run.repo, run.branch)
    edited = held_and_edited(run, home, tree)[1] if home else []
    if edited:
        why = "%s changes files that are edited and not committed in %s: %s. Nothing was moved. Commit those edits or move them away, then commit again."
        raise Refused(why % (unit, home, ", ".join(edited)), files=edited)


def check_tree(run, scope, unit, path, tree):
    """Run the project's check on a tree on top of the branch, unless it passed there before. Returns its event."""
    passed = run.of("check_run", scope=scope, unit=unit, parent=run.tip, tree=tree, ok=True)
    if passed:
        return passed[-1]
    log, postponed = run.new_file("logs", unit or "lead", ".log"), run.dir / run.new_file("postponed", unit or "lead", ".txt")
    limit = run.settings["check_minutes"] * 60
    variables = {"SHIP_BASE": run.tip, "SHIP_UNIT": unit or "lead", "SHIP_DEADLINE": int(time.time()) + limit, "SHIP_POSTPONED_OUT": postponed}
    ok, seconds = run.execute("check", path, log, limit, **variables)
    changed = names(path, tree, snapshot(path))
    why = "Files changed while it ran, so it says nothing about the commit: %s. " % ", ".join(changed) if changed else ""
    if not ok and seconds >= limit:
        why = "It was still running after %d minutes, so it was stopped. " % run.settings["check_minutes"]
    lines = [line.strip() for line in postponed.read_text(encoding="utf-8", errors="replace").splitlines()] if postponed.exists() else []
    check = {"event": "check_run", "scope": scope, **({"unit": unit} if unit else {}), "parent": run.tip, "tree": tree}
    check |= {"ok": ok and not changed, "seconds": seconds, "postponed": list(dict.fromkeys(filter(None, lines))), "log": log}
    run.record(check | ({"why": why} if why else {}))
    return run.events[-1]


def failed(run, check, what, again):
    text = "The check of %s failed after %d seconds. %sCorrect it, and the lead reviewer reads that edit. " % (what, check["seconds"], check.get("why", ""))
    text += "If the cause lies outside, the lead corrects it on %s first. Then commit again." % run.branch
    return result(text, again, [run.tail(check["log"])], CHECK_FAILED, log=str(run.dir / check["log"]), seconds=check["seconds"])


def land(run, sha, again, held=()):
    """Move the branch to its new commit, and with it the checkout it is checked out in. Edits there stay.

    git refuses to touch a file that differs from its index, so the index first gets the files that hold the new state already."""
    home = checkout_on(run.repo, run.branch)
    try:
        if home:
            held = held or held_and_edited(run, home, sha)[0]
            if held:
                git(home, "reset", "--quiet", sha, "--", *(":(top,literal)" + name for name in held))
            git(home, *NO_HOOKS, "merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", "--quiet", sha, lock=run.lock)
        else:
            git(run.repo, "update-ref", "refs/heads/" + run.branch, sha, run.tip)
    except Refused as refusal:  # an edit made meanwhile is in the way, or somebody moved the branch without ship
        raise Refused("%s could not be moved, so nothing is committed. %s" % (run.branch, refusal.message), again) from None


def settle(run):
    """Write the event of each commit ship made that has none: the one just made, and any whose ship was killed after it."""
    known = {e["commit"] for e in run.events if e["event"].endswith("_committed")}
    passed = {(e["parent"], e["tree"]): e for e in run.of("check_run", ok=True) if e["scope"] in ("unit", "contract", "lead")}
    for c in run.commits:
        check = passed.get((c["parent"], c["tree"]))
        if c["sha"] in known or not (check or c["lead"]):
            continue
        scope, unit = (check["scope"], check.get("unit")) if check else ("lead", None)
        event = {"event": scope + "_committed", **({"unit": unit} if unit else {}), "commit": c["sha"], "checked": bool(check)}
        if scope == "unit":
            counted = git(run.repo, "--attr-source=" + c["sha"], "diff", "--numstat", "--find-renames", c["parent"], c["sha"], "--", *WRITTEN)
            added = [line.split("\t")[0] for line in counted.splitlines()]
            event |= {"written_lines": sum(int(n) for n in added if n.isdigit()), "reviews": len(rounds(run, unit)), "minutes": run.minutes(unit)}
        run.record(event)


def landed(run, unit, sha, scope):
    """The answer for a commit that is on the branch. The unit's checkout then stands on it."""
    for path in [e["checkout"] for e in run.of("unit_opened", unit=unit)][-1:]:
        if Path(path).is_dir() and git(path, "rev-parse", "HEAD") == git(run.repo, "rev-parse", sha + "^"):
            stand_on(path, sha)
    event = next(iter(run.of(scope + "_committed", commit=sha)), {})
    owed = [line for e in run.of("check_run", unit=unit, tree=tree_of(run.repo, sha), ok=True)[-1:] for line in e["postponed"]]
    details = ["Postponed to the check of the area: " + ", ".join(owed)] if owed else []
    message = "%s is committed on %s (%s)." % ("The contract of " * (scope == "contract") + unit, run.branch, sha[:10])
    facts = {k: v for k, v in event.items() if k not in ("seq", "at", "event")} | {"unit": unit, "commit": sha, "postponed": owed}
    return result(message, run.command("next", unit) if scope == "contract" else run.command("status"), details, **facts)


# The commit hook, shared by all checkouts of a repository


def restore_hook(repo):
    """Install the hook, or put it back in front of one that replaced it. Returns a warning, or nothing."""
    ours = (HERE / "hook.sh").read_text(encoding="utf-8")
    first = ours.splitlines()[1].encode()  # tells ours, of any version, from others
    text = ours.replace("@TOOL@", shlex.quote(str(HERE / "commit.py"))).replace("@STATE@", shlex.quote(str(state_dir()))).encode()
    other = git(repo, "config", "core.hooksPath", check=False)
    if other:
        return "core.hooksPath is %s, so the commit hook of ship is not used and a plain `git commit` is not refused.\n" % other
    hook = Path(repository_of(repo), "hooks", "commit-msg")
    try:
        hook.parent.mkdir(exist_ok=True)
        there = hook.read_bytes() if hook.exists() else b""
        saved = hook.with_name("commit-msg.before-ship")
        if saved.exists() and OLD_TOOL in saved.read_bytes():
            saved.unlink()  # an earlier version kept it
        if there == text and os.access(hook, os.X_OK):
            return ""
        if there and first not in there and OLD_TOOL not in there:
            saved.write_bytes(there)
            saved.chmod(hook.stat().st_mode)
        write_file(hook, text.decode(), 0o755)
    except OSError as error:
        return "The commit hook could not be installed: %s.\n" % error
    return ""


def why_not_plain():
    """Why the commit that git is about to make here has to be made with ship, or None."""
    here = top_of(Path.cwd())
    branch = git(here, "symbolic-ref", "--quiet", "HEAD", check=False)
    for run in open_runs(here):
        made = {Path(e["checkout"]): e["for"] for e in run.of("checkout_added")}
        if here in made or branch == "refs/heads/" + run.branch:
            what = [made[here]] if here in made else ["--lead", "--reason", "WHY"]
            command = run.command("commit", *what, "--message-file", "FILE") + " PATH..." * (here not in made)
            return "Run %s is open here, so a commit goes through its review and check. Nothing was committed.\nNext: %s" % (run.id, command)


if __name__ == "__main__":  # called by hook.sh
    why = why_not_plain()
    if why:
        print(why, file=sys.stderr)
        sys.exit(PLAIN_COMMIT)
