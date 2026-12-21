"""Lists of installed files with their digests: written by install.sh, compared by `ship status`.

A run's version also reads the list of skill texts that a newer version wrote, so the format stays as it is."""

import hashlib
import json
import sys
from pathlib import Path

FILES = "files.json"  # in a version's folder: its own files
SKILLS = "skills.json"  # beside the versions: the small texts in the skill folders of every harness


def digest(path):
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def write(listing, commit, paths):
    """Paths in the folder of the list are kept relative, because that folder is moved into place afterwards."""
    names = [p.relative_to(listing.parent) if p.is_relative_to(listing.parent) else p for p in map(Path, paths)]
    files = {str(name): digest(listing.parent / name) for name in names}
    listing.write_text(json.dumps({"commit": commit, "files": files}, indent=1) + "\n", encoding="utf-8")


def changed(listing):
    """The files that are no longer what was installed, or the list itself when it cannot be read."""
    try:
        files = json.loads(listing.read_text(encoding="utf-8"))["files"]
    except (OSError, ValueError, KeyError):
        return [str(listing)]
    return [str(listing.parent / name) for name, sha in files.items() if digest(listing.parent / name) != sha]


def edited(folder):
    """Every changed file of the version installed in this folder, and of the skill texts that lead to it."""
    return changed(folder / FILES) + changed(folder.parent / SKILLS)


if __name__ == "__main__":  # version.py LIST: print what changed. version.py LIST COMMIT FILE...: write the list
    if len(sys.argv) == 2:
        print("\n".join(changed(Path(sys.argv[1]))))
    else:
        write(Path(sys.argv[1]), sys.argv[2], sys.argv[3:])
