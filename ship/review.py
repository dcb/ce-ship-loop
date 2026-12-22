"""`ship review` and `ship submit`: which review a unit needs, its briefs and keys, and the results (CONTRACT.md, sections 4 and 7)."""

import hashlib
import json
import re
import secrets
import shlex
from dataclasses import dataclass
from pathlib import Path

from checkout import BROKEN, WRITTEN, Refused, change_in, git, names, replay, result, same_change
from record import SPECIALISTS, locked, private_dir, write_file

HERE = Path(__file__).resolve().parent
FIX_CHECKS = 2
BLOCKS = ("requirement", "data", "cost", "security", "stuck", None)
WAYS = ("cut", "change", "builder", "set-aside")  # what each means: SKILL.md


# What the record says


@dataclass
class Round:
    number: int
    kind: str
    change: str  # the commit that holds what was reviewed
    reviewers: dict  # role -> its newest entry in `review_asked`
    handed_in: set

    @property
    def waiting(self):
        return [role for role in self.reviewers if role not in self.handed_in]


def rounds(run, unit, contract=False):
    """The reviews of a unit so far, or those of its contract."""
    found = {}
    for e in run.events:
        if e["event"] == "review_asked" and e["unit"] == unit and (e["kind"] == "contract") is contract:
            asked = found.setdefault(e["review"], Round(e["review"], e["kind"], e["change"], {}, set()))
            asked.reviewers.update({r["role"]: r for r in e["reviewers"]})
        elif e["event"] == "review_submitted" and e["unit"] == unit and e["review"] in found:
            found[e["review"]].handed_in.add(e["role"])
    return list(found.values())


def blocking(run, unit, contract=False):
    """Blocking findings that are still open. A review of the contract answers only for the contract's."""
    own = {r.number for r in rounds(run, unit, contract=True)}
    return [f for f in run.findings(unit) if f["blocks"] and (not contract or f["review"] in own)]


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
    """Where the review of an open unit stands, for `ship status`: (sentence, command)."""
    asked = rounds(run, unit, contract=True)[-1:] + rounds(run, unit)[-1:]
    for one in asked:
        if one.waiting:
            what = "%s waits for the result of %s in R%d. If that reviewer is gone, ask again" % (unit, ", ".join(one.waiting), one.number)
            return what, ask_again(run, unit, one)
    found, ways = blocking(run, unit), after_blocking(run, unit)[1]
    if found and ways:
        command = way_command(run, unit, ways[0], found) if len(ways) == 1 else run.command("review", unit)  # which lists them all
        return "%s: %s. Choose: %s" % (unit, still_open(found), " or ".join(ways)), command
    state = still_open(found) if found else "reviewed, not committed" if asked else "being built"
    return "%s is open (%s). If its builder is gone, give a new one this text" % (unit, state), run.command("next", unit)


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
        raise Refused("%s is not open." % unit, run.command("next", unit), BROKEN)
    if unit not in run.plan.units:
        raise Refused("%s is no longer in the plan. Put it back, or set it aside." % unit, way_command(run, unit, "set-aside"))
    path = Path(run.open[unit]["checkout"])
    if not path.is_dir():
        raise Refused("The checkout of %s is gone: %s. Its work with it. Make a new one." % (unit, path), run.command("next", unit), BROKEN)
    return path


