"""`ship commit`: put a change on the branch once its review and its check allow it, and the commit hook (CONTRACT.md, section 7)."""

import hashlib
import json
import os
import re
import shlex
import sys
import tempfile
import time
from pathlib import Path

import plan as plans
from checkout import (BROKEN, CHECK_FAILED, NO_HOOKS, WRITTEN, Refused, as_commit, change_in, checkout_on, git, names, replay, repository_of,
                      result, same_change, snapshot, stand_on, top_of, tree_of, tree_with)
from record import locked, open_runs, read_settings, state_dir, write_file
from review import checkout_of, drop_keys, need, rounds, specialist_paths

HERE = Path(__file__).resolve().parent
PLAIN_COMMIT = 9  # the hook's exit code for a commit it refuses


def commit(args, look):
    run = look(args)
    if not args.what or args.lead != bool(args.reason) or (args.contract if args.lead else len(args.what) > 1) or (args.plan_edit and not args.lead):
        raise Refused("Name one unit, or give --lead with --reason and the files.", "ship commit --help", BROKEN)
    if args.builder_session:
        thread, model, rounds = args.builder_session
        if (args.lead or not args.writer or not re.fullmatch(r"[\w:.-]{1,250}", thread)
                or model not in ("neon", "sol", "sonnet", "opus") or rounds not in ("1", "2", "3")):
            raise Refused("A builder session needs its unit's writer, a thread, model and one to three rounds.", code=BROKEN)
        args.builder_session = {"thread": {"threadId": thread}, "model": model, "rounds": int(rounds)}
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
    if unit in run.done and (not args.contract or run.done[unit] == run.contracts.get(unit)):
        return landed(run, unit, run.done[unit], scope)  # by a try that was killed after its commit
    run.require_writer(unit, args.writer)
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
    ref = git(path, "rev-parse", "--verify", "refs/worktree/ship/checked", check=False)
    checked = next((sha for sha in [ref, *(r.change for r in reversed(rounds(run, unit, args.contract)))]
                    if sha and args.review_tree and tree_of(run.repo, sha) == args.review_tree), None)
    if args.review_tree and args.review_tree != tree_of(run.repo, now) and not (checked and same_change(run.repo, checked, now)):
        raise Refused("The checkout changed after the check before review.", changed=True)
    require_review(run, args, unit, now)
    if conflicts:
        stand_on(path, now)
        here = "git -C %s " % shlex.quote(str(path))
        why = "%s and what was committed meanwhile both change %s. Its work is saved as commit %s. The command below puts both sides into the files. "
        why += "Resolve them, `git add` them, and commit again."
        resolve = "%scheckout -q --detach %s && %scherry-pick --no-commit %s" % (here, run.tip, here, now)
        if args.writer:
            git(path, *NO_HOOKS, "checkout", "--quiet", "--detach", "--no-overwrite-ignore", run.tip, lock=run.lock)
            git(path, *NO_HOOKS, "cherry-pick", "--no-commit", now, fine=(0, 1), lock=run.lock)
            raise Refused("Resolve the conflicts already in %s, stage the resolution and report ready for review." % ", ".join(conflicts),
                          conflicts=conflicts, saved=now)
        raise Refused(why % (unit, ", ".join(conflicts), now[:10]), resolve, conflicts=conflicts)
    if args.pictured_tree and args.pictured_tree != tree:
        paths = specialist_paths(run, "usability")
        if not paths and checked:
            paths = [":(top,literal)" + p for p in names(run.repo, checked + "^", checked)]
        if not checked or args.pictured_tree == "unapproved" or not paths or names(run.repo, args.pictured_tree, tree, *paths):
            raise Refused("The changes visible in the approved pictures have moved.", pictures_changed=True)
    if run.settings["check_beside"] and not passed_beside(run, unit, as_commit(run.repo, tree, run.tip, "candidate for wide checks\n")):
        quick = run.command("--json", "review", unit, "--check")
        wide = run.command("review", unit, "--beside", "--tree", "TREE")
        raise Refused("The wide check must pass on this candidate. Run %s, then %s with the tree it reports." % (quick, wide),
                      quick, beside=True)
    require_sound(run, tree)
    require_no_collision(run, unit, tree)
    move_on(run, path, now, tree)
    check = check_tree(run, scope, unit, path, tree)
    if not check["ok"]:
        return failed(run, check, unit, again)
    with locked(run.dir / "review.lock", "Waiting to land against the latest review.") as review_lock:
        final = look(args, run)
        final.require_writer(unit, args.writer)
        require_ready(final, unit)
        if any(final.of(event, unit=unit) != run.of(event, unit=unit) for event in ("review_asked", "review_submitted")):
            require_review(final, args, unit, now)
        sha = as_commit(run.repo, tree, run.tip, message)
        if args.builder_session and not final.of("builder_session", unit=unit, commit=sha):
            final.record({"event": "builder_session", "unit": unit, "commit": sha, "session": args.builder_session})
        land(run, sha, again, lock=(run.lock, review_lock))
    run = look(args, run)
    settle(run)
    return landed(run, unit, sha, scope)


