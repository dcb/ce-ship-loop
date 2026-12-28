# Build a plan with AI agents

Skills and a small tool that let AI agents build a plan of many units over days, without losing track and without certifying their
own work.

- A **lead** starts the agents, decides, and reports to you.
- A **builder** writes one unit, from its plan text to its commit, in a checkout of its own.
- **Reviewers** in fresh sessions read the unit's change. After the fixes, one reads only the fixes. Small edits after that go straight
  to the project's check.
- **`ship`** keeps the record. It commits a unit only when its review is finished and the project's checks passed on exactly that
  code.

It works in Claude Code, Codex and Google Antigravity, also mixed, and with T3 Code to start agents of several providers.

## Use it

1. Give the repository a `ship.toml` with the build branch and three commands of your own: the check before a commit, the one at
   the end of an area, and the one at the end of the step. The [contract](ship/CONTRACT.md) describes it in section 2.
2. Ask for the skill `ship-plan` to turn your draft into units, with one review of the plan.
3. Ask for the skill `ship-loop` to build it. Ask it again at any time, in any session, how the build stands.

| Part | For |
|---|---|
| [`ship-loop/SKILL.md`](ship-loop/SKILL.md) | The lead |
| [`ship-builder/SKILL.md`](ship-builder/SKILL.md) | The builder |
| [`ship-plan/SKILL.md`](ship-plan/SKILL.md) | Whoever prepares the plan |
| [`ship/checklist.md`](ship/checklist.md) | What the lead reviewer settles, and builders read before they start |
| [`ship/simple.md`](ship/simple.md) | The simplest way, sound and fast: what every plan, unit and fix is held to |
| [`ship-models/SKILL.md`](ship-models/SKILL.md) | Which model and account runs each role. It always takes the newest version |
| [`root-fix/SKILL.md`](root-fix/SKILL.md) | Finding the cause of a bug together with you. Not part of a build |
| [`ship/CONTRACT.md`](ship/CONTRACT.md) | Commands, settings, record and plan format |
| [`evals/README.md`](evals/README.md) | Replaying recorded reviews, to judge a new version before its release |

## Install

From a clean checkout of this repository, with Python 3.11 or newer, git and flock:

```bash
bash install.sh                  # the newest version in this checkout
bash install.sh --version v2.1   # that version
```

A version is a tag, named `v` and numbers. Its files go read-only into `~/.local/share/ship/<version>/` and are never changed
there. A build keeps the version it started with until `ship upgrade`, so installing is safe while builds run.

- `~/.local/bin/ship` starts the newest version installed, which hands a call over to the version of the build at hand.
- `~/.claude`, every other `~/.claude*` folder with a `.claude.json`, Codex and Antigravity get the five skills as short texts that
  lead to the instructions of the right version. What lay in their place, also the skills of the process before version 2, is
  moved to `<skills folder>.bak/`. `ship-unit` goes there too: the lead starts a `ship-builder` instead.
- Installing the same version again changes nothing. It restores files that were edited and keeps the edited copy in
  `~/.local/share/ship/.edited/`. `ship status` names such files.
- Refused are a checkout with uncommitted changes, a tag that has moved since it was installed, a version that lacks a file or does
  not start, and a command called `ship` that came from somewhere else.

The process before version 2 is in the history: `git show 0d02fda:README.md`.

## Change it

Each rule stands once, in the text of the one who must act on it. A rule that is added replaces another one. A new version is
released only after the replay in `evals/` shows that its reviews still find what they must.

```bash
python3 -m pytest ship evals
bash ship-models/scripts/ship-models-selftest.sh
```

The tests of the text check its size, the commands it names, and that no limit stands in two places.

## License

MIT. See [LICENSE](LICENSE).