def need(run, unit, now, contract=False):
    """The kind of the review that this change needs next, or None when its review is finished.

    `ship review` asks for it and `ship commit` refuses because of it, so the two never disagree."""
    asked = rounds(run, unit, contract)
    last = asked[-1] if asked else None
    if last and last.waiting:
        why = "R%d of %s waits for the result of %s. Only if that reviewer is gone, ask for it again." % (last.number, unit, ", ".join(last.waiting))
        raise Refused(why, ask_again(run, unit, last), waiting=last.waiting)
    if contract:
        paths = run.settings["contract"]
        other = names(run.repo, now + "^", now, ":/", *(":(top,exclude,glob)" + path for path in paths))
        if other:
            # Not plain `git stash`: its list is shared by all checkouts, so another builder could take this work out of it.
            here, rest = "git -C %s " % shlex.quote(run.open[unit]["checkout"]), "refs/worktree/ship/rest-" + now[:10]
            put_away = "%sstash push -q -u -- %s && %supdate-ref %s stash@{0} && %sstash drop -q" % (here, shlex.join(other), here, rest, here)
            why = "A contract holds only what `contract` in ship.toml names (%s), and this is other code: %s. " % (", ".join(paths) or "nothing yet", ", ".join(other))
            raise Refused(why + "Put it away, and after the contract's commit bring it back with `%sstash apply %s`." % (here, rest), put_away, other=other)
    found = blocking(run, unit, contract)
    seen = last and same_change(run.repo, last.change, now, run.tip)
    if contract:
        return None if seen and not found else "contract"
    kinds = [r.kind for r in asked]
    if not kinds and run.plan.units[unit].design_review:
        return "design"
    note = "DESIGN-%s.md" % unit
    if names(run.repo, now + "^", now, ":(top,literal)" + note):
        raise Refused("The design note is still in the change. Its review is over, so delete it.", shlex.join(["rm", run.open[unit]["checkout"] + "/" + note]))
    if "full" not in kinds:
        return "full"
    if not found:
        return None if seen else "edit"
    kind, ways = after_blocking(run, unit)
    if ways:
        commands = [way_command(run, unit, way, found) for way in ways]
        why = "%s, and no fix check is left. The lead chooses a way out:\n  %s" % (still_open(found), "\n  ".join(commands))
        raise Refused(why, commands[0] if len(ways) == 1 else None, offered=ways, commands=commands)
    if seen and "\n".join(run.says(unit)) in (run.dir / last.reviewers["lead"]["brief"]).read_text(encoding="utf-8"):
        why = "%s, and neither the code nor the plan of %s changed since R%d. Fix it first. If a finding is wrong, show that with a test or a comment in the code."
        raise Refused(why % (still_open(found), unit, last.number), run.command("review", unit), findings=[f["id"] for f in found])
    return kind


# ship review


def ask(args, look):
    """`look` gives the run as it is now, once more after waiting for the lock."""
    run = look(args)
    with locked(run.dir / "review.lock", "Another review command of this run is running."):
        run = look(args, run)
        if args.exit:
            return take_way_out(run, args.unit, args.exit, " ".join((args.reason or "").split()))
        return ask_for_review(run, args.unit, args.contract, args.replace)


def ask_for_review(run, unit, contract, replace):
    path, asked = checkout_of(run, unit), rounds(run, unit, contract)
    if replace:
        if not asked or replace not in asked[-1].waiting:
            raise Refused("No review of %s waits for a result of %s." % (unit, replace), run.command("status"))
        now, number, kind, roles = asked[-1].change, asked[-1].number, asked[-1].kind, [replace]
        asked.pop()
    else:
        now = change_in(path, run.tip)
        kind = need(run, unit, now, contract)
        if not kind:
            raise Refused("%s is reviewed as it is now. Its builder can commit it with `ship commit`." % unit)
        number = 1 + max((r.number for r in rounds(run, unit) + rounds(run, unit, contract=True)), default=0)
        roles = ["lead"] + (specialists(run, now) if kind == "full" else [])
        if kind in ("full", "contract") and not names(run.repo, now + "^", now):
            raise Refused("The checkout of %s holds no change yet: %s" % (unit, path), run.command("next", unit))
    since = now + "^"
    if kind in ("fix", "edit", "last"):
        since = replay(run.repo, asked[-1].change, now + "^")[0]
    diff = run.new_file("changes", "%s-R%d" % (unit, number), ".diff")
    shown = ("--no-color", "--no-ext-diff", "--no-textconv", "--find-renames", since, now, "--", *WRITTEN)
    write_file(run.dir / diff, git(path, "diff", *shown) + "\n")
    generated = sorted({*names(path, since, now)} - {*names(path, since, now, *WRITTEN)})
    reviewers, started = [], []
    for role in roles:
        key, brief = secrets.token_hex(16), run.new_file("briefs", "%s-R%d-%s" % (unit, number, role), ".md")
        write_file(run.dir / brief, write_brief(run, unit, number, kind, role, path, now, since, run.dir / diff, generated))
        reviewers.append({"role": role, "key_sha256": sha256(key), "brief": brief})
        started.append({"role": role, "brief": str(run.dir / brief), "key": key})
    git(path, "update-ref", "refs/worktree/ship/R%d" % number, now)  # so that git keeps what was reviewed as long as the checkout
    event = {"event": "review_asked", "unit": unit, "review": number, "kind": kind, "change": now, "reviewers": reviewers}
    run.record(event | ({"replaces": replace} if replace else {}))
    details = ["Start each reviewer in a fresh session, with this line and nothing else:"]
    details += ["  %(role)s: Read %(brief)s and do what it says. Your key: %(key)s" % r for r in started]
    if set(SPECIALISTS) <= set(roles):
        details.append("This unit needs all %d reviewers, so it is too broad. Split units like it in the plan." % len(roles))
    message = "R%d of %s is a review of kind `%s`. The keys are shown only here." % (number, unit, kind)
    return result(message, run.command("status"), details, unit=unit, review=number, kind=kind, reviewers=started, diff=str(run.dir / diff))


