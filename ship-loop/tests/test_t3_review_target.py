import json
from pathlib import Path
import runpy
import subprocess
import sys
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "t3-review-target.py"
resolve = runpy.run_path(str(SCRIPT))["review_target"]


def provider(instance, driver, *models, cross_provider=True, enabled=True):
    return {
        "providerInstanceId": instance,
        "driverKind": driver,
        "canRunChildTask": enabled,
        "canRunCrossProviderChildTask": cross_provider,
        "models": [{"id": model} for model in models],
    }


def catalog(lead):
    return {
        "features": {"appOwnedSubagents": True},
        "inheritedProviderInstanceId": lead,
        "providers": [
            provider("codex", "codex", "gpt-example"),
            provider("claude-one", "claudeAgent", "claude-haiku-example", "claude-opus-example"),
            provider("claude-two", "claudeAgent", "claude-sonnet-example"),
            provider("agy", "antigravity", "claude-opus-example", "gemini-example"),
        ],
    }


class ReviewTargetTest(unittest.TestCase):
    def test_each_lead_can_review_through_another_provider(self):
        routes = (
            ("codex", "gpt-example", "claude-one", "claude-opus-example"),
            ("claude-one", "claude-opus-example", "agy", "gemini-example"),
            ("agy", "gemini-example", "codex", "gpt-example"),
        )
        for author, model, reviewer, review_model in routes:
            with self.subTest(lead=author):
                result = resolve(catalog(author), author, model)
                self.assertEqual((result["providerInstanceId"], result["model"]), (reviewer, review_model))

    def test_selection_follows_the_author_when_the_lead_differs(self):
        result = resolve(catalog("agy"), "claude-one", "claude-opus-example")
        self.assertEqual(result["providerInstanceId"], "agy")
        self.assertEqual(result["model"], "gemini-example")

    def test_pinned_targets_cannot_reuse_the_authors_harness_or_model_family(self):
        for pinned in ({"provider_id": "claude-two"}, {"provider_id": "agy", "model_id": "claude-opus-example"}):
            with self.subTest(pinned=pinned), self.assertRaisesRegex(ValueError, "no independent review"):
                resolve(catalog("claude-one"), "claude-one", "claude-opus-example", **pinned)

    def test_author_model_family_can_differ_from_its_driver(self):
        with self.assertRaisesRegex(ValueError, "no independent review"):
            resolve(catalog("agy"), "agy", "claude-opus-example", provider_id="claude-one")

    def test_native_claude_builder_alias_still_has_a_known_family(self):
        result = resolve(catalog("claude-one"), "claude-one", "sonnet")
        self.assertEqual(result["model"], "gemini-example")

    def test_eligibility_depends_on_cross_provider_access_from_the_lead(self):
        data = catalog("codex")
        data["providers"][-1]["canRunCrossProviderChildTask"] = False
        with self.assertRaisesRegex(ValueError, "no independent review"):
            resolve(data, "claude-one", "claude-opus-example", provider_id="agy")
        data["inheritedProviderInstanceId"] = "agy"
        result = resolve(data, "claude-one", "claude-opus-example", provider_id="agy")
        self.assertEqual(result["model"], "gemini-example")

    def test_disabled_pinned_provider_is_never_substituted(self):
        data = catalog("codex")
        data["providers"][1]["canRunChildTask"] = False
        with self.assertRaisesRegex(ValueError, "requested: claude-one"):
            resolve(data, "codex", "gpt-example", provider_id="claude-one")
        self.assertEqual(resolve(data, "codex", "gpt-example")["providerInstanceId"], "claude-two")

    def test_unknown_author_model_cannot_establish_independence(self):
        with self.assertRaisesRegex(ValueError, "model's family"):
            resolve(catalog("codex"), "codex", "unknown")

    def test_cli_accepts_the_wrapped_mcp_response(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--author-provider", "agy", "--author-model", "gemini-example"],
            input=json.dumps({"structuredContent": catalog("agy")}),
            text=True,
            capture_output=True,
            check=True,
        )
        self.assertEqual(json.loads(result.stdout)["providerInstanceId"], "codex")
