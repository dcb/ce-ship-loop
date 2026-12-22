import json
import shlex
import subprocess

import pytest
import record


def finish_everything(project):
    for unit in ("U1", "U2", "U3", "U4"):
        project.finish(unit)
    for area in ("orders", "shop", "print"):
        project.ship("area", area)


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
    assert failed["next"] == "ship --run %s status" % project.run and "ship --run %s area orders" % project.run in failed["message"]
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

    def finish(unit, *lines):
        project.finish(unit)
        project.checked(project.tree(), "replaced by the next check", unit=unit, parent="HEAD~")
        project.checked(project.tree(), *lines, unit=unit, parent="HEAD~")

    project.checked("f" * 40, "of a tree that was never committed", unit="U1")
    finish("U1", "slow orders", "shared")
    finish("U4", "slow menu")
    project.commit("lead", {"notes": "x"})
    project.checked(project.tree(), "lead's own", scope="lead", parent="HEAD~")
    assert project.ship("status")["postponed"] == ["slow orders", "shared", "slow menu", "lead's own"]
    assert project.ship("area", "orders")["postponed"] == ["slow orders", "shared", "lead's own"]
    assert seen.read_text().splitlines() == ["slow orders", "shared", "lead's own", first]
    assert project.ship("status")["postponed"] == ["slow menu"]
    finish("U2", "shared")
    status = project.ship("status")
    assert status["postponed"] == ["slow menu", "shared"], "the same test, postponed again by a later unit"
    assert status["areas"]["orders"] == "due"
    assert status["minutes"] >= 9.0


def test_an_area_check_does_not_settle_tests_of_a_later_commit(project):
    project.start()
    project.finish("U1")
    (project.repo / "notes").write_text("x")
    project.checked(project.tree(), "slow", scope="lead")
    assert project.ship("area", "orders")["postponed"] == []
    project.commit("lead")
    assert project.ship("status")["postponed"] == ["slow"]
    assert project.ship("area", "orders")["postponed"] == ["slow"]
    assert project.ship("status")["postponed"] == []


def test_commits_with_the_same_tree_owe_their_own_tests(project):
    project.start()
    for text, lines in (("a", ["slow 1"]), ("b", []), ("a", ["slow 2"]), ("b", []), ("a", [])):
        (project.repo / "notes").write_text(text)
        project.checked(project.tree(), *lines, scope="lead")
        project.commit("lead")
    assert project.ship("status")["postponed"] == ["slow 1", "slow 2"]


def test_an_area_check_does_not_settle_tests_of_a_coming_revert(project):
    project.start()
    project.finish("U1")
    for text in "ab":
        project.commit("lead", {"notes": text})
    (project.repo / "notes").write_text("a")
    project.checked(project.tree(), "slow", scope="lead")
    assert project.ship("area", "orders")["postponed"] == []
    project.commit("revert")
    assert project.ship("status")["postponed"] == ["slow"]


def test_a_check_is_one_event_so_a_crash_cannot_forget_half_of_it(project):
    project.settings(check_area="false")
    project.commit("settings")
    project.start()
    project.finish("U1")
    before = len(project.events())
    project.ship("area", "orders", code=3)
    added = [e for e in project.events()[before:] if e["event"] != "checkout_added"]
    assert [(e["event"], e["scope"], e["area"], e["ok"]) for e in added] == [("check_run", "area", "orders", False)]
    assert added[0]["commit"] == project.git("rev-parse", "HEAD")
    assert project.ship("status")["areas"]["orders"] == "failed"


def without(project, *units):
    parts = (project.repo / "plan.md").read_text().split("\n### ")
    project.commit("smaller plan", {"plan.md": "\n### ".join(p for p in parts if p.split(".")[0] not in units)})


def test_an_open_unit_gone_from_the_plan_stays_open(project):
    project.settings(open_units=1)
    project.commit("settings")
    project.start()
    project.install("v2")
    checkout = project.ship("next", "U4")["checkout"]
    without(project, "U4")
    status = project.ship("status")
    assert [(u["unit"], u["title"], u["checkout"]) for u in status["units"]] == [("U4", "(no longer in the plan)", checkout)]
    assert "U4 is open but no longer in the plan" in status["to_do"][0]["what"]
    assert "U4 still open" in project.ship("upgrade", "v2", code=1)["message"]
    assert project.ship("next")["room"] == 0
    project.append({"event": "exit_chosen", "unit": "U4", "exit": "set-aside", "reason": "no paper"})
    assert project.ship("next")["room"] == 1
    assert project.ship("status")["units"][0]["reason"] == "no paper"
    project.ship("upgrade", "v2")


def test_the_step_waits_for_an_open_unit_gone_from_the_plan(project):
    project.start()
    project.ship("next", "U4")
    without(project, "U4")
    for unit in ("U1", "U2", "U3"):
        project.finish(unit)
    for area in ("orders", "shop"):
        project.ship("area", area)
    assert "U4 not committed" in project.ship("area", "--step", code=1)["message"]


def test_postponed_tests_of_a_unit_gone_from_the_plan_are_still_owed(project):
    project.settings(check_step='cp "$SHIP_POSTPONED_IN" "%s"' % (project.root / "seen"))
    project.commit("settings")
    project.start()
    finish_everything(project)
    project.finish("U4")
    project.checked(project.tree(), "slow", unit="U4", parent="HEAD~")
    without(project, "U4")
    assert project.ship("status")["postponed"] == ["slow"]
    project.ship("area", "--step")
    assert (project.root / "seen").read_text() == "slow\n"