def specialists(run, now):
    """The reviewers whose paths this change touches."""
    patterns = run.settings["specialists"]
    return [r for r in SPECIALISTS if patterns.get(r) and names(run.repo, now + "^", now, *(":(top,glob)" + p for p in patterns[r]))]


def sha256(key):
    return hashlib.sha256(key.encode()).hexdigest()


def write_brief(run, unit, number, kind, role, path, now, since, diff, generated):
    found = blocking(run, unit, kind == "contract") if role == "lead" else []
    noted = [f["title"] for f in run.findings(unit) if not f["blocks"]]
    chosen = [e for e in run.of("exit_chosen", unit=unit) if e["exit"] != "set-aside"]
    draft = private_dir(run.dir / "results") / ("%s-R%d-%s.draft.json" % (unit, number, role))
    tags = {kind, role, "found" if found else "clean", *(["generated"] if generated else []), *(["noted"] if noted else [])}
    return fill(
        "fix-check.md" if kind in ("fix", "edit", "last") else "review.md",
        tags,
        **{"unit": unit, "review": "R%d" % number, "role": role, "checkout": path, "change": now, "base": now + "^", "since": since},
        **{"diff": diff, "generated": "\n".join("- " + g for g in generated), "plan": "\n".join(run.says(unit)), "plan_path": run.plan_path},
        **{"findings": "\n".join(map(describe, found)), "noted": "\n".join("- " + title for title in noted)},
        **{"draft": draft, "submit": run.command("submit", "--key", "KEY", value=str(draft)), "checklist": HERE / "checklist.md"},
        **{"contract": ", ".join(run.settings["contract"]), "exit": "%(exit)s: %(reason)s" % chosen[-1] if chosen else ""},
    )


def fill(name, tags, **values):
    """A text of briefs/. Lines from `@when a|b c` to `@end` stay when (a or b) and c are among the tags. {{name}} is a value."""
    lines, keep = [], True
    for line in (HERE / "briefs" / name).read_text(encoding="utf-8").splitlines():
        if line.startswith("@"):
            keep = all(set(word.split("|")) & tags for word in line.split()[1:])
        elif keep:
            lines.append(line)
    return re.sub(r"\{\{(\w+)\}\}", lambda found: str(values[found[1]]), "\n".join(lines)) + "\n"


def take_way_out(run, unit, way, reason):
    if not reason:
        raise Refused("Say with --reason why.", code=BROKEN)
    checkout, asked, ways = run.open.get(unit, {}).get("checkout"), rounds(run, unit), ["set-aside"]
    if way != "set-aside" or not checkout:
        checkout_of(run, unit)
        ways = after_blocking(run, unit)[1] if blocking(run, unit) and not asked[-1].waiting else []
    if way not in ways:
        if ways:
            raise Refused("Only %s is left for %s." % (" or ".join(ways), unit), way_command(run, unit, ways[0], blocking(run, unit)), offered=ways)
        raise Refused("%s needs no way out yet. Its next step is a review, or the result of one." % unit, run.command("review", unit), offered=[])
    run.record({"event": "exit_chosen", "unit": unit, "exit": way, "reason": reason})
    message = "The way out for %s is `%s`. One last review follows it." % (unit, way)
    if way == "set-aside":
        message = "%s is set aside, with its work in %s. Tell the owner. `ship next %s` takes it up again." % (unit, checkout, unit)
    return result(message, run.command("status"), unit=unit, exit=way)


