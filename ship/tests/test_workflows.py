import json
from pathlib import Path

import pytest


def test_workflow_writer_can_resume_but_a_second_writer_cannot(project):
    project.start()
    opened = project.ship("--writer", "one", "next", "U1")
    checkout = Path(opened["checkout"])
    (checkout / "work.txt").write_text("keep this\n")
    assert project.ship("--writer", "one", "next", "U1")["checkout"] == str(checkout)
    assert project.ship("--writer", "two", "next", "U1", code=1)["occupied"]
    assert project.ship("next", "U1", code=1)["occupied"]
    assert project.ship("review", "U1", "--exit", "set-aside", "--reason", "takeover", code=1)["occupied"]
    project.ship("--writer", "one", "review", "U1", "--exit", "set-aside", "--reason", "handoff")
    assert project.ship("next")["room"] == 4
    assert project.ship("next", "U1")["checkout"] == str(checkout)
    assert (checkout / "work.txt").read_text() == "keep this\n"


def test_repeated_owner_park_keeps_the_answer_route_until_the_writer_reopens(project):
    project.start()
    writer = ("--writer", "one")
    opened = project.ship(*writer, "next", "U1")
    park = (*writer, "review", "U1", "--exit", "set-aside", "--reason", "approve", "--owner-wait", "look")
    project.ship(*park)
    project.ship(*park)
    assert len(project.events("exit_chosen")) == 1
    answer = project.root / "answer.json"
    words = "It's approved.\nKeep this wording."
    answer.write_text(json.dumps({"question": "look", "choice": "Approve", "reason": words, "answeredBy": "T3 Connect"}))
    project.ship(*writer, "next", "U1", "--owner-answer", str(answer))
    assert project.ship("next")["resume_owner"]["U1"] == {"writer": "one", "wait": "look"}
    assert project.events("owner_answer")[0]["reason"] == words
    assert project.ship(*writer, "next", "U1")["checkout"] == opened["checkout"]


def test_a_coordinator_can_release_a_stopped_builder_checkout(project):
    project.start()
    opened = project.ship("--writer", "one", "next", "U1")
    project.ship("--writer", "one", "review", "U1", "--exit", "set-aside", "--reason", "Builder may still be active.")
    assert project.ship("--writer", "two", "next", "U1", code=1)["occupied"]
    assert project.ship("next", "U1", "--builder-stopped", "Verified stopped")["checkout"] == opened["checkout"]
    assert project.events("exit_chosen")[-1]["builder_stopped"]


def test_review_resume_reuses_ticket_until_the_reviewer_submits(project):
    project.start()
    path = Path(project.ship("--writer", "one", "next", "U1")["checkout"])
    (path / "work.txt").write_text("candidate\n")
    asked = ("--writer", "one", "review", "U1", "--ticket", "request")
    issued = project.ship(*asked)
    reviewer, = issued["reviewers"]
    assert "key" not in reviewer and project.ship(*asked)["reviewers"][0]["key_file"] == reviewer["key_file"]
    key = Path(reviewer["key_file"])
    assert key.stat().st_mode & 0o777 == 0o600
    result = project.root / "result"
    result.write_text('{"read":["work.txt"],"findings":[]}')
    project.ship("submit", "--key-file", str(key), str(result))
    assert key.exists() and project.ship(*asked)["reviewers"] == []
    assert project.ship("status", "U1")["pending"] == {}
    assert len(project.events("review_asked")) == 1
    project.ship("--writer", "one", "commit", "U1", "--message-file", project.message())
    assert not key.exists()


def test_quick_check_measures_the_candidate_and_pictures_cannot_approve_another_tree(project):
    project.settings(max_lines=2, check_review="grep -qx ready work.txt")
    project.commit("settings")
    project.start()
    path = Path(project.ship("--writer", "one", "next", "U1")["checkout"])
    work = path / "work.txt"
    check = ("--writer", "one", "review", "U1", "--check")
    work.write_text("one\ntwo\nthree\n")
    assert project.ship(*check, code=1)["lines"] == 3
    work.write_text("wrong\n")
    project.ship(*check, code=3)
    work.write_text("ready\n")
    approved = project.ship(*check)["integrated"]
    work.write_text("changed\n")
    project.ship("--writer", "one", "review", "U1", "--ticket", "request", "--tree", approved, code=1)
    clean = project.ship("--writer", "one", "review", "U1", "--ticket", "request")
    project.submit({"key": Path(clean["reviewers"][0]["key_file"]).read_text().strip()})
    message = project.root / "msg"
    message.write_text("A change\n")
    refused = project.ship("--writer", "one", "commit", "U1", "--message-file", str(message), "--pictured-tree", approved, code=1)
    assert refused["pictures_changed"]


