#!/usr/bin/env python3
"""ship-models - fail-closed role-to-model routing for ship-loop / ship-unit.

Owns compiled-in defaults, write-time validation, and
~/.claude/ship-models.json, with the owner's account order in
ship-models-accounts.json beside it. Tests set SHIP_MODELS_PATH;
consumers must not.

Output contract
  success            status WORD on line 1, compact JSON on line 2, exit 0
  operational fail   WORD, JSON detail, message on stderr, exit 1
  trust fail         UNREADABLE, message on stderr, exit 4

Every failure message names /ship-models as the recovery.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

HARNESSES = ("claude", "openai", "pi", "t3")
ROLES = (
    "orchestrator",
    "builder",
    "reviewer",
    "alternate-reviewer",
    "scout",
    "exceptional",
)
# Judgment roles refuse small-class models. builder and scout do spec-bound or
# mechanical work (bulk search, file mapping, log scanning), where a small model
# is the point: the cheap lane keeps that churn off the expensive ones.
FLOOR_ROLES = tuple(role for role in ROLES if role not in ("builder", "scout"))
FLOOR_RE = re.compile(r"(^|[^a-z0-9])(mini|nano|haiku|flash)([^a-z0-9]|$)", re.I)
DATED_RE = re.compile(r"\d{8}")
RECOVERY = "/ship-models"
# Roles that must run on a provider other than the author's when T3 offers one.
PROVIDER_ROLES = ("alternate-reviewer", "exceptional")

# Aliases only. No version pins: pi resolve expands each alias to the latest
# matching slug in the caller-supplied roster. claude and openai spawn the alias.
DEFAULTS = {
    "claude": {
        "orchestrator": ["opus"],
        "builder": ["sonnet"],
        "reviewer": ["opus"],
        "alternate-reviewer": ["fable"],
        "scout": ["sonnet"],
        "exceptional": ["fable"],
    },
    "openai": {
        "orchestrator": ["sol"],
        "builder": ["terra"],
        "reviewer": ["sol"],
        "alternate-reviewer": ["astra"],
        "scout": ["luna"],
        "exceptional": ["astra"],
    },
    "pi": {
        "orchestrator": ["opus"],
        "builder": ["grok"],
        "reviewer": ["opus"],
        "alternate-reviewer": ["sol"],
        "scout": ["luna"],
        "exceptional": ["astra", "fable"],
    },
    # T3: <driver>:<alias>[@<effort>]. The model id comes from the live
    # orchestrator_capabilities catalog at resolve time, never from here.
    "t3": {
        "orchestrator": ["claudeAgent:opus"],
        "builder": ["claudeAgent:sonnet"],
        "reviewer": ["claudeAgent:opus"],
        "alternate-reviewer": ["codex:astra@high"],
        "scout": ["claudeAgent:haiku", "claudeAgent:sonnet"],
        "exceptional": ["codex:astra@high", "claudeAgent:fable"],
    },
}

CATALOG = {
    "claude": frozenset({"opus", "sonnet", "fable", "haiku"}),
    "openai": frozenset({"sol", "terra", "luna", "astra"}),
    "pi": frozenset({"opus", "sonnet", "fable", "haiku", "grok", "glm", "sol", "terra", "luna", "astra"}),
}
T3_DRIVERS = {
    "claudeAgent": frozenset({"opus", "sonnet", "fable", "haiku"}),
    "codex": frozenset({"sol", "terra", "luna", "astra"}),
    "antigravity": frozenset({"neon"}),
}
T3_EFFORTS = ("low", "medium", "high", "xhigh", "max")
T3_SMALL_ALIASES = frozenset({"haiku", "luna"})
# The model option that carries reasoning effort, by option id.
T3_EFFORT_OPTION_IDS = ("reasoningEffort", "thought_level", "effort")

# Pi roster matchers. They run on the leaf of the slug (the id with every
# provider prefix stripped), because a roster carries "wonderful-ai/grok-4.7"
# as often as a bare "grok-4.7". Version digits stay out of the config; latest
# is chosen from the live slug list the caller passes in.
MATCHERS = {
    "opus": lambda leaf: "claude-opus" in leaf,
    "sonnet": lambda leaf: "claude-sonnet" in leaf,
    "fable": lambda leaf: "claude-fable" in leaf,
    "haiku": lambda leaf: "claude-haiku" in leaf,
    "grok": lambda leaf: leaf.startswith("grok-"),
    # GLM ids are upper-case (GLM-5.3); the -Flash variants are a smaller
    # class and must never win "latest" for this alias.
    "glm": lambda leaf: leaf.lower().startswith("glm-") and not leaf.lower().endswith("-flash"),
    "sol": lambda leaf: leaf.endswith("-sol"),
    "luna": lambda leaf: leaf.endswith("-luna"),
    "terra": lambda leaf: leaf.endswith("-terra"),
    "astra": lambda leaf: leaf.endswith("-astra"),
}

# T3 catalog matchers, on the leaf of the model id. Claude aliases reuse the pi matchers.
T3_MATCHERS = {
    **{a: MATCHERS[a] for a in ("opus", "sonnet", "fable", "haiku")},
    **{a: (lambda leaf, a=a: leaf.startswith("gpt-") and a in leaf) for a in ("sol", "terra", "luna", "astra")},
    # gemini-pro-orchestrator-neon is a different, larger class and must never win "neon".
    "neon": lambda leaf: leaf.startswith("gemini-") and "neon" in leaf and "orchestrator" not in leaf,
}

FAMILIES = ("claude", "openai", "xai", "zai", "deepseek", "moonshot", "google", "unknown")
ALIAS_FAMILY = {
    "opus": "claude", "sonnet": "claude", "fable": "claude", "haiku": "claude",
    "sol": "openai", "terra": "openai", "luna": "openai", "astra": "openai",
    "grok": "xai", "glm": "zai", "neon": "google",
}


def leaf_of(slug: str) -> str:
    return slug.rsplit("/", 1)[-1]


def family_of(model: str) -> str:
    """Vendor family of a slug, a bare id, or a compiled alias (KTD32)."""
    if model in ALIAS_FAMILY:
        return ALIAS_FAMILY[model]
    lowered = model.lower()
    leaf = leaf_of(lowered)
    if leaf.startswith("claude-"):
        return "claude"
    if leaf.startswith("gpt-") or re.match(r"o\d", leaf):
        return "openai"
    if leaf.startswith("gemini-"):
        return "google"
    if leaf.startswith("grok-"):
        return "xai"
    if leaf.startswith("glm-") or "/zai-org/" in "/" + lowered:
        return "zai"
    if leaf.startswith("deepseek"):
        return "deepseek"
    if leaf.startswith("kimi") or "/moonshotai/" in "/" + lowered:
        return "moonshot"
    return "unknown"


class Operational(Exception):
    """A refusal the caller can act on. Exit 1."""

    def __init__(self, word: str, message: str, detail=None):
        super().__init__(message)
        self.word = word
        self.detail = detail if detail is not None else {"recovery": RECOVERY}


class TrustFailure(Exception):
    """State cannot be trusted. Exit 4."""


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def config_path() -> Path:
    env = os.environ.get("SHIP_MODELS_PATH")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".claude" / "ship-models.json"


def accounts_path() -> Path:
    # A file of its own: an installed older version refuses a mapping that has a key it does not know.
    return config_path().with_name(config_path().stem + "-accounts.json")


def refuse(word: str, message: str, **detail) -> None:
    payload = {"recovery": RECOVERY}
    payload.update(detail)
    raise Operational(word, "%s Recover with %s." % (message, RECOVERY), payload)


def load_overrides(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise TrustFailure("cannot parse %s: %s" % (path, exc))
    if not isinstance(data, dict) or data.get("version") != 1:
        raise TrustFailure("missing or unsupported version in %s" % path)
    extra = set(data) - {"version", "harnesses"}
    if extra:
        raise TrustFailure("unknown keys %s in %s" % (sorted(extra), path))
    raw = data.get("harnesses")
    if not isinstance(raw, dict):
        raise TrustFailure("harnesses is not an object in %s" % path)
    out = {}
    for harness, roles in raw.items():
        if harness not in HARNESSES:
            raise TrustFailure("unknown harness %r in %s" % (harness, path))
        if not isinstance(roles, dict):
            raise TrustFailure("harness %s is not an object in %s" % (harness, path))
        cell = {}
        for role, model in roles.items():
            if role not in ROLES:
                raise TrustFailure(
                    "unknown role %r in harness %s in %s" % (role, harness, path)
                )
            if isinstance(model, str) or not isinstance(model, list) or not model:
                raise TrustFailure(
                    "cell %s.%s must be a non-empty list in %s" % (harness, role, path)
                )
            if any(not isinstance(item, str) or not item for item in model):
                raise TrustFailure(
                    "cell %s.%s has a non-string entry in %s" % (harness, role, path)
                )
            if len(model) != len(set(model)):
                raise TrustFailure(
                    "cell %s.%s repeats a model in %s" % (harness, role, path)
                )
            cell[role] = list(model)
        if cell:
            out[harness] = cell
    return out


def load_accounts() -> list:
    """The owner's account order, best first. Without one, the order of the catalog decides."""
    path = accounts_path()
    if not path.exists():
        return []
    try:
        order = json.loads(path.read_text(encoding="utf-8"))["accounts"]
        if not isinstance(order, list) or not all(isinstance(item, str) and item for item in order):
            raise ValueError("`accounts` is not a list of names")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        refuse("ACCOUNTS", "cannot read the account order %s: %r. Give it again with `accounts <id> <id>`." % (path, exc), path=str(path))
    return order


