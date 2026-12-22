import json
import os
import signal
import subprocess
import time
from pathlib import Path
from unittest import mock

import pytest
from test_checkout import wait_for


def ready(project, unit="U1", **files):
    """A unit that is built and reviewed."""
    project.open(unit, **files)
    project.review(unit)
    return project.path


def begin(project, *args, **options):
    quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.PIPE, "text": True, **options}
    return subprocess.Popen(project.command(*args), cwd=project.repo, env=project.env, **quiet)


def ended(number):
    state = Path("/proc/%s/stat" % number)
    return not state.exists() or state.read_text().split()[2] == "Z"


def test_what_is_reviewed_and_checked_is_what_is_committed(project):
    project.settings(check="git status --short > ../seen; test -x run.sh && test -L link && test ! -e old && test -e kept.log")
    project.commit("start", {"old": "gone", "moved": "same\n" * 9, ".gitignore": "*.log\n", ".gitattributes": "*.gen linguist-generated\n"})
    project.start()
    path = project.open(sub__new="a\nb\n")
    (path / "old").unlink()
    (path / "moved").rename(path / "renamed")
    (path / "link").symlink_to("renamed")
    (path / "run.sh").write_text("#!/bin/sh\n")
    (path / "run.sh").chmod(0o755)
    (path / "all.gen").write_text("x\n" * 50)
    for name in ("ignored.log", "kept.log"):
        (path / name).write_text("log\n")
    project.git("add", "-f", "kept.log", cwd=path)
    project.git("update-index", "--assume-unchanged", "plan.md", cwd=path)
    (path / "plan.md").write_text((path / "plan.md").read_text() + "\nA note.\n")
    project.review("U1", None)
    done = project.land()
    assert done["next"].endswith("status") and project.git("rev-parse", "main") == done["commit"]
    listed = project.git("diff", "--name-status", "--no-renames", "main~", "main").split("\n")
    assert sorted(listed) == ["A\tall.gen", "A\tkept.log", "A\tlink", "A\trenamed", "A\trun.sh", "A\tsub/new", "D\tmoved", "D\told", "M\tplan.md"]
    assert project.git("ls-tree", "main", "link", "run.sh").split()[0::4] == ["120000", "100755"]
    message = project.git("log", "-1", "--format=%B", "main").split("\n")
    assert message[0] == "Bake it" and message[-2:] == ["Co-Authored-By: Someone <someone@example.com>", "Plan-Unit: U1"]
    # 2 + 1 lines written, a link, 1 log and 2 lines of plan; the generated file and the moved lines do not count
    event = project.events("unit_committed")[0]
    assert (event["written_lines"], event["reviews"]) == (7, 1) and event.keys() >= {"minutes", "commit"}
    assert project.git("status", "--short") == "" and (project.repo / "renamed").exists() and not (project.repo / "old").exists()
    project.ship("next", "U4")
    assert not path.exists(), "it holds nothing of its own any more"


def test_each_refusal_says_what_is_missing(project):
    project.settings(check="test ! -e broken")
    project.commit("settings")
    project.start()
    project.open(broken="")
    refused = project.land(code=1)
    assert "has not been reviewed" in refused["message"] and refused["kind"] == "full" and refused["next"] is None
    assert refused["message"].endswith("Tell the lead.")
    reviewer = project.ship("review", "U1")["reviewers"][0]
    refused = project.land(code=1)
    assert refused["waiting"] == ["lead"] and refused["next"] is None and "--replace" not in json.dumps(refused)
    project.submit(reviewer, "data")
    refused = project.land(code=1)
    assert "R1-lead-1 still open" in refused["message"] and refused["next"] is None
    project.write(U1_py="fixed")
    assert "until a reviewer has checked the fix" in project.land(code=1)["message"]
    project.review("U1", closed=["R1-lead-1"])
    failed = project.land(code=3)
    assert "The check of U1 failed" in failed["message"] and failed["next"].endswith("commit U1 --message-file %s" % project.message())
    project.land(code=3)
    assert [e["ok"] for e in project.events("check_run")] == [False, False], "a failed check may be tried again"
    (project.path / "broken").unlink()
    assert "changed since its last review" in project.land(code=1)["message"]
    assert project.review("U1")["kind"] == "edit"
    project.land()
    assert "U1 is committed" in project.land()["message"]
    assert len(project.events("unit_committed")) == 1


