"""Tests of the replay harness on invented data: no model, no recorded case."""

import json
import subprocess
from pathlib import Path

import pytest

import replay_review as review
import replay_run as run

SAME = "An expired token still opens the account page because the clock is compared the wrong way round"
RECORDED = [
    {"severity": "critical", "title": "Expired tokens are accepted", "file": "app.py", "line": 2,
     "scenario": "A token that expired yesterday is presented and the request succeeds instead of being refused"},
    {"severity": "high", "title": "Same, seen by the second reviewer", "file": "app.py", "line": 2,
     "scenario": "Present an expired token to the account page and it renders the account"},
    {"severity": "low", "title": "Typo", "file": "app.py", "line": 1, "scenario": "The comment has a spelling mistake"},
]


def sh(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@example.com", *args], check=True,
                   capture_output=True)


@pytest.fixture
def made(tmp_path):
    """A repository with a reviewed, then fixed, change, and the case made from it."""
    repo = tmp_path / "repo"
    repo.mkdir()
    sh(repo, "init", "-q")
    (repo / "app.py").write_text("one\n")
    (repo / "other.py").write_text("x\n")
    sh(repo, "add", ".")
    sh(repo, "commit", "-qm", "base")
    (repo / "app.py").write_text("one\nif now < expiry: refuse()\n")
    diff = tmp_path / "change.diff"
    diff.write_text(subprocess.run(["git", "-C", str(repo), "diff"], capture_output=True, text=True).stdout)
    (repo / "app.py").write_text("one\nif now > expiry: refuse()\n")
    sh(repo, "commit", "-qam", "fixed")
    (tmp_path / "plan.md").write_text("<!-- packet -->\n# Packet\n\n- run: r1\n\n## Unit\nAccept only live tokens.\n")
    (tmp_path / "review.json").write_text(json.dumps({"findings": RECORDED}))
    selection = {"name": "tokens", "kind": "permission", "repo": str(repo), "base": "HEAD~1", "final": "HEAD",
                 "diff": str(diff), "plan": str(tmp_path / "plan.md"), "review": str(tmp_path / "review.json"),
                 "findings": [{"sources": [1, 0], "changed": ["app.py"], "evidence": "comparison turned round"}]}
    cases = tmp_path / "cases"
    cases.mkdir()

    def make(**changes):
        (tmp_path / "selection.json").write_text(json.dumps({**selection, **changes}))
        return review.make(tmp_path / "selection.json", cases)

    return tmp_path, cases, make


def result(failure=SAME, title="Clock check inverted", where="app.py:2", blocks="security"):
    return {"read": [], "findings": [{"title": title, "where": where, "failure": failure, "blocks": blocks,
                                      "fix": "turn it round", "from_fix": False}]}


def scored(tmp, cases, new, match, final=False):
    (tmp / "result.json").write_text(json.dumps(new))
    questions = review.judge(cases, "tokens", tmp / "result.json", tmp / "questions", final)
    answers = tmp / "answers"
    answers.mkdir(exist_ok=True)
    (answers / "F1.json").write_text(json.dumps(
        {"finding": "F1", "result": review.digest(new), "match": match, "why": "both accept an expired token"}))
    return questions, review.score(cases, "tokens", tmp / "result.json", answers, final)


def test_make_merges_duplicates_and_rebuilds_the_reviewed_tree(made):
    tmp, cases, make = made
    case = make()
    assert case["changed_lines"] == 1
    assert [(f["severity"], len(f["also"])) for f in case["findings"]] == [("critical", 1)]
    assert (cases / "tokens/plan.md").read_text().startswith("## Unit")
    dest = review.prepare(cases, "tokens", tmp / "prepared")
    assert (dest / "repo/app.py").read_text() == "one\nif now < expiry: refuse()\n"
    log = subprocess.run(["git", "-C", str(dest / "repo"), "log", "--all", "--format=%s"], capture_output=True,
                         text=True).stdout
    assert log == "base\n"  # the fix commit is not there for the reviewer to find