def load_for_mutate(path: Path, *, scoped: bool) -> dict:
    try:
        return load_overrides(path)
    except TrustFailure:
        if scoped:
            refuse(
                "REFUSED",
                "file is unreadable; a role or harness reset will not run. "
                "Use whole-mapping reset (`ship-models.py reset` with no flags).",
            )
        refuse(
            "REFUSED",
            "file is unreadable; use whole-mapping reset (`ship-models.py reset`).",
        )
        return {}


def unlink_config(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        return
    except OSError as exc:
        refuse("REFUSED", "could not unlink %s: %s" % (path, exc), path=str(path))


def write_overrides(path: Path, overrides: dict) -> None:
    payload = {"version": 1, "harnesses": {}}
    for harness in HARNESSES:
        roles = overrides.get(harness) or {}
        if roles:
            payload["harnesses"][harness] = dict(roles)
    write_json(path, payload)


def write_json(path: Path, payload: dict) -> None:
    raw = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / (path.name + ".tmp")
    try:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, raw.encode("utf-8"))
        finally:
            os.close(fd)
        os.replace(str(tmp), str(path))
    except OSError as exc:
        try:
            os.unlink(str(tmp))
        except OSError:
            pass
        refuse("REFUSED", "could not write %s: %s" % (path, exc), path=str(path))


