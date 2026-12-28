import fcntl
import json
import shlex
import subprocess
from pathlib import Path

import pytest

SPECIALISTS = '\n[specialists]\ndatabase = ["db/**"]\nusability = ["web/*.html"]\nsecurity = ["auth/**"]\n'


def with_specialists(project):
    with (project.repo / "ship.toml").open("a") as out:
        out.write(SPECIALISTS)
    project.commit("settings")


def brief(asked, role="lead"):
    return Path(next(r["brief"] for r in asked["reviewers"] if r["role"] == role)).read_text()


def test_the_brief_holds_the_change_the_plan_and_no_key(project):
    project.start()
    project.open(new_py="first\n")
    asked = project.ship("review", "U1")
    text = brief(asked)
    assert (asked["review"], asked["kind"], [r["role"] for r in asked["reviewers"]]) == (1, "full", ["lead"])
    assert "Write the table." in text and "one order survives a restart" in text and str(project.path) in text
    assert "break it.**" in text and "{{" not in text and "@when" not in text and "attacker" not in text
    assert str(Path(__file__).parents[1] / "checklist.md") in text
    assert "+first" in Path(asked["reviewers"][0]["diff"]).read_text() and asked["reviewers"][0]["diff"] in text
    key = asked["reviewers"][0]["key"]
    everything = [p for folder in (project.state, project.repo, project.path) for p in folder.rglob("*") if p.is_file()]
    assert not [p for p in everything if key.encode() in p.read_bytes()], "the builder can read all of this"
    entry = project.events("review_asked")[0]
    assert entry["reviewers"][0].keys() == {"role", "key_sha256", "brief"}
    assert project.git("show", entry["change"] + ":new.py") == "first"


def test_a_result_needs_the_unused_key_of_its_review(project):
    project.start()
    project.open()
    reviewer = project.ship("review", "U1")["reviewers"][0]
    assert "given this key" in project.submit({"key": "guess"}, code=1)["message"]
    waiting = project.ship("review", "U1", code=1)
    assert waiting["waiting"] == ["lead"] and waiting["next"] is None, "waiting is not a step"
    again, = waiting["commands"]
    assert again.endswith("review U1 --replace lead") and "Only if that reviewer is gone" in waiting["message"]
    step = project.ship("status")["to_do"][0]
    assert step["command"] is None and again in step["what"]
    second = project.ship(*shlex.split(again)[1:])
    assert (second["review"], second["kind"]) == (1, "full")
    assert "no longer counts" in project.submit(reviewer, code=1)["message"]
    project.submit(second["reviewers"][0], None)
    assert "already handed in" in project.submit(second["reviewers"][0], code=1)["message"]
    status = project.ship("status")
    assert status["units"][0]["other_findings"] == 1
    assert "waits for a result" in project.ship("review", "U1", "--replace", "lead", code=1)["message"]


def test_a_result_that_is_not_in_the_agreed_form_can_be_corrected(project):
    project.start()
    project.open()
    reviewer = project.ship("review", "U1")["reviewers"][0]
    assert "`read`" in project.submit(reviewer, read=[], code=2)["wrong"][0]
    bad = {"title": 5, "where": "U1.py", "blocks": "taste", "failure": "x", "fix": "y"}
    wrong = project.submit(reviewer, findings=[bad, "salt"], earlier=[{"id": "R9-lead-1", "closed": True, "why": ""}], code=2)["wrong"]
    for word in ("finding 1 is", "`title`, `where`, `blocks`, `from_fix`", "finding 2 is", "`earlier`"):
        assert word in "; ".join(wrong)
    unknown = [{"id": "R9-lead-1", "closed": True, "why": "x"}]
    assert "there are none" in project.submit(reviewer, earlier=unknown, code=2)["message"]
    assert not project.events("review_submitted")
    (project.root / "result.json").write_text("{")
    assert "read as JSON" in project.ship("submit", "--key", reviewer["key"], str(project.root / "result.json"), code=2)["message"]
    project.submit(reviewer, "data")
    assert project.events("review_submitted")[0]["blocking"] == 1


