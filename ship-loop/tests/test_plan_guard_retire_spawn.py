"""retire-spawn: a reviewer that never submitted (its provider refused the task) is retired with a logged reason, so
the round it belonged to can be recorded from the reviewers that did run. U11, 2026-12-16: the Codex adversarial
reviewer was refused by its provider's filter, an Opus reviewer replaced it, and `findings` refused the round for
the missing slot.

Run: python3 -m unittest discover -s ship-loop/tests -v
"""
import json
import unittest

from test_plan_guard_review import RUN, UNIT, Harness, blocking


class RetireSpawn(Harness):
    def spawn_review(self):
        word, body, _, _ = self.guard("spawn", "--run-id", RUN, "--unit", UNIT, "--role", "review")
        self.assertEqual(word, "SPAWNED")
        return body["reviews"] + body["verifies"] + body["repairs"] + body["takeovers"] - 1

    def retire(self, index, reason="the provider refused the task; replaced by spawn 1"):
        return self.guard("retire-spawn", "--run-id", RUN, "--unit", UNIT, "--spawn", str(index), "--reason", reason)

    def test_a_retired_reviewer_no_longer_holds_up_the_round(self):
        refused = self.spawn_review()
        ran = self.spawn_review()
        path = self.tmp / "f.json"
        path.write_text(json.dumps({"unit": UNIT, "findings": [blocking("a")]}), encoding="utf-8")
        self.assertEqual(self.submit("findings", path, index=ran)[0], "SUBMITTED")
        word, body, _, _ = self.guard("findings", "--run-id", RUN, "--unit", UNIT, "--file", str(path))
        self.assertEqual((word, body["spawns"]), ("REFUSED", [refused]))

        word, _, rc, _ = self.retire(refused)
        self.assertEqual((word, rc), ("RETIRED", 0))
        word, _, _, _ = self.guard("findings", "--run-id", RUN, "--unit", UNIT, "--file", str(path))
        self.assertEqual(word, "FINDINGS_RECORDED")
        logged = [e for e in self.log_entries() if "retired" in e["text"] and "provider refused" in (e.get("because") or "")]
        self.assertEqual(len(logged), 1)

    def test_a_reviewer_that_submitted_cannot_be_retired(self):
        index = self.spawn_review()
        path = self.tmp / "f.json"
        path.write_text(json.dumps({"unit": UNIT, "findings": []}), encoding="utf-8")
        self.assertEqual(self.submit("findings", path, index=index)[0], "SUBMITTED")
        self.assertEqual(self.retire(index)[0], "REFUSED")

    def test_a_reason_is_required_and_a_retired_key_cannot_submit(self):
        index = self.spawn_review()
        self.assertEqual(self.retire(index, reason="")[0], "REFUSED")
        self.assertEqual(self.retire(index)[0], "RETIRED")
        path = self.tmp / "f.json"
        path.write_text(json.dumps({"unit": UNIT, "findings": []}), encoding="utf-8")
        self.assertEqual(self.submit("findings", path, index=index)[0], "REFUSED")


if __name__ == "__main__":
    unittest.main()