def require_harness(value: str | None) -> str:
    if value not in HARNESSES:
        refuse("UNKNOWN_HARNESS", "unknown harness %r." % value, harness=value)
    return value


def require_role(value: str | None) -> str:
    if value not in ROLES:
        refuse("UNKNOWN_ROLE", "unknown role %r." % value, role=value)
    return value


def version_key(slug: str) -> tuple:
    return tuple(int(part) for part in re.findall(r"\d+", leaf_of(slug)))


def newer(left: str, right: str) -> bool:
    """True when left is a newer version than right. Equal prefix: longer wins."""
    a, b = version_key(left), version_key(right)
    n = min(len(a), len(b))
    if a[:n] != b[:n]:
        return a[:n] > b[:n]
    return len(a) > len(b)


def roster_from_json(doc, path: str) -> list:
    models = doc.get("models") if isinstance(doc, dict) else None
    if not isinstance(models, list):
        refuse("ROSTER", "roster %s is JSON without a models list." % path, path=path)
    slugs = []
    for entry in models:
        if not isinstance(entry, dict) or not isinstance(entry.get("slug"), str):
            refuse("ROSTER", "roster %s has a model entry without a slug." % path, path=path)
        slug = entry["slug"].strip()
        if entry.get("disabledReason") or not slug or leaf_of(slug) == "auto":
            continue
        if slug not in slugs:
            slugs.append(slug)
    return slugs


