#!/usr/bin/env python3
"""Choose an independent review target from T3's live delegation catalog."""

import argparse
import json
import re
import sys


DRIVERS = ("codex", "claudeAgent", "antigravity")
CLAUDE_ALIASES = {"opus", "sonnet", "fable", "haiku"}
SMALL_MODEL = re.compile(r"(?:^|[-_])(mini|nano|haiku|flash)(?:[-_]|$)", re.I)


def model_family(model):
    model = model.lower()
    if model.startswith(("gpt-", "codex-")) or re.match(r"^o[1-9](?:-|$)", model):
        return "OpenAI"
    if model.startswith("claude-"):
        return "Anthropic"
    if model.startswith("gemini-"):
        return "Google"
    return None


def review_target(catalog, author_provider, author_model, provider_id=None, model_id=None):
    providers = catalog["providers"]
    lead = catalog["inheritedProviderInstanceId"]
    if not lead or not catalog["features"]["appOwnedSubagents"]:
        raise ValueError("T3 delegation is unavailable in this thread")

    author = next((p for p in providers if p["providerInstanceId"] == author_provider), None)
    if author is None or author["driverKind"] not in DRIVERS:
        raise ValueError("author's T3 provider is missing or unsupported")
    author_driver = author["driverKind"]
    family = model_family(author_model)
    if author_driver == "claudeAgent" and author_model.lower() in CLAUDE_ALIASES:
        family = "Anthropic"
    if family is None:
        raise ValueError("cannot establish the author model's family: " + author_model)

    if provider_id == author_provider:
        raise ValueError("the requested review provider is also the author provider")
    # Rotate through the supported harnesses so each can lead or review. Within
    # a harness, preserve the preference order returned by the live catalog.
    author_index = DRIVERS.index(author_driver)
    review_drivers = DRIVERS[author_index + 1:] + DRIVERS[:author_index]
    for driver in review_drivers:
        for provider in providers:
            instance = provider["providerInstanceId"]
            if provider["driverKind"] != driver or (provider_id and instance != provider_id):
                continue
            if not provider["canRunChildTask"]:
                continue
            if instance != lead and not provider["canRunCrossProviderChildTask"]:
                continue
            for entry in provider["models"]:
                model = entry["id"]
                if model_id and model != model_id:
                    continue
                review_family = model_family(model)
                if review_family and review_family != family and not SMALL_MODEL.search(model):
                    return {"providerInstanceId": instance, "driverKind": driver, "model": model}

    requested = " ".join(value for value in (provider_id, model_id) if value) or "any provider"
    raise ValueError(
        "no independent review target for %s / %s (requested: %s)"
        % (author_provider, author_model, requested)
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--author-provider", required=True, help="author's T3 provider instance ID")
    parser.add_argument("--author-model", required=True, help="author's resolved or executed model ID")
    parser.add_argument("--provider", help="require this exact reviewer provider instance ID")
    parser.add_argument("--model", help="require this exact reviewer model ID")
    args = parser.parse_args()
    try:
        snapshot = json.load(sys.stdin)
        target = review_target(
            snapshot.get("structuredContent", snapshot),
            args.author_provider,
            args.author_model,
            args.provider,
            args.model,
        )
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        parser.exit(1, "T3 review target unavailable: %s\n" % error)
    print(json.dumps(target))


if __name__ == "__main__":
    main()
