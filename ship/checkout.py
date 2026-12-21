"""Git, the project's commands, and the checkouts units and area checks work in."""

import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

REFUSED, BROKEN, CHECK_FAILED = 1, 2, 3  # exit codes, CONTRACT.md section 1

UNIT_TRAILER = re.compile(r"^Plan-Unit:[ \t]*(U\d+)[ \t]*$", re.M)
CONTRACT_TRAILER = re.compile(r"^Plan-Contract:[ \t]*(U\d+)[ \t]*$", re.M)
# Set by git while it runs a hook. They would point every call here at the hook's repository.
GIT_VARIABLES = {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY"}


class Refused(Exception):
    """`ship` stops here: what is missing, and the exact command that moves on."""

    def __init__(self, message, next=None, code=REFUSED, **fields):
        super().__init__(message)
        self.message, self.next, self.code, self.fields = message, next, code, fields


def _environment():
    return {k: v for k, v in os.environ.items() if k not in GIT_VARIABLES}


def git(repo, *args, check=True):
    """The output of a git command. With check=False a failure returns None."""
    done = subprocess.run(
        ["git", "-C", str(repo), *map(str, args)], capture_output=True, text=True, errors="replace", env=_environment()
    )
    if done.returncode == 0:
        return done.stdout.rstrip("\n")
    if not check:
        return None
    raise Refused("git %s failed in %s: %s" % (args[0], repo, done.stderr.strip()), code=BROKEN)


def top_of(path):
    top = git(path, "rev-parse", "--show-toplevel", check=False)
    if not top:
        raise Refused("%s is not in a git checkout. Run ship inside the project." % path, code=BROKEN)
    return Path(top)


def repository_of(path):
    """What all checkouts of one repository share, or None."""
    return git(path, "rev-parse", "--path-format=absolute", "--git-common-dir", check=False)


def commits(repo, base, tip):
    """Commits after base, oldest first, with the units each finishes and the unit contracts it commits."""
    found = []
    for entry in git(repo, "log", "--reverse", "--topo-order", "--format=%H%x1f%P%x1f%T%x1f%B%x1e", base + ".." + tip).split("\x1e"):
        if entry.strip():
            sha, parents, tree, message = entry.strip("\n").split("\x1f", 3)
            # Not git's own trailer reader: it only looks at the last paragraph, and real commits have the line above it.
            found.append(
                {
                    "sha": sha,
                    "parent": parents.split(" ")[0],
                    "tree": tree,
                    "units": UNIT_TRAILER.findall(message),
                    "contracts": CONTRACT_TRAILER.findall(message),
                }
            )
    return found


def run_command(command, cwd, log, variables, lock=None):
    """Run a project command with its output in the log file. Returns its exit code and the seconds it took.

    The outer shell has the lock as its input and so holds it until the command ends, also when ship is killed. The command itself
    does not get it: a server it leaves running would hold it for ever."""
    environment = {k: v for k, v in _environment().items() if not k.startswith("SHIP_")}
    environment.update({k: str(v) for k, v in variables.items()})
    started = time.monotonic()
    with open(log, "ab") as out:
        process = subprocess.Popen(
            ["sh", "-c", 'sh -c "$1" </dev/null; exit $?', "sh", command],
            **{"cwd": cwd, "env": environment, "stdin": lock or subprocess.DEVNULL, "stdout": out, "stderr": out},
            start_new_session=True,
        )
        try:
            code = process.wait()
        except BaseException:
            _stop(process)
            raise
    return code, round(time.monotonic() - started, 1)


def _stop(process):
    """End the command and everything it started."""
    for sign, wait in ((signal.SIGTERM, 10), (signal.SIGKILL, None)):
        try:
            os.killpg(process.pid, sign)
            process.wait(wait)
        except subprocess.TimeoutExpired:
            continue
        except ProcessLookupError:
            return


def is_checkout(repo, path):
    listed = git(repo, "worktree", "list", "--porcelain", "-z").split("\0")
    return any(e.startswith("worktree ") and Path(e[9:]).resolve() == Path(path).resolve() for e in listed)


def add_checkout(repo, path, commit):
    path.parent.mkdir(parents=True, exist_ok=True)
    git(repo, "-c", "core.hooksPath=/dev/null", "worktree", "add", "--quiet", "--detach", path, commit)


def discard_checkout(repo, path):
    """Delete a checkout with everything in it. Only for one named in the run's record that no builder was ever given."""
    if is_checkout(repo, path):
        if os.path.lexists(path):
            shutil.rmtree(path)
        git(repo, "worktree", "remove", "--force", "--force", path)


def remove_checkout(repo, path, branch):
    """Remove a checkout that holds no work of its own. Ignored files do not count. Returns why it was kept, or None."""
    if not Path(path).exists():
        return None
    if not is_checkout(repo, path):
        return "it is not a checkout of this project"
    if git(path, "status", "--porcelain", "--untracked-files=normal", check=False) != "":
        return "it has uncommitted work"
    if git(repo, "merge-base", "--is-ancestor", git(path, "rev-parse", "HEAD"), "refs/heads/" + branch, check=False) is None:
        return "it has commits that are not on %s" % branch
    if git(repo, "worktree", "remove", path, check=False) is None:
        return "git could not remove it"
    return None