def test_specialists_join_by_the_paths_of_the_change(project):
    with_specialists(project)
    project.commit("a page", {"page.html": "x\n"})
    project.start()
    project.open(db__orders="table\n")
    (project.path / "ship.toml").write_text("")  # what the unit does to the settings does not count
    asked = project.ship("review", "U1")
    assert [r["role"] for r in asked["reviewers"]] == ["lead", "database"]
    assert "What do deletes leave behind" in brief(asked, "database") and "Second pass" not in brief(asked, "database")
    waiting = project.submit(asked["reviewers"][0]) and project.land(code=1)
    assert "waits for the result of database" in waiting["message"]
    project.submit(asked["reviewers"][1], "data")
    assert any("U1 is open (R1-database-1 still open)" in step["what"] for step in project.ship("status")["to_do"])
    project.write(U1_py="fixed\n")
    (project.path / "db/orders").write_text("table 2\n")
    asked = project.review("U1", closed=["R1-database-1"])
    assert [r["role"] for r in asked["reviewers"]] == ["lead", "database"], "the fix touches the database specialist's paths"


def test_a_specialist_whose_paths_come_later_reads_only_the_repair(project):
    with_specialists(project)
    project.start()
    project.open(a_py="first\n")
    project.review("U1")
    project.write(auth__login="open\n")
    asked = project.ship("review", "U1")
    assert (asked["kind"], [r["role"] for r in asked["reviewers"]]) == ("edit", ["lead", "security"])
    again = project.ship("review", "U1", "--replace", "security")["reviewers"][0]
    for text, diff in ((brief(asked, "security"), asked["reviewers"][1]["diff"]), (Path(again["brief"]).read_text(), again["diff"])):
        assert "Focus on security" in text and "{{" not in text
        assert "+first" not in Path(diff).read_text() and "+open" in Path(diff).read_text()
    assert "a check of what changed" in brief(asked) and "+first" not in Path(asked["reviewers"][0]["diff"]).read_text()
    project.submit(asked["reviewers"][0])
    project.submit(again, "security")
    project.write(auth__login="closed\n", web__page_html="")
    (project.path / "web/page.html").write_text("")
    asked = project.review("U1", closed=["R2-security-1"])
    assert (asked["kind"], [r["role"] for r in asked["reviewers"]]) == ("fix", ["lead", "usability", "security"])
    project.write(a_py="second\n")
    subsequent = project.ship("review", "U1", "--ticket", "edit")
    assert [r["role"] for r in subsequent["reviewers"]] == ["lead"], "an unrelated edit needs neither specialist"


def test_a_fix_check_holds_the_fix_and_the_open_findings_only(project):
    project.start()
    project.open(a_py="one\ntwo\n", b_py="untouched\n")
    project.review("U1", "data", None)
    refused = project.ship("review", "U1", code=1)
    assert "neither the code nor the plan" in refused["message"] and refused["findings"] == ["R1-lead-1"]
    project.write(a_py="one\nthree\n")
    asked = project.ship("review", "U1")
    diff, text = Path(asked["reviewers"][0]["diff"]).read_text(), brief(asked)
    assert asked["kind"] == "fix" and "-two\n+three" in diff and "untouched" not in diff
    assert "R1-lead-1. too salty" in text and "eating it, one is thirsty" in text and "R1-lead-2. " not in text
    assert "leave them out" in text and "Is each finding closed" in text and "What did the edit break" not in text
    assert "R1-lead-1" in project.submit(asked["reviewers"][0], code=2)["message"], "each open finding needs an answer"
    replacement = project.ship("review", "U1", "--replace", "lead")["reviewers"][0]
    assert Path(replacement["diff"]).read_text() == diff
    project.submit(replacement, earlier=[{"id": "R1-lead-1", "closed": True, "why": "tasted"}])
    assert project.ship("status")["units"][0]["blocking"] == []


def test_a_finding_can_be_answered_by_changing_the_plan(project):
    project.start()
    project.open()
    project.review("U1", "requirement")
    project.commit("smaller", {"plan.md": (project.repo / "plan.md").read_text().replace("Write the table.", "Write half the table.")})
    asked = project.ship("review", "U1")
    text = brief(asked)
    assert asked["kind"] == "fix" and "The plan changed too" in text and "Write half the table." in text
    assert "had deleted a file" not in text and Path(asked["reviewers"][0]["diff"]).read_text() == "\n"