def test_postponed_tests_do_not_hold_the_commit_and_go_to_the_area_check(project):
    values = '"$SHIP_UNIT" "$SHIP_BASE" "$((SHIP_DEADLINE - $(date +%s)))"'
    project.settings(check="echo %s > ../seen; printf 'slow menu\\n\\nslow oven\\n' > \"$SHIP_POSTPONED_OUT\"" % values)
    base = project.commit("settings")
    project.start()
    ready(project)
    assert project.land()["postponed"] == ["slow menu", "slow oven"]
    unit, parent, left = (project.root / "units/seen").read_text().split()
    assert (unit, parent) == ("U1", base) and 590 <= int(left) <= 600
    assert project.ship("area", "orders")["postponed"] == ["slow menu", "slow oven"]


def test_a_clean_rebase_keeps_the_review_and_repeats_the_check(project):
    project.settings(check="ls > ../seen; echo x >> ../runs; test ! -e stop", open_units=3)
    project.commit("settings", {"page": "1\n2\n3\n4\n5\n6\n7\n8\n9\n"})
    project.start()
    path = ready(project, page="one\n2\n3\n4\n5\n6\n7\n8\n9\n")
    (path / "stop").touch()
    project.review("U1")
    project.land(code=3)
    project.commit("meanwhile", {"page": "1\n2\n3\n4\n5\n6\n7\n8\nnine\n", "other": ""})
    project.land(code=3)
    assert "other" in (project.root / "units/seen").read_text(), "the check ran on top of the other commit"
    assert (path / "page").read_text().split() == ["one", *"2345678", "nine"]
    (path / "stop").unlink()
    project.review("U1")
    # A collision with an edit where the branch is checked out: refused before the check, and nothing is touched.
    runs = (project.root / "units/runs").read_text()
    (project.repo / "page").write_text("mine\n")
    refused = project.land(code=1)
    assert refused["files"] == ["page"] and (project.repo / "page").read_text() == "mine\n"
    assert (project.root / "units/runs").read_text() == runs
    project.git("checkout", "page")
    (project.repo / "other").write_text("mine too\n")
    (project.repo / "untracked").touch()
    project.land()
    assert project.git("status", "--short") == "M other\n?? untracked" and (project.repo / "page").read_text().startswith("one")


def test_a_conflict_is_brought_into_the_checkout_and_its_resolution_reviewed(project):
    project.commit("page", {"page": "1\n2\n"})
    project.start()
    path = ready(project, page="unit\n2\n", other_py="new\n")
    project.commit("meanwhile", {"page": "main\n2\n"})
    refused = project.land(code=1)
    assert refused["conflicts"] == ["page"] and (path / "page").read_text() == "unit\n2\n" and (path / "other.py").exists()
    subprocess.run(refused["next"], shell=True, env=project.env, capture_output=True)
    assert "<<<<<<<" in (path / "page").read_text() and (path / "other.py").exists()
    assert "unresolved conflicts: page" in project.land(code=1)["message"]
    (path / "page").write_text("main and unit\n2\n")
    project.git("add", "page", cwd=path)
    asked = project.review("U1")
    diff = Path(asked["reviewers"][0]["diff"]).read_text()
    assert asked["kind"] == "edit" and "-<<<<<<<" in diff and "+main and unit" in diff and "other.py" not in diff
    project.land()
    assert project.git("show", "main:page") == "main and unit\n2"


def test_keeping_a_file_that_was_deleted_meanwhile_is_read_too(project):
    """A conflict that leaves no marks in the file."""
    project.commit("page", {"page": "1\n"})
    project.start()
    path = ready(project, page="unit\n")
    (project.repo / "page").unlink()
    project.commit("meanwhile")
    refused = project.land(code=1)
    subprocess.run(refused["next"], shell=True, env=project.env, capture_output=True)
    assert (path / "page").read_text() == "unit\n"
    project.git("add", "page", cwd=path)
    assert project.review("U1")["kind"] == "edit"
    project.land()


