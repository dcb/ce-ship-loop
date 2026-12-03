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
- **Status:** `status --order` lists units by fan-out, with what each waits on, since when, idle alerts, and alerts for a unit whose last result has waited on the driver longer than `DRIVER_ALERT_MINUTES`.
- **Audit:** an append-only, hash-chained decision log, and a final audit of plan against git.

**Equip-check and related tests.** Before any quality round, `plan-guard.py equip-check --run-id <id> --sample <changed file> [--measure]` prints the real command of the mutation and coverage legs and refuses one that would run the whole test suite. When `CPU_AFFINITY` is set, it also checks that the CPU pool is pinned to it, and with `--measure` it checks the cores the mutation command really uses. `quality` records nothing (`EQUIP_REQUIRED`) until it has passed, and again after the leg settings change. Without project settings, `quality-run.py` runs only the related tests: vitest `related --run {file}`, jest `--findRelatedTests {file}`. A project overrides them with `MUTATION_TEST_COMMAND` (`{file}`) and `COVERAGE_COMMAND` (`{files}`) in `.plan-guard.conf`. A project that really must run its whole suite writes why in `WHOLE_SUITE_REASON`, and the run logs it as a decision. `REQUIRE_EQUIP=0` turns the gate off, and status and audit say so.

## Helpers (`ship-loop/tools/bin/`, bash)

| Command | Use |
|---|---|
| `cpu` | One CPU token pool for nested parallel jobs. It counts affinity, cgroup quota and a budget, keeps a fair queue, and can hold heavy jobs while a host-health command fails. |
| `waitfor` | One blocking wait on a file pattern, a process or a file's removal, instead of polling. |
| `show` | Several file ranges in one call. It refuses files that usually hold secrets. |
| `replace` | Exact, literal replacement that fails unless it matches exactly once. |
| `breakred` | Proves a test goes red: changes one line, runs the test command and always restores the file, under the repository's tree lock, or in a temporary worktree with `--copy`. |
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
- **For the quality legs** (the installer sets them up):
  - `mutator`, `crapper` and `dryer` (github.com/unclebob), at pinned commits, through `ship-loop/tools/scripts/tools-sync.sh`;
  - `jscpd` for duplication in PHP and JavaScript, through `ship-loop/tools/scripts/jscpd-sync.py`;
  - a mutation adapter in `ship-loop/scripts/mutation_adapters/` for any language `mutator` does not read. One ships for PHP: `infection.py` runs the project's own Infection (`vendor/bin/infection`), narrowed to the unit's changed files and lines. `INFECTION_TESTS` can narrow it further to the tests that reach them. Another is opt-in for TypeScript, JavaScript and Svelte: `stryker.py` runs StrykerJS with its vitest runner, so each mutant runs only the tests that execute its line, with the test workers kept warm. Turn it on with `MUTATION_ADAPTERS_FIRST=stryker` and `STRYKER_HOME` (a folder with `@stryker-mutator/core` and `@stryker-mutator/vitest-runner` installed). It mutates a sandbox copy unless `STRYKER_IN_PLACE=1`.

## Install

```bash
curl -fsSL https://raw.githubusercontent.com/dcb/ce-ship-loop/main/install.sh | bash
```

It installs everything the skills need, in this order:

1. **System commands** (`git`, `jq`, `flock`, `python3` 3.9+, bash 4+), when they are missing.
   - With Homebrew it installs them directly.
   - Otherwise it shows the package manager's command (apt, dnf, yum, pacman, zypper, apk), and runs it with `sudo` only after you answer yes on the terminal.
2. **The skills** `ship-loop`, `ship-unit`, `ship-models` and `root-fix`, into `~/.claude/skills/`. A skill folder of the same name that is already there is moved to `~/.claude/skills.bak/<name>-<time>`, never overwritten.
3. **The compound-engineering plugin** (`ce-plan`, `ce-work`, `ce-compound`), through the `claude` command, when it is missing or disabled.
4. **The quality tools**:
   - `mutator`, `crapper` and `dryer` from github.com/unclebob;
   - `jscpd`.

   They are installed at pinned versions, with digests checked before anything is unpacked, in `~/.claude/skills.ship-loop-tools/`. They need Python 3.11+; without it they are skipped, with the reason.

Options go after `bash -s --`:
- `--no-tools`: skips the quality tools;
- `--no-plugin`: skips the plugin;
- `--yes`: installs missing system commands without asking;
- `--ref <tag or commit>`: installs that version instead of `main`;
- `--dir <folder>`: uses another skills folder.

```bash
curl -fsSL https://raw.githubusercontent.com/dcb/ce-ship-loop/main/install.sh | bash -s -- --no-tools
```

Restart Claude Code afterwards.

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