def test_taking_the_last_lines_out_of_the_plan_is_a_change_of_it(project):
    text = (project.repo / "plan.md").read_text()
    project.commit("longer", {"plan.md": text + "\nPrint a poster.\n"})
    project.start()
    project.open("U4")
    project.review("U4", "requirement")
    project.commit("cut", {"plan.md": text})
    assert project.ship("review", "U4")["kind"] == "fix"


def test_what_a_reviewer_adds_to_a_finding_does_not_replace_what_the_tool_says_of_it(project):
    project.start()
    project.open()
    own = {"id": "F1", "review": "R1", "closed": True}
    finding = {"title": "salty", "where": "a:1", "blocks": "data", "failure": "thirst", "fix": "water", "from_fix": False}
    project.submit(project.ship("review", "U1")["reviewers"][0], findings=[{**finding, **own}])
    found, = project.ship("status", "U1")["blocking"]
    assert (found["id"], found["review"], found["closed"]) == ("R1-lead-1", 1, False)
    fix(project, 1)
    project.review("U1", closed=["R1-lead-1"])
    project.land()


def test_only_the_lead_asks_for_reviews(project):
    project.start()
    path = project.open()
    (path / "deep").mkdir()
    for here in (path, path / "deep"):
        refused = project.ship("review", "U1", code=1, cwd=here)
        assert refused["next"] is None and "Only the lead" in refused["message"]
    assert not project.events("review_asked")


def test_the_first_review_never_leads_to_a_way_out(project):
    project.start()
    project.open()
    project.review("U1", *["data"] * 5)
    for way in ("builder", "cut", "change"):
        refused = project.ship("review", "U1", "--exit", way, "--reason", "so many", code=1)
        assert refused["next"].endswith("review U1") and refused["offered"] == []
    assert "Say with --reason" in project.ship("review", "U1", "--exit", "set-aside", code=2)["message"]


def fix(project, n):
    project.write(U1_py="try %d\n" % n)


def test_two_fix_checks_then_a_way_out_then_one_last_check(project):
    project.start()
    project.open()
    project.review("U1", "data")
    for n in (1, 2):
        fix(project, n)
        assert project.review("U1", still=["R1-lead-1"])["kind"] == "fix"
    fix(project, 3)
    landing = project.land(code=1)
    assert landing["offered"] == ["cut", "change", "builder"] and "commands" not in landing
    assert "ship" not in landing["message"] and landing["message"].endswith("Tell the lead.")
    refused = project.ship("review", "U1", code=1)
    assert refused["offered"] == ["cut", "change", "builder"] and refused["next"] is None
    assert "set-aside" not in refused["message"] and refused["commands"][2] in refused["message"]
    project.ship(*shlex.split(refused["commands"][2])[1:])
    asked = project.review("U1", still=["R1-lead-1"])
    assert asked["kind"] == "last" and "**builder: R1-lead-1 still open**" in brief(asked)
    fix(project, 4)
    refused = project.ship("review", "U1", code=1)
    assert refused["offered"] == ["set-aside"] and "--exit set-aside" in refused["next"]
    assert project.land(code=1)["next"] is None
    assert project.ship("review", "U1", "--exit", "cut", "--reason", "x", code=1)["offered"] == ["set-aside"]
    project.ship(*shlex.split(refused["next"])[1:])
    assert project.ship("next")["set_aside"] == ["U1"]
    assert "not open" in project.land(code=2)["message"]
    project.ship("next", "U1")
    assert (project.path / "U1.py").read_text() == "try 4\n"
    assert project.ship("review", "U1")["kind"] == "fix", "the owner was told, so it starts anew"


def test_a_unit_can_wait_for_an_answer_at_any_time(project):
    project.start()
    project.open()
    reviewer = project.ship("review", "U1")["reviewers"][0]
    project.ship("review", "U1", "--exit", "set-aside", "--reason", "the owner has to choose")
    assert "no longer open" in project.submit(reviewer, code=1)["message"]
    project.ship("next", "U1")
    project.submit(reviewer)
    project.land()