def test_two_commits_at_once_land_one_after_the_other(project):
    project.settings(check="echo $SHIP_UNIT >> ../runs; ls > ../seen-$SHIP_UNIT; while [ ! -e ../go ]; do sleep 0.02; done")
    project.commit("settings")
    project.start()
    for unit in ("U1", "U4"):
        ready(project, unit)
    message = project.message()
    first = begin(project, "commit", "U1", "--message-file", message)
    wait_for((project.root / "units/runs").exists)
    second = begin(project, "commit", "U4", "--message-file", message)
    assert second.stderr.readline().startswith("U1 is being committed.")
    (project.root / "units/go").touch()
    assert (first.wait(), second.wait()) == (0, 0)
    assert "U1.py" in (project.root / "units/seen-U4").read_text()
    assert [u for u in project.ship("status")["done"]] == ["U1", "U4"]
    assert project.events("check_run")[1]["parent"] == project.events("unit_committed")[0]["commit"]


def test_a_killed_commit_does_not_block_the_next_try(project):
    project.settings(check="echo x >> ../runs; while [ ! -e ../go ]; do sleep 0.02; done")
    project.commit("settings")
    project.start()
    path, message = ready(project), project.message()
    killed = begin(project, "commit", "U1", "--message-file", message)
    wait_for((project.root / "units/runs").exists)
    killed.kill()
    killed.wait()
    retry = begin(project, "commit", "U1", "--message-file", message)
    assert "U1 is being committed" in retry.stderr.readline()
    (project.root / "units/go").touch()
    assert retry.wait() == 0
    # Killed between the commit and the record, before the checkout stands on the new commit:
    lines = project.record.read_text().splitlines(keepends=True)
    assert json.loads(lines.pop())["event"] == "unit_committed"
    project.record.write_text("".join(lines))
    project.git("reset", "--soft", "HEAD~", cwd=path)
    assert project.ship("status")["done"].keys() == {"U1"}
    project.land()
    assert len(project.events("unit_committed")) == 1 and len(project.events("check_run")) == 1
    assert project.git("status", "--short", cwd=path) == ""
    # Killed after the check: the pass counts for the same parent and tree.
    ready(project, "U4")
    project.land("U4")
    project.git("reset", "--hard", "HEAD~")
    project.git("reset", "--soft", "HEAD~", cwd=project.path)
    project.land("U4")
    assert len(project.events("check_run")) == 2


@pytest.mark.parametrize("group", [True, False])
def test_a_kill_while_git_updates_the_branch_s_checkout_does_not_block_the_next_try(project, group):
    """With its process group, or git alone too: then files hold the new state, are missing, and git's own lock is left."""
    begun, slow = project.root / "begun", project.root / "slow"
    project.commit("files", {"a": "old\n", "b": "old\n", "c": "old\n", ".gitattributes": "b filter=slow\n"})
    project.start()
    ready(project, a="new\n", b="new\n", c="new\n")
    slow.touch()
    project.git("config", "filter.slow.clean", "cat")
    project.git("config", "filter.slow.smudge", "touch '%s'; while [ -e '%s' ]; do sleep 0.02; done; cat" % (begun, slow))
    killed = begin(project, "commit", "U1", "--message-file", project.message(), start_new_session=True)
    wait_for(begun.exists)
    os.killpg(killed.pid, signal.SIGKILL)
    killed.communicate()
    assert (project.repo / "a").read_text() == "new\n" and not (project.repo / "b").exists()
    if group:
        slow.unlink()
        assert "U1 is committed" in project.land()["message"]
    else:
        held = subprocess.run(["fuser", project.record.parent / "land.lock"], capture_output=True, text=True).stdout.split()
        for pid in held:  # the git of this test's own repository, which the kill above did not reach
            os.kill(int(pid), signal.SIGKILL)
        slow.unlink()
        lock = project.repo / ".git/index.lock"
        assert lock.exists() and "index.lock" in project.land(code=1)["message"]
        lock.unlink()
        (project.repo / "c").write_text("mine\n")
        assert project.land(code=1)["files"] == ["c"] and (project.repo / "c").read_text() == "mine\n"
        project.git("checkout", "c")
        project.land()
        assert len(project.events("check_run")) == 1
    assert project.git("status", "--short") == "" and project.git("show", "main:b") == (project.repo / "b").read_text().strip() == "new"