def test_the_same_defect_in_other_words_counts(made):
    tmp, cases, make = made
    make()
    questions, report = scored(tmp, cases, result(), 0)
    text = (questions / "F1.md").read_text()
    assert SAME in text and "A token that expired yesterday" in text and "app.py:2" in text
    assert report["critical"] == [1, 1] and report["extra_blocking"] == [] and report["not_blocking"] == []


# A dotted name or a slash is not a file name: only the judge can say whether these state the failure.
@pytest.mark.parametrize("failure", ["Expired tokens are still accepted.", "io.EOF", "n/0", "other.py"])
def test_a_short_failure_goes_to_the_judge(made, failure):
    tmp, cases, make = made
    make()
    questions, report = scored(tmp, cases, result(failure), 0)
    assert report["critical"] == [1, 1] and report["ignored"] == []
    question = (questions / "F1.md").read_text()
    assert f"What goes wrong: {failure}\n" in question and "only names files, or only says" in question


@pytest.mark.parametrize("failure, where", [
    ("", "app.py:2"), ("app.py", "app.py:2"), ("`app.py:2`.", "app.py:2"), ("app.py", "server/app.py:2-4"),
    ("src/My Test File.py", "src/My Test File.py:2"), ("My Test File.py:2", "src/My Test File.py:2")])
def test_naming_the_file_is_not_finding_the_defect(made, failure, where):
    tmp, cases, make = made
    make()
    new = result(failure, title="app.py", where=where)
    with pytest.raises(review.Refused, match="not a new finding that states a failure"):
        scored(tmp, cases, new, 0)
    assert "(none)" in (tmp / "questions/F1.md").read_text()
    report = scored(tmp, cases, new, None)[1]
    assert report["missed"] == ["F1"] and report["ignored"] == [0]


def test_unmatched_blocking_findings_are_listed(made):
    tmp, cases, make = made
    make()
    assert scored(tmp, cases, result(), None)[1]["extra_blocking"][0]["where"] == "app.py:2"


@pytest.mark.parametrize("change", [
    {"match": 7}, {"match": "0"}, {"why": " "}, {"finding": "F2"}, {"result": "stale"}])
def test_a_malformed_or_stale_answer_is_refused(made, change):
    tmp, cases, make = made
    case = make()
    answer = {"finding": "F1", "result": review.digest(result()), "match": 0, "why": "same", **change}
    with pytest.raises(review.Refused):
        review.count(case, result(), {"F1": answer})
    with pytest.raises(review.Refused, match="missing"):
        review.count(case, result(), {})


@pytest.mark.parametrize("change", [
    {"where": "app.py"}, {"where": "app.py:0"}, {"title": " "}, {"blocks": "style"}, {"failure": None},
    {"from_fix": "no"}])
def test_a_result_out_of_format_is_refused(change):
    with pytest.raises(review.Refused):
        review.check_result({"read": [], "findings": [{**result()["findings"][0], **change}]})


@pytest.mark.parametrize("field", ["title", "where", "blocks", "failure", "fix", "from_fix", "read", "findings"])
def test_a_result_lacking_a_field_of_the_contract_is_refused(field):
    new = result()
    (new if field in new else new["findings"][0]).pop(field)
    with pytest.raises(review.Refused):
        review.check_result(new)


def test_generated_files_return_to_the_tree_but_not_to_the_change(made):
    tmp, cases, make = made
    make()
    first = review.prepare(cases, "tokens", tmp / "first")
    (first / "repo/other.py").write_text("generated again\n")
    (first / "repo/new_gen.py").write_text("new\n")
    assert review.keep_generated(cases, "tokens", first) == ["new_gen.py", "other.py"]
    make()  # the same case made again keeps them
    second = review.prepare(cases, "tokens", tmp / "second") / "repo"
    assert (second / "other.py").read_text() == "generated again\n" and (second / "new_gen.py").exists()
    staged = subprocess.run(["git", "-C", str(second), "diff", "--cached", "--name-only"], capture_output=True,
                            text=True).stdout
    assert staged == "app.py\n"


def test_the_recorded_review_scores_all_of_its_own_findings(made):
    _, cases, make = made
    make()
    assert review.score_self(cases, "tokens")["critical"] == [1, 1]