def move_on(run, path, change, tree):
    if git(path, "rev-parse", change + "^") == run.tip:
        return False
    stand_on(path, change)
    moved = as_commit(path, tree, run.tip, "work in progress\n")
    git(path, *NO_HOOKS, "checkout", "--quiet", "--detach", "--no-overwrite-ignore", moved, lock=run.lock)
    git(path, "reset", "--quiet", "--soft", run.tip)
    return True


def commit_lead(args, run, look):
    repo, again = Path(run.repo), run.command("commit", "--lead", "--reason", args.reason, "--message-file", args.message_file, "--", *args.what)
    paths = []
    for given in map(Path, args.what):
        path = given.parent.resolve() / given.name
        if not path.is_relative_to(repo) or (path.is_dir() and not path.is_symlink()):
            raise Refused("%s is not a file in %s. Name each file, not a folder." % (given, repo), code=BROKEN)
        paths.append(path.relative_to(repo).as_posix())
    if args.plan_edit and paths != [run.plan_path]:
        raise Refused("A plan edit may change only the run's plan.", code=BROKEN)
    tree, trailers = plan_edit(run, args) if args.plan_edit else (tree_with(repo, run.tip, *paths), [])
    message = read_message(args.message_file, "Plan-Lead: yes", "Plan-Reason: " + " ".join(args.reason.split()), *trailers)
    changed = names(repo, run.tip, tree)
    if not changed:
        if args.plan_edit:
            return result("The plan already includes the edit.")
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
    land(run, sha, again, paths if not args.plan_edit and checkout_on(repo, run.branch) == repo else [])
    settle(look(args, run))
    return result("Committed %d files on %s (%s)." % (len(changed), run.branch, sha[:10]), run.command("status"), commit=sha, files=changed)


def plan_edit(run, args):
    """Apply a model's exact edit without putting uncommitted text in the coordinator's checkout."""
    try:
        edit = json.loads(Path(args.plan_edit).read_text(encoding="utf-8"))
        before, after = edit["before"], edit["after"]
        if not isinstance(before, str) or not before.strip() or not isinstance(after, str) or not after.strip():
            raise ValueError("the before and after text must both be present")
    except (TypeError, KeyError, ValueError) as error:
        raise Refused("Invalid plan edit: %s." % error, code=BROKEN) from None
    key = hashlib.sha256(json.dumps([before, after, args.plan_unit, args.repair_area]).encode()).hexdigest()
    if any(c.get("edit") == key for c in run.commits):
        return tree_of(run.repo, run.tip), []
    original = run._committed(run.plan_path)
    if original.count(before) != 1:
        raise Refused("The plan changed since this edit was proposed. Decide again.", changed=True)
    updated = original.replace(before, after, 1)
    old, new = run.plan, plans.parse(updated)
    if new.problems:
        raise Refused(" ".join(new.problems), problems=new.problems)
    changed = {u for u in old.units.keys() & new.units.keys() if old.units[u].text != new.units[u].text}
    added = new.units.keys() - old.units.keys()
    if old.outside != new.outside or old.definitions != new.definitions or old.units.keys() - new.units.keys():
        raise Refused("The owner must decide edits outside unit text or removal of a unit or requirement.", code=BROKEN)
    if changed & (run.done.keys() | (run.open.keys() - {args.plan_unit})):
        raise Refused("The owner must decide changes to committed units and other open units.", code=BROKEN)
    if any(new.units[u].contract_only and not old.units[u].contract_only for u in changed):
        raise Refused("The owner must decide whether to reduce an existing unit to its contract.", code=BROKEN)
    for u in changed | added:
        was, now = old.units.get(u) or old.units.get(args.plan_unit), new.units[u]
        if (now.builder.startswith("opus") and (u in added or now.builder != was.builder)) or (was and (
                was.pictures and not now.pictures or was.critical and not now.critical or
                not set(was.requirements) <= set(now.requirements) or
                any(role.lower() not in now.review.lower() for role in re.findall(r"\w+", was.review)) or
                was.core_first and was.core_first != now.core_first)):
            raise Refused("The owner must decide changes to review, picture, critical, requirement or Opus gates for %s." % u, code=BROKEN)
    trailers = ["Plan-Edit: " + key]
    if args.repair_area is not None:
        area = args.repair_area
        if changed or len(added) != 1 or (area and new.units[next(iter(added))].area != area):
            raise Refused("A repair decision must add one unit in the affected area.", code=BROKEN)
        if sum(c.get("repair", [None])[0] == area for c in run.commits) >= 2:
            raise Refused("The check already has two repairs. Ask the owner what it needs.", code=BROKEN)
        trailers.append("Plan-Repair: " + json.dumps([area, sorted(added)]))
    with tempfile.TemporaryDirectory(prefix="ship-plan-") as folder:
        index = str(Path(folder) / "index")
        git(run.repo, "read-tree", run.tip, index=index)
        blob = git(run.repo, "hash-object", "-w", "--stdin", text=updated + "\n")
        mode = git(run.repo, "ls-tree", run.tip, "--", run.plan_path).split()[0]
        git(run.repo, "update-index", "--cacheinfo", mode, blob, run.plan_path, index=index)
        return git(run.repo, "write-tree", index=index), trailers


