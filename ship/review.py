"""`ship review` and `ship submit`: which review a unit needs, its briefs and keys, and the results (CONTRACT.md, sections 4 and 7)."""

import contextlib
import hashlib
import json
import re
import secrets
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path

from checkout import BROKEN, WRITTEN, Refused, change_in, git, names, replay, result, same_change, tree_of
from record import SPECIALISTS, locked, private_dir, write_file

HERE = Path(__file__).resolve().parent
FIX_CHECKS = 2
SMALL = 100  # changed lines after a review that no reviewer reads again
CHECKS = ("fix", "edit", "last")
BLOCKS = ("requirement", "data", "cost", "security", "stuck", None)
WAYS = ("cut", "change", "builder", "set-aside")  # what each means: ship-loop/SKILL.md


# What the record says


@dataclass
class Round:
    number: int
    kind: str
    change: str  # the commit that holds what was reviewed
    reviewers: dict  # role -> its newest entry in `review_asked`
    waiting: list  # the roles that have not handed in


def rounds(run, unit, contract=False):
    """The reviews of a unit so far, or those of its contract."""
    found = {}
    for e in run.events:
        if e["event"] == "review_asked" and e["unit"] == unit and (e["kind"] == "contract") is contract:
            asked = found.setdefault(e["review"], Round(e["review"], e["kind"], e["change"], {}, []))
            asked.reviewers.update({r["role"]: r for r in e["reviewers"]})
            asked.waiting = list(dict.fromkeys([*asked.waiting, *(r["role"] for r in e["reviewers"])]))
        elif e["event"] == "review_submitted" and "offset" not in e and e["unit"] == unit and e["review"] in found:
            found[e["review"]].waiting.remove(e["role"])
        elif e["event"] == "exit_chosen" and e["unit"] == unit and e.get("abandon_reviews"):
            found = {number: one for number, one in found.items() if not one.waiting}
    return list(found.values())


def blocking(run, unit, contract=False):
    """Blocking findings that are still open. A review of the contract answers only for the contract's."""
    own = {r.number for r in rounds(run, unit, contract=True)}
    return [f for f in run.findings(unit) if f["blocks"] and (not contract or f["review"] in own)]


def to_answer(run, unit, number, role, contract):
    """What a reviewer has to answer: the lead reviewer the findings that were open when the review was asked."""
    return [f for f in blocking(run, unit, contract) if f["review"] < number] if role == "lead" else []


def after_blocking(run, unit):
    """What follows while a blocking finding is open: the kind of the next review, or the ways out the lead has."""
    fixes, chosen, last = 0, False, False
    for step in (e.get("kind") or e.get("exit") for e in run.events if e.get("unit") == unit and "replaces" not in e):
        if step == "set-aside" and last:  # the owner was told, so a unit taken up again starts with new fix checks
            fixes, chosen, last = 0, False, False
        fixes += step == "fix"
        last = last or step == "last"
        chosen = chosen or step in ("cut", "change", "builder")
    if fixes < FIX_CHECKS:
        return "fix", []
    if last:
        return None, ["set-aside"]
    return ("last", []) if chosen else (None, ["cut", "change", "builder"])


def progress(run, unit):
    """Where an open unit stands, a hint for the lead, and the lead's command if there is one to run now."""
    if unit not in run.plan.units:
        hint = ". Put it back in the plan or set it aside"
        return "is open but no longer in the plan", hint, way_command(run, unit, "set-aside")
    for one in rounds(run, unit, contract=True)[-1:] + rounds(run, unit)[-1:]:
        if one.waiting:
            what = "waits for the result of %s in R%d" % (", ".join(one.waiting), one.number)
            return what, ". Only if that reviewer is gone: " + ask_again(run, unit, one), None
    found, ways = blocking(run, unit), after_blocking(run, unit)[1]
    if found and ways:  # asking for the review lists the commands
        return "has %s. The lead chooses %s" % (still_open(found), " or ".join(ways)), "", run.command("review", unit)
    built = bool(rounds(run, unit))
    state = still_open(found) if found else "reviewed, not committed" if built else "being built"
    return "is open (%s)" % state, ". Only if its builder is gone, a new one gets: " + run.command("next", unit), None


