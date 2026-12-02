# ship-loop skills

Agent skills for building a planned feature end to end with AI agents. A driver ships the plan unit by unit. Each unit is:
- implemented by a builder agent;
- reviewed in a fresh context;
- root-fixed;
- measured mechanically (mutation, duplication, complexity);
- certified against its plan section, and committed.

A controller script enforces the gates, so the discipline doesn't depend on the agent remembering it.

The run also measures itself. After every round, a script reads the agents' transcripts. It turns repeated work into tools for the project being built, and fixes the briefs.

Written for Claude Code.

## The skills

| Skill | What it does |
|---|---|
| `ship-loop/` | The driver. It locks the plan, orders the units by how many others wait on them, equips the run (CPU budget, project tools, brief template), ships every unit through `ship-unit`, measures each round, and gives a final accounting. It holds the controller and the helpers. |
| `ship-unit/` | One unit, end to end: anti-stub implementation, clean-context review, the root-fix loop, the quality gauntlet, the conformance verdict, the certified commit. It can also run on its own for a single feature. |
| `ship-models/` | Which model each role uses (orchestrator, builder, reviewer, alternate reviewer, scout, exceptional), as ordered lists that the escalation ladder climbs. |
| `root-fix/` | Root-cause diagnosis before any fix. It rejects band-aids. It runs interactively, or unattended inside `ship-unit`. |

## What the controller enforces (`ship-loop/scripts/plan-guard.py`)

- **Plan lock:** the plan is hashed at the start, and a changed plan is refused unless it is deliberately relocked.
- **Briefs:** each unit's brief is copied from the plan verbatim, never retyped.
- **Commit gate:** a `commit-msg` hook rejects any commit without a token, and a token needs a clean conformance verdict.
- **Review loop:**
  - every review, repair and takeover agent is registered, and rounds are counted from those records;
  - the cap is 4 rounds;
  - loop signals stop it earlier: a finding that returns after it was fixed, fix-caused findings that are not falling, the same flow twice, a repair that broke its neighbour, a finding repeating three times;
  - the escalation ladder: a design review (state table), then a takeover by the next step of the `exceptional` role, then a verify review, then a stop with two lines for the user.
- **File claims:**
  - a file belongs to one open unit;
  - conflicts are refused when the claim is made, not at commit;
  - the commit hook refuses another unit's files.
- **Status:** `status --order` lists units by fan-out, with what each waits on, since when, and idle alerts.
- **Audit:** an append-only, hash-chained decision log, and a final audit of plan against git.

## Helpers (`ship-loop/tools/bin/`, bash)

| Command | Use |
|---|---|
| `cpu` | One CPU token pool for nested parallel jobs. It counts affinity, cgroup quota and a budget, keeps a fair queue, and can hold heavy jobs while a host-health command fails. |
| `waitfor` | One blocking wait on a file pattern, a process or a file's removal, instead of polling. |
| `show` | Several file ranges in one call. It refuses files that usually hold secrets. |
| `replace` | Exact, literal replacement that fails unless it matches exactly once. |
| `mine` | Measures a round of agent transcripts: repeated commands and sequences, hook refusals, waits, timeouts, re-reads, idle gaps, tokens. It proposes tools and brief fixes. |

`ship-loop/references/run-tooling.md` holds the rules for the project-specific tools the driver builds for each project:
- lookup;
- an impact-aware test runner;
- tiered throwaway databases;
- shared fixtures;
- lanes balanced by duration;
- briefs as files.

## Requirements

- **Shell tools:** bash, git, jq 1.6+, flock, awk, coreutils.
- **Python 3.9+** for the controller and the quality runner (standard library only).
- **The `compound-engineering` Claude Code plugin**, for `ce-plan`, `ce-work`, `ce-compound` and its reference files.
- **Optional, for the quality legs:**
  - `mutator`, `crapper` and `dryer` (github.com/unclebob), installed at pinned commits by `ship-loop/tools/scripts/tools-sync.sh`;
  - `jscpd` for duplication in PHP and JavaScript;
  - a mutation adapter in `ship-loop/scripts/mutation_adapters/` for any language `mutator` does not read.

## Install

```bash
curl -fsSL https://raw.githubusercontent.com/dcb/ce-ship-loop/main/install.sh | bash
```

It downloads this repository and puts the four skills in `~/.claude/skills/`. A skill folder of the same name that is already there is moved to `~/.claude/skills.bak/<name>-<time>`, never overwritten. It then lists anything still missing on the machine (`jq`, `flock`, `python3`…). It uses no `sudo`.

Options go after `bash -s --`:
- `--with-tools`: also installs the optional quality tools, which need Python 3.11+;
- `--ref <tag or commit>`: installs that version instead of `main`;
- `--dir <folder>`: uses another skills folder.

```bash
curl -fsSL https://raw.githubusercontent.com/dcb/ce-ship-loop/main/install.sh | bash -s -- --with-tools
```

Restart Claude Code afterwards. By hand: copy the four folders into `~/.claude/skills/`.

## Tests

```bash
bash ship-loop/scripts/plan-guard-selftest.sh
```

```bash
bash ship-loop/scripts/quality-run-selftest.sh
```

```bash
bash ship-loop/tests/tools-selftest.sh
```

```bash
python3 -m unittest discover -s ship-loop/tests
```

```bash
ship-loop/tests/dry-run.sh
```

```bash
bash ship-models/scripts/ship-models-selftest.sh
```

`dry-run.sh` plays a 5-unit plan on a throwaway Go project. It covers:
- critical-path order;
- a file claimed by two units;
- a complexity breach caught at build time;
- a looping unit sent up the escalation ladder;
- the CPU budget;
- the transcript miner.

## License

MIT. See [LICENSE](LICENSE).
