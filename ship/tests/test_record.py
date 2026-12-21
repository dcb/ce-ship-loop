import json
import signal
import subprocess
import time

import pytest
import record


def test_units_committed_before_the_start_do_not_count(project):
    project.finish("U1")
    project.finish("U2")
    base = project.git("rev-parse", "HEAD")
    project.finish("U1")
    project.start("--base", base)
    listed = project.ship("next")
    assert listed["done"] == ["U1"]
    assert listed["can_start"] == ["U2", "U3", "U4"]


def test_a_unit_waits_for_a_commit_or_a_contract(project):
    project.start()
    listed = project.ship("next")
    assert listed["can_start"] == ["U1", "U4"]
    assert listed["waiting"]["U2"] == "waits for U1 to be committed"
    refused = project.ship("next", "U2", code=1)
    assert "U2 waits for U1" in refused["message"] and refused["next"] == "ship --run %s next" % project.run
    project.finish("U1", "Plan-Contract")
    listed = project.ship("next")
    assert listed["can_start"] == ["U1", "U2", "U3", "U4"] and listed["done"] == []


def test_a_failed_area_check_holds_dependents_until_it_passes(project):
    project.settings(check_area="test ! -e broken")
    project.commit("settings", {"broken": ""})
    project.start()
    project.finish("U1")
    assert "U3" in project.ship("next")["can_start"]
    project.finish("U2")
    failed = project.ship("area", "orders", code=3)
    assert failed["next"] == "ship --run %s area orders" % project.run
    listed = project.ship("next")
    assert listed["can_start"] == ["U4"] and "area orders" in listed["waiting"]["U3"]
    assert "area orders" in project.ship("next", "U3", code=1)["message"]
    assert "Add a unit in that area" in project.ship("status")["to_do"][0]["what"]

    # The unit that repairs an area belongs to it, so the failure must not hold it.
    text = (project.repo / "plan.md").read_text() + "\n### U5. Repair\n**Area:** orders\n**Dependencies:** U2\n"
    project.commit("plan the repair", {"plan.md": text})
    assert "U5" in project.ship("next")["can_start"]
    (project.repo / "broken").unlink()
    project.finish("U5")
    assert project.ship("status")["to_do"][0]["command"] == "ship --run %s area orders" % project.run
    assert "U3" in project.ship("next")["waiting"]
    project.ship("area", "orders")
    assert "U3" in project.ship("next")["can_start"]
    assert project.ship("status")["areas"]["orders"] == "passed"


def test_postponed_tests_go_to_the_area_check_and_then_leave_the_list(project):
    seen = project.root / "seen"
    project.settings(check_area='test "$SHIP_AREA" = orders && cat "$SHIP_POSTPONED_IN" > "%s"; git rev-parse "$SHIP_BASE" >> "%s"' % (seen, seen))
    first = project.commit("settings")
    project.start()

    def check(unit, *lines, scope="unit"):
        of = {"unit": unit} if unit else {}
        project.append({"event": "check_run", "scope": scope, **of, "tree": "t", "ok": True, "seconds": 90, "postponed": list(lines), "log": "l"})

    check("U1", "first try")
    check("U1", "slow orders", "shared")
    project.finish("U1")
    check("U4", "slow menu")
    project.finish("U4")
    check(None, "lead's own", scope="lead")
    check("U3", "not committed")
    assert project.ship("status")["postponed"] == ["slow orders", "shared", "slow menu", "lead's own"]
    assert project.ship("area", "orders")["postponed"] == ["slow orders", "shared", "lead's own"]
    assert seen.read_text().splitlines() == ["slow orders", "shared", "lead's own", first]
    assert project.ship("status")["postponed"] == ["slow menu"]
    check("U2", "shared")
    project.finish("U2")
    status = project.ship("status")
    assert status["postponed"] == ["slow menu", "shared"], "the same test, postponed again by a later unit"
    assert status["areas"]["orders"] == "due"
    assert status["minutes"] >= 9.0


def test_the_step_check_needs_every_unit_and_closes_the_run(project):
    project.start()
    assert "U1, U2, U3, U4" in project.ship("area", "--step", code=2)["message"]
    for unit in ("U1", "U2", "U3", "U4"):
        project.finish(unit)
    assert project.ship("status")["to_do"][-1]["command"].endswith("area --step")
    project.ship("area", "--step")
    assert project.events("run_closed")[0]["reason"] == "the step check passed"
    assert "No run is open" in project.ship("status", code=2)["message"]
    assert project.ship("--run", project.run, "status")["closed"]
    assert "is closed" in project.ship("--run", project.run, "next", code=2)["message"]


def test_a_check_that_cannot_be_run_is_neither_pass_nor_failure(project):
    project.settings(check_area="no-such-command")
    project.commit("settings")
    project.start()
    project.finish("U1")
    assert "could not be run" in project.ship("area", "orders", code=2)["message"]
    assert project.events("area_checked") == project.events("check_run") == []


@pytest.mark.parametrize("cut", ['{"seq": 2, "event": "unit_op', '{"seq": 2, "at": "x", "event": "note"}'])
def test_a_record_cut_short_resumes_with_its_last_complete_entry(project, cut):
    project.start()
    with project.record.open("a") as out:
        out.write(cut)
    before = project.ship("status")
    project.ship("next", "U1")
    events = project.events()
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    assert events[-1]["event"] == "unit_opened" and len(events) == (3 if cut.endswith("}") else 2)
    assert before["done"] == project.ship("status")["done"]