def read_message(path, *trailers):
    """The commit message. Only ship says which unit a commit finishes, so such lines of others are taken out."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"^Plan-(Unit|Contract|Lead|Reason|Edit|Repair):.*$", "", text, flags=re.M).strip()
    if not text:
        raise Refused("The message in %s is empty. Say there what changed and why." % path, code=BROKEN)
    options = [word for trailer in trailers for word in ("--trailer", trailer)]
    text = git(".", "interpret-trailers", "--no-divider", "--if-missing", "add", *options, text=text + "\n") + "\n"
    if not {*trailers} <= {*text.splitlines()}:
        why = "git's settings for trailers change the lines %s. `git config --get-regexp ^trailer` shows them."
        raise Refused(why % ", ".join(trailers), code=BROKEN)
    return text


def require_ready(run, unit):
    """Where a unit is built, if it is open and everything it depends on is committed."""
    path, why = checkout_of(run, unit), run.why_not(unit)
    if why:
        raise Refused("%s cannot be committed yet: it %s." % (unit, why), run.command("status"), why=why,
                      held_by=", ".join(run.missing(unit)))
    return path


def require_review(run, args, unit, change):
    kind, why, fields = need(run, unit, change, args.contract, strict=bool(args.writer))
    if why:
        raise Refused(why + ". Tell the lead.", kind=kind, **{k: v for k, v in fields.items() if k != "commands"})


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


def passed_beside(run, unit, change):
    """A wide check covers the same tree or the same change moved over other files."""
    tree = tree_of(run.repo, change)
    for event in reversed(run.of("check_run", scope="beside", unit=unit, ok=True, command=run.settings["check_beside"])):
        if event["tree"] == tree:
            return True
        was = event["change"]
        paths = [":(top,literal)" + path for path in names(run.repo, was + "^", was)]
        if same_change(run.repo, was, change) and not names(run.repo, was + "^", change + "^", *paths):
            return True
    return False


def check_beside(args, look):
    run = look(args)
    if not run.settings["check_beside"]:
        return result("This project has no wide check.")
    checkout_of(run, args.unit)
    unit, purpose = args.unit, "beside-" + args.unit
    with locked(run.dir / (purpose + ".lock"), "A wide check of this unit is already running.") as lock:
        run = look(args, run)
        run.lock = lock
        run.require_writer(unit, args.writer)
        checkout = checkout_of(run, unit)
        change = git(checkout, "rev-parse", "--verify", "refs/worktree/ship/checked", check=False)
        if not change or tree_of(run.repo, change) != args.tree:
            raise Refused("The wide check needs the checked tree of this review.", beside=True)
        run.discard_interrupted(purpose)
        if not run.settings["check_beside"] or passed_beside(run, unit, change):
            return result("The wide check is already satisfied.")
        log = run.new_file("logs", purpose, ".log")
        path = run.prepare_checkout(purpose, log, run.command("review", unit, "--beside", "--tree", args.tree), change)
        limit = run.settings["beside_minutes"] * 60
        try:
            if snapshot(path) != args.tree:
                raise Refused("Setup changed the tree before the wide check.", beside=True)
            ok, seconds, timed_out = run.execute("check_beside", path, log, limit, SHIP_BASE=git(path, "rev-parse", "HEAD^"),
                                                 SHIP_UNIT=unit, SHIP_DEADLINE=int(time.time()) + limit)
            ok = ok and snapshot(path) == args.tree
            run.record({"event": "check_run", "scope": "beside", "unit": unit, "tree": args.tree, "change": change,
                        "command": run.settings["check_beside"], "ok": ok, "seconds": seconds, "timed_out": timed_out,
                        "postponed": [], "log": log})
        finally:
            run.discard(path)
    if ok:
        return result("The wide check passed.")
    minutes = limit // 60
    message = (f"The wide check was stopped after {minutes} minute{'s' if minutes != 1 else ''}." if timed_out
               else "The wide check failed or changed files.")
    return result(message + "\n" + run.tail(log), code=CHECK_FAILED, timed_out=timed_out)


def check_tree(run, scope, unit, path, tree):
    """Run the project's check on a tree on top of the branch, unless it passed there before. Returns its event."""
    passed = run.of("check_run", scope=scope, unit=unit, parent=run.tip, tree=tree, ok=True)
    if passed:
        return passed[-1]
    log, postponed = run.new_file("logs", unit or "lead", ".log"), run.dir / run.new_file("postponed", unit or "lead", ".txt")
    limit = run.settings["check_minutes"] * 60
    variables = {"SHIP_BASE": run.tip, "SHIP_UNIT": unit or "lead", "SHIP_DEADLINE": int(time.time()) + limit, "SHIP_POSTPONED_OUT": postponed}
    ok, seconds, timed_out = run.execute("check", path, log, limit, **variables)
    changed = names(path, tree, snapshot(path))
    why = "Files changed while it ran, so it says nothing about the commit: %s. " % ", ".join(changed) if changed else ""
    if timed_out:
        why = "It was still running after %d minutes, so it was stopped. " % run.settings["check_minutes"]
    lines = [line.strip() for line in postponed.read_text(encoding="utf-8", errors="replace").splitlines()] if postponed.exists() else []
    check = {"event": "check_run", "scope": scope, **({"unit": unit} if unit else {}), "parent": run.tip, "tree": tree}
    check |= {"ok": ok and not changed, "seconds": seconds, "postponed": list(dict.fromkeys(filter(None, lines))), "log": log}
    run.record(check | ({"why": why} if why else {}))
    return run.events[-1]