def read_roster(path: str) -> list:
    """Slugs from a sessions.models JSON document, or one id per line."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        refuse("ROSTER", "cannot read roster %s: %s" % (path, exc), path=path)
        return []
    try:
        doc = json.loads(text)
    except ValueError:
        doc = None
    if doc is not None:
        slugs = roster_from_json(doc, path)
    else:
        slugs = []
        for line in text.splitlines():
            slug = line.split("#", 1)[0].strip()
            if slug:
                slugs.append(slug)
    if not slugs:
        refuse("ROSTER", "roster %s is empty." % path, path=path)
    return slugs


def latest(hits: list) -> str:
    best = hits[0]
    for slug in hits[1:]:
        if newer(slug, best):
            best = slug
    return best


def expand_alias(alias: str, slugs: list) -> str:
    match = MATCHERS.get(alias)
    if match is None:
        refuse("ROSTER", "no pi matcher for alias %r." % alias, alias=alias)
    hits = [slug for slug in slugs if match(leaf_of(slug))]
    if not hits:
        refuse(
            "ROSTER",
            "alias %r matches nothing in the live roster." % alias,
            alias=alias,
        )
    return latest(hits)


def parse_t3(entry: str):
    """<driver>:<alias>[@<effort>] -> (driver, alias, effort or None), or None on bad syntax."""
    m = re.fullmatch(r"([A-Za-z]+):([a-z]+)(?:@([a-z]+))?", entry)
    return m.groups() if m else None


def validate_t3(harness: str, role: str, model: str) -> None:
    parts = parse_t3(model)
    if parts is None:
        refuse("SYNTAX", "a t3 entry is <driver>:<alias>[@<effort>], e.g. antigravity:neon@high.", harness=harness, role=role, model=model)
    driver, alias, effort = parts
    if driver not in T3_DRIVERS:
        refuse("CATALOG", "unknown t3 driver %r; one of %s." % (driver, sorted(T3_DRIVERS)), harness=harness, role=role, model=model)
    if alias not in T3_DRIVERS[driver]:
        refuse("CATALOG", "alias %r is not in the compiled catalog for t3 driver %s." % (alias, driver), harness=harness, role=role, model=model)
    if effort is not None and effort not in T3_EFFORTS:
        refuse("SYNTAX", "effort %r is not one of %s." % (effort, list(T3_EFFORTS)), harness=harness, role=role, model=model)
    if role in FLOOR_ROLES and alias in T3_SMALL_ALIASES:
        refuse("FLOOR", "this role rejects small-class aliases (haiku, luna).", harness=harness, role=role, model=model)


def validate_model(harness: str, role: str, model: str) -> None:
    if not model or re.search(r"\s", model) or DATED_RE.search(model):
        refuse("SYNTAX", "model id is empty, has whitespace, or looks dated.", harness=harness, role=role, model=model)
    if harness == "t3":
        return validate_t3(harness, role, model)
    if role in FLOOR_ROLES and FLOOR_RE.search(model):
        refuse(
            "FLOOR",
            "this role rejects mini/nano/haiku/flash class names.",
            harness=harness,
            role=role,
            model=model,
        )
    if model not in CATALOG[harness]:
        refuse(
            "CATALOG",
            "model is not in the compiled catalog for harness %s." % harness,
            harness=harness,
            role=role,
            model=model,
        )


def cell_models(overrides: dict, harness: str, role: str) -> tuple[list, str]:
    if harness in overrides and role in overrides[harness]:
        return list(overrides[harness][role]), "file"
    return list(DEFAULTS[harness][role]), "default"


def effective(overrides: dict, harness: str | None = None) -> dict:
    names = (harness,) if harness else HARNESSES
    out = {}
    for name in names:
        out[name] = {}
        for role in ROLES:
            models, source = cell_models(overrides, name, role)
            out[name][role] = {"models": models, "source": source}
    return out


def cmd_show(args):
    path = config_path()
    harness = require_harness(args.harness) if args.harness else None
    overrides = load_overrides(path)
    return "SHOWN", {
        "path": str(path),
        "exists": path.exists(),
        "accounts": load_accounts(),
        "harnesses": effective(overrides, harness),
    }


def cmd_accounts(args):
    path = accounts_path()
    if args.clear:
        if args.account:
            refuse("SYNTAX", "give account ids or --clear, not both.")
        unlink_config(path)
    elif args.account:
        if len(args.account) != len(set(args.account)) or not all(re.fullmatch(r"\S+", item) for item in args.account):
            refuse("SYNTAX", "an account id stands in the order twice, is empty or holds a space.", accounts=args.account)
        write_json(path, {"accounts": args.account})
    return "ACCOUNTS", {"accounts": load_accounts(), "path": str(path)}


def _option_values(opt: dict) -> list:
    return [v.get("id", v.get("value")) if isinstance(v, dict) else v for v in opt.get("values") or []]


def t3_options(model: dict, effort: str | None, alias: str) -> dict:
    """Map an effort to the model's option, refusing when the model lists options but none accepts it."""
    opts = model.get("options")
    if effort is None:
        return {}
    if not opts:
        # A requested effort that cannot be applied must not vanish silently.
        refuse("NO_MATCH", "model %s lists no options, so effort %r cannot be applied; re-run orchestrator_capabilities with search=%s." % (model.get("id"), effort, alias), alias=alias, effort=effort, model=model.get("id"))
    for opt in opts if isinstance(opts, list) else []:
        if isinstance(opt, dict) and opt.get("id") in T3_EFFORT_OPTION_IDS and effort in _option_values(opt):
            return {opt["id"]: effort}
    refuse(
        "NO_MATCH",
        "model %s lists options but none accepts effort %r." % (model.get("id"), effort),
        alias=alias,
        effort=effort,
        model=model.get("id"),
    )