def still_open(found):
    return "%s still open" % ", ".join(f["id"] for f in found)


def ask_again(run, unit, one):
    return run.command("review", unit, *(["--contract"] if one.kind == "contract" else []), "--replace", one.waiting[0])


def way_command(run, unit, way, found=()):
    return run.command("review", unit, "--exit", way, "--reason", still_open(found) if found else "no longer in the plan")


def describe(finding):
    lines = ["### %(id)s. %(title)s", "", "- Where: %(where)s", "- Blocks: %(blocks)s", "- What goes wrong: %(failure)s", "- Suggested fix: %(fix)s", ""]
    return "\n".join(lines) % finding


# What a unit needs


def checkout_of(run, unit):
    """Where an open unit is built."""
    if unit in run.done:
        raise Refused("%s is already committed (%s)." % (unit, run.done[unit][:10]), run.command("next"), BROKEN)
    if unit not in run.open:
        raise Refused("%s is not open. Only the lead opens it." % unit, run.command("status"), BROKEN)
    if unit not in run.plan.units:
        why = "%s is no longer in the plan. The lead puts it back or sets it aside." % unit
        raise Refused(why, run.command("status"))
    path = Path(run.open[unit]["checkout"])
    if not path.is_dir():
        why = "The checkout of %s is gone, and its work with it: %s. Make a new one." % (unit, path)
        raise Refused(why, run.command("next", unit), BROKEN)
    return path


def core_status(run, unit):
    seen = run.of("core_reviewed", unit=unit, core=run.plan.units[unit].core_first)
    return seen[-1] if seen else {}


def look_at_core(run, args):
    unit, path = args.unit, checkout_of(run, args.unit)
    core = run.plan.units[unit].core_first
    if not core:
        raise Refused("%s has no Core first field." % unit)
    last = core_status(run, unit)
    change = change_in(path, run.tip)
    plan = "\n".join(run.says(unit))
    candidate = {"core": core, "round": last.get("round", 0) + 1, "tree": tree_of(run.repo, change), "plan": sha256(plan)}
    ref = "refs/worktree/ship/core-%d" % candidate["round"]
    if args.core:
        reply = json.loads(Path(args.core).read_text(encoding="utf-8"))
        if not isinstance(reply, dict):
            raise Refused("Give a core answer as a JSON object.", code=BROKEN)
        answer, reason = reply.get("answer"), reply.get("reason")
        if answer not in ("go on", "other way") or not isinstance(reason, str) or not reason.strip():
            raise Refused("Give go on or other way and a reason.", code=BROKEN)
        if last and all(last.get(key) == reply.get(key) for key in (*candidate, "answer", "reason")):
            return result("The core answer is already recorded.")
        if (any(reply.get(key) != value for key, value in candidate.items()) or
                git(path, "rev-parse", "--verify", ref + "^{tree}", check=False) != candidate["tree"]):
            raise Refused("The core or its plan changed since the reader took it up.")
    if last.get("answer") == "go on" or candidate["round"] > 2:
        raise Refused("The core has already been approved or has had both looks.")
    if candidate["tree"] == tree_of(run.repo, change + "^"):
        raise Refused("Build the working core and its test first.")
    if args.core:
        run.record({"event": "core_reviewed", "unit": unit, "writer": args.writer, **candidate, "answer": answer, "reason": reason})
        return result("Recorded the core answer.")
    git(path, "update-ref", ref, change)
    return result("The core is ready for its reader.", change=change, text=plan, **candidate)