def test_an_edit_after_a_clean_review_is_read_alone_and_costs_no_fix_check(project, every_edit_is_read):
    project.start()
    project.open(a_py="a\n", b_py="b\n")
    project.review("U1", "data")
    for n in (1, 2):
        project.write(a_py="try %d\n" % n)
        project.review("U1", **({"still": ["R1-lead-1"]} if n == 1 else {"closed": ["R1-lead-1"]}))
    assert "needs no further review" in project.ship("review", "U1", code=1)["message"]
    project.write(b_py="edited\n")
    refused = project.land(code=1)
    assert refused["next"] is None and refused["kind"] == "edit" and "changed since its last review" in refused["message"]
    asked = project.review("U1", "data")
    diff = Path(asked["reviewers"][0]["diff"]).read_text()
    assert asked["kind"] == "edit" and "+edited" in diff and "a.py" not in diff
    assert project.ship("review", "U1", code=1)["offered"] == ["cut", "change", "builder"]


def test_a_small_late_edit_goes_to_the_check_unread(project):
    """U4. The tests above are about U1, which is critical, so there every edit is read."""
    with (project.repo / "ship.toml").open("a") as out:
        out.write('contract = ["api"]\n[specialists]\nsecurity = ["login"]\n')
    project.commit("settings", {".gitattributes": "*.gen linguist-generated=true\n"})
    project.start()
    project.open("U4", menu="soup\n")
    project.review("U4", "data")
    project.write(menu="fish\n")
    assert project.review("U4", "stuck", closed=["R1-lead-1"])["kind"] == "fix", "the first fix of a finding is always read"
    assert "has to be fixed first" in project.land("U4", code=1)["message"]
    for name, text in {"x.gen": "made\n", "menu": "fish\n" * 102, "api": "", "login": ""}.items():
        (project.path / name).write_text(text)
        assert project.land("U4", code=1)["kind"] == "fix", "nothing written, too much, a contract, and something for a specialist"
        project.write(menu="fish\n")
        (project.path / name).unlink() if name != "menu" else None
    (project.path / "login").touch()
    asked = project.ship("review", "U4")
    project.submit(asked["reviewers"][0], earlier=[{"id": "R2-lead-1", "closed": True, "why": "tasted it"}])
    project.submit(asked["reviewers"][1], "security")
    project.write(menu="chips\n")
    assert project.land("U4", code=1)["offered"], "the specialist looked for the first time, so somebody checks its finding"


def test_a_small_edit_after_a_clean_review_needs_no_reader(project):
    """U1 is critical: also there, once a review was clean."""
    project.start()
    project.open("U1")
    project.review("U1")
    project.write(U1_py="roast()\n")
    assert "needs no further review" in project.ship("review", "U1", code=1)["message"]
    project.land("U1")


def test_a_change_of_generated_files_alone_needs_no_reader(project):
    """Here another unit's contract changed the same generated file."""
    with (project.repo / "ship.toml").open("a") as out:
        out.write('contract = ["api", "x.gen"]\n')
    project.commit("settings", {".gitattributes": "*.gen linguist-generated\n", "x.gen": "one\n"})
    project.start()
    project.open("U1", api="bread\n")
    (project.path / "x.gen").write_text("one bread\n")
    project.review("U1", args=["--contract"])
    project.write(api="breads\n" * 102)
    assert project.land("U1", "--contract", code=1)["kind"] == "contract"
    project.write(api="bread\n")
    (project.path / "x.gen").write_text("one bread and soup\n")
    project.land("U1", "--contract")


