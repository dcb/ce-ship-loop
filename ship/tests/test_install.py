"""`install.sh --version` with invented versions, in a home folder made for each test."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import version as versions

SOURCE = Path(__file__).resolve().parents[2]
SKILLS = ("ship-loop", "ship-plan", "ship-builder", "ship-models", "root-fix")
OLD = ("ship-loop", "ship-unit", "ship-plan", "ship-models", "root-fix")
HOMES = (".claude", ".claude_work", ".codex", ".gemini/config")
# Kills the installer at a step of its Python part, named as Python's audit events name it.
KILLER = """import os, sys
sys.addaudithook(lambda event, _: event == os.environ["KILL_AT"] and os.killpg(0, 9))
"""


def snapshot(*folders):
    """Everything about the files below: kind, mode, time of change, content."""
    found = {}
    for folder in folders:
        for path in [folder, *sorted(folder.rglob("*"))]:
            info = path.lstat()
            content = os.readlink(path) if path.is_symlink() else path.read_bytes() if path.is_file() else None
            found[str(path)] = (info.st_mode, info.st_mtime_ns, content)
    return found


class Machine:
    def __init__(self, root):
        self.home, self.repo = root / "home", root / "skills"
        self.versions = self.home / ".local/share/ship"
        kept = {k: v for k, v in os.environ.items() if not k.startswith(("SHIP_", "GIT_", "CLAUDE", "CODEX"))}
        self.env = kept | {"HOME": str(self.home), "SHIP_STATE": str(root / "state"), "PYTHONDONTWRITEBYTECODE": "1"}
        self.env["PATH"] = "%s:%s" % (self.home / ".local/bin", os.environ["PATH"])
        for who in ("AUTHOR", "COMMITTER"):
            self.env |= {"GIT_%s_NAME" % who: "Baker", "GIT_%s_EMAIL" % who: "baker@example.com"}
        for home in HOMES:
            for name in OLD:
                skill = self.home / home / "skills" / name
                if home == ".claude_work":  # the second account links to the skills of the first
                    skill.parent.mkdir(parents=True, exist_ok=True)
                    skill.symlink_to(self.home / ".claude/skills" / name)
                else:
                    skill.mkdir(parents=True)
                    (skill / "SKILL.md").write_text("old %s\n" % name)
        (self.home / ".claude_work/.claude.json").write_text("{}")
        (self.home / ".claude-other-tool").mkdir()
        (self.home / ".claude/CLAUDE.md").write_text("mine\n")
        for name in ("ship", "ship-models"):  # its SKILL.md is replaced by `release`
            shutil.copytree(SOURCE / name, self.repo / name, ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("hook.sh", "briefs/review.md", "briefs/fix-check.md"):  # not all of them are written yet
            (self.repo / "ship" / name).parent.mkdir(exist_ok=True)
            (self.repo / "ship" / name).touch()
        shutil.copy(SOURCE / "install.sh", self.repo)
        self.run("git", "init", "-q", "-b", "main", cwd=self.repo)
        self.release("v1")

    def run(self, *command, code=0, cwd=None):
        done = subprocess.run(command, cwd=cwd or self.repo, env=self.env, capture_output=True, text=True)
        assert done.returncode == code, done.stdout + done.stderr
        return done.stdout + done.stderr

    def release(self, version):
        for name in SKILLS:
            (self.repo / name).mkdir(exist_ok=True)
            (self.repo / name / "SKILL.md").write_text("---\nname: %s\ndescription: %s of %s\n---\n\nRules of %s.\n" % (name, name, version, version))
        self.run("git", "add", "-A")
        self.run("git", "commit", "-q", "-m", version)
        self.run("git", "tag", version)

    def install(self, version, code=0):
        return self.run("bash", "install.sh", "--version", version, code=code)

    def install_killed(self, at):
        """Install v1 and be killed at a Python event, or by a shell command: before it runs, or after it with a `+`."""
        trap = self.home.parent / "trap"
        trap.mkdir()
        (trap / "sitecustomize.py").write_text(KILLER)
        name = at.rstrip("+")
        (trap / name).write_text("#!/bin/sh\n%s\nkill -9 0\n" % ('%s "$@"' % shutil.which(name) if at != name else ":"))
        (trap / name).chmod(0o755)
        env = self.env | {"PATH": "%s:%s" % (trap, self.env["PATH"]), "PYTHONPATH": str(trap), "KILL_AT": at}
        done = subprocess.run(
            ["bash", "install.sh", "--version", "v1"], cwd=self.repo, env=env, capture_output=True, start_new_session=True
        )
        shutil.rmtree(trap)
        assert done.returncode == -9

    def move_tag(self, version):
        with open(self.repo / "ship-builder/SKILL.md", "a") as file:
            file.write("Other rules.\n")
        self.run("git", "commit", "-qam", "more")
        self.run("git", "tag", "-f", version)

    def texts(self, home):
        return {name: (self.home / home / "skills" / name / "SKILL.md").read_text() for name in SKILLS}

    def bakery(self):
        repo = self.home / "bakery"
        repo.mkdir()
        (repo / "plan.md").write_text("### U1. Bake\n\n**Area:** oven\n")
        settings = {"branch": "main", "check": "true", "check_area": "true", "check_step": "true"}
        (repo / "ship.toml").write_text("".join("%s = %s\n" % (k, json.dumps(v)) for k, v in settings.items()))
        self.run("git", "init", "-q", "-b", "main", cwd=repo)
        self.run("git", "add", "-A", cwd=repo)
        self.run("git", "commit", "-q", "-m", "start", cwd=repo)
        return repo

    def rules(self, repo, name="ship-builder", code=0):
        """What an agent reads that follows the installed skill."""
        assert "Run `ship status`" in self.texts(".codex")[name]
        folder = self.run("ship", "status", cwd=repo, code=code).split("Instructions: ")[1].splitlines()[0]
        return (Path(folder) / name / "SKILL.md").read_text().splitlines()[-1]


@pytest.fixture
def machine(tmp_path):
    made = Machine(tmp_path)
    yield made
    subprocess.run(["chmod", "-R", "u+w", made.home])  # so that pytest can delete it


def test_an_installed_version_is_its_tag_and_read_only(machine):
    machine.install("v1")
    folder = machine.versions / "v1"
    tagged = machine.run("git", "ls-tree", "-r", "--name-only", "v1", "--", "ship", *SKILLS).split()
    wanted = {f for f in tagged if not f.startswith("ship/tests/") and "selftest" not in f}
    files = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
    assert files == wanted | {"files.json"} and {"ship/ship.py", "ship/version.py", "ship-models/scripts/ship-models.py"} <= files
    for name in wanted:
        assert (folder / name).read_bytes() == subprocess.check_output(["git", "show", "v1:" + name], cwd=machine.repo)
    assert not [p for p in [folder, *folder.rglob("*")] if p.stat().st_mode & 0o222]
    assert machine.run("ship", "plan", "plan.md", cwd=machine.bakery()).startswith("1 units")


def test_every_harness_gets_the_same_texts_and_what_was_there_is_kept(machine):
    for home in HOMES[2:]:  # what v2.0 left, and somebody's own skill of that name
        text = machine.home / home / "skills/ship-planner/SKILL.md"
        text.parent.mkdir()
        text.write_text("This is a signpost, written by install.sh. The instructions are kept per version, because a build keeps the version it started with.")
    own = machine.home / ".claude/skills/ship/SKILL.md"
    own.parent.mkdir()
    own.write_text("mine")
    machine.install("v1")
    for home in HOMES:
        assert machine.texts(home) == machine.texts(".claude")
        there = {p.name for p in (machine.home / home / "skills").iterdir()}
        assert there == {*SKILLS, "ship"} if home == ".claude" else there == {*SKILLS}
        kept = {p.name[:-len(p.name.split("-2")[-1]) - 2]: p for p in (machine.home / home / "skills.bak").iterdir()}
        assert set(kept) == {*OLD}
        if home == ".claude_work":  # links, to skills that have moved too
            assert all(p.is_symlink() for p in kept.values())
        else:
            assert all((p / "SKILL.md").read_text() == "old %s\n" % name for name, p in kept.items())
    assert "description: ship-plan of v1\n---" in machine.texts(".claude")["ship-plan"]
    assert own.read_text() == "mine" and (machine.home / ".claude/CLAUDE.md").read_text() == "mine\n"
    assert not list((machine.home / ".claude-other-tool").iterdir())


def test_the_skills_used_outside_a_build_name_the_newest_version(machine):
    machine.install("v1")
    machine.release("v2")
    machine.install("v2")
    for name in ("ship-models", "root-fix"):
        path = machine.texts(".codex")[name].split("Read `")[1].split("`")[0]
        assert "Rules of v2." in Path(path.replace("~", str(machine.home))).read_text()


def test_without_a_version_the_newest_one_of_the_checkout_is_installed(machine):
    for version in ("v9", "v10"):
        machine.release(version)
    machine.run("git", "tag", "vnext")
    assert "installed v10" in machine.run("bash", "install.sh")
    machine.run("git", "checkout", "-q", "v9")
    assert "installed v9" in machine.run("bash", "install.sh")


def test_installing_again_changes_nothing(machine):
    machine.install("v1")
    places = [machine.versions / "v1", machine.versions / "skills.json", machine.home / ".local/bin/ship"]
    places += [machine.home / home / "skills" for home in HOMES]
    before = snapshot(*places)
    assert "already installed" in machine.install("v1")
    assert snapshot(*places) == before


def test_an_older_version_installed_later_does_not_take_over(machine):
    machine.release("v9")
    machine.release("v10")
    (machine.versions / "v99").mkdir(parents=True)  # not a whole version, so not the newest
    for version in ("v10", "v9"):
        machine.install(version)
    assert "of v10" in machine.texts(".codex")["ship-loop"]
    assert os.readlink(machine.home / ".local/bin/ship") == str(machine.versions / "v10/ship/ship.py")


def refused(machine, version, because):
    before = snapshot(machine.home)
    assert because in machine.install(version, code=1)
    assert snapshot(machine.home) == before


def test_refusals_leave_the_home_as_it_was(machine):
    refused(machine, "v7", "no tag v7")
    refused(machine, "main", "not 'main'")
    refused(machine, "../v1", "not '../v1'")
    (machine.repo / "notes").write_text("new file")
    machine.run("git", "config", "status.showUntrackedFiles", "no")
    refused(machine, "v1", "?? notes")
    (machine.repo / "notes").unlink()
    with open(machine.repo / "ship/plan.py", "a") as edited:
        edited.write("# edited\n")
    refused(machine, "v1", " M ship/plan.py")
    machine.run("git", "commit", "-qam", "edited")
    machine.run("git", "rm", "-q", "-r", "ship-loop")
    (machine.repo / "ship/SKILL.md").write_text("as in v2.0")
    machine.run("git", "add", "-A")
    machine.run("git", "commit", "-qm", "before")
    machine.run("git", "tag", "v0")
    refused(machine, "v0", "older than this installer")
    (machine.home / ".local/bin").mkdir(parents=True)
    (machine.home / ".local/bin/ship").write_text("somebody's own command")
    refused(machine, "v1", "not from this installer")


def test_a_version_that_lacks_a_file_is_refused(machine):
    for number, name in enumerate(("ship-plan/SKILL.md", "ship/version.py", "ship/briefs/review.md"), 2):
        machine.run("git", "rm", "-q", name)
        machine.run("git", "commit", "-q", "-m", "less")
        machine.run("git", "tag", "v%d" % number)
        machine.run("git", "checkout", "-q", "--detach", "v1")
        refused(machine, "v%d" % number, "no " + name)


def test_a_version_that_cannot_be_used_leaves_the_ones_there_working(machine):
    machine.install("v1")
    tool, text = machine.repo / "ship/ship.py", machine.repo / "ship-plan/SKILL.md"
    header = "---\nname: %s\ndescription: %s\n---\n"
    why = {"v2": "does not start", "v3": "does not start", "v6": "no ship/checklist.md in its archive"}
    broken = {
        "v2": lambda: tool.write_text(tool.read_text().replace("\nimport json\n", "\nimport json, no_such_part\n")),
        "v3": lambda: tool.chmod(0o644),
        "v4": lambda: text.write_text(header % ("ship-planner", "Plans.")),
        "v5": lambda: text.write_text(header % ("ship-plan", "|-\nother: x")),
        "v6": lambda: (machine.repo / ".gitattributes").write_text("ship/checklist.md export-ignore\n"),
    }
    places = [machine.versions / "v1", machine.home / ".local/bin", *(machine.home / home / "skills" for home in HOMES)]
    before = snapshot(*places)
    for version, breaks in broken.items():
        machine.run("git", "checkout", "-q", "--detach", "v1")
        breaks()
        machine.run("git", "add", "-A")
        machine.run("git", "commit", "-qm", "broken")
        machine.run("git", "tag", version)
        assert why.get(version, "and a description") in machine.install(version, code=1)
        assert snapshot(*places) == before
        assert {p.name for p in machine.versions.iterdir()} == {"v1", "skills.json", "install.lock"}


def test_a_moved_tag_is_refused_also_when_the_list_is_damaged(machine):
    machine.install("v1")
    machine.move_tag("v1")
    files = machine.versions / "v1/files.json"
    before = snapshot(machine.versions / "v1")
    assert "its tag is now at" in machine.install("v1", code=1)
    assert snapshot(machine.versions / "v1") == before
    files.chmod(0o644)
    for listing in ("", "[]", '{"commit": "%s", "files": null}' % ("a" * 40), '{"files": null}', "{}"):
        files.write_text(listing)
        assert versions.edited(machine.versions / "v1") == [str(files)]
    before = snapshot(machine.versions / "v1")
    said = machine.install("v1", code=1)
    assert "nothing says which commit" in said and snapshot(machine.versions / "v1") == before
    machine.run(*said.split("after: ")[1].split())
    assert "installed v1" in machine.install("v1")


@pytest.mark.parametrize("at", ["tar", "mv", "mv+", "ln", "os.rename"])
def test_an_interrupted_install_leaves_no_version_or_a_whole_one(machine, at):
    machine.install_killed(at)
    versions_there = [p.parent.parent for p in machine.versions.glob("*/ship/ship.py")]
    assert [p.name for p in versions_there] == (["v1"] if at in ("mv+", "ln") else [])
    assert [versions.changed(p / "files.json") for p in versions_there] == [[]] * len(versions_there)
    machine.install("v1")
    assert versions.edited(machine.versions / "v1") == [] and not (machine.versions / ".new").exists()
    assert "Rules" not in machine.texts(".claude")["ship-loop"]


def test_an_edited_version_is_restored_and_the_edit_kept(machine):
    machine.install("v1")
    folder = machine.versions / "v1"
    whole = (folder / "ship/plan.py").read_text()
    (folder / "ship/plan.py").chmod(0o644)
    (folder / "ship/plan.py").write_text("edited")
    (folder / "ship/ship.py").chmod(0o444)
    folder.chmod(0o755)
    (folder / "ship-plan").chmod(0o755)
    shutil.rmtree(folder / "ship-plan")
    (folder / "ship").chmod(0o755)
    (folder / "ship/toml.py").write_text("added")
    lost = [str(folder / name) for name in ("ship-plan/SKILL.md", "ship/plan.py", "ship/ship.py", "ship/toml.py")]
    assert sorted(versions.edited(folder)) == lost
    said = machine.install("v1")
    assert [name for name in lost if name not in said] == [] and versions.edited(folder) == []
    assert (folder / "ship/plan.py").read_text() == whole and not (folder / "ship/toml.py").exists()
    assert [p.read_text() for p in machine.versions.glob(".edited/*/ship/toml.py")] == ["added"]
    assert not [p for p in [folder, *folder.rglob("*")] if p.stat().st_mode & 0o222]
    assert [p.read_text() for p in machine.versions.glob(".edited/*/ship/plan.py")] == ["edited"]


@pytest.mark.parametrize("at", ["mv+", "os.rename"])
def test_an_interrupted_repair_leaves_the_version_working_and_its_origin_known(machine, at):
    machine.install("v1")
    repo = machine.bakery()
    text = machine.versions / "v1/ship-builder/SKILL.md"
    text.chmod(0o644)
    text.write_text("edited")
    if at == "mv+":  # the repair moves nothing with mv, except when the command is gone too
        (machine.home / ".local/bin/ship").unlink()
    machine.install_killed(at)
    assert machine.run("ship", "plan", "plan.md", cwd=repo).startswith("1 units")
    machine.move_tag("v1")
    assert "its tag is now at" in machine.install("v1", code=1)
    assert "Other rules" not in text.read_text()


def test_nothing_is_written_through_a_link_that_lies_in_a_skill_folder(machine):
    old = machine.home / "notes.md"
    old.write_text("mine")
    for home in HOMES:
        skill = machine.home / home / "skills/ship-builder"
        skill.mkdir()
        (skill / "SKILL.md").symlink_to(old)
    machine.install("v1")
    assert old.read_text() == "mine" and machine.texts(".codex") == machine.texts(".claude")


def test_a_text_that_lost_its_mark_is_kept_beside_the_skills(machine):
    machine.install("v1")
    (machine.home / ".codex/skills/ship-builder/SKILL.md").write_text("mine now")
    machine.install("v1")
    assert [p.read_text() for p in (machine.home / ".codex/skills.bak").glob("ship-builder-*/SKILL.md")] == ["mine now"]
    assert versions.edited(machine.versions / "v1") == []


def test_a_build_keeps_its_version_until_it_is_upgraded(machine):
    repo = machine.bakery()
    machine.install("v1")
    assert machine.rules(repo, code=2) == "Rules of v1."  # no run is open yet
    machine.run("ship", "start", "plan.md", cwd=repo)
    machine.release("v2")
    machine.install("v2")
    assert "of v2" in machine.texts(".claude")["ship-loop"]
    assert [machine.rules(repo, name) for name in SKILLS[:3]] == ["Rules of v1."] * 3
    assert json.loads(machine.run("ship", "--json", "status", cwd=repo))["instructions"] == str(machine.versions / "v1")

    machine.run("ship", "next", "U1", cwd=repo)
    assert "U1 still open" in machine.run("ship", "upgrade", "v2", cwd=repo, code=1)
    assert machine.rules(repo) == "Rules of v1."
    machine.run("git", "-c", "core.hooksPath=/dev/null", "commit", "-q", "--allow-empty", "-m", "bake\n\nPlan-Unit: U1", cwd=repo)
    machine.run("ship", "upgrade", "v2", cwd=repo)
    assert machine.rules(repo) == "Rules of v2."


@pytest.mark.parametrize("name", [".local/share/ship/v1/ship/plan.py", ".claude_work/skills/ship-loop/SKILL.md"])
def test_status_reports_an_edited_installed_file(machine, name):
    repo = machine.bakery()
    machine.install("v1")
    machine.run("ship", "start", "plan.md", cwd=repo)
    assert json.loads(machine.run("ship", "--json", "status", cwd=repo))["edited"] == []
    path = machine.home / name
    path.chmod(0o644)
    with open(path, "a") as file:
        file.write("# edited\n")
    assert str(path) in machine.run("ship", "status", cwd=repo)
    machine.install("v1")
    assert json.loads(machine.run("ship", "--json", "status", cwd=repo))["edited"] == []