def need(run, unit, now, contract=False, strict=False):
    """What a change needs before its commit, for `ship review` and `ship commit` alike: the kind of the review that is
    due, or None, then why, and fields. The lead's `commands` are among them. Without a why its review is finished."""
    if run.plan.units[unit].core_first and core_status(run, unit).get("answer") != "go on":
        return "core", unit + " needs a go-on answer to its core review", {}
    asked = rounds(run, unit, contract)
    last = asked[-1] if asked else None
    if last and last.waiting:
        why = "R%d of %s waits for the result of %s" % (last.number, unit, ", ".join(last.waiting))
        return None, why, {"waiting": last.waiting, "commands": [ask_again(run, unit, last)]}
    kinds = [r.kind for r in asked]
    if contract:
        require_contract_only(run, unit, now)
    what, due = "The contract of " * contract + unit, "contract" if contract else "edit"
    if "full" not in kinds and not (contract and kinds):
        return "contract" if contract else "full", what + " has not been reviewed", {}
    found = blocking(run, unit, contract)
    seen = same_change(run.repo, last.change, now, *() if found or strict else WRITTEN)
    if not seen and not contract and not strict and needs_no_reader(run, unit, asked, found, now):
        return None, "", {}
    if not found:
        return (None, "", {}) if seen and (not strict or same_plan(run, unit, last)) else (due, what + " changed since its last review", {})
    due, ways = (due, []) if contract else after_blocking(run, unit)
    if ways:
        commands = [way_command(run, unit, way, found) for way in ways]
        return None, still_open(found) + ", and no fix check is left", {"offered": ways, "commands": commands}
    if seen and same_plan(run, unit, last):
        why = "%s, and neither the code nor the plan of %s changed since R%d. It has to be fixed first. " \
              "If a finding is wrong, a test or a comment in the code shows that"
        return None, why % (still_open(found), unit, last.number), {"findings": [f["id"] for f in found]}
    return due, still_open(found) + " until a reviewer has checked the fix", {}


def needs_no_reader(run, unit, asked, found, now):
    """Whether what changed since the last review goes to the commit check unread: CONTRACT.md, section 7."""
    last, own = asked[-1], "R%d-lead-" % asked[-1].number
    unread = any(f["review"] >= last.number and not f["id"].startswith(own) for f in found)  # a specialist's, whose first look this was
    if found and (unread or last.kind != "fix" or after_blocking(run, unit)[0] == "last") or specialists(run, asked, now):
        return False
    before, contract = replay(run.repo, last.change, now + "^")[0], [":(top,glob)" + path for path in run.settings["contract"]]
    if found and (re.search(r"^\W*(Critical\W*:|Kind\W*:\W*contract)", run.says(unit)[0], re.M | re.I)
                  or contract and names(run.repo, before, now, *contract)):
        return False
    counted = git(run.repo, "--attr-source=" + now, "diff", "--numstat", "--no-renames", before, now, "--", *WRITTEN)
    return bool(found) <= sum(int(n) for line in counted.splitlines() for n in line.split("\t")[:2] if n.isdigit()) <= SMALL


def same_plan(run, unit, before):
    """Whether the plan says the same about the unit as in the brief of an earlier review, where a heading follows."""
    brief = (run.dir / before.reviewers["lead"]["brief"]).read_text(encoding="utf-8")
    return "\n".join([*run.says(unit), "", "## "]) in brief


def require_contract_only(run, unit, now):
    paths = run.settings["contract"]
    other = names(run.repo, now + "^", now, ":/", *(":(top,exclude,glob)" + path for path in paths))
    if other:
        # Not plain `git stash`: its list is shared by all checkouts, so another builder could take this work out of it.
        here, rest = "git -C %s " % shlex.quote(run.open[unit]["checkout"]), "refs/worktree/ship/rest-" + now[:10]
        steps = ["stash push -q -u -- " + shlex.join(other), "update-ref %s stash@{0}" % rest, "stash drop -q"]
        why = "A contract holds only what `contract` in ship.toml names (%s), and this is other code: %s. " \
              "Put it away, and after the contract's commit bring it back with `%sstash apply %s`."
        known = ", ".join(paths) or "nothing yet"
        raise Refused(why % (known, ", ".join(other), here, rest), " && ".join(here + s for s in steps), other=other)