def t3_target(entry: str, roster_path: str | None, without: list) -> tuple[dict, str, list]:
    """The target, its model, and the accounts in the owner's order that the catalog does not have."""
    driver, alias, effort = parse_t3(entry)
    if not roster_path:
        refuse(
            "ROSTER",
            "t3 resolve needs --roster: save the orchestrator_capabilities output to a file and pass it.",
            harness="t3",
        )
    try:
        doc = json.loads(Path(roster_path).read_text(encoding="utf-8"))
        providers = doc.get("structuredContent", doc)["providers"]
        lead = doc.get("structuredContent", doc).get("inheritedProviderInstanceId")
    except (OSError, UnicodeError, ValueError, KeyError, AttributeError, TypeError) as exc:
        refuse("ROSTER", "cannot read the capabilities catalog %s: %s" % (roster_path, exc), path=roster_path)
    order = load_accounts()
    rank = {account: place for place, account in enumerate(order)}
    unknown = [account for account in order if account not in {prov.get("providerInstanceId") for prov in providers}]
    match = T3_MATCHERS[alias]
    empty = None  # an eligible instance whose catalog lists no models at all
    candidates = []
    for prov in providers:
        if prov.get("driverKind") != driver or not prov.get("canRunChildTask"):
            continue
        if prov.get("providerInstanceId") in without:
            continue
        if prov.get("providerInstanceId") != lead and not prov.get("canRunCrossProviderChildTask"):
            continue
        entries = [m for m in prov.get("models") or [] if isinstance(m, dict) and isinstance(m.get("id"), str)]
        if not entries:
            empty = empty or prov.get("providerInstanceId")
            continue
        candidates.extend((prov, m) for m in entries
                          if not m.get("disabledReason") and match(leaf_of(m["id"])))
    if candidates:
        # The newest version wins. For equal ones the owner's account order decides, then the catalog's.
        prov, model = max(candidates, key=lambda pair: (
            version_key(pair[1]["id"]), -rank.get(pair[0]["providerInstanceId"], len(rank))))
        return {
            "providerInstanceId": prov["providerInstanceId"],
            "model": model["id"],
            "options": t3_options(model, effort, alias),
        }, model["id"], unknown
    refuse(
        "NO_MATCH",
        "no eligible %s instance lists a model for alias %r%s. Re-run orchestrator_capabilities with search=%r, save it, and pass that file."
        % (driver, alias, " (instance %s lists no models)" % empty if empty else "", alias),
        driver=driver,
        alias=alias,
        search=alias,
    )


def cmd_resolve(args):
    harness = require_harness(args.harness)
    role = require_role(args.role)
    raw_step = args.step
    if not isinstance(raw_step, str) or not raw_step.isdigit() or int(raw_step) < 1:
        refuse("REFUSED", "step must be an integer >= 1.", step=raw_step)
    step = int(raw_step)
    overrides = load_overrides(config_path())
    models, source = cell_models(overrides, harness, role)
    if step > len(models):
        refuse(
            "REFUSED",
            "role %s has %d model(s); step %d does not exist. Do not substitute another role."
            % (role, len(models), step),
            role=role,
            step=step,
            models=models,
        )
    alias = models[step - 1]
    model = alias
    target, unknown = None, []
    if harness == "t3":
        target, model, unknown = t3_target(alias, args.roster_file, args.without)
    elif harness == "pi":
        if not args.roster_file:
            refuse(
                "ROSTER",
                "pi resolve needs --roster-file: the sessions.models output, or one live slug per line.",
                harness=harness,
                role=role,
            )
        model = expand_alias(alias, read_roster(args.roster_file))
    body = {
        "harness": harness,
        "role": role,
        "step": step,
        "alias": alias,
        "model": model,
        "family": family_of(model),
        "models": models,
        "source": source,
    }
    if target is not None:
        body["target"] = target
    if unknown:
        body["accounts_not_in_catalog"] = unknown
    if (args.t3 or harness == "t3") and role in PROVIDER_ROLES:
        # In T3 the provider is part of the answer: the target comes from the live
        # catalog, on a provider other than the author's. The model above is the
        # fallback for a run with one provider (plain Claude Code).
        body["provider_rule"] = "other-than-author"
        if (Path(__file__).resolve().parents[2] / "ship-loop/scripts/t3-review-target.py").exists():
            body["resolve_with"] = "ship-loop/scripts/t3-review-target.py --author-provider <p> --author-model <m> < capabilities.json"
    return "RESOLVED", body


