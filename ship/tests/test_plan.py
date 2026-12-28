import plan
import pytest


def problems(text):
    return " ".join(plan.parse(text).problems)


def test_reads_fields_with_and_without_dashes():
    units = plan.parse(
        "### U1. First\n\n**Area:** a\n**Kind:** contract\n**Size:** ~1,200 lines (700/0/500)\n"
        "### U2. Second\n- **Area:** b\n- **Dependencies:** U1, S2U3 and\n  the menu\n- **Core first:** The lock and its caller.\n\nU7 is mentioned here.\n"
    ).units
    assert (units["U1"].area, units["U1"].size) == ("a", 1200)
    assert (units["U2"].area, units["U2"].dependencies) == ("b", ["U1"])
    assert units["U2"].core_first.startswith("The lock and its caller.")


def test_obsolete_design_review_is_refused_and_names_core_first(project):
    (project.repo / "old.md").write_text("### U1. First\n**Design review:** required\n")
    refused = project.ship("plan", "old.md", code=1)
    assert "uses Design review" in refused["message"] and "**Core first:**" in refused["message"]
    assert "must say what to build" in problems("### U1. First\n**Core first:**\n")


def test_a_dependency_list_below_its_label_is_read():
    units = plan.parse("### U1. A\n### U2. B\n### U3. C\n**Dependencies:**\n\n- U1\n- U2\n").units
    assert units["U3"].dependencies == ["U1", "U2"]


@pytest.mark.parametrize("heading", ["### U8a. Oven", "### U8a Oven", "#### U8. Oven", "### U8 Oven", "### **U8. Oven**", "## U8: Oven"])
def test_a_heading_not_read_as_a_unit_is_refused_by_name(heading):
    assert "'%s' on line 2" % heading in problems("### U1. A\n%s\n" % heading)


def test_a_circle_names_its_units():
    text = "### U1. A\n**Dependencies:** U3\n### U2. B\n**Dependencies:** U1\n### U3. C\n**Dependencies:** U2\n### U4. D\n"
    found = problems(text)
    assert "wait for each other" in found and all(u in found for u in ("U1", "U2", "U3")) and "U4" not in found


@pytest.mark.parametrize(
    ("text", "says"),
    [
        ("### U1. A\n### U1. B\n", "U1 is planned twice"),
        ("### U1. A\n**Dependencies:** U9\n", "U1 depends on U9"),
        ("### U1. A\n### U2. B\n**Dependencies:** U1a\n", "U2 depends on U1a"),
        ("### U1. A\n**Dependencies:** U1\n", "wait for each other"),
        ("### U1. A\n### U2. B\n### U3. C\n### U4. D\n**Dependencies:** U1-U3\n", "U4 gives its dependencies as a range"),
        ("# Nothing\n", "no units"),
        ("### U1. A\n### U2. B\n### U3. C\n**Dependencies:** U1\n**dependencies:** U2\n", "U3 gives 'Dependencies' a second time on line 5"),
        ("### U1. A\n```\n### U2. B\n", "opened on line 2 is never closed"),
    ],
)
def test_other_plans_that_cannot_be_built_in_order(text, says):
    assert says in problems(text)


def test_headings_inside_code_blocks_are_text():
    parsed = plan.parse("### U1. A\n```sh\n## not a section\n### U8a. Example\n```\n**Dependencies:** U2\n### U2. B\n")
    assert parsed.problems == []
    assert parsed.units["U1"].dependencies == ["U2"] and "U8a" in parsed.units["U1"].text


def test_plan_command_lists_large_units_and_refuses_disorder(project):
    (project.repo / "big.md").write_text("### U1. A\n**Size:** 1,201\n### U2. B\n**Size:** 1200 lines\n")
    assert project.ship("plan", "big.md")["over_size"] == {"U1": 1201}
    (project.repo / "bad.md").write_text("### U8a. A\n")
    refused = project.ship("plan", "bad.md", code=1)
    assert "U8a" in refused["message"] and refused["next"] == "ship plan bad.md"
    assert project.ship("plan", "missing.md", code=2)["ok"] is False


def test_plain_prose_after_single_line_workflow_fields_does_not_hide_them():
    unit = plan.parse("### U1. First\n### U2. Second\n**Pictures:** yes\nDescribe the screen.\n"
                      "**Builder:** sol\nDescribe the work.\n**Continues:** U1\nDo the rest.\n").units["U2"]
    assert (unit.pictures, unit.builder, unit.continues) == (True, "sol", "U1")
    for given in ("yes.", "yes, first page", ""):
        assert plan.parse("### U1. First\n**Pictures:** " + given).problems
