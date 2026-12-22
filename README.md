# Build a plan with AI agents

Skills and a small tool that let AI agents build a plan of many units over days, without losing track and without certifying their
own work.

- A **lead** starts the agents, decides, and reports to you.
- A **builder** writes one unit, from its plan text to its commit, in a checkout of its own.
- **Reviewers** in fresh sessions read the unit's change. After the fixes, one reads only the fixes.
- **`ship`** keeps the record. It commits a unit only when its review is finished and the project's checks passed on exactly that
  code.

It works in Claude Code, Codex and Google Antigravity, also mixed, and with T3 Code to start agents of several providers.

## Use it

1. Give the repository a `ship.toml` with the build branch and three commands of your own: the check before a commit, the one at
   the end of an area, and the one at the end of the step. The [contract](ship/CONTRACT.md) describes it in section 2.
2. Ask for the skill `ship-planner` to turn your draft into units, with one review of the plan.
3. Ask for the skill `ship` to build it. Ask it again at any time, in any session, how the build stands.

| Part | For |
|---|---|
| [`ship/SKILL.md`](ship/SKILL.md) | The lead |
| [`ship-builder/SKILL.md`](ship-builder/SKILL.md) | The builder |
| [`ship-planner/SKILL.md`](ship-planner/SKILL.md) | Whoever prepares the plan |
| [`ship/checklist.md`](ship/checklist.md) | What builders check before a review, and lead reviewers in it |
| [`ship-models/SKILL.md`](ship-models/SKILL.md) | Which model and account runs each role. It always takes the newest version |
| [`root-fix/SKILL.md`](root-fix/SKILL.md) | Finding the cause of a bug together with you. Not part of a build |
| [`ship/CONTRACT.md`](ship/CONTRACT.md) | Commands, settings, record and plan format |
| [`evals/README.md`](evals/README.md) | Replaying recorded reviews, to judge a new version before its release |

## Install

### The new process, one version beside another

`ship`, `ship-builder` and `ship-planner` replace the skills of the earlier process step by step. They are installed by version,
from a clean checkout:

```bash
bash install.sh --version v2.0
```

A version is a tag of this repository, named `v` and numbers. Its files go read-only into `~/.local/share/ship/<version>/` and are
never changed there. A build keeps the version it started with until `ship upgrade`, so installing is safe while builds run. It
needs Python 3.11 or newer, git and flock.

- `~/.local/bin/ship` starts the newest version installed, which hands a call over to the version of the build at hand.
- `~/.claude`, every other `~/.claude*` folder with a `.claude.json`, Codex and Antigravity get the three skills as a short text
  that leads to the instructions of that version, through `ship status`. The older skills are not touched.
- Installing the same version again changes nothing. It restores files that were edited and keeps the edited copy in
  `~/.local/share/ship/.edited/`. `ship status` names such files.
- Refused are a checkout with uncommitted changes, a tag that has moved since it was installed, a version that lacks a file or does
  not start, and a skill or command called `ship`, `ship-builder` or `ship-planner` that came from somewhere else.

### The earlier process

`ship-loop`, `ship-unit` and `ship-plan` stay until the last build that uses them has finished. `bash install.sh` without
`--version` installs them for each harness it finds, together with `ship-models`, `root-fix` and the Compound Engineering plugin.
`bash install.sh --help` lists the options. They are described in [`ship-loop/SKILL.md`](ship-loop/SKILL.md) and
[run-tooling](ship-loop/references/run-tooling.md), and the settings of its mutation runs in an earlier version of this file:
`git show 0d02fda:README.md`.

## Change it

Each rule stands once, in the text of the one who must act on it. A rule that is added replaces another one. A new version is
released only after the replay in `evals/` shows that its reviews still find what they must.

```bash
python3 -m pytest ship evals
bash ship-models/scripts/ship-models-selftest.sh
```

The tests of the text check its size, the commands it names, and that no limit stands in two places. The tests of the earlier
process are in `ship-loop/tests` and `ship-loop/scripts/*-selftest.sh`.

## License

MIT. See [LICENSE](LICENSE).