def test_a_check_past_its_deadline_is_stopped_with_all_it_started(project):
    project.start()
    ready(project)
    script = "import sys; sys.path.insert(0, %r); import checkout; checkout.PATIENCE = 1; print(*checkout.run_command(sys.argv[1], '.', 'log', {}, limit=1))"
    command = "setsid sh -c 'trap \"\" TERM; echo $$ > stubborn; while :; do sleep 1; done' & timeout 50 sleep 40 & echo $! > child; wait"
    run = ["python3", "-c", script % str(Path(__file__).parents[1]), command]
    began = time.monotonic()
    done = subprocess.run(run, cwd=project.root, env=project.env, capture_output=True, text=True, check=True)
    assert done.stdout.startswith("None ") and 1 <= time.monotonic() - began < 20
    assert all(ended((project.root / name).read_text().strip()) for name in ("stubborn", "child"))


def test_files_changed_while_the_check_runs_are_not_committed(project):
    project.settings(check="date +%s%N > stamp")
    project.commit("settings")
    project.start()
    ready(project)
    failed = project.land(code=3)
    assert not project.events("check_run")[0]["ok"] and "Files changed while it ran" in failed["message"] and "stamp" in failed["message"]
    assert project.git("log", "-1", "--format=%s", "main") == "settings"


CONTRACT = 'contract = ["api/**", "gen/*"]\n'


def test_a_contract_is_committed_first_and_lets_dependents_start(project):
    with (project.repo / "ship.toml").open("a") as out:
        out.write(CONTRACT)
    project.commit("settings", {"old": ""})
    project.start()
    path = project.open(api__order="id\n", gen__order="id\n", U1_py="half\n")
    (path / "old").unlink()
    put_away = project.ship("review", "U1", "--contract", code=1)
    assert put_away["other"] == ["U1.py", "old"]
    subprocess.run(put_away["next"], shell=True, env=project.env, check=True)
    assert not (path / "U1.py").exists() and (path / "old").exists() and project.git("stash", "list") == ""
    assert "has not been reviewed" in project.land("U1", "--contract", code=1)["message"]
    asked = project.review("U1", "data", args=["--contract"])
    assert asked["kind"] == "contract" and "Paths that count as contract: api/**, gen/*" in Path(asked["reviewers"][0]["brief"]).read_text()
    for refused in (project.land("U1", "--contract", code=1), project.ship("review", "U1", "--contract", code=1)):
        assert refused["findings"] == ["R1-lead-1"] and "neither the code nor the plan" in refused["message"]
    project.write(api__order="id\nprice\n")
    assert project.review("U1", closed=["R1-lead-1"], args=["--contract"])["review"] == 2
    project.write(other_py="")
    assert project.land("U1", "--contract", code=1)["other"] == ["other.py"]
    (path / "other.py").unlink()
    project.land("U1", "--contract")
    assert "U1 is open (being built)" in project.ship("status", "U1")["message"]
    assert project.events("contract_committed")[0]["commit"] == project.git("rev-parse", "main")
    text = (project.repo / "plan.md").read_text().replace("Write the table.", "Write the table. Contract: pinned.")
    (project.repo / "plan.md").write_text(text)
    assert project.lead("plan.md")["files"] == ["plan.md"]
    listed = project.ship("next")
    assert "U2" in listed["can_start"] and listed["open"] == ["U1"] and listed["done"] == []
    project.write(api__order="id\nprice\ntax\n")
    assert project.land("U1", "--contract", code=1)["kind"] == "contract"
    assert project.review("U1", args=["--contract"])["review"] == 3
    project.land("U1", "--contract")
    assert len(project.events("contract_committed")) == 2 and project.ship("next")["done"] == []
    subprocess.run(put_away["message"].split("`")[-2], shell=True, env=project.env, check=True, capture_output=True)
    assert not (path / "old").exists()
    asked = project.review("U1")
    assert asked["kind"] == "full" and "half" in Path(asked["reviewers"][0]["diff"]).read_text() and "api/order" not in Path(asked["reviewers"][0]["diff"]).read_text()
    project.land()
    assert project.events("unit_committed")[0]["reviews"] == 1
    assert set(project.ship("status")["done"]) == {"U1"}