@pytest.mark.parametrize("second", ["go on", "other way"])
def test_core_review_is_bound_to_the_working_tree_and_blocks_landing(project, second):
    text = (project.repo / "plan.md").read_text().replace("Write the table.", "**Core first:** One stored order.\n\nWrite the table.")
    project.commit("plan", {"plan.md": text})
    project.start()
    project.open()
    request = ("review", "U1", "--core")
    answer_file = project.root / "core.json"
    candidate = project.ship(*request)
    assert candidate["round"] == 1
    assert project.land(code=1)["kind"] == "core"
    answer_file.write_text(json.dumps({**candidate, "answer": "other way", "reason": "Use a single lock."}))
    project.write(U1_py="changed while the reader worked\n")
    assert "core or its plan changed" in project.ship(*request, str(answer_file), code=1)["message"]
    project.write(U1_py="bake()\n")
    project.commit("revised requirements", {"plan.md": text.replace("Write the table.", "Write the table and dry-run the migration.")})
    assert "core or its plan changed" in project.ship(*request, str(answer_file), code=1)["message"]
    candidate = project.ship(*request)
    answer_file.write_text(json.dumps({**candidate, "answer": "other way", "reason": "Use a single lock."}))
    project.ship(*request, str(answer_file))
    project.ship(*request, str(answer_file))
    project.write(U1_py="one lock\n")
    candidate = project.ship(*request)
    assert candidate["round"] == 2
    answer_file.write_text(json.dumps({**candidate, "answer": second, "reason": "One lock covers both callers."}))
    project.ship(*request, str(answer_file))
    assert len(project.events("core_reviewed")) == 2
    assert "both looks" in project.ship(*request, code=1)["message"]
    if second == "go on":
        assert project.review("U1")["kind"] == "full"
        project.land()
    else:
        assert "go-on answer" in project.ship("review", "U1", code=1)["message"]
        assert project.land(code=1)["kind"] == "core"


def test_a_way_out_is_refused_while_only_the_contract_was_reviewed(project):
    with (project.repo / "ship.toml").open("a") as out:
        out.write('contract = ["api"]\n')
    project.commit("settings")
    project.start()
    project.open(api="id\n")
    project.review("U1", "data", args=["--contract"])
    assert project.ship("review", "U1", "--exit", "cut", "--reason", "x", code=1)["offered"] == []


def test_a_review_of_nothing_is_refused(project):
    project.start()
    project.ship("next", "U1")
    assert "no change yet" in project.ship("review", "U1", code=1)["message"]
    assert "is not open" in project.ship("review", "U4", code=2)["message"]


def test_generated_files_are_named_and_not_shown(project):
    project.commit("marks", {".gitattributes": "*.gen linguist-generated=true\n"})
    project.start()
    project.open(U1_py="bake()\n")
    (project.path / "api.gen").write_text("generated code\n")
    asked = project.ship("review", "U1")
    assert "- api.gen" in brief(asked) and "generated code" not in Path(asked["reviewers"][0]["diff"]).read_text()


def test_a_unit_can_be_read_in_full_without_changing_anything(project):
    project.start()

    def read(unit="U1"):
        before = project.record.read_text()
        done = subprocess.run(project.command("status", unit), cwd=project.repo, env=project.env, capture_output=True, text=True)
        assert done.returncode == 0 and project.record.read_text() == before
        return done.stdout

    assert read("U2").startswith("U2 waits for U1 to be committed.") and read().startswith("U1 can start.")
    project.open()
    assert read().startswith("U1 is open (being built).") and str(project.path) in read()
    asked = project.ship("review", "U1")
    assert "U1 waits for the result of lead in R1." in read() and asked["reviewers"][0]["key"] not in read()
    project.submit(asked["reviewers"][0], "stuck", None)
    said = read()
    assert "U1 is open (R1-lead-1 still open)" in said and "R1-lead-1. too salty" in said and "R1-lead-2" in said
    assert "eating it, one is thirsty" in said and "less salt" in said and "Write the table." in said and "R1. Orders" in said
    unit = project.ship("status", "U1")
    assert (unit["state"], len(unit["findings"]), len(unit["blocking"])) == ("open", 2, 1) and "Write the table." in unit["text"]
    project.ship("review", "U1", "--exit", "set-aside", "--reason", "the owner has to choose")
    assert "U1 is set aside: the owner has to choose." in read() and project.ship("next")["open"] == []
    project.finish("U4")
    assert read("U4").startswith("U4 is committed (")
    assert "no unit U9" in project.ship("status", "U9", code=2)["message"]
    assert "not allowed with" in project.ship("status", "U1", "--close", "done", code=2)["message"] and not project.events("run_closed")


def test_an_open_unit_gone_from_the_plan_can_be_set_aside_with_the_command_status_gives(project):
    project.start()
    project.open("U4")
    text = (project.repo / "plan.md").read_text()
    project.commit("smaller", {"plan.md": text[: text.index("### U4")]})
    assert "no longer in the plan" in project.land("U4", code=1)["message"]
    project.ship(*shlex.split(project.ship("status")["to_do"][0]["command"])[1:])
    assert project.ship("status")["units"][0]["reason"] == "no longer in the plan"