def failed(run, check, what, again):
    text = "The check of %s failed after %d seconds. %sCorrect it, or the lead does on %s if the cause lies outside. Then commit again."
    return result(text % (what, check["seconds"], check.get("why", ""), run.branch), again, [run.tail(check["log"])], CHECK_FAILED, log=str(run.dir / check["log"]), seconds=check["seconds"])


def land(run, sha, again, held=(), lock=None):
    """Move the branch to its new commit, and with it the checkout it is checked out in. Edits there stay.

    git refuses to touch a file that differs from its index, so the index first gets the files that hold the new state already."""
    home = checkout_on(run.repo, run.branch)
    try:
        if home:
            held = held or held_and_edited(run, home, sha)[0]
            if held:
                git(home, "reset", "--quiet", sha, "--", *(":(top,literal)" + name for name in held), lock=lock or run.lock)
            git(home, *NO_HOOKS, "merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", "--quiet", sha, lock=lock or run.lock)
        else:
            git(run.repo, "update-ref", "refs/heads/" + run.branch, sha, run.tip, lock=lock or run.lock)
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
        if unit and (reused := run.builder_reused(unit)) is not None:
            event["builder_reused"] = reused
        if scope == "unit":
            counted = git(run.repo, "--attr-source=" + c["sha"], "diff", "--numstat", "--find-renames", c["parent"], c["sha"], "--", *WRITTEN)
            added = [line.split("\t")[0] for line in counted.splitlines()]
            event |= {"written_lines": sum(int(n) for n in added if n.isdigit()), "reviews": len(rounds(run, unit)), "minutes": run.minutes(unit)}
        run.record(event)


def landed(run, unit, sha, scope):
    """The answer for a commit that is on the branch. The unit's checkout then stands on it."""
    drop_keys(run, unit, contract=scope == "contract")
    for path in [run.checkout(unit)]:
        latest = next(reversed(run.of("unit_opened", checkout=path)), {})
        if latest.get("unit") == unit and Path(path).is_dir() and git(path, "rev-parse", "HEAD") == git(run.repo, "rev-parse", sha + "^"):
            stand_on(path, sha)
    event = next(iter(run.of(scope + "_committed", commit=sha)), {})
    owed = [line for e in run.of("check_run", unit=unit, tree=tree_of(run.repo, sha), ok=True)[-1:] for line in e["postponed"]]
    details = ["Postponed to the check of the area: " + ", ".join(owed)] if owed else []
    message = "%s is committed on %s (%s)." % ("The contract of " * (scope == "contract") + unit, run.branch, sha[:10])
    facts = {k: v for k, v in event.items() if k not in ("seq", "at", "event")} | {"unit": unit, "commit": sha, "postponed": owed}
    return result(message, run.command("next", unit) if unit not in run.done else run.command("status"), details, **facts)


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
        if there == text and os.access(hook, os.X_OK):
            return ""
        if there and first not in there:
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