def test_retry_accepts_the_reviewed_change_after_an_unrelated_landing(project):
    busy = project.root / "busy"
    project.settings(check='test ! -e "%s"' % busy)
    project.commit("settings")
    project.start()
    writer = ("--writer", "one")
    checkout = Path(project.ship(*writer, "next", "U1")["checkout"])
    (checkout / "store.txt").write_text("order\n")
    checked = project.ship(*writer, "review", "U1", "--check")
    review = project.ship(*writer, "review", "U1", "--ticket", "request", "--tree", checked["tree"])
    project.submit({"key": Path(review["reviewers"][0]["key_file"]).read_text().strip()})
    project.open("U4", menu_txt="menu\n")
    project.review("U4")
    parent = project.land("U4")["commit"]
    land = (*writer, "commit", "U1", "--message-file", project.message(), "--review-tree", checked["tree"])
    busy.touch()
    project.ship(*land, code=3)
    busy.unlink()
    assert project.ship(*land)["commit"]
    assert [e["parent"] for e in project.events("check_run") if e.get("unit") == "U1"] == [parent, parent]


@pytest.mark.parametrize("overlap", [False, True])
def test_wide_check_covers_the_reviewed_tree_and_only_unrelated_advances(project, overlap):
    project.settings(check_beside='git rev-parse "HEAD^{tree}"', check_minutes=3)
    original = "first\nsecond\nthird\nfourth\nfifth\n"
    project.commit("settings and existing code", {"store.txt": original})
    project.start()
    project.open(**{"store.txt": original.replace("first", "new first")})
    checked = project.ship("review", "U1", "--check")
    assert checked["beside_minutes"] == 3
    project.review("U1")
    refused = project.land(code=1)
    assert refused["beside"] and "--json review U1 --check" in refused["next"]
    assert "review U1 --beside --tree TREE" in refused["message"]
    for _ in range(2):
        project.ship("review", "U1", "--beside", "--tree", checked["tree"])
    event, = project.events("check_run")
    assert event["tree"] == checked["tree"] and event["ok"]
    assert checked["tree"] in (project.record.parent / event["log"]).read_text()

    project.commit("advance", {"store.txt": original.replace("fifth", "new fifth")} if overlap else {"menu.txt": "menu\n"})
    if overlap:
        assert project.land(code=1)["beside"], "a clean merge in the same file still needs its own wide check"
    else:
        assert project.land()["commit"]
    assert len([e for e in project.events("check_run") if e["scope"] == "beside"]) == 1


def test_picture_base_survives_a_check_retry_after_sync(project):
    with (project.repo / "ship.toml").open("a") as out:
        out.write('\n[specialists]\nusability = ["*.html"]\n')
    project.commit("settings")
    project.start()
    writer = ("--writer", "one")
    checkout = Path(project.ship(*writer, "next", "U1")["checkout"])
    base = project.git("rev-parse", "HEAD", cwd=checkout)
    (checkout / "screen.html").write_text("screen\n")
    (project.open("U4") / "menu.html").write_text("menu\n")
    project.review("U4")
    project.land("U4")
    check = (*writer, "review", "U1", "--check", "--sync", "--tree", base)
    assert project.ship(*check)["pictures_changed"]
    repeated = project.ship(*check)
    assert not repeated["moved"] and repeated["pictures_changed"]
    project.git("add", "screen.html", cwd=checkout)
    project.git("commit", "--no-verify", "-m", "builder committed locally", cwd=checkout)
    head = project.git("rev-parse", "HEAD", cwd=checkout)
    assert not project.ship(*check[:-1], head)["pictures_changed"]


