"""Git, the project's commands, and the checkouts units and area checks work in."""

import contextlib
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path

REFUSED, BROKEN, CHECK_FAILED = 1, 2, 3  # exit codes, CONTRACT.md section 1

UNIT_TRAILER = re.compile(r"^Plan-Unit:[ \t]*(U\d+)[ \t]*$", re.M)
CONTRACT_TRAILER = re.compile(r"^Plan-Contract:[ \t]*(U\d+)[ \t]*$", re.M)
NO_HOOKS = ("-c", "core.hooksPath=/dev/null")
# Set by git while it runs a hook. They would point every call here at the hook's repository.
GIT_VARIABLES = {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY"}


class Refused(Exception):
    """`ship` stops here: what is missing, and the exact command that moves on."""

    def __init__(self, message, next=None, code=REFUSED, **fields):
        super().__init__(message)
        self.message, self.next, self.code, self.fields = message, next, code, fields


def result(message, next=None, details=(), code=0, **fields):
    """What a command answers. `details` are extra lines for people; with --json the fields say the same."""
    return {"message": message, "next": next, "details": list(details), "code": code, "fields": fields}


def _environment():
    return {k: v for k, v in os.environ.items() if k not in GIT_VARIABLES}


def git(repo, *args, check=True, fine=(0,), index=None, text=None, lock=None):
    """The output of a git command. With check=False a failure returns None. `text` is its input, `index` another index file.

    It ends its work also when ship is stopped or killed, because halfway it leaves its own lock and missing files. With `lock` it
    holds ship's lock until then, so that the next try waits for it."""
    environment = _environment() | ({"GIT_INDEX_FILE": index} if index else {})
    locks = lock if isinstance(lock, tuple) else (lock,) if lock else ()
    streams = {"stdin": locks[0] if locks else (None if text is None else subprocess.PIPE), "stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
               "pass_fds": tuple(handle.fileno() for handle in locks)}
    command = ["git", "-C", str(repo), *map(str, args)]
    process = subprocess.Popen(command, **streams, text=True, errors="replace", env=environment, start_new_session=True)
    try:
        output, said = process.communicate(text)
    except BaseException:
        process.communicate()
        raise
    if process.returncode in fine:
        return output.rstrip("\n")
    if not check:
        return None
    raise Refused("git %s failed in %s: %s" % (args[0], repo, said.strip()), code=BROKEN)


def top_of(path):
    top = git(path, "rev-parse", "--show-toplevel", check=False)
    if not top:
        raise Refused("%s is not in a git checkout. Run ship inside the project." % path, code=BROKEN)
    return Path(top)


def repository_of(path):
    """What all checkouts of one repository share, or None."""
    return git(path, "rev-parse", "--path-format=absolute", "--git-common-dir", check=False)


def commits(repo, base, tip):
    """Commits after base, oldest first, with the units each finishes and the unit contracts it commits.

    Only the branch's own line: a merged branch brings the units of another plan, whose numbers can be the same as ours."""
    found = []
    for entry in git(repo, "log", "--reverse", "--first-parent", "--format=%H%x1f%P%x1f%T%x1f%B%x1e", base + ".." + tip).split("\x1e"):
        if entry.strip():
            sha, parents, tree, message = entry.strip("\n").split("\x1f", 3)
            # Not git's own trailer reader: it only looks at the last paragraph, and real commits have the line above it.
            named = {"units": UNIT_TRAILER.findall(message), "contracts": CONTRACT_TRAILER.findall(message), "lead": "\nPlan-Lead: yes" in message}
            if named["lead"]:
                for field in ("edit", "repair"):
                    if match := re.search("^Plan-" + field.title() + r": (.+)$", message, re.M):
                        named[field] = json.loads(match[1]) if field == "repair" else match[1]
            found.append({"sha": sha, "parent": parents.split(" ")[0], "tree": tree, **named})
    return found


def run_command(command, cwd, log, variables, lock=None, limit=None):
    """Run a project command with its output in the log file. Returns its exit code and the seconds it took.

    One still running after `limit` seconds is stopped, and its exit code is None. The outer shell has the lock as its input and so
    holds it until the command ends, also when ship is killed. The command itself does not get it: a server it leaves running would
    hold it for ever."""
    environment = {k: v for k, v in _environment().items() if not k.startswith("SHIP_")}
    environment.update({k: str(v) for k, v in variables.items()}, SHIP_MARK=secrets.token_hex(8))
    guard = ["timeout", "--kill-after=10", str(limit + 30)] if limit else []  # for the case that ship is killed before the limit
    started = time.monotonic()
    with open(log, "ab") as out:
        process = subprocess.Popen(
            [*guard, "sh", "-c", 'sh -c "$1" </dev/null; exit $?', "sh", command],
            **{"cwd": cwd, "env": environment, "stdin": lock or subprocess.DEVNULL, "stdout": out, "stderr": out},
            start_new_session=True,
        )
        try:
            code = process.wait(limit)
        except subprocess.TimeoutExpired:
            _stop(process, environment["SHIP_MARK"])
            code = None
        except BaseException:
            _stop(process, environment["SHIP_MARK"])
            raise
    return code, round(time.monotonic() - started, 1)


def _started_by(mark):
    """Running processes that inherited the mark, also those that left the command's process group."""
    for environment in Path("/proc").glob("[0-9]*/environ"):
        with contextlib.suppress(OSError):
            if mark.encode() in environment.read_bytes():
                yield int(environment.parent.name)


PATIENCE = 10  # seconds a stopped command gets to end by itself


def _stop(process, mark):
    """End the command and everything it started."""
    for sign in (signal.SIGTERM, signal.SIGKILL):
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, sign)
        for pid in _started_by(mark):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, sign)
        end = time.monotonic() + PATIENCE
        while time.monotonic() < end and (process.poll() is None or any(_started_by(mark))):
            time.sleep(0.1)