def test_the_step_waits_until_every_area_passed(project):
    project.settings(check_area='test "$SHIP_AREA" != shop -o -e fixed')
    project.commit("settings")
    project.start()
    for unit in ("U1", "U2", "U3", "U4"):
        project.finish(unit)
    assert not any("--step" in (s["command"] or "") for s in project.ship("status")["to_do"])
    assert "orders, shop, print has not passed" in project.ship("area", "--step", code=1)["message"]
    project.ship("area", "orders")
    project.ship("area", "print")
    project.ship("area", "shop", code=3)
    assert not any("--step" in (s["command"] or "") for s in project.ship("status")["to_do"])
    without(project, "U3")  # taking the area out of the plan does not make its failure good
    status = project.ship("status")
    assert status["areas"]["shop"] == "failed" and "no longer in the plan" in status["to_do"][0]["what"]
    assert "area shop" in project.ship("area", "--step", code=1)["message"]
    project.git("revert", "--no-edit", "HEAD")
    project.commit("fix", {"fixed": ""})
    project.ship("area", "shop")
    assert project.ship("status")["to_do"][-1]["command"].endswith("area --step")
    project.ship("area", "--step")
    assert project.events("run_closed")


def test_the_step_check_needs_every_unit_and_closes_the_run(project):
    project.start()
    assert "U1, U2, U3, U4" in project.ship("area", "--step", code=1)["message"]
    finish_everything(project)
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
    assert project.events("check_run") == []


@pytest.mark.parametrize("cut", ['{"seq": 2, "event": "unit_op', '{"seq": 2, "at": "x", "event": "note"}'])
def test_a_record_cut_short_resumes_with_its_last_complete_entry(project, cut):
    project.start()
    with project.record.open("a") as out:
        out.write(cut)
    before = project.ship("status")
    project.ship("next", "U1")
    events = project.events()
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    assert events[-1]["event"] == "unit_opened" and len(events) == (4 if cut.endswith("}") else 3)
    assert before["done"] == project.ship("status")["done"]


def test_damage_before_the_last_line_is_reported(project):
    project.start()
    project.record.write_text("{broken\n" + project.record.read_text())
    assert "Line 1 of" in project.ship("status", code=2)["message"]


def test_a_new_session_sees_the_same_units_and_findings(project):
    project.start()
    checkout = project.ship("next", "U1")["checkout"]

    def review(number, role, findings, earlier=()):
        name = "r%d-%s.json" % (number, role)
        (project.record.parent / name).write_text(json.dumps({"read": [], "findings": findings, "earlier": list(earlier)}))
        project.append({"event": "review_submitted", "unit": "U1", "review": number, "role": role, "result": name, "blocking": 1})

    def finding(title, blocks):
        return {"title": title, "where": "a.py:1", "blocks": blocks, "failure": "f", "fix": "x", "from_fix": False}

    review(1, "lead", [finding("minor", None), finding("loses an order", "data"), finding("still wrong", "requirement")])
    review(2, "lead", [], [{"id": "R1-lead-2", "closed": True, "why": "w"}, {"id": "R1-lead-3", "closed": False, "why": "w"}])
    status = project.ship("status")
    assert status == project.ship("status", cwd=checkout)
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
    assert refused["next"] is None and len(refused["commands"]) == 2
    for command, run in zip(refused["commands"], sorted([first, second])):
        assert "\n  %s\n" % command in refused["message"] + "\n"  # on a line of its own, to copy
        assert project.ship(*[w for w in shlex.split(command)[1:] if w != "--json"])["run"] == run
    assert project.ship("--run", second, "status")["branch"] == "other"
    project.ship("--run", second, "status", "--close", "a trial")
    assert project.ship("status")["run"] == first


def test_an_upgrade_waits_for_open_units_and_later_calls_use_the_new_version(project):
    project.start()
    project.install("v2")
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
    project.settings(check_step='git -C "%s" commit -q --no-verify --allow-empty -m late' % project.repo)
    project.commit("settings")
    project.start()
    finish_everything(project)
    assert "stays as it is" in project.ship("area", "--step")["message"]
    assert project.events("run_closed") == []
    assert project.ship("status")["to_do"][-1]["command"].endswith("area --step")


@pytest.mark.parametrize("content", [None, b"branch = \"ma\xefn\"\n", b"branch = main\n", b"branch = \"main\"\n"])
def test_settings_that_cannot_be_used_say_what_to_do(project, content):
    path = project.repo / "ship.toml"
    path.unlink() if content is None else path.write_bytes(content)
    refused = project.ship("start", "plan.md", code=2)
    assert "ship.toml" in refused["message"] and "commit it" in refused["message"] and refused["next"] is None


def test_an_area_named_like_an_option_can_be_checked_as_suggested(project):
    project.commit("plan", {"plan.md": "### U1. A\n**Area:** -example\n"})
    project.start()
    project.finish("U1")
    suggested = shlex.split(project.ship("status")["next"])
    assert suggested[-2:] == ["--", "-example"]
    project.ship(*suggested[1:])


def test_a_missing_version_names_the_commands_that_help(project):
    project.start()
    project.install("v2")
    project.append({"event": "upgraded", "from": "dev", "to": "v1"})
    refused = project.ship("status", code=2)
    assert "\n  ship --run %s upgrade v2" % project.run in refused["message"] and refused["next"] is None
    project.append({"event": "unit_opened", "unit": "U1", "checkout": "gone", "base": "HEAD"})
    assert project.ship("status", code=2)["message"].endswith("Install it.")  # an open unit rules out an upgrade


def test_a_run_name_never_reads_as_an_option(project):
    project.git("branch", "+test")
    run = project.start("--branch", "+test")
    assert run.startswith("test-") and project.ship("--run", run, "status")["run"] == run