def test_plan_edit_is_checked_and_committed_without_touching_other_edits(project):
    project.start()
    edit, message = project.root / "edit.json", project.root / "msg"
    message.write_text("Fix the plan\n")
    unrelated = project.repo / "unrelated.txt"
    unrelated.write_text("the coordinator's work\n")
    command = ("commit", "--lead", "--reason", "clarify storage", "--message-file", str(message),
               "--plan-edit", str(edit), "--", "plan.md")
    edit.write_text(json.dumps({"before": "Write the table.", "after": "Write the order table."}))
    landed = project.ship(*command)["commit"]
    assert "Write the order table." in project.git("show", landed + ":plan.md")
    assert project.ship(*command)["message"] == "The plan already includes the edit."
    assert unrelated.read_text() == "the coordinator's work\n"
    edit.write_text(json.dumps({"before": "Write the order table.", "after": "Write the order table"}))
    project.ship(*command)
    assert "Write the order table." not in project.git("show", "main:plan.md")
    edit.write_text(json.dumps({"before": "**Requirements:** R2", "after": "**Pictures:** yes"}))
    assert "owner must decide" in project.ship(*command, code=2)["message"]
    edit.write_text(json.dumps({"before": "Write the order table", "after": "Write the order table\n### U3. Collision"}))
    assert "planned twice" in project.ship(*command, code=1)["message"]


def test_lean_settings_are_copied_only_to_the_ignored_unit_path(project):
    settings = project.root / "lean.json"
    settings.write_text('{"enabledPlugins":{}}\n')
    project.settings(builder_settings=str(settings))
    project.commit("settings", {".gitignore": ".claude/settings.local.json\n"})
    project.start()
    opened = Path(project.ship("next", "U1")["checkout"])
    assert (opened / ".claude/settings.local.json").read_text() == settings.read_text()
    assert not (project.repo / ".claude/settings.local.json").exists()
    assert project.git("status", "--short", cwd=opened) == ""


def test_contract_only_commit_is_finished_and_safe_to_retry(project):
    project.settings(contract=["**/*.proto"])
    plan = project.repo / "plan.md"
    project.commit("contract plan", {"plan.md": plan.read_text().replace("**Size:** 300 lines", "**Size:** 300 lines\n**Kind:** contract")})
    project.start()
    opened = project.ship("--writer", "one", "next", "U1")
    assert opened["contract_only"]
    (Path(opened["checkout"]) / "thing.proto").write_text("schema\n")
    review = project.ship("--writer", "one", "review", "U1", "--contract", "--ticket", "request")
    project.submit({"key": Path(review["reviewers"][0]["key_file"]).read_text().strip()})
    command = ("--writer", "one", "commit", "U1", "--contract", "--message-file", project.message())
    assert project.ship(*command)["commit"] == project.ship(*command)["commit"]
    assert project.ship("status", "U1")["state"] == "committed"
    assert len(project.events("contract_committed")) == 1


def test_a_named_specialist_does_not_repeat_for_the_noncontract_part(project):
    plan = project.repo / "plan.md"
    project.settings(contract=["**/*.proto"])
    project.commit("contract and review", {"plan.md": plan.read_text().replace("**Size:** 300 lines", "**Size:** 300 lines\n**Review:** security")})
    project.start()
    writer = ("--writer", "one")
    checkout = Path(project.ship(*writer, "next", "U1")["checkout"])
    (checkout / "thing.proto").write_text("schema\n")
    contract = project.ship(*writer, "review", "U1", "--contract", "--ticket", "contract")
    assert [r["role"] for r in contract["reviewers"]] == ["lead", "security"]
    for reviewer in contract["reviewers"]:
        project.submit({"key": Path(reviewer["key_file"]).read_text().strip()})
    project.ship(*writer, "commit", "U1", "--contract", "--message-file", project.message())
    edit = project.root / "edit.json"
    edit.write_text(json.dumps({"before": "**Review:** security", "after": "**Review:** security\n**Kind:** contract"}))
    refused = project.ship("commit", "--lead", "--reason", "early finish", "--message-file", project.message(),
                           "--plan-edit", str(edit), "--plan-unit", "U1", "--", "plan.md", code=2)
    assert "owner must decide" in refused["message"]
    (checkout / "work.txt").write_text("implementation\n")
    full = project.ship(*writer, "review", "U1", "--ticket", "implementation")
    assert [r["role"] for r in full["reviewers"]] == ["lead"]


