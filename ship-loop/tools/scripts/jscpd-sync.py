#!/usr/bin/env python3
"""Install the pinned jscpd binary beside the quality tools, or say why not.

    jscpd-sync.py              install at the pin (no-op if current)
    jscpd-sync.py --uninstall  remove only <tools>/jscpd

Same root as tools-sync.sh: ${SKILL_ROOT%/}.wonderful-ce-tools, in its own jscpd/
directory, so neither installer touches the other's files. The tarball's sha256 is
checked before anything is read from it, and the one binary is the only member
extracted. No npm, and no package scripts are run.

Python 3.9, standard library only; curl does the download.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

PIN = Path(__file__).resolve().parents[1] / "jscpd.pin"
MEMBER = "package/bin/jscpd"
MAX_DOWNLOAD = 64 * 1024 * 1024
MAX_BINARY = 128 * 1024 * 1024


def die(message: str):
    sys.exit("jscpd-sync: %s" % message)


def tools_dir() -> Path:
    root = os.environ.get("SKILL_ROOT")
    if root == "":
        die("SKILL_ROOT is set but empty; refusing to fall back to the default")
    root = os.path.realpath(root or os.path.expanduser("~/.claude/skills"))
    if root == "/":
        die("refusing SKILL_ROOT /: it has no sibling to hold the tools")
    return Path(root + ".wonderful-ce-tools")


def read_pin() -> dict:
    pin = {}
    for line in PIN.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, _, value = line.partition("=")
        if key in pin:
            die("%s appears twice in %s" % (key, PIN))
        pin[key] = value
    if not re.fullmatch(r"\d+\.\d+\.\d+", pin.get("VERSION", "")):
        die("VERSION in %s must be an exact version" % PIN)
    for key, value in pin.items():
        if key != "VERSION" and not re.fullmatch(r"[0-9a-f]{64}", value):
            die("%s in %s is not a sha256 digest" % (key, PIN))
    return pin


def this_platform() -> str:
    arch = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x64", "amd64": "x64"}.get(platform.machine().lower())
    system = platform.system().lower()
    if arch and system == "linux":
        return "linux-%s-%s" % (arch, "gnu" if platform.libc_ver()[0] == "glibc" else "musl")
    return "%s-%s" % (system, arch or platform.machine())


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(str(path), "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sync() -> None:
    pin, name = read_pin(), this_platform()
    if name not in pin:
        die("no digest for %s in %s; add a line for it. Nothing was installed." % (name, PIN))
    target = tools_dir() / "jscpd"
    if target.is_symlink():
        die("%s is a symlink; refusing to write through it" % target)
    state, binary = target / "installed.pin", target / "jscpd"
    version = pin["VERSION"]
    if (os.access(str(binary), os.X_OK) and state.is_file()
            and state.read_text(encoding="utf-8").split() == [version, name, pin[name], sha256(binary)]):
        print("jscpd-sync: jscpd %s already current in %s" % (version, target))
        return
    url = "https://registry.npmjs.org/jscpd-%s/-/jscpd-%s-%s.tgz" % (name, name, version)
    with tempfile.TemporaryDirectory(prefix="jscpd-sync-") as tmp:
        tarball = Path(tmp) / "jscpd.tgz"
        print("jscpd-sync: fetching %s" % url)
        # -q first: a user's ~/.curlrc must not change how this is fetched. No redirects.
        if subprocess.call(["curl", "-q", "--proto", "=https", "--tlsv1.2", "--fail", "--silent", "--show-error",
                            "--max-time", "300", "--max-filesize", str(MAX_DOWNLOAD), "--output", str(tarball), url]):
            die("fetch failed for %s. Nothing was installed." % url)
        actual = sha256(tarball)
        if actual != pin[name]:
            die("digest does not match %s\n  expected %s\n  actual   %s\nNothing was installed." % (PIN, pin[name], actual))
        target.mkdir(parents=True, exist_ok=True)
        fd, staged = tempfile.mkstemp(dir=str(target), prefix=".jscpd-")
        try:
            with tarfile.open(str(tarball), "r:gz") as archive, os.fdopen(fd, "wb") as out:
                member = archive.getmember(MEMBER)
                if not member.isfile() or not 0 < member.size <= MAX_BINARY:
                    die("%s is not a plain file of a sane size" % MEMBER)
                shutil.copyfileobj(archive.extractfile(member), out)
            os.chmod(staged, 0o755)
            shown = subprocess.run([staged, "--version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   universal_newlines=True).stdout.split()
            if version not in shown:
                die("the binary reports %r, not %s" % (" ".join(shown), version))
            if state.exists():
                state.unlink()
            os.replace(staged, str(binary))
        finally:
            if os.path.exists(staged):
                os.unlink(staged)
        state.write_text("%s\n%s\n%s\n%s\n" % (version, name, pin[name], sha256(binary)), encoding="utf-8")
    print("jscpd-sync: jscpd %s installed in %s" % (version, target))


def uninstall() -> None:
    target = tools_dir() / "jscpd"
    if target.is_symlink():
        target.unlink()
    elif not target.exists():
        print("jscpd-sync: nothing at %s" % target)
        return
    elif not (target / "installed.pin").is_file():
        die("%s has no installed.pin, so this script did not finish writing it; remove it yourself" % target)
    else:
        shutil.rmtree(str(target))
    print("jscpd-sync: removed %s" % target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--uninstall", action="store_true")
    uninstall() if parser.parse_args().uninstall else sync()