def test_a_finding_text_with_marks_of_the_brief_stays_as_it_is(project):
    project.start()
    project.open()
    asked = project.ship("review", "U1")
    odd = {"title": "{{plan}}\n@when x", "where": "a:1", "blocks": "data", "failure": "100%s", "fix": "x", "from_fix": False}
    project.submit(asked["reviewers"][0], findings=[odd])
    fix(project, 1)
    text = brief(project.ship("review", "U1"))
    assert "{{plan}}\n@when x" in text and "100%s" in text
    assert json.loads((project.record.parent / "results/U1-R1-lead.json").read_text())["findings"] == [odd]


def test_reviewers_of_one_review_do_not_answer_for_each_other(project):
    with_specialists(project)
    project.start()
    project.open(db__orders="")
    lead, database = project.ship("review", "U1")["reviewers"]
    project.submit(database, "data", None)
    lead = project.ship("review", "U1", "--replace", "lead")["reviewers"][0]
    assert "R1-database-1" not in Path(lead["brief"]).read_text() and "too salty" not in Path(lead["brief"]).read_text()
    project.submit(lead, "cost")  # needs no answer to what the other one found meanwhile
    project.write(U1_py="fixed\n")
    lead = project.ship("review", "U1")["reviewers"][0]
    answers = [{"id": id, "closed": True, "why": "tasted"} for id in ("R1-lead-1", "R1-database-1")]
    assert "answer each open finding" in project.submit(lead, earlier=answers[:1], code=2)["message"]
    assert "answer each open finding" in project.submit(lead, earlier=[*answers, answers[0]], code=2)["message"]
    project.submit(lead, earlier=answers)


def test_a_reviewer_asked_again_reads_the_same_change(project, every_edit_is_read):
    project.start()
    project.open()
    first = project.ship("review", "U1")
    project.write(U1_py="edited meanwhile\n")
    second = project.ship("review", "U1", "--replace", "lead")
    assert Path(first["reviewers"][0]["diff"]).read_text() == Path(second["reviewers"][0]["diff"]).read_text()
    project.submit(second["reviewers"][0])
    assert project.ship("review", "U1")["kind"] == "edit"


def test_second_result_after_owner_parking_still_blocks_landing(project):
    project.start()
    writer = ("--writer", "one")
    checkout = Path(project.ship(*writer, "next", "U1")["checkout"])
    (checkout / "order.txt").write_text("one order\n")
    lead, = project.ship(*writer, "review", "U1")["reviewers"]
    project.submit(lead)
    project.ship(*writer, "review", "U1", "--exit", "set-aside", "--reason", "Pictures", "--owner-wait", "look-1", "--keep-review")
    answer = project.root / "approve.json"
    answer.write_text(json.dumps({"question": "look-1", "choice": "Approve"}))
    project.ship(*writer, "next", "U1", "--owner-answer", str(answer))
    project.ship(*writer, "next", "U1")
    project.submit(lead, "data")
    refused = project.ship(*writer, "commit", "U1", "--message-file", project.message(), code=1)
    assert refused["findings"] == ["R1-lead-1"]


def test_a_specialist_without_paths_never_joins(project):
    with (project.repo / "ship.toml").open("a") as out:
        out.write("\n[specialists]\nsecurity = []\n")
    project.commit("settings")
    project.start()
    project.open()
    assert [r["role"] for r in project.ship("review", "U1")["reviewers"]] == ["lead"]


def test_two_results_at_once_wait_for_each_other(project):
    project.start()
    project.open()
    reviewer = project.ship("review", "U1")["reviewers"][0]
    command = project.command("--run", project.run, "submit", "--key", reviewer["key"], str(project.root / "none"))
    with open(project.record.parent / "review.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        waiting = subprocess.Popen(command, cwd=project.repo, env=project.env, stderr=subprocess.PIPE, text=True)
        assert "Waiting for it" in waiting.stderr.readline()
    assert "cannot be read" in waiting.communicate()[1]