def test_cases_and_outputs_are_refused_inside_a_repository(made):
    tmp, cases, make = made
    make()
    with pytest.raises(review.Refused, match="inside the git repository"):
        review.make(tmp / "selection.json", tmp / "repo" / "cases")
    with pytest.raises(review.Refused, match="inside the git repository"):
        review.score_self(tmp / "repo", "tokens")
    with pytest.raises(review.Refused, match="inside the git repository"):
        review.prepare(cases, "tokens", tmp / "repo" / "out")


def test_a_held_back_case_needs_final(made):
    tmp, cases, make = made
    make(held_back=True)
    with pytest.raises(review.Refused, match="held back"):
        review.prepare(cases, "tokens", tmp / "prepared")
    assert scored(tmp, cases, result(), 0, final=True)[1]["critical"] == [1, 1]


@pytest.mark.parametrize("changes, message", [
    ({"findings": [{"sources": [0], "changed": ["app.py"], "evidence": "e"}]}, "neither in the case nor"),
    ({"findings": [{"sources": [0, 1], "changed": ["other.py"], "evidence": "e"}]}, "shows no change"),
    ({"findings": [{"sources": [0, 1], "changed": [], "evidence": "e"}]}, "no evidence"),
    ({"findings": [{"sources": [0, 1, 2], "changed": ["app.py"], "evidence": "e"}]}, "neither critical nor high")])
def test_make_refuses_a_finding_the_commits_do_not_show(made, changes, message):
    _, _, make = made
    with pytest.raises(review.Refused, match=message):
        make(**changes)


class Model:
    """The review and commit rules of the plan, in memory: enough to play a history of one unit."""

    def do(self, action, inputs):
        return getattr(self, action)(**inputs)

    def open(self, unit, specialists=()):
        self.roles = ["lead", *specialists]
        self.pending, self.blocking, self.fix_checks = {}, 0, 0
        self.reviewed = self.edited = self.exited = self.last_done = False
        self.check_ok = True
        return {"code": 0}

    def edit(self, what):
        self.edited = True
        return {"code": 0}

    def review(self, replace=None):
        if replace:
            self.pending[replace] = "new"
            return {"code": 0, "kind": self.kind}
        if not self.reviewed:
            self.kind, roles = "full", self.roles
        elif self.blocking and self.fix_checks < 2:
            self.kind, roles, self.fix_checks = "fix", ["lead"], self.fix_checks + 1
        elif self.blocking and self.exited:
            self.kind, roles, self.exited, self.last_done = "last", ["lead"], False, True
        elif self.blocking:
            offered = ["set-aside"] if self.last_done else ["cut", "change", "builder"]
            return {"code": 1, "next": "exit", "offered": offered}
        elif self.edited:
            self.kind, roles = "edit", ["lead"]
        else:
            return {"code": 1, "next": "commit"}
        self.pending, self.found = dict.fromkeys(roles, "new"), 0
        return {"code": 0, "kind": self.kind}

    def submit(self, role, blocking=0, still_open=0, noted=0, key="current"):
        if key != "current" or self.pending.get(role) != "new":
            return {"code": 1}
        del self.pending[role]
        self.found += blocking + still_open
        if not self.pending:
            self.blocking, self.reviewed, self.edited = self.found, True, False
        return {"code": 0}

    def lose_reviewer(self, role):
        self.pending[role] = "lost"
        return {"code": 0}

    def exit(self, exit, reason):
        if exit == "set-aside":  # the lead may always set a unit aside; a review only offers it after the last check
            return {"code": 0}
        if not self.blocking or self.fix_checks < 2:
            return {"code": 1, "next": "review"}
        if self.exited or self.last_done:
            return {"code": 1}
        self.exited = True
        return {"code": 0}

    def commit(self):
        if self.blocking and self.fix_checks >= 2 and not self.exited:
            return {"code": 1, "next": "exit"}
        if self.pending or not self.reviewed or self.blocking or self.edited:
            return {"code": 1, "next": "review"}
        return {"code": 0 if self.check_ok else 3}

    def rebase(self):
        return {"code": 0}

    def check(self, ok):
        self.check_ok = ok
        return {"code": 0}


def step(do, code=0, expect=None, **inputs):
    return {"do": do, "with": inputs, "expect": {"code": code, **(expect or {})}}


