"""Read a plan file: its units, their order, and the requirements they cite (CONTRACT.md, section 5)."""

import graphlib
import re
from dataclasses import dataclass, field

PLANNED_LINES = 1200  # a unit planned above this is listed for splitting

UNIT_HEADING = re.compile(r"^###\s+(U\d+)\.\s*(.*?)\s*$")
UNIT_LIKE_HEADING = re.compile(r"^#{1,6}\s+[*_`]*(U-?\d+\w*)")
SECTION_HEADING = re.compile(r"^#{1,3}\s")
FIELD = re.compile(r"^(?:[-*+]\s+)?\*\*([A-Za-z][A-Za-z /-]*?)\s*:?\*\*\s*:?\s*(.*)$")
FENCE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
UNIT_REF = re.compile(r"\bU\d+\w*")  # S2U4 does not match: it belongs to an earlier step and counts as done
UNIT_RANGE = re.compile(r"\bU\d+(?:\s*(?:-|–|—|\.{2,3}|to|through)\s*U\d+|[-–—]\d+)\b")
DEFINITION = re.compile(r"^[-*+]\s+\**([A-Z]{1,6}\d+)\b")
CITED = re.compile(r"\b[A-Z]{1,6}\d+\b")
READ = {"Area", "Dependencies", "Size", "Kind", "Requirements", "Core first", "Builder", "Review", "Pictures", "Continues", "Critical", "Holds"}


@dataclass
class Unit:
    id: str
    title: str
    text: str
    area: str = ""
    size: int | None = None
    dependencies: list = field(default_factory=list)
    requirements: list = field(default_factory=list)
    core_first: str = ""
    builder: str = ""
    review: str = ""
    pictures: bool = False
    continues: str = ""
    critical: bool = False

    @property
    def contract_only(self):
        return bool(re.search(r"^\W*Kind\W*:\W*contract", self.text, re.M | re.I))


@dataclass
class Plan:
    units: dict  # id -> Unit, in the plan's order
    problems: list  # why the plan cannot be built in order, one sentence each
    definitions: dict  # requirement id -> its text
    outside: list

    def areas(self):
        found = {}
        for unit in self.units.values():
            if unit.area:
                found.setdefault(unit.area, []).append(unit.id)
        return found

    def needs(self, unit):
        """Every unit this one depends on, directly or through others."""
        seen, todo = set(), list(self.units[unit].dependencies)
        while todo:
            dependency = todo.pop()
            if dependency not in seen and dependency in self.units:
                seen.add(dependency)
                todo += self.units[dependency].dependencies
        return seen


def parse(text):
    lines = text.splitlines()
    prose, problems = _blank_code_blocks(lines)
    starts = []
    for number, line in enumerate(prose):
        heading = UNIT_HEADING.match(line)
        if heading:
            starts.append((number, heading.group(1), heading.group(2)))
        elif UNIT_LIKE_HEADING.match(line):
            why = "The heading '%s' on line %d looks like a unit but is not read as one. Write '### U<number>. Title', without a letter."
            problems.append(why % (line.strip(), number + 1))
    units, holds, outside, previous = {}, {}, [], 0
    for start, uid, title in starts:
        end = next((n for n in range(start + 1, len(prose)) if SECTION_HEADING.match(prose[n])), len(prose))
        if part := "\n".join(lines[previous:start]).strip():
            outside.append(part)
        previous = end
        if uid in units:
            problems.append("%s is planned twice. Give the one on line %d another number." % (uid, start + 1))
            continue
        fields, twice = _fields(prose[start + 1 : end])
        builder = fields.get("Builder", "").strip()
        pictures = fields.get("Pictures", "no").lower()
        if "Design review" in fields:
            problems.append("%s uses Design review. Name the working core with **Core first:** instead." % uid)
        if "Core first" in fields and not fields["Core first"].strip():
            problems.append("%s must say what to build in **Core first:**." % uid)
        if pictures not in ("yes", "no"):
            problems.append("%s must give Pictures as exactly yes or no." % uid)
        if builder and not re.fullmatch(r"(?:neon|sol|sonnet|opus\s*[:—-]\s*\S.*)", builder):
            problems.append("%s must name neon, sol, sonnet, or opus with a reason after a colon." % uid)
        problems += ["%s gives '%s' a second time on line %d. Join the two." % (uid, name, start + 2 + n) for name, n in twice]
        size = re.search(r"\d[\d,. ]*", fields.get("Size", ""))
        depends = fields.get("Dependencies", "")
        if UNIT_RANGE.search(depends):
            problems.append("%s gives its dependencies as a range. Name each unit." % uid)
        holds[uid] = UNIT_REF.findall(fields.get("Holds", ""))
        units[uid] = Unit(
            uid,
            title,
            "\n".join(lines[start:end]).rstrip(),
            area=fields.get("Area", "").split("\n")[0].strip("` "),
            size=int(re.sub(r"\D", "", size.group())) if size else None,
            dependencies=list(dict.fromkeys(UNIT_REF.findall(depends))),
            requirements=list(dict.fromkeys(CITED.findall(fields.get("Requirements", "")))),
            core_first=fields.get("Core first", "").strip(),
            builder=builder,
            review=fields.get("Review", ""),
            pictures=pictures == "yes",
            continues=fields.get("Continues", "").strip(),
            critical="Critical" in fields,
        )
    for uid, held in holds.items():
        for name in held:
            if name in units and uid not in units[name].dependencies:
                units[name].dependencies.append(uid)
    if not units:
        problems.append("The plan has no units. A unit starts with a heading such as '### U1. Title'.")
    problems += _order_problems(units)
    if part := "\n".join(lines[previous:]).strip():
        outside.append(part)
    return Plan(units, problems, _definitions(lines, prose), outside)