def test_the_lead_commits_only_the_files_it_names(project):
    project.settings(check="pwd > $SHIP_STATE/where; test ! -e secret")
    project.commit("settings", {"status.md": "", "old.md": ""})
    project.start()
    (project.repo / "status.md").write_text("one done\n")
    (project.repo / "old.md").unlink()
    project.lead("status.md", "old.md")
    (project.repo / "status.md").write_text("two done\n")
    (project.repo / "secret").write_text("a draft")
    project.git("add", "secret")
    done = project.lead("status.md", text="Note it\n\nPlan-Unit: U1\n")
    where = Path((project.state / "where").read_text().strip())
    assert where != project.repo and not where.exists(), "checked in a checkout of its own, without the draft"
    assert project.git("show", "--name-only", "--format=%B", done["commit"]).split("\n") == [
        "Note it", "", "Plan-Lead: yes", "Plan-Reason: the owner decided", "", "", "status.md"]
    assert project.git("status", "--short") == "A  secret"
    assert [e["commit"] for e in project.events("lead_committed")][-1] == done["commit"]
    assert "the same on main already" in project.lead("status.md", code=1)["message"]
    assert "not a folder" in project.lead(".", code=2)["message"]
    assert "is empty" in project.lead("secret", code=2, text="Plan-Unit: U1\n")["message"]
    assert project.ship("status")["done"] == {}


def test_the_lead_can_repair_the_check_and_cannot_break_the_plan(project):
    project.settings(check="no-such-command")
    project.commit("settings")
    project.start()
    ready(project)
    assert "could not be run" in project.land(code=2)["message"]
    project.settings(check="true")
    project.lead("ship.toml")
    project.land()
    (project.repo / "plan.md").write_text("### U1. A\n**Dependencies:** U9\n")
    assert "U9" in project.lead("plan.md", code=1)["message"]
    (project.repo / "ship.toml").write_text("branch = 1\n")
    assert "`branch` must be" in project.lead("ship.toml", code=2)["message"]
    assert project.git("log", "-1", "--format=%s") == "Bake it"


def test_a_plan_is_committed_without_a_check_so_that_a_broken_branch_can_be_repaired(project):
    project.settings(check="test -e fixed")
    project.commit("settings", {"status.md": ""})
    project.start()
    with (project.repo / "plan.md").open("a") as plan:
        plan.write("\n### U5. Repair\n")
    project.lead("plan.md")
    assert not project.events("check_run") and project.events("lead_committed")[0]["checked"] is False
    assert "U5" in project.ship("next")["can_start"]
    for name in ("plan.md", "status.md"):
        (project.repo / name).write_text((project.repo / name).read_text() + "\nMore.\n")
    project.lead("plan.md", "status.md", code=3)
    ready(project, "U5", fixed="")
    project.land("U5")
    assert project.events("unit_committed")[0]["checked"] is True
    project.lead("plan.md", "status.md")


def test_an_area_that_failed_meanwhile_holds_the_commit(project):
    project.settings(check_area="false")
    project.commit("settings")
    project.start()
    project.finish("U1")
    project.finish("U2")
    ready(project, "U3")
    project.ship("area", "orders", code=3)
    assert "waits for area orders" in project.land("U3", code=1)["message"]