BLOCKED = {"name": "blocked", "why": "two fix checks used, still blocking", "steps": [
    step("open", unit="U1", specialists=["database"]), step("edit", what="build"),
    step("review", expect={"kind": "full"}), step("submit", role="lead", blocking=1), step("submit", role="database"),
    step("exit", 1, {"next": "review"}, exit="builder", reason="early"),
    step("edit", what="fix"), step("review", expect={"kind": "fix"}), step("submit", role="lead", still_open=1),
    step("edit", what="fix"), step("review", expect={"kind": "fix"}), step("submit", role="lead", still_open=1),
    step("review", 1, {"next": "exit", "offered": ["builder", "change", "cut"]}),
    step("exit", exit="builder", reason="second builder"), step("edit", what="fix"),
    step("review", expect={"kind": "last"}), step("submit", role="lead", still_open=1),
    step("review", 1, {"next": "exit", "offered": ["set-aside"]}), step("exit", exit="set-aside", reason="told")]}


def test_a_history_plays_through_a_driver():
    assert run.play(BLOCKED, Model()) is None


class SkipsTheCheckAfterARebase(Model):
    def rebase(self):
        self.rebased = True
        return {"code": 0}

    def commit(self):
        out = super().commit()
        return {"code": 0} if out["code"] == 3 and getattr(self, "rebased", False) else out


class SpendsAFixCheckOnAnEdit(Model):
    def review(self, replace=None):
        out = super().review(replace)
        self.fix_checks += out.get("kind") == "edit"
        return out


START = [step("open", unit="U1"), step("edit", what="build"), step("review", expect={"kind": "full"})]
WRONG = {
    SkipsTheCheckAfterARebase: [*START, step("submit", role="lead"), step("check", ok=False), step("commit", 3),
                                step("rebase"), step("commit", 3)],
    SpendsAFixCheckOnAnEdit: [*START, step("submit", role="lead", blocking=1), step("edit", what="fix"),
                              step("review", expect={"kind": "fix"}), step("submit", role="lead"),
                              step("edit", what="after-clean"), step("review", expect={"kind": "edit"}),
                              step("submit", role="lead", blocking=1), step("edit", what="fix"),
                              step("review", expect={"kind": "fix"})],
}


@pytest.mark.parametrize("wrong", WRONG, ids=lambda d: d.__name__)
def test_a_wrong_driver_is_caught(wrong):
    history = {"name": "h", "why": "w", "steps": WRONG[wrong]}
    assert run.play(history, Model()) is None
    assert run.play(history, wrong()) is not None


def test_the_first_differing_step_is_reported():
    history = {**BLOCKED, "steps": [step("open", unit="U1"), step("commit"), step("edit", what="build")]}
    assert run.play(history, Model()) == "blocked step 2 (commit): code is 1, expected 0"


@pytest.mark.parametrize("bad", [
    {"do": "deploy", "expect": {"code": 0}}, {"do": "commit", "expect": {}},
    {"do": "commit", "expect": {"code": 0, "output": "x"}}, {"do": "commit", "command": "ship commit",
                                                            "expect": {"code": 0}}])
def test_a_malformed_history_is_refused(tmp_path, bad):
    path = tmp_path / "h.json"
    path.write_text(json.dumps({"name": "n", "why": "w", "steps": [bad]}))
    with pytest.raises(ValueError):
        run.load(path)
    assert run.main([str(tmp_path)]) == 1


RECORDED_HISTORIES = sorted((review.DEFAULT_CASES / "histories").glob("*.json"))


@pytest.mark.skipif(not RECORDED_HISTORIES, reason="no recorded histories on this machine")
@pytest.mark.parametrize("path", RECORDED_HISTORIES, ids=lambda p: p.stem)
def test_the_recorded_histories_agree_with_the_rules(path):
    assert run.play(run.load(path), Model()) is None


@pytest.mark.skipif(not RECORDED_HISTORIES, reason="no recorded histories on this machine")
@pytest.mark.parametrize("wrong", WRONG, ids=lambda d: d.__name__)
def test_the_recorded_histories_catch_a_wrong_driver(wrong):
    assert any(run.play(run.load(path), wrong()) for path in RECORDED_HISTORIES)