def _blank_code_blocks(lines):
    """The lines with code blocks emptied, so a heading in an example is not read as a unit."""
    out, fence, opened = [], None, 0
    for number, line in enumerate(lines):
        mark = FENCE.match(line)
        if fence is None and mark and not (mark.group(1)[0] == "`" and "`" in mark.group(2)):
            fence, opened = mark.group(1), number + 1
            out.append("")
        elif fence is not None:
            if mark and mark.group(1).startswith(fence) and not mark.group(2).strip():
                fence = None
            out.append("")
        else:
            out.append(line)
    if fence is None:
        return out, []
    return out, ["The code block opened on line %d is never closed, so what follows cannot be read. Close it." % opened]


def _fields(lines):
    """Read the fields and report duplicates, with their line numbers."""
    fields, twice, current = {}, [], None
    for number, line in enumerate(lines):
        found = FIELD.match(line) or re.match(r"^(Pictures?):\s*(.*)$", line, re.I)
        if found:
            current = found.group(1).capitalize()
            if current == "Picture":
                current = "Pictures"
            if current in fields and current in READ:
                twice.append((current, number))
            fields[current] = found.group(2).strip()
        elif current and line.strip():
            fields[current] = (fields[current] + "\n" + line.strip()).strip()
        elif current and fields[current]:
            current = None
        if current == "Core first" or current in ("Builder", "Pictures", "Continues") and fields[current]:
            current = None
    return fields, twice


def _order_problems(units):
    problems = []
    for unit in units.values():
        unknown = [d for d in unit.dependencies if d not in units]
        if unknown:
            why = "%s depends on %s, which this plan does not have. A unit of an earlier step is written S<step>U<number>."
            problems.append(why % (unit.id, ", ".join(unknown)))
    try:
        graphlib.TopologicalSorter({u.id: [d for d in u.dependencies if d in units] for u in units.values()}).prepare()
    except graphlib.CycleError as error:
        circle = " needs ".join(reversed(error.args[1]))
        problems.append("These units wait for each other, so none can start: %s. Remove one of the dependencies." % circle)
    return problems


def _definitions(lines, prose):
    """List items that begin with an id, such as `- R3. ...` or `- **R3. ...**`, with their indented lines."""
    found = {}
    for start, line in enumerate(prose):
        item = DEFINITION.match(line)
        if not item or item.group(1) in found:
            continue
        end = start + 1
        while end < len(prose):
            after = prose[end]
            if re.match(r"[-*+#|]", after) or (after[:1].strip() and not prose[end - 1].strip()):
                break
            end += 1
        found[item.group(1)] = "\n".join(lines[start:end]).rstrip()
    return found
