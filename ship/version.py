"""Lists of installed files, with the state each one was installed in: made for install.sh, compared by `ship status`.

A run's version also reads the list of skill texts that a newer version wrote, so the format stays as it is."""

import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

FILES = "files.json"  # in a version's folder: its own files
SKILLS = "skills.json"  # beside the versions: the small texts in the skill folders of every harness


def state(path):
    """The digest of a file, with an x if it can be executed. None if it cannot be read."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest() + (" x" if path.stat().st_mode & 0o100 else "")
    except OSError:
        return None


def read(listing):
    """What a list says, or None unless it names its commit and the files."""
    try:
        found = json.loads(listing.read_text(encoding="utf-8"))
        whole = re.fullmatch("[0-9a-f]{40,64}", found["commit"]) and all(isinstance(s, str) for s in found["files"].values())
        return found if whole and found["files"] else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def changed(listing):
    """The files that are no longer what was installed, or the list itself when it cannot be used."""
    found = read(listing)
    return [str(listing.parent / f) for f, s in found["files"].items() if state(listing.parent / f) != s] if found else [str(listing)]


def added(folder):
    """The files in a version's folder that its list does not name, without Python's own caches."""
    found, there = read(folder / FILES), (p.relative_to(folder) for p in folder.rglob("*") if p.is_symlink() or not p.is_dir())
    known = [*found["files"], FILES] if found else []
    return sorted(p.as_posix() for p in there if known and p.as_posix() not in known and "__pycache__" not in p.parts)


def edited(folder):
    """Every changed or added file of the version installed in this folder, and every changed skill text that leads to it."""
    return changed(folder / FILES) + [str(folder / name) for name in added(folder)] + changed(folder.parent / SKILLS)


# For install.sh


def put(path, text):
    """Write a file in one step. The temporary name is a new one, so nothing that lies there already is followed."""
    if state(path) == hashlib.sha256(text).hexdigest():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".new-")
    with open(handle, "wb") as out:
        out.write(text)
    os.chmod(temporary, 0o644)
    os.replace(temporary, path)


def write(listing, commit, files):
    put(listing, (json.dumps({"commit": str(commit), "files": files}, indent=1) + "\n").encode())


def describe(stage, commit):
    write(stage / FILES, commit, {p.relative_to(stage).as_posix(): state(p) for p in sorted(stage.rglob("*")) if p.is_file()})


def repair(stage, target, kept):
    """Bring an installed version back to its tag, a file at a time and each in one step, because a build may be using it."""
    ours, theirs, version = read(stage / FILES), read(target / FILES), target.name
    if not theirs:
        why = "%s is missing or damaged, so nothing says which commit %s came from. If no open run uses it, install again after: mv %s %s"
        sys.exit("ship-loop: " + why % (target / FILES, version, target, str(target) + ".damaged"))
    if theirs["commit"] != ours["commit"]:
        why = "%s was installed from commit %s, but its tag is now at %s. A version never changes: give the new files a new tag"
        sys.exit("ship-loop: " + why % (version, theirs["commit"], ours["commit"]))
    more = added(target)
    different = [name for name in [*ours["files"], FILES] if state(target / name) != state(stage / name)] + more
    for folder in [target, *(p for p in target.rglob("*") if p.is_dir())] if different else []:
        folder.chmod(0o755)
    for name in different:
        (kept / name).parent.mkdir(parents=True, exist_ok=True)
        if name in more:
            os.replace(target / name, kept / name)
        else:
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            if (target / name).exists():
                os.link(target / name, kept / name)
            os.replace(stage / name, target / name)
        print(target / name)


def newest(root):
    """The newest version whose files are all there."""
    lists = {p.parent: read(p) for p in root.glob("v*/" + FILES) if re.fullmatch(r"v\d+(\.\d+)*", p.parent.name)}
    whole = [folder for folder, found in lists.items() if found and all((folder / name).is_file() for name in found["files"])]
    print(max(whole, key=lambda folder: [int(n) for n in folder.name[1:].split(".")]).name)


def connect(version, texts, *folders):
    """Give every skill folder the texts made for this version."""
    paths = {folder / text.stem / "SKILL.md": text.read_bytes() for folder in folders for text in sorted(texts.iterdir())}
    for path, text in paths.items():
        put(path, text)
    write(version.parent / SKILLS, read(version / FILES)["commit"], {str(path): state(path) for path in paths})


if __name__ == "__main__":
    {f.__name__: f for f in (describe, repair, newest, connect)}[sys.argv[1]](*map(Path, sys.argv[2:]))