def test_only_the_committed_builder_session_is_offered_and_reuse_is_recorded(project):
    plan = project.repo / "plan.md"
    project.commit("continue U1", {"plan.md": plan.read_text().replace("### U2. List orders", "### U2. List orders\n**Continues:** U1")})
    project.start()
    opened = Path(project.ship("--writer", "one", "next", "U1")["checkout"])
    (opened / "store.txt").write_text("order\n")
    record = ("--writer", "one", "next", "U1", "--builder-reused", "no")
    project.ship("next", "U1", "--builder-reused", "yes", code=1)
    project.ship(*record)
    project.ship(*record)
    assert project.ship("status", "U1")["builder_reused"] is False
    assert len(project.events("builder_started")) == 1
    session = {"thread": {"threadId": "workflow:builder"}, "model": "neon", "rounds": 2}
    assert "U2" not in project.ship("next")["can_start"]
    review = project.ship("--writer", "one", "review", "U1", "--ticket", "request")
    project.submit({"key": Path(review["reviewers"][0]["key_file"]).read_text().strip()})
    command = ("--writer", "one", "commit", "U1", "--message-file", project.message(), "--builder-session", "workflow:builder", "neon", "2")
    landed = project.ship(*command)["commit"]
    assert project.ship(*command)["commit"] == landed
    project.append({"event": "builder_session", "unit": "U1", "commit": "not-landed", "session": session | {"rounds": 1}})
    assert project.ship("next")["builders"]["U2"]["continuation"] == session | {"checkout": str(opened)}
    assert len(project.events("builder_session")) == 2  # one unlanded candidate and one accepted session
    assert project.events("unit_committed")[-1]["builder_reused"] is False
    project.commit("no unit is named", {"plan.md": plan.read_text().replace("**Continues:** U1\n", "")})
    assert project.ship("next")["builders"]["U2"]["continuation"] == session | {"checkout": str(opened)}  # U2 builds on U1 in the same area
    assert project.ship("--writer", "two", "next", "U2", "--continue-builder")["checkout"] == str(opened)
    project.ship("--writer", "two", "next", "U2", "--builder-reused", "yes")
    assert project.ship("status", "U2")["builder_reused"] is True


def test_an_ended_opening_cannot_take_a_checkout_later(project):
    project.start()
    project.ship("--writer", "old", "review", "U1", "--exit", "set-aside", "--reason", "cancelled before open")
    assert "already ended" in project.ship("--writer", "old", "next", "U1", code=2)["message"]
    assert project.ship("--writer", "new", "next", "U1")["checkout"]


def test_the_disk_floor_leaves_the_unit_unopened(project):
    project.settings(min_free_mb=10**12)
    project.commit("disk floor")
    project.start()
    assert project.ship("next")["disk_low"]
    assert project.ship("next", "U1", code=1)["disk_low"]
    assert not project.events("checkout_added")


def test_workflow_simulator(tmp_path):
    import shutil
    import subprocess

    if not shutil.which("node"):
        pytest.skip("Node is needed to run the workflow files")
    script = Path(__file__).with_name("workflow-sim.mjs")
    for case in ("setup", "quota", "unknown-quota", "held-dispatch", "area", "area-no-repair", "pictures", "pictures-chat", "refusal", "active-builder",
                 "worst", "pause", "review-retry", "review-ignored", "review-quota", "decision-approve", "decision-refuse", "decision-budget",
                 "decision-owner", "decision-unreachable", "wide", "wide-rebase", "wide-timeout", "manual-wide", "pictures-repair",
                 "picture-other", "picture-words", "picture-withdraw", "picture-wide", "picture-late", "picture-resume",
                 "core-go", "core-other", "core-disagree", "core-long", "core-reader-limit", "core-builder-limit", "early-word", "old-run"):
        subprocess.run(["node", "--experimental-strip-types", "--no-warnings", str(script), case, str(tmp_path / case)],
                       check=True, timeout=90)


def test_a_workflow_imports_every_shared_name_it_uses():
    import re

    files = Path(__file__).parents[2] / "workflows"
    shared = re.findall(r"^export (?:const|function|async function) (\w+)", (files / "lib/ship.ts").read_text(), re.M)
    for name in ("ship-build.ts", "ship-unit.ts"):
        text = (files / name).read_text()
        imports = re.search(r'import \{(.*?)\} from "\./lib/ship\.ts"', text, re.S)
        body = text.replace(imports[0], "")
        missing = [s for s in shared if re.search(rf"(?<![\w.]){s}\(", body) and not re.search(rf"\b{s}\b", imports[1])
                   and not re.search(rf"(?:const|function) {s}\b", body)]
        assert not missing, f"{name} uses {missing} without importing it"