def ask(args, look):
    """`look` gives the run as it is now, once more after waiting for the lock."""
    run = look(args)
    if any(Path.cwd().is_relative_to(e["checkout"]) for e in run.of("checkout_added")):
        raise Refused("Only the lead asks for reviews, and from its own checkout. Tell it where %s stands." % args.unit)
    unit, writer, way = args.unit, args.writer, args.exit
    with contextlib.ExitStack() as locks:
        if writer and way == "set-aside":
            locks.enter_context(locked(run.dir / "land.lock", "Waiting for any in-flight commit to finish before setting the unit aside."))
            locks.enter_context(locked(run.dir / "run.lock", "The checkout is being opened."))
        locks.enter_context(locked(run.dir / "review.lock", "Another review command of this run is running."))
        run = look(args, run)
        if writer and way == "set-aside" and run.open.get(unit, {}).get("writer") != writer:
            parked = run.set_aside.get(unit, {})
            if parked.get("owner_wait") and parked["writer"] == writer:
                if parked["owner_wait"] == args.owner_wait:
                    return result("The unit is already waiting for this answer.")
                run.record({"event": "exit_chosen", "unit": unit, "exit": way, "reason": args.reason,
                            "abandon_reviews": True})
            if not run.of("opening_ended", unit=unit, writer=writer):
                run.record({"event": "opening_ended", "unit": unit, "writer": writer})
            return result("This workflow no longer holds the unit.")
        run.require_writer(unit, writer)
        if args.core is not None:
            return look_at_core(run, args)
        if args.keep_review and (way != "set-aside" or not args.owner_wait or not writer):
            raise Refused("Keeping the review requires a workflow parking for an owner answer.", code=BROKEN)
        if not way:
            return ask_for_review(run, unit, args.contract, args.replace, args.ticket, args.tree)
        if args.keep_review and run.of("owner_answer", unit=unit, writer=writer, question=args.owner_wait):
            return result("The owner already answered.")
        if args.keep_review and blocking(run, unit):
            return result("The unit needs repairs before parking.", needs_repair=True)
        abandon = bool(writer and way == "set-aside" and not args.keep_review)
        answer = take_way_out(run, unit, way, " ".join((args.reason or "").split()), abandon, args.after_area, args.owner_wait, writer)
        if abandon:
            drop_keys(run, unit)
        return answer


def drop_keys(run, unit, contract=False):
    for event in run.of("review_asked", unit=unit):
        if not contract or event["kind"] == "contract":
            for item in event["reviewers"]:
                if item.get("key_file"):
                    (run.dir / item["key_file"]).unlink(missing_ok=True)


