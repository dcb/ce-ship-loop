"""The instructions stay short, name only what the tool has, and state each limit once."""

import argparse
import re

import pytest
import ship
from conftest import SHIP

ROOT = SHIP.parent
SKILLS = [ROOT / name / "SKILL.md" for name in ("ship", "ship-builder", "ship-planner", "ship-models", "root-fix")]
CHECKLIST = SHIP / "checklist.md"
INSTRUCTIONS = [*SKILLS, CHECKLIST, ROOT / "root-fix/pipeline-mode.md"]
TEXTS = [*INSTRUCTIONS, *sorted((SHIP / "briefs").glob("*.md"))]
READ_BY_PEOPLE = [ROOT / "README.md"]

LIMITS = {
    "planned lines of a unit": r"\b1[,.]?000\b",
    "written lines at which a unit is split": r"\b1[,.]?500\b",
    "fix checks": r"\b(?:two|2|second) fix checks?\b",
    "minutes of the commit check": r"\b(?:10|ten)[ -]minutes?\b",
    "minutes of mutation testing": r"\b(?:30|thirty)[ -]minutes?\b",
    "steps without a result before mutation testing goes": r"\btwo steps in a row\b",
    "open units": r"\b(?:4|four) (?:open )?units\b",
    "questions of the checklist": r"\b(?:12|twelve)\b(?=[ -]questions?)",
}
MODEL = re.compile(
    r"\b(?:(?:claude|opus|sonnet|haiku|fable|gpt|sol|terra|luna|astra|gemini|neon|carbon|grok|glm)(?:[ -][a-z]+)?[ -]?v?\d|o\d\b)", re.I
)


def commands(text):
    """Every `ship ...` in a code span or on a line of a code block, also one that follows another command there."""
    blocks = re.findall(r"^```.*?\n(.*?)^```", text, re.S | re.M)
    prose = re.sub(r"^```.*?\n.*?^```", "", text, flags=re.S | re.M)
    spans = [span for part in re.split(r"\n\s*\n", prose) for span in re.findall(r"`([^`]+)`", part)]
    lines = [line for block in blocks for line in block.splitlines()] + spans
    single = [command for line in lines for command in re.split(r"&&?|\|\||;|\s\|\s", line)]
    return [command.split() for command in single if re.match(r"\s*ship\s", command)]


def options_in(words):
    return {option for word in words for option in re.findall(r"^\[?(--?[A-Za-z][A-Za-z-]*)", word)}


def known():
    """{command: its options}, from the tool."""
    sub = next(a for a in ship.parser()._actions if isinstance(a, argparse._SubParsersAction))
    return {name: {o for a in p._actions for o in a.option_strings} for name, p in sub.choices.items()}


def wrong_commands(text, tool):
    wrong = []
    for words in commands(text):
        rest = words[1:]
        while rest and rest[0] in ("--run", "--json"):
            rest = rest[2 if rest[0] == "--run" else 1 :]
        if not rest or rest[0] not in tool or not options_in(rest) <= tool[rest[0]]:
            wrong.append(" ".join(words))
    return wrong


def repeated_limits(texts):
    places = {name: [path for path, text in texts.items() if re.search(limit, text, re.I)] for name, limit in LIMITS.items()}
    return {name: found for name, found in places.items() if len(found) > 1}


def read(paths):
    return {str(p.relative_to(ROOT)): re.sub(r"\s+", " ", p.read_text(encoding="utf-8")) for p in paths}


@pytest.mark.parametrize("path", SKILLS, ids=lambda p: p.parent.name)
def test_a_skill_is_short_and_has_its_header(path):
    text = path.read_text(encoding="utf-8")
    header = re.match(r"---\nname: (.+)\ndescription: (.+)\n---\n", text)
    assert header and header[1] == path.parent.name and len(header[2]) <= 1024
    assert text.count("\n") < 200 and len(text.encode()) <= 18_000


def test_all_text_together_and_what_a_builder_reads_stay_small():
    assert sum(p.stat().st_size for p in TEXTS) <= 60_000
    assert (ROOT / "ship-builder/SKILL.md").stat().st_size + CHECKLIST.stat().st_size <= 20_000  # the rest is for the unit's own text


def test_the_checklist_has_at_most_twelve_questions():
    assert 0 < len(re.findall(r"^\d+\. ", CHECKLIST.read_text(encoding="utf-8"), re.M)) <= 12


@pytest.mark.parametrize("path", TEXTS + READ_BY_PEOPLE, ids=lambda p: str(p.relative_to(ROOT)))
def test_a_text_names_only_commands_files_and_models_that_hold(path):
    text = path.read_text(encoding="utf-8")
    assert wrong_commands(text, known()) == []
    assert MODEL.findall(text) == []
    missing = [name for name in re.findall(r"`(\.\./[\w./-]+)`", text) if not (path.parent / name).exists()]
    assert missing == []


def test_each_limit_stands_in_one_text():
    assert repeated_limits(read(INSTRUCTIONS + READ_BY_PEOPLE)) == {}


def test_what_these_tests_are_there_to_catch():
    tool = known()
    assert {"plan", "start", "next", "review", "submit", "commit", "area", "status", "upgrade"} == set(tool)
    assert wrong_commands("Run `ship --run RUN --json status`, then `ship review U1 --exit cut --reason R`.", tool) == []
    assert wrong_commands("Run `ship finish U1`.", tool) == ["ship finish U1"]
    assert wrong_commands("```\nship status --all\n```", tool) == ["ship status --all"]
    assert wrong_commands("Run `ship status -x`, `ship status [-Q]`.", tool) == ["ship status -x", "ship status [-Q]"]
    assert wrong_commands("Run `ship status && ship finish U1 & ship end`.", tool) == ["ship finish U1", "ship end"]
    assert wrong_commands("Run `cd there; ship finish U1 | tail`.", tool) == ["ship finish U1"]
    assert wrong_commands("Run `ship status --json`.", tool) == ["ship status --json"]  # it goes before the command
    assert wrong_commands("Run `ship commit U1\n--force`.", tool) == ["ship commit U1 --force"]
    assert list(repeated_limits({"a": "at most 1,500 lines", "b": "past 1500"})) == ["written lines at which a unit is split"]
    assert repeated_limits({"a": "at most 1,500 lines, never 1,500"}) == {}
    assert all(MODEL.search(name) for name in ("claude-opus-9", "Opus 9.1", "gpt-9", "Sonnet 9", "gemini 9", "o4-mini"))
    assert not MODEL.search("Claude, `ship-models` and section 2")
