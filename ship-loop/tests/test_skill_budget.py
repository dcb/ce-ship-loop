"""The instructions an agent reads have a budget: a new rule replaces an old one.

Every agent of a run reads these files, and every turn carries them again. A measured build
showed that rules added here did not lower the defects reviewers found, while the text they
added was paid for on every turn. To add a rule, remove one, or turn one into a check the
controller makes. Raise the budget only with the owner's yes.

Run: python3 -m unittest discover -s ship-loop/tests -v
"""
import unittest
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2]
FILES = [SKILLS / "ship-loop" / "SKILL.md", SKILLS / "ship-unit" / "SKILL.md"] + sorted(
    (SKILLS / "ship-loop" / "references").glob("*.md")
)
BUDGET_WORDS = 24900


class SkillBudget(unittest.TestCase):
    def test_the_instructions_stay_within_their_budget(self):
        words = {path.relative_to(SKILLS).as_posix(): len(path.read_text(encoding="utf-8").split()) for path in FILES}
        total = sum(words.values())
        self.assertLessEqual(
            total, BUDGET_WORDS,
            "the skill's instructions are %d words and the budget is %d: remove a rule, or make "
            "it a check, before adding one.\n%s"
            % (total, BUDGET_WORDS, "\n".join("%6d %s" % (n, f) for f, n in sorted(words.items()))),
        )


if __name__ == "__main__":
    unittest.main()