def ask_for_review(run, unit, contract, replace, ticket=None, tree=None):
    path, asked = checkout_of(run, unit), rounds(run, unit, contract)
    if ticket:
        recorded = run.of("review_asked", unit=unit, ticket=ticket)
        if recorded:
            event = recorded[-1]
            one = next(r for r in asked if r.number == event["review"])
            pending = [{"role": role, "brief": str(run.dir / one.reviewers[role]["brief"]),
                        "key_file": str(run.dir / one.reviewers[role]["key_file"])} for role in one.waiting]
            return result("Review R%d is on record." % one.number, review=one.number, kind=one.kind, reviewers=pending)
    if replace:
        if not asked or replace not in asked[-1].waiting:
            raise Refused("No review of %s waits for a result of %s." % (unit, replace), run.command("status"))
        again = asked.pop()
        now, number, kind, roles = again.change, again.number, again.kind, [replace]
    else:
        now = change_in(path, run.tip)
        if tree and git(run.repo, "rev-parse", now + "^{tree}") != tree:
            raise Refused("The checkout changed after the check before review. Check it again.")
        kind, why, fields = need(run, unit, now, contract, strict=bool(ticket))
        if kind == "core":
            raise Refused(why + ".", run.command("review", unit, "--core"))
        if not kind:
            why = (why or "%s needs no further review, so its builder can commit it" % unit) + "."
            if ticket and not fields:
                return result(why, reviewers=[])
            if "commands" in fields:
                hint = "Only if that reviewer is gone, ask again:" if "waiting" in fields else "The lead chooses:"
                why = "\n  ".join([why + " " + hint, *fields["commands"]])
            raise Refused(why, fields["commands"][0] if fields.get("offered") == ["set-aside"] else None, **fields)
        number = 1 + max((e["review"] for e in run.of("review_asked", unit=unit)), default=0)
        if kind in ("full", "contract") and not names(run.repo, now + "^", now):
            raise Refused("The checkout of %s holds no change yet: %s" % (unit, path), run.command("status"))
        seen = sorted([*asked, *rounds(run, unit, not contract)], key=lambda r: r.number) if ticket else asked
        repair = replay(run.repo, asked[-1].change, now + "^")[0] if asked and kind in (*CHECKS, "contract") else None
        roles = ["lead", *(specialists(run, seen, now, repeat=bool(ticket), since=repair) if ticket or kind != "contract" else [])]
        if ticket and kind in ("full", "contract"):
            extra = re.findall(r"\b(database|security|usability)\b", run.plan.units[unit].review.lower())
            roles = list(dict.fromkeys([*roles, *(r for r in extra if specialist_changed(run, seen, now, r))]))
    before = asked[-1] if asked and kind in (*CHECKS, "contract") else None
    reviewers, started = [], []
    for role in roles:
        brief, diff = write_brief(run, unit, number, kind if role == "lead" or before else "full", role, path, now, before)
        key = secrets.token_hex(16)
        reviewers.append({"role": role, "key_sha256": sha256(key), "brief": brief})
        started.append({"role": role, "brief": str(run.dir / brief), "diff": str(run.dir / diff), "key": key})
        if ticket:
            relative = "keys/%s-R%d-%s" % (unit, number, role)
            write_file(private_dir(run.dir / "keys").parent / relative, key + "\n")
            reviewers[-1]["key_file"] = relative
            started[-1]["key_file"] = str(run.dir / relative)
            del started[-1]["key"]
    git(path, "update-ref", "refs/worktree/ship/R%d" % number, now)  # so that git keeps it as long as the checkout
    event = {"event": "review_asked", "unit": unit, "review": number, "kind": kind, "change": now, "reviewers": reviewers}
    run.record(event | ({"replaces": replace} if replace else {}) | ({"ticket": ticket} if ticket else {}))
    if ticket:
        return result("R%d of %s is a review of kind %s." % (number, unit, kind),
                      unit=unit, review=number, kind=kind, reviewers=started)
    details = ["Start each reviewer in a fresh session, with this line and nothing else:"]
    details += ["  %(role)s: Read %(brief)s and do what it says. Your key: %(key)s" % r for r in started]
    message = "R%d of %s is a review of kind `%s`. The keys are shown only here." % (number, unit, kind)
    return result(message, run.command("status"), details, unit=unit, review=number, kind=kind, reviewers=started)


def specialists(run, asked, now, repeat=False, since=None):
    return [r for r in SPECIALISTS if (paths := specialist_paths(run, r))
            and names(run.repo, since or now + "^", now, *paths) and (since or specialist_changed(run, asked, now, r, repeat))]


def specialist_paths(run, role):
    return [":(top,glob)" + p for p in run.settings["specialists"].get(role, [])]


def specialist_changed(run, asked, now, role, repeat=True):
    past = next((r.change for r in reversed(asked) if role in r.reviewers), None)
    paths = specialist_paths(run, role)
    return past is None or bool(repeat and paths and not same_change(run.repo, past, now, *paths))


def sha256(key):
    return hashlib.sha256(key.encode()).hexdigest()