# ship submit


def submit(args, look):
    run = look(args)
    with locked(run.dir / "review.lock", "Another review command of this run is running."):
        run = look(args, run)
        digest = sha256(args.key)
        asked = [(e, r["role"]) for e in run.of("review_asked") for r in e["reviewers"] if r["key_sha256"] == digest]
        if not asked:
            raise Refused("No reviewer of run %s was given this key." % run.id)
        (event, role), = asked
        unit, contract = event["unit"], event["kind"] == "contract"
        one = next(r for r in rounds(run, unit, contract) if r.number == event["review"])
        name = "R%d-%s of %s" % (one.number, role, unit)
        if role in one.handed_in:
            raise Refused("%s was already handed in. A key is good for one result." % name)
        if one.reviewers[role]["key_sha256"] != digest:
            raise Refused("%s was asked again from another reviewer, so this key no longer counts." % name)
        if unit not in run.open:
            raise Refused("%s is no longer open, so its reviews are over." % unit)
        found = [f["id"] for f in blocking(run, unit, contract) if f["review"] < one.number] if role == "lead" else []
        try:
            given = json.loads(Path(args.file).read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise Refused("%s cannot be read as JSON: %s." % (args.file, error), code=BROKEN) from None
        wrong = what_is_wrong(given, found)
        if wrong:
            raise Refused("Not accepted yet: %s. Correct the file and submit it again with the same key." % "; ".join(wrong), code=BROKEN, wrong=wrong)
        stored = "results/%s-R%d-%s.json" % (unit, one.number, role)
        write_file(private_dir(run.dir / "results").parent / stored, json.dumps(given, ensure_ascii=False, indent=1) + "\n")
        count = sum(f["blocks"] is not None for f in given["findings"])
        run.record({"event": "review_submitted", "unit": unit, "review": one.number, "role": role, "result": stored, "blocking": count})
    message = "%s is on record: %d findings, %d of them blocking. Your review is done." % (name, len(given["findings"]), count)
    return result(message, None, unit=unit, review=one.number, role=role, blocking=count)


def what_is_wrong(given, found):
    """Why a result is not in the form of CONTRACT.md, section 4. `found` are the blocking findings it has to answer."""
    if not isinstance(given, dict) or not all(isinstance(given.get(key, []), list) for key in ("read", "findings", "earlier")) or "findings" not in given:
        return ["the result has to be an object with the lists `read`, `findings` and `earlier`"]
    wrong = [] if given.get("read") else ["`read` has to list the paths you read"]
    texts = {"title": r"\S", "where": r"^.+:[1-9]\d*(-\d+)?$", "failure": r"\S", "fix": r"\S"}
    for n, finding in enumerate(given["findings"], 1):
        finding = finding if isinstance(finding, dict) else {}
        bad = [key for key, form in texts.items() if not re.search(form, str(finding.get(key) or ""))]
        bad += ["blocks"] * (finding.get("blocks", "") not in BLOCKS) + ["from_fix"] * (type(finding.get("from_fix")) is not bool)
        if bad:
            wrong.append("finding %d is missing or misusing `%s`" % (n, "`, `".join(bad)))
    earlier = given.get("earlier", [])
    answered = [str(e.get("id")) for e in earlier if isinstance(e, dict) and type(e.get("closed")) is bool and str(e.get("why") or "").strip()]
    if sorted(answered) != sorted(found) or len(answered) < len(earlier):
        wrong.append("`earlier` has to answer each open finding of your brief once, with `closed` and `why`: %s" % (", ".join(found) or "there are none"))
    return wrong