def test_damage_before_the_last_line_is_reported(project):
    project.start()
    project.record.write_text("{broken\n" + project.record.read_text())
    assert "Line 1 of" in project.ship("status", code=2)["message"]


def test_a_new_session_sees_the_same_units_and_findings(project):
    project.start()
    project.ship("next", "U1")

    def review(number, role, findings, earlier=()):
        name = "r%d-%s.json" % (number, role)
        (project.record.parent / name).write_text(json.dumps({"read": [], "findings": findings, "earlier": list(earlier)}))
        project.append({"event": "review_submitted", "unit": "U1", "review": number, "role": role, "result": name, "blocking": 1})

    def finding(title, blocks):
        return {"title": title, "where": "a.py:1", "blocks": blocks, "failure": "f", "fix": "x", "from_fix": False}

    review(1, "lead", [finding("minor", None), finding("loses an order", "data"), finding("still wrong", "requirement")])
    review(2, "lead", [], [{"id": "R1-lead-2", "closed": True, "why": "w"}, {"id": "R1-lead-3", "closed": False, "why": "w"}])
    status = project.ship("status")
    assert status == project.ship("status", cwd=project.root / "units" / (project.run + "-U1"))
    unit = status["units"][0]
    assert (unit["unit"], unit["state"], unit["other_findings"]) == ("U1", "open", 1)
    assert [f["id"] for f in unit["blocking"]] == ["R1-lead-3"]


def test_two_processes_append_without_losing_or_mixing_entries(tmp_path):
    path = tmp_path / "record.jsonl"
    code = "import sys; sys.path.insert(0, %r); import record, pathlib\nfor n in range(40): record.append(pathlib.Path(%r), {'event': 'x', 'n': n})"
    command = ["python3", "-c", code % (record.__file__.rpartition("/")[0], str(path))]
    for process in [subprocess.Popen(command) for _ in range(3)]:
        assert process.wait() == 0
    assert [e["seq"] for e in record.read_events(path)] == list(range(1, 121))
    assert path.stat().st_mode & 0o077 == 0


def test_a_killed_process_leaves_no_lock(project):
    project.settings(setup="touch ../started; sleep 30")
    project.commit("settings")
    project.start()
    process = subprocess.Popen(project.command("next", "U1"), cwd=project.repo, env=project.env, stderr=subprocess.DEVNULL)
    while not (project.root / "units/started").exists():
        time.sleep(0.02)
    process.send_signal(signal.SIGKILL)
    process.wait()
    project.settings()
    project.commit("settings")
    began = time.monotonic()
    project.ship("next", "U1")
    assert time.monotonic() - began < 5


def test_settings_that_are_wrong_are_all_named(project):
    project.start()
    (project.repo / "ship.toml").write_text('branch = "main"\nchek = "x"\nopen_units = 0\n[specialists]\ncats = ["a"]\n')
    project.commit("settings")
    message = project.ship("next", code=2)["message"]
    assert all(word in message for word in ("`check`", "`chek`", "`open_units`", "`cats`"))


def test_several_runs_in_one_repository_must_be_named(project):
    first = project.start()
    assert first in project.ship("start", "plan.md", code=2)["message"]
    project.git("branch", "other")
    second = project.start("--branch", "other")
    refused = project.ship("status", code=2)
    assert first in refused["message"] and second in refused["message"]
    assert project.ship("--run", second, "status")["branch"] == "other"
    project.ship("--run", second, "status", "--close", "a trial")
    assert project.ship("status")["run"] == first


def test_an_upgrade_waits_for_open_units_and_later_calls_use_the_new_version(project):
    project.start()
    installed = project.root / ".local/share/ship/v2/ship"
    installed.mkdir(parents=True)
    (installed / "ship.py").write_text("import sys; print('v2', *sys.argv[1:])")
    assert "Installed: v2" in project.ship("upgrade", "v3", code=2)["message"]
    project.ship("next", "U1")
    assert "U1 still open" in project.ship("upgrade", "v2", code=1)["message"]
    project.finish("U1")
    assert project.ship("upgrade", "v2")["version"] == "v2"
    assert [(e["from"], e["to"]) for e in project.events("upgraded")] == [("dev", "v2")]
    done = subprocess.run(project.command("next"), cwd=project.repo, env=project.env, capture_output=True, text=True)
    assert done.stdout == "v2 next\n"


def test_wrong_use_is_answered_in_json_and_in_words(project):
    assert project.ship("nonsense", code=2)["next"] == "ship --help"
    project.start()
    done = subprocess.run(project.command("next", "U9"), cwd=project.repo, env=project.env, capture_output=True, text=True)
    assert (done.returncode, done.stdout) == (2, "") and done.stderr.splitlines()[-1] == "Next: ship --run %s next" % project.run


def test_a_step_check_overtaken_by_a_commit_does_not_close_the_run(project):
    project.settings(check_step='git -C "%s" commit -q --allow-empty -m late' % project.repo)
    project.commit("settings")
    project.start()
    for unit in ("U1", "U2", "U3", "U4"):
        project.finish(unit)
    assert "stays open" in project.ship("area", "--step")["message"]
    assert project.events("run_closed") == []
    assert project.ship("status")["to_do"][-1]["command"].endswith("area --step")