def test_a_branch_that_is_checked_out_nowhere_moves_too(project):
    project.start()
    ready(project)
    project.git("switch", "-q", "--detach")
    project.land()
    assert project.git("log", "-1", "--format=%s", "main") == "Bake it"


@pytest.mark.parametrize("key, value", [("trailer.ifmissing", "doNothing"), ("trailer.plan-unit.key", "Unit-Of")])
def test_a_commit_never_lands_without_the_line_of_its_unit(project, key, value):
    project.start()
    ready(project)
    project.git("config", key, value)
    if value == "doNothing":
        project.land()
        assert project.ship("status")["done"].keys() == {"U1"}
    else:
        assert "Plan-Unit: U1" in project.land(code=2)["message"] and not project.events("check_run")


def test_a_unit_whose_work_is_on_the_branch_already_is_told_the_way_out(project):
    project.start()
    ready(project)
    project.commit("without ship", {"U1.py": "bake()\n"})
    refused = project.land(code=1)
    assert refused["next"] is None and "takes the unit out of the plan and then sets it aside" in refused["message"]


def test_a_branch_that_was_locked_lands_with_the_next_try(project):
    """git has written the files into the branch's checkout by then."""
    project.start()
    ready(project, a="new\n")
    lock = project.repo / ".git/refs/heads/main.lock"
    lock.touch()
    assert "main could not be moved" in project.land(code=1)["message"]
    assert (project.repo / "a").exists(), "this is the state the test is about"
    lock.unlink()
    project.land()
    assert project.git("status", "--short") == "" and len(project.events("check_run")) == 1


# The hook

OTHER_HOOK = """#!/bin/sh
echo "$@" >> "%s"
case "$(pwd)" in *strict) echo "the other hook refuses" >&2; exit 1;; esac
"""


def plain(project, cwd=None):
    """A `git commit` somebody makes by hand. Returns its exit code and what it said."""
    options = {"cwd": cwd or project.repo, "env": project.env, "capture_output": True, "text": True}
    done = subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "by hand"], **options)
    return done.returncode, done.stderr


def test_the_hook_refuses_plain_commits_of_its_run_and_passes_the_others_on(project):
    seen, hook = project.root / "seen", project.repo / ".git/hooks/commit-msg"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(OTHER_HOOK % seen)
    hook.chmod(0o755)
    strict, other = project.root / "strict", project.root / "other"
    for path in (strict, other):
        project.git("worktree", "add", "-q", "-b", path.name, str(path))
    project.start()
    path = project.open()
    code, said = plain(project)
    assert code == 1 and "commit --lead" in said and "Nothing was committed" in said
    code, said = plain(project, path)
    assert code == 1 and "ship --run %s commit U1 --message-file FILE" % project.run in said
    assert not seen.exists()
    assert plain(project, strict) == (1, "the other hook refuses\n") and plain(project, other) == (0, "")
    assert len(seen.read_text().splitlines()) == 2 and "COMMIT_EDITMSG" in seen.read_text()

    # Somebody installs the other hook again.
    ours = hook.read_text()
    hook.write_text(OTHER_HOOK % seen)
    assert plain(project)[0] == 0
    project.ship("status")
    assert hook.read_text() == ours and plain(project)[0] == 1 and plain(project, strict)[0] == 1

    # What the hook cannot read must not hold up anybody's commit, and the other hook still has its say.
    whole = project.record.read_text()
    project.record.write_text("{broken\n" + whole)
    code, said = plain(project)
    assert code == 0 and "did not check this commit" in said
    code, said = plain(project, strict)
    assert code == 1 and "did not check this commit" in said and "the other hook refuses" in said
    project.record.write_text(whole)
    hook.write_text(ours.replace("commit.py", "gone.py"))
    code, said = plain(project)
    assert code == 0 and "is missing" in said
    code, said = plain(project, strict)
    assert code == 1 and "is missing" in said and "the other hook refuses" in said
    project.ship("status", "--close", "enough")
    assert plain(project)[0] == 0