def checkouts(repo):
    """Every checkout git knows of the repository, with what is checked out there."""
    listed = git(repo, "worktree", "list", "--porcelain", "-z").strip("\0").split("\0\0")
    return {Path(entry.split("\0")[0].removeprefix("worktree ")): entry.split("\0")[1:] for entry in listed}


def checkout_on(repo, branch):
    """The checkout in which a branch is checked out, or None."""
    return next((path for path, what in checkouts(repo).items() if "branch refs/heads/" + branch in what and path.is_dir()), None)


def add_checkout(repo, path, commit, lock):
    path.parent.mkdir(parents=True, exist_ok=True)
    git(repo, *NO_HOOKS, "worktree", "add", "--quiet", "--detach", path, commit, lock=lock)


def discard_checkout(repo, path):
    """Delete a checkout with everything in it. Only for one named in the run's record that no builder was ever given."""
    if Path(path).resolve() in checkouts(repo):
        if os.path.lexists(path):
            shutil.rmtree(path)
        git(repo, "worktree", "remove", "--force", "--force", path)


def remove_checkout(repo, path, branch):
    """Remove a checkout that holds no work of its own. Ignored files do not count. Returns why it was kept, or None."""
    if not Path(path).exists():
        return None
    if Path(path).resolve() not in checkouts(repo):
        return "it is not a checkout of this project"
    if git(path, "status", "--porcelain", "--untracked-files=normal", check=False) != "":
        return "it has uncommitted work"
    if git(repo, "merge-base", "--is-ancestor", git(path, "rev-parse", "HEAD"), "refs/heads/" + branch, check=False) is None:
        return "it has commits that are not on %s" % branch
    return "git could not remove it" if git(repo, "worktree", "remove", path, check=False) is None else None


def tree_with(checkout, tree, *paths):
    """The tree with these files of the checkout as they are now, or with all that git does not ignore."""
    with tempfile.TemporaryDirectory(prefix="ship-") as folder:
        index = folder + "/index"
        git(checkout, "read-tree", tree, index=index)
        git(checkout, "add", "-A", "--", *([":(top,literal)" + path for path in paths] or [":/"]), index=index)
        return git(checkout, "write-tree", index=index)


def snapshot(checkout):
    """The tree of everything in a checkout but ignored files. The checkout's own index stays as it is."""
    unresolved = git(checkout, "diff", "--name-only", "--diff-filter=U").split("\n")
    if unresolved != [""]:
        raise Refused("%s has unresolved conflicts: %s. Resolve them and mark them with `git add`." % (checkout, ", ".join(unresolved)))
    return tree_with(checkout, git(checkout, "write-tree"))  # its index holds ignored files that were added on purpose


def as_commit(repo, tree, parent, message):
    """Make a commit without a hook and without moving a branch."""
    return git(repo, "commit-tree", tree, "-p", parent, "-F", "-", text=message)


def tree_of(repo, commit):
    return git(repo, "rev-parse", "--verify", commit + "^{tree}")


def change_in(checkout, tip):
    """The change in a unit's checkout, as a commit on top of the one it was made on."""
    base = git(checkout, "merge-base", "HEAD", tip)
    return as_commit(checkout, snapshot(checkout), base, "work in progress\n")


def replay(repo, change, onto):
    """The tree of a change moved to another commit, and the files in conflict. Those hold both sides in that tree."""
    command = ("-c", "core.quotePath=false", "merge-tree", "--write-tree", "--name-only", "--no-messages", onto, change)
    tree, *conflicts = git(repo, *command, fine=(0, 1)).split("\n")
    return tree, conflicts


def same_change(repo, was, now, *paths):
    """Whether `now` is the change `was`, perhaps moved to another commit. With paths, files outside them may differ."""
    tree, conflicts = replay(repo, was, now + "^")
    return {*conflicts} <= {*names(repo, tree, now)} and not names(repo, tree, now, *paths)


def stand_on(checkout, commit):
    """Make a commit the checkout's HEAD. No file changes, so what differs from the commit shows as an edit."""
    git(checkout, "update-ref", "--no-deref", "HEAD", commit)
    git(checkout, "reset", "--quiet", "--refresh")


def names(repo, old, new, *paths):
    """The files that differ. A renamed file counts under both names."""
    return [name for name in git(repo, "--attr-source=" + new, "diff", "--name-only", "--no-renames", "-z", old, new, "--", *paths).split("\0") if name]


GENERATED = ("attr:linguist-generated", "attr:linguist-generated=true")
WRITTEN = (":/", *(":(top,exclude,%s)" % mark for mark in GENERATED))
