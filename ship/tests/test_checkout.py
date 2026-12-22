import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest


def wait_for(condition):
    end = time.monotonic() + 20
    while not condition():
        assert time.monotonic() < end, "waited too long"
        time.sleep(0.02)


def test_opening_a_unit_twice_returns_the_same_checkout(project):
    project.start()
    first = project.ship("next", "U1")
    (Path(first["checkout"]) / "work").write_text("half done")
    assert project.ship("next", "U1") == first
    assert (Path(first["checkout"]) / "work").exists()
    assert len(project.events("unit_opened")) == 1
    assert "Write the table." in first["text"]
    assert first["requirements"]["R1"].endswith("one order survives a restart.") and first["requirements"]["R9"] is None


def test_the_unit_text_and_requirements_are_printed(project):
    project.start()
    done = subprocess.run(project.command("next", "U1"), cwd=project.repo, env=project.env, capture_output=True, text=True)
    assert "### U1. Store an order" in done.stdout and "R1. Orders" in done.stdout and "R2. Prices" not in done.stdout
    assert "R9: not described in this plan" in done.stdout


def test_two_agents_opening_units_at_once(project):
    project.settings(open_units=1, setup="sleep 0.2")
    project.commit("settings")
    project.start()
    options = {"cwd": project.repo, "env": project.env, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    codes = sorted(p.wait() for p in [subprocess.Popen(project.command("next", unit), **options) for unit in ("U1", "U4")])
    assert codes == [0, 1] and len(project.events("unit_opened")) == 1
    codes = [p.wait() for p in [subprocess.Popen(project.command("next", project.events()[-1]["unit"]), **options) for _ in range(2)]]
    assert codes == [0, 0] and len(project.events("unit_opened")) == 1


def test_a_failed_setup_does_not_block_a_retry(project):
    project.settings(setup="echo no oven; touch made; test -e ../oven")
    project.commit("settings")
    project.start()
    failed = project.ship("next", "U1", code=2)
    assert "no oven" in failed["message"] and failed["next"] == "ship --run %s next U1" % project.run
    assert not list((project.root / "units").iterdir()) and not project.events("unit_opened")
    (project.root / "units/oven").touch()
    project.ship("next", "U1")


def test_two_runs_with_the_same_name_never_share_a_checkout(project):
    """Two state folders do not know of each other, so both name their run alike."""
    project.start()
    first = Path(project.ship("next", "U1")["checkout"])
    (first / "work").write_text("mine")
    project.env["SHIP_STATE"] = str(project.root / "state2")
    assert project.ship("start", "plan.md")["run"] == project.run
    second = Path(project.ship("next", "U1")["checkout"])
    assert first != second and (first / "work").read_text() == "mine"


def test_a_retry_waits_for_the_setup_a_killed_ship_left_running(project):
    project.settings(setup="echo $$ >> ../started; while [ ! -e ../go ]; do sleep 0.02; done; echo setup > made")
    project.commit("settings")
    project.start()
    quiet = {"cwd": project.repo, "env": project.env, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    started = project.root / "units/started"
    killed = subprocess.Popen(project.command("next", "U1"), **quiet)
    wait_for(started.exists)
    killed.kill()
    killed.wait()
    retry = subprocess.Popen(project.command("next", "U1"), **quiet)
    time.sleep(0.5)
    assert retry.poll() is None and len(started.read_text().splitlines()) == 1
    (project.root / "units/go").touch()
    assert retry.wait() == 0
    first, second = (Path(e["checkout"]) for e in project.events("checkout_added"))
    assert not first.exists(), "what the killed attempt left is removed"
    assert project.events("unit_opened")[0]["checkout"] == str(second) and (second / "made").exists()


def test_a_check_outliving_its_ship_still_counts_as_running(project):
    project.settings(check_area="touch ../began; while [ ! -e ../go ]; do sleep 0.02; done")
    project.commit("settings")
    project.start()
    project.finish("U1")
    quiet = {"cwd": project.repo, "env": project.env, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    killed = subprocess.Popen(project.command("area", "orders"), **quiet)
    wait_for((project.root / "units/began").exists)
    killed.kill()
    killed.wait()
    assert "is running" in project.ship("status")["to_do"][0]["what"]
    assert "already running" in project.ship("area", "orders", code=2)["message"]
    (project.root / "units/go").touch()
    wait_for(lambda: "is running" not in project.ship("status")["to_do"][0]["what"])
    project.ship("area", "orders")
    assert not list((project.root / "units").glob("*-check-*"))


def test_a_server_left_running_by_setup_does_not_hold_the_lock(project):
    project.settings(setup="sleep 20 & echo $! > ../server", open_units=2)
    project.commit("settings")
    project.start()
    began = time.monotonic()
    project.ship("next", "U1")
    project.ship("next", "U4")
    assert time.monotonic() - began < 10
    os.kill(int((project.root / "units/server").read_text()), signal.SIGTERM)


def while_setup_waits(project, *commands):
    """Open U1 with a setup that waits, queue the commands behind it, change the plan or version, then let go."""
    project.settings(setup="touch ../began; while [ ! -e ../go ]; do sleep 0.02; done")
    project.commit("settings")
    project.start()
    options = {"cwd": project.repo, "env": project.env, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "text": True}
    waiting = [subprocess.Popen(project.command("next", "U1"), **options)]
    wait_for((project.root / "units/began").exists)
    for command in commands:
        waiting.append(subprocess.Popen(project.command(*command), **options))
        assert "Waiting for it" in waiting[-1].stderr.readline()
    yield
    (project.root / "units/go").touch()
    yield [(p.communicate(), p.returncode) for p in waiting]


@pytest.mark.parametrize(
    ("change", "code", "says"),
    [("**Dependencies:** none|**Dependencies:** U4", 1, "wait for each other"), ("### U4. Print a menu|### U5. Print a menu", 2, "no unit U4")],
)
def test_a_waiting_opening_looks_at_the_plan_again(project, change, code, says):
    steps = while_setup_waits(project, ["next", "U4"])
    next(steps)
    project.commit("plan", {"plan.md": (project.repo / "plan.md").read_text().replace(*change.split("|"))})
    _, ((_, error), returned) = next(steps)
    assert returned == code and says in error
    assert [e["unit"] for e in project.events("unit_opened")] == ["U1"]


def test_a_waiting_opening_is_handed_to_the_version_the_run_moved_to(project):
    project.install("v2")
    steps = while_setup_waits(project, ["next", "U4"])
    next(steps)
    project.append({"event": "upgraded", "from": "dev", "to": "v2"})
    _, ((output, _), _) = next(steps)
    assert output == "v2 next U4\n" and len(project.events("unit_opened")) == 1


def test_closing_waits_for_an_opening(project):
    steps = while_setup_waits(project, ["--json", "status", "--close", "done"])
    next(steps)
    _, ((output, _), returned) = next(steps)
    assert returned == 0 and json.loads(output)["unfinished"] == ["U1"]
    assert [e["event"] for e in project.events()][-2:] == ["unit_opened", "run_closed"]


def test_each_build_sets_up_its_units_from_its_own_checkout(project):
    """Two builds of one repository, each with its own database server named in a file outside git."""
    project.settings(setup='cp "$SHIP_SOURCE/stack.local" .')
    project.commit("settings", {".gitignore": "stack.local\n"})
    second = project.root / "second"
    project.git("worktree", "add", "-q", "-b", "other", str(second))
    (project.repo / "stack.local").write_text("server one")
    (second / "stack.local").write_text("server two")
    runs = [project.start(), project.ship("start", "plan.md", "--branch", "other", cwd=second)["run"]]
    opened = [Path(project.ship("--run", run, "next", "U1")["checkout"]) for run in runs]
    assert [(path / "stack.local").read_text() for path in opened] == ["server one", "server two"]


def test_a_finished_checkout_goes_only_when_it_holds_no_work(project):
    project.settings(open_units=3)
    project.commit("settings")
    project.start()
    clean, edited = (Path(project.ship("next", unit)["checkout"]) for unit in ("U1", "U4"))
    (edited / "note").write_text("keep me")
    project.finish("U1")
    project.finish("U4")
    project.ship("next", "U2")
    assert not clean.exists() and (edited / "note").exists()
    assert str(edited) in str(project.ship("status")["to_do"])
    (edited / "note").unlink()
    project.git("commit", "-q", "--no-verify", "--allow-empty", "-m", "own work", cwd=edited)
    project.ship("next", "U3")
    assert edited.exists(), "a commit that is only in this checkout is work too"


def test_a_unit_set_aside_frees_its_place_and_comes_back_with_its_work(project):
    project.settings(open_units=1)
    project.commit("settings")
    project.start()
    path = Path(project.ship("next", "U1")["checkout"])
    (path / "work").write_text("half done")
    assert "1 units are open" in project.ship("next", "U4", code=1)["message"]
    assert project.ship("next")["room"] == 0
    project.append({"event": "exit_chosen", "unit": "U1", "exit": "set-aside", "reason": "no flour"})
    listed = project.ship("next")
    assert (listed["can_start"], listed["set_aside"], listed["open"]) == (["U4"], ["U1"], [])
    assert project.ship("next", "U1")["checkout"] == str(path) and (path / "work").exists()
    assert project.ship("next")["open"] == ["U1"]


def test_an_area_check_sees_the_commit_not_the_lead_s_edits(project):
    project.settings(check_area="test ! -e unsaved && pwd")
    project.commit("settings")
    project.start()
    project.finish("U1")
    (project.repo / "unsaved").touch()
    passed = project.ship("area", "orders")
    assert Path(passed["log"]).read_text().strip().rpartition("-")[0].endswith("-check")
    assert not list((project.root / "units").iterdir())


def test_a_stopped_area_check_ends_its_command_and_can_be_repeated(project):
    project.settings(check_area="touch ../began; sleep 60 & echo $! > ../child; wait")
    project.commit("settings")
    project.start()
    project.finish("U1")
    process = subprocess.Popen(project.command("area", "orders"), cwd=project.repo, env=project.env, stderr=subprocess.DEVNULL)
    child = project.root / "units/child"
    while not (child.exists() and child.read_text().strip()):
        time.sleep(0.02)
    assert "already running" in project.ship("area", "orders", code=2)["message"]
    assert "is running" in project.ship("status")["to_do"][0]["what"]
    process.send_signal(signal.SIGTERM)
    assert process.wait() == 143
    state = Path("/proc/%s/stat" % child.read_text().strip())
    assert not state.exists() or state.read_text().split()[2] == "Z"
    assert not project.events("check_run") and not list((project.root / "units").glob("*-check-*"))


def test_ignored_files_go_with_the_checkout_and_the_builder_is_told(project):
    project.commit("settings", {".gitignore": "draft\n"})
    project.start()
    done = subprocess.run(project.command("next", "U1"), cwd=project.repo, env=project.env, capture_output=True, text=True)
    assert "deleted, with every file that git ignores" in done.stdout
    path = Path(project.events("unit_opened")[0]["checkout"])
    (path / "draft").touch()
    project.finish("U1")
    project.ship("next", "U4")
    assert not path.exists()


def test_a_relative_state_folder_reaches_the_checks_as_an_absolute_one(project):
    project.settings(check_area='test -f "$SHIP_POSTPONED_IN" && case "$SHIP_STATE" in /*) ;; *) exit 1;; esac')
    project.commit("settings", {".gitignore": ".state\n"})
    project.env["SHIP_STATE"] = ".state"
    project.ship("start", "plan.md")
    project.finish("U1")
    project.ship("area", "orders")


def test_status_says_when_the_plan_on_disk_is_not_the_committed_one(project):
    project.start()
    assert "not committed" not in project.ship("next")["message"]
    with (project.repo / "plan.md").open("a") as out:
        out.write("\n### U5. Sweep\n")
    assert "changes that are not committed" in project.ship("next")["message"]


def test_calls_from_a_git_hook_use_the_right_repository(project):
    project.start()
    project.env["GIT_DIR"] = str(project.root / "elsewhere")
    assert project.ship("next")["can_start"] == ["U1", "U4"]


def test_a_unit_set_aside_without_work_gets_a_new_checkout(project):
    project.start()
    path = Path(project.ship("next", "U1")["checkout"])
    project.append({"event": "exit_chosen", "unit": "U1", "exit": "set-aside", "reason": "no flour"})
    assert (Path(project.ship("next", "U1")["checkout"]) / "plan.md").exists() and not path.exists()


def test_a_checkout_deleted_by_hand_is_made_again(project):
    project.start()
    path = Path(project.ship("next", "U1")["checkout"])
    shutil.rmtree(path)
    assert (Path(project.ship("next", "U1")["checkout"]) / "plan.md").exists()