def test_the_hook_of_the_retired_tool_is_replaced_for_good(project):
    hook = project.repo / ".git/hooks/commit-msg"
    saved = hook.with_name("commit-msg.before-ship")
    retired = "#!/bin/sh\n# installed by ship-loop plan-guard\necho retired >&2\nexit 1\n"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(retired)
    hook.chmod(0o755)
    project.start()
    assert plain(project)[0] == 1 and not saved.exists()
    project.git("switch", "-q", "-c", "elsewhere")
    assert plain(project) == (0, "")
    # The version before this one kept it, and had its mark in its own hook.
    ours = hook.read_text()
    hook.write_text(ours.replace("tool=", "# installed by ship-loop plan-guard\ntool=", 1))
    saved.write_text(retired)
    saved.chmod(0o755)
    assert plain(project)[0] == 1
    project.ship("status")
    assert hook.read_text() == ours and not saved.exists() and plain(project) == (0, "")


def test_a_hook_folder_of_the_project_is_left_alone(project):
    project.git("config", "core.hooksPath", "hooks")
    project.start()
    assert not (project.repo / "hooks").exists() and not (project.repo / ".git/hooks/commit-msg").exists()
    done = subprocess.run(project.command("status"), cwd=project.repo, env=project.env, capture_output=True, text=True)
    assert "core.hooksPath is hooks" in done.stdout


def test_a_stopped_commit_ends_its_check(project):
    project.settings(check="echo $$ > ../child; sleep 60")
    project.commit("settings")
    project.start()
    ready(project)
    process = begin(project, "commit", "U1", "--message-file", project.message())
    child = project.root / "units/child"
    wait_for(lambda: child.exists() and child.read_text().strip())
    process.send_signal(signal.SIGTERM)
    assert process.wait() == 143 and ended(child.read_text().strip()) and not project.events("check_run")


@pytest.mark.parametrize("args", [[], ["U1", "U2"], ["U1", "--lead"], ["--lead", "x"], ["U1", "--reason", "x"], ["--lead", "--reason", "x"]])
def test_wrong_use_of_commit_is_explained(project, args):
    project.start()
    assert project.ship("commit", *args, "--message-file", project.message(), code=2)["next"] == "ship commit --help"


def test_a_hook_that_is_not_executable_counts_as_missing(project):
    project.env["SHIP_STATE"] = str(project.root / "sta te's")  # the hook has to quote it
    project.ship("start", "plan.md")
    hook = project.repo / ".git/hooks/commit-msg"
    assert hook.stat().st_mode & 0o777 == 0o755 and plain(project)[0] == 1
    hook.chmod(0o644)
    assert plain(project)[0] == 0
    project.ship("status")
    assert plain(project)[0] == 1 and not hook.with_name("commit-msg.before-ship").exists(), "ours is never kept as the one before"
    with mock.patch("os.replace", side_effect=OSError("full")):
        hook.unlink()
        project.ship("status")
    assert {p.name for p in hook.parent.glob("commit-msg*")} <= {"commit-msg.sample"}, "whole and executable, or not at all"


# What happens while a check runs


@pytest.fixture
def checking(project):
    """A commit of U1, which adds `a`, whose check waits until `finish` lets it go on. Returns the exit code and what was said."""
    project.settings(check="touch ../began; while [ ! -e ../go ]; do sleep 0.02; done")
    project.commit("settings", {"b": "old\n"})
    project.start()
    ready(project, a="new\n", b="new\n")
    process = begin(project, "commit", "U1", "--message-file", project.message())
    wait_for((project.root / "units/began").exists)

    def finish():
        (project.root / "units/go").touch()
        return process.communicate()[1], process.returncode

    return finish


def test_a_unit_set_aside_during_its_check_is_not_committed(project, checking):
    project.ship("review", "U1", "--exit", "set-aside", "--reason", "the owner has to choose")
    said, code = checking()
    assert code == 2 and "U1 is not open" in said and project.git("log", "-1", "--format=%s") == "settings"