def cmd_family(args):
    if not args.model or re.search(r"\s", args.model):
        refuse("SYNTAX", "family needs one --model slug without whitespace.", model=args.model)
    return "FAMILY", {"model": args.model, "family": family_of(args.model)}


def cmd_set(args):
    path = config_path()
    harness = require_harness(args.harness)
    role = require_role(args.role)
    models = list(args.model or [])
    if not models:
        refuse("SYNTAX", "set needs at least one --model.", harness=harness, role=role)
    if len(models) != len(set(models)):
        refuse("REFUSED", "a role list must not repeat a model.", harness=harness, role=role, models=models)
    for model in models:
        validate_model(harness, role, model)
    overrides = load_for_mutate(path, scoped=False)
    overrides.setdefault(harness, {})[role] = models
    write_overrides(path, overrides)
    return "SET", {
        "harness": harness,
        "role": role,
        "models": models,
        "source": "file",
    }


def cmd_reset(args):
    path = config_path()
    scoped = args.harness is not None or args.role is not None
    if args.role is not None and args.harness is None:
        refuse(
            "REFUSED",
            "--role requires --harness; omit both for whole-mapping reset.",
        )
    if not scoped:
        unlink_config(path)
        return "RESET", {"scope": "all", "unlinked": True}

    harness = require_harness(args.harness)
    role = require_role(args.role) if args.role is not None else None
    overrides = load_for_mutate(path, scoped=True)
    if role is None:
        overrides.pop(harness, None)
        scope = "harness"
    else:
        if harness in overrides:
            overrides[harness].pop(role, None)
            if not overrides[harness]:
                overrides.pop(harness)
        scope = "role"
    if not overrides:
        unlink_config(path)
        return "RESET", {"scope": scope, "unlinked": True}
    write_overrides(path, overrides)
    return "RESET", {"scope": scope, "unlinked": False}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ship-models.py", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("show", help="print the effective mapping")
    p.add_argument("--harness")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("set", help="persist one cell after validation")
    p.add_argument("--harness", required=True)
    p.add_argument("--role", required=True)
    p.add_argument("--model", action="append", required=True)
    p.set_defaults(func=cmd_set)

    p = sub.add_parser("reset", help="drop overrides; unlink when none remain")
    p.add_argument("--harness")
    p.add_argument("--role")
    p.set_defaults(func=cmd_reset)

    p = sub.add_parser("resolve", help="return one step of a role for spawn")
    p.add_argument("--harness", required=True)
    p.add_argument("--role", required=True)
    p.add_argument("--step", default="1")
    p.add_argument("--roster-file", "--roster", dest="roster_file", help="pi: live slug roster; t3: saved orchestrator_capabilities JSON")
    p.add_argument("--t3", action="store_true", help="T3 run: for alternate-reviewer and exceptional, add provider_rule other-than-author and the resolver to use")
    p.add_argument("--without", action="append", default=[], metavar="ACCOUNT", help="t3: leave this account out, for example one that has reached its limit")
    p.set_defaults(func=cmd_resolve)

    p = sub.add_parser("accounts", help="show or set which account is used first when several offer the same version")
    p.add_argument("account", nargs="*", help="provider instance ids, first choice first")
    p.add_argument("--clear", action="store_true", help="forget the order")
    p.set_defaults(func=cmd_accounts)

    p = sub.add_parser("family", help="vendor family of one model slug")
    p.add_argument("--model", required=True)
    p.set_defaults(func=cmd_family)

    return parser


def main(argv) -> int:
    args = build_parser().parse_args(argv)
    try:
        word, body = args.func(args)
    except Operational as exc:
        print(exc.word)
        print(canonical(exc.detail))
        sys.stderr.write("ship-models: %s\n" % exc)
        return 1
    except TrustFailure as exc:
        print("UNREADABLE")
        sys.stderr.write("ship-models: %s; recover with %s reset\n" % (exc, RECOVERY))
        return 4
    print(word)
    print(canonical(body))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
