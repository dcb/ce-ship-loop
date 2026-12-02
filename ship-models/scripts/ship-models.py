#!/usr/bin/env python3
"""ship-models - fail-closed role-to-model routing for ship-loop / ship-unit.

Owns compiled-in defaults, write-time validation, and
~/.claude/ship-models.json. Tests set SHIP_MODELS_PATH; consumers
must not. The only harness is claude (Claude Code); --harness claude is accepted
and is the default.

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

HARNESSES = ("claude",)
DEFAULT_HARNESS = "claude"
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

# Aliases only. No version pins: Claude Code resolves an alias to that
# family's newest model.
DEFAULTS = {
    "claude": {
        "orchestrator": ["opus"],
        "builder": ["sonnet"],
        "reviewer": ["opus"],
        "alternate-reviewer": ["fable"],
        "scout": ["sonnet"],
        "exceptional": ["fable"],
    },
}

CATALOG = {
    "claude": frozenset({"opus", "sonnet", "fable", "haiku"}),
}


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


def validate_model(harness: str, role: str, model: str) -> None:
    if not model or re.search(r"\s", model) or DATED_RE.search(model):
        refuse("SYNTAX", "model id is empty, has whitespace, or looks dated.", harness=harness, role=role, model=model)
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
        "harnesses": effective(overrides, harness),
    }


def cmd_resolve(args):
    harness = require_harness(args.harness or DEFAULT_HARNESS)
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
    return "RESOLVED", {
        "harness": harness,
        "role": role,
        "step": step,
        "alias": alias,
        "model": model,
        "models": models,
        "source": source,
    }


def cmd_set(args):
    path = config_path()
    harness = require_harness(args.harness or DEFAULT_HARNESS)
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
    p.add_argument("--harness", default=DEFAULT_HARNESS)
    p.add_argument("--role", required=True)
    p.add_argument("--model", action="append", required=True)
    p.set_defaults(func=cmd_set)

    p = sub.add_parser("reset", help="drop overrides; unlink when none remain")
    p.add_argument("--harness")
    p.add_argument("--role")
    p.set_defaults(func=cmd_reset)

    p = sub.add_parser("resolve", help="return one step of a role for spawn")
    p.add_argument("--harness", default=DEFAULT_HARNESS)
    p.add_argument("--role", required=True)
    p.add_argument("--step", default="1")
    p.set_defaults(func=cmd_resolve)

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