def test_an_area_that_fails_during_the_check_holds_the_commit(project):
    project.settings(check="touch ../began; while [ ! -e ../go ]; do sleep 0.02; done")
    project.commit("settings")
    project.start()
    project.finish("U1")
    project.finish("U2")
    ready(project, "U3")
    process = begin(project, "commit", "U3", "--message-file", project.message())
    wait_for((project.root / "units/began").exists)
    tip = project.git("rev-parse", "main")
    failed = {"scope": "area", "area": "orders", "commit": tip, "tree": "t", "ok": False}
    project.append({"event": "check_run", **failed, "seconds": 1, "postponed": [], "covers": [], "log": "l"})
    (project.root / "units/go").touch()
    said = process.communicate()[1]
    assert process.returncode == 1 and "waits for area orders" in said and project.git("rev-parse", "main") == tip


def test_an_ignored_file_that_appears_during_the_check_is_not_overwritten(project):
    project.settings(check="touch ../began; while [ ! -e ../go ]; do sleep 0.02; done")
    project.commit("settings", {".gitignore": "*.local\n"})
    project.start()
    path = project.open()
    (path / "my.local").write_text("the unit's\n")
    project.git("add", "-f", "my.local", cwd=path)
    project.review("U1")
    process = begin(project, "commit", "U1", "--message-file", project.message())
    wait_for((project.root / "units/began").exists)
    (project.repo / "my.local").write_text("the lead's\n")
    (project.root / "units/go").touch()
    assert "main could not be moved" in process.communicate()[1] and process.returncode == 1
    assert (project.repo / "my.local").read_text() == "the lead's\n"


def test_a_branch_that_moved_during_the_check_is_not_moved_back(project, checking):
    other = project.commit("without ship")  # it holds nothing, so the tree is the one that was checked, on top of another commit
    said, code = checking()
    assert code == 1 and "main could not be moved" in said and project.git("rev-parse", "main") == other
    project.land()
    assert [e["parent"] == other for e in project.events("check_run")] == [False, True]


def test_an_edit_made_during_the_check_is_kept_and_the_check_not_repeated(project, checking):
    (project.repo / "b").write_text("mine\n")
    said, code = checking()
    assert code == 1 and "could not be moved" in said and (project.repo / "b").read_text() == "mine\n" and not (project.repo / "a").exists()
    project.git("checkout", "b")
    project.land()
    assert len(project.events("check_run")) == 1


def test_an_ignored_file_is_never_overwritten(project):
    project.commit("start", {".gitignore": "*.local\n", "page": "x\n"})
    project.start()
    path = project.open(page="y\n")
    (path / "my.local").write_text("the unit's\n")
    project.git("add", "-f", "my.local", cwd=path)
    project.review("U1")
    (project.repo / "my.local").write_text("the lead's\n")
    assert project.land(code=1)["files"] == ["my.local"] and (project.repo / "my.local").read_text() == "the lead's\n"
    # The other way round: the branch gets a file that the unit's checkout has as an ignored one.
    path = ready(project, "U4")
    (path / "my.local").write_text("the builder's\n")
    project.git("add", "-f", "my.local")
    project.commit("meanwhile")
    assert "my.local" in project.land("U4", code=2)["message"] and (path / "my.local").read_text() == "the builder's\n"


def test_a_unit_cannot_break_the_settings_or_the_plan(project):
    project.start()
    path = project.open()
    (path / "ship.toml").write_text("branch = 1\n")
    project.review("U1")
    assert "`branch` must be" in project.land(code=2)["message"]
    project.git("checkout", "ship.toml", cwd=path)
    (path / "plan.md").unlink()
    project.review("U1")
    assert "could not be built" in project.land(code=1)["message"]


def test_a_commit_gives_its_check_the_deadline_of_the_settings(project):
    import record

    project.settings(check_minutes=1)
    project.commit("settings")
    project.start()
    ready(project)
    with mock.patch.object(record, "run_command", return_value=(None, 60.0)) as called:
        assert "still running after 1 minutes" in project.land(code=3)["message"]
    assert called.call_args.args[-1] == 60 and project.events("check_run")[0]["ok"] is False