def write_brief(run, unit, number, kind, role, path, now, before):
    """Write what one reviewer reads: its brief, and the diff since the round `before`, or else the whole change."""
    since = replay(run.repo, before.change, now + "^")[0] if before else now + "^"
    name = "%s-R%d-%s" % (unit, number, role)
    diff, brief = run.new_file("changes", name, ".diff"), run.new_file("briefs", name, ".md")
    shown = ("--no-color", "--no-ext-diff", "--no-textconv", "--find-renames", since, now, "--", *WRITTEN)
    write_file(run.dir / diff, git(path, "diff", *shown) + "\n")
    changed, replanned = names(path, since, now), before and not same_plan(run, unit, before)
    lists = {"generated": sorted({*changed} - {*names(path, since, now, *WRITTEN)})}
    lists["noted"] = [f["title"] for f in run.findings(unit) if not f["blocks"] and f["review"] < number]
    found = to_answer(run, unit, number, role, kind == "contract")
    chosen = [e for e in run.of("exit_chosen", unit=unit) if e["exit"] != "set-aside"]
    draft = private_dir(run.dir / "results") / (name + ".draft.json")
    tags = {kind, role, "found" if found else "clean", *(key for key, lines in lists.items() if lines)}
    tags.add("replanned" if replanned else "changed" if changed else "unchanged")
    text = fill(
        "fix-check.md" if before else "review.md",
        tags,
        **{"unit": unit, "review": "R%d" % number, "role": role, "checkout": path, "change": now, "base": now + "^"},
        **{"diff": run.dir / diff, "plan": "\n".join(run.says(unit)), "plan_path": run.plan_path, "branch": run.branch},
        **{key: "\n".join("- " + line for line in lines) for key, lines in lists.items()},
        **{"findings": "\n".join(map(describe, found)), "contract": ", ".join(run.settings["contract"])},
        **{"draft": draft, "submit": run.command("submit", "--key", "KEY", value=str(draft))},
        **{"checklist": HERE / "checklist.md", "exit": "%(exit)s: %(reason)s" % chosen[-1] if chosen else ""},
    )
    write_file(run.dir / brief, text)
    return brief, diff


def fill(name, tags, **values):
    """A text of briefs/. Lines from `@when a|b c` to `@end` stay when (a or b) and c are among the tags. {{name}} is a value."""
    lines, keep = [], True
    for line in (HERE / "briefs" / name).read_text(encoding="utf-8").splitlines():
        if line.startswith("@"):
            keep = all(set(word.split("|")) & tags for word in line.split()[1:])
        elif keep:
            lines.append(line)
    return re.sub(r"\{\{(\w+)\}\}", lambda found: str(values[found[1]]), "\n".join(lines)) + "\n"


def take_way_out(run, unit, way, reason, abandon=False, after_area=False, owner_wait=None, writer=None):
    if not reason:
        raise Refused("Say with --reason why.", code=BROKEN)
    last = next((e for e in reversed(run.events) if e.get("unit") == unit and e["event"] in
                 ("unit_opened", "exit_chosen", "review_asked")), {})
    if last.get("exit") == way and last.get("reason") == reason:
        return result("The way out is already recorded.", unit=unit, exit=way)
    if way == "set-aside" and unit in run.open:
        message = "%s is set aside, with its work in %s. Tell the owner. `ship next %s` takes it up again." % (unit, run.open[unit]["checkout"], unit)
    else:
        checkout_of(run, unit)
        waiting = any(r.waiting for r in rounds(run, unit))
        ways = after_blocking(run, unit)[1] if blocking(run, unit) and not waiting else []
        if way not in ways:
            why = "`%s` is no way out for %s now. Asking for its review shows what comes next." % (way, unit)
            raise Refused(why, run.command("review", unit), offered=ways)
        message = "The way out for %s is `%s`. One last review follows it." % (unit, way)
    event = {"event": "exit_chosen", "unit": unit, "exit": way, "reason": reason}
    if after_area:
        event["after_area"] = True
    if owner_wait:
        event |= {"owner_wait": owner_wait, "writer": writer}
    run.record(event | ({"abandon_reviews": True} if abandon else {}))
    return result(message, run.command("status"), unit=unit, exit=way)


def submit(args, look):
    run = look(args)
    with locked(run.dir / "review.lock", "Another review command of this run is running."):
        run = look(args, run)
        digest = sha256(args.key if args.key else Path(args.key_file).read_text(encoding="utf-8").strip())
        asked = [(e, r["role"]) for e in run.of("review_asked") for r in e["reviewers"] if r["key_sha256"] == digest]
        if not asked:
            raise Refused("No reviewer of run %s was given this key." % run.id)
        (event, role), = asked
        unit, contract = event["unit"], event["kind"] == "contract"
        one = next((r for r in rounds(run, unit, contract) if r.number == event["review"]), None)
        if one is None:
            raise Refused("This review was closed when %s was set aside." % unit)
        name = "R%d-%s of %s" % (one.number, role, unit)
        if one.reviewers[role]["key_sha256"] != digest:
            raise Refused("%s was asked again from another reviewer, so this key no longer counts." % name)
        prior = run.of("review_submitted", unit=unit, review=one.number, role=role)
        parked = run.set_aside.get(unit, {})
        if unit not in run.open and not (prior and parked.get("owner_wait") and not parked.get("abandon_reviews")):
            raise Refused("%s is no longer open, so its reviews are over." % unit)
        abandoned = any(e["seq"] > event["seq"] and e.get("abandon_reviews") for e in run.of("exit_chosen", unit=unit))
        if prior and (len(prior) > 1 or abandoned or contract and unit in run.contracts):
            raise Refused("%s was already handed in and cannot take additional findings." % name)
        original = json.loads((run.dir / prior[0]["result"]).read_text(encoding="utf-8")) if prior else None
        found = [f["id"] for f in (original.get("earlier", []) if original else to_answer(run, unit, one.number, role, contract))]
        try:
            given = json.loads(Path(args.file).read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise Refused("%s cannot be read as JSON: %s." % (args.file, error), code=BROKEN) from None
        wrong = what_is_wrong(given, found)
        if wrong:
            raise Refused("Not accepted yet: %s. Correct the file and submit it again with the same key." % "; ".join(wrong), code=BROKEN, wrong=wrong)
        if original:
            given["findings"] = [f for f in given["findings"] if f not in original["findings"]]
            if not given["findings"]:
                raise Refused("%s was already handed in. There are no additional findings." % name)
            given["earlier"] = []  # Only the first result may answer previous findings.
        stored = "results/%s-R%d-%s%s.json" % (unit, one.number, role, "-extra" if original else "")
        write_file(private_dir(run.dir / "results").parent / stored, json.dumps(given, ensure_ascii=False, indent=1) + "\n")
        count = sum(f["blocks"] is not None for f in given["findings"])
        event = {"event": "review_submitted", "unit": unit, "review": one.number, "role": role, "result": stored, "blocking": count}
        run.record(event | ({"offset": len(original["findings"])} if original else {}))
    message = "%s is on record: %d findings, %d of them blocking. Your review is done." % (name, len(given["findings"]), count)
    if count and parked.get("owner_wait") and not parked.get("abandon_reviews"):
        # Submit the result first. A failed wake must never erase a reviewer's finding.
        try:
            wake = subprocess.run(["t3", "workflow", "signal", "--run", parked["writer"],
                                   "--wait", "repair-" + parked["owner_wait"], "true"],
                                  cwd=run.repo, capture_output=True, timeout=10)
            sent = wake.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            sent = False
        if not sent:
            message += " The waiting workflow could not be woken. Tell the coordinator about this finding."
    return result(message, None, unit=unit, review=one.number, role=role, blocking=count)


def what_is_wrong(given, found):
    """Why a result is not in the form of CONTRACT.md, section 4. `found` are the blocking findings it has to answer."""
    if not isinstance(given, dict) or not all(isinstance(given.get(key, []), list) for key in ("read", "findings", "earlier")) or "findings" not in given:
        return ["the result has to be an object with the lists `read`, `findings` and `earlier`"]
    wrong = [] if given.get("read") else ["`read` has to list the paths you read"]
    texts = {"title": r"\S", "where": r"^.+:[1-9]\d*(-\d+)?$", "failure": r"\S", "fix": r"\S"}
    for n, finding in enumerate(given["findings"], 1):
        finding = finding if isinstance(finding, dict) else {}
        bad = [key for key, form in texts.items() if not (isinstance(finding.get(key), str) and re.search(form, finding[key]))]
        bad += ["blocks"] * (finding.get("blocks", "") not in BLOCKS) + ["from_fix"] * (type(finding.get("from_fix")) is not bool)
        if bad:
            wrong.append("finding %d is missing or misusing `%s`" % (n, "`, `".join(bad)))
    earlier = given.get("earlier", [])
    answered = [str(e.get("id")) for e in earlier if isinstance(e, dict) and type(e.get("closed")) is bool and str(e.get("why") or "").strip()]
    if sorted(answered) != sorted(found) or len(answered) < len(earlier):
        wrong.append("`earlier` has to answer each open finding of your brief once, with `closed` and `why`: %s" % (", ".join(found) or "there are none"))
    return wrong
