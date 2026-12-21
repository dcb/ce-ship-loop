# ship-loop skills

Agent skills for building a planned feature end to end with AI agents. A driver ships the plan unit by unit. Each unit is:
- implemented by a builder agent;
- reviewed in a fresh context;
- root-fixed;
- measured mechanically (mutation, duplication, complexity);
- certified against its plan section, and committed.

A controller script enforces the gates, so the discipline doesn't depend on the agent remembering it.

The run also measures itself. After every round, a script reads the agents' transcripts. It turns repeated work into tools for the project being built, and fixes the briefs.

Runs in Claude Code, Codex and Google Antigravity.

## Install

From a checkout, run:

```bash
bash install.sh
```

The installer detects `claude`, `codex` and `agy` or `antigravity` on your
`PATH`. It uses the checkout's skill files and installs Compound Engineering
through each detected harness. Select a single harness with `--claude`,
`--codex` or `--antigravity`.

| Harness | Skill directory | Invocation |
|---|---|---|
| Claude Code | `$CLAUDE_SKILLS_DIR` or `~/.claude/skills` | `/ship-loop` |
| Codex | `${CODEX_HOME:-~/.codex}/skills` | `$ship-loop` |
| Antigravity | `~/.gemini/config/skills` or an existing global `ship-tools` plugin | `/ship-loop` |

Existing skill directories are backed up in a sibling `skills.bak` directory.
Pinned quality tools need Python 3.11+. The runner honours `--tools-dir` and
`QUALITY_TOOLS_DIR`, then looks beside the skills in `skills.wonderful-ce-tools`.
When that directory is absent it can reuse an existing `skills.ship-loop-tools`
installation with matching pins. Start a new session before invoking updated skills.

The three harnesses use the same ship skill source and controller. Each has
its own installation and uses the tool instructions for its harness. The
bundled transcript miner and model-routing configuration support Claude Code.
T3 Code, native Codex, and native Antigravity use worker reports and controller
events for round analysis.

Other flags include `--no-tools`, `--no-plugin`, `--yes` for missing system
dependencies, `--ref <tag or commit>` to install a remote revision, and
`--dir <folder>` for a single destination.

### The new process, one version beside another

`ship`, `ship-builder` and `ship-planner` replace the skills above step by step. They are installed by version, from a clean checkout:

```bash
bash install.sh --version v2.0
```

A version is a tag of this repository, named `v` and numbers. Its files go read-only into `~/.local/share/ship/<version>/` and are never
changed there. A build keeps the version it started with until `ship upgrade`, so installing is safe while builds run.
It needs Python 3.11 or newer, git and flock.

- `~/.local/bin/ship` starts the newest version installed, which hands a call over to the version of the build at hand.
- `~/.claude`, every other `~/.claude*` folder with a `.claude.json`, Codex and Antigravity get the three skills as a short text that leads
  to the instructions of that version, through `ship status`. The older skills are not touched.
- Installing the same version again changes nothing. It restores files that were edited and keeps the edited copy in
  `~/.local/share/ship/.edited/`. `ship status` names such files.
- Refused are a checkout with uncommitted changes, a tag that has moved since it was installed, and a skill or command called
  `ship`, `ship-builder` or `ship-planner` that came from somewhere else.

## Cross-provider reviews in T3 Code

Start the ship loop from a Codex, Claude Code, or Antigravity thread. The lead
uses T3's live delegation catalog to route the independent review lens to a
different harness and model family from the author. A reviewer can inspect
the unit's uncommitted changes in the shared checkout. To require a particular
reviewer, name its provider and, optionally, its model when invoking the skill.
See [T3 delegation](ship-loop/references/t3-delegation.md).

## The skills

Use `$ship-plan <plan>` in Codex or `/ship-plan <plan>` in Claude Code or Antigravity
to prepare an existing draft without starting a build. Include paths to earlier reviews
to reuse them. For a read-only check run `python3 ship-loop/scripts/plan-guard.py preflight --plan <plan>`.

| Skill | What it does |
|---|---|
| `ship-plan/` | Splits a draft into buildable units, checks references and coverage, and records four focused reviews with at most one closure pass. |
| `ship-loop/` | The driver. It locks the plan, orders the units by how many others wait on them, equips the run (CPU budget, project tools, brief template), ships every unit through `ship-unit`, measures each round, and gives a final accounting. It holds the controller and the helpers. |
| `ship-unit/` | One unit, end to end: anti-stub implementation, clean-context review, the root-fix loop, the quality gauntlet, the conformance verdict, the certified commit. It can also run on its own for a single feature. |
| `ship-models/` | Which model each role uses (orchestrator, builder, reviewer, alternate reviewer, scout, exceptional), as ordered lists that the escalation ladder climbs. |
| `root-fix/` | Root-cause diagnosis before any fix. It rejects band-aids. It runs interactively, or unattended inside `ship-unit`. |

## What the controller enforces (`ship-loop/scripts/plan-guard.py`)

- **Design evidence** — After `packet` and `rigor`, use `design-scope` on an approved, reviewed plan.
  Cite an exact passage with `--anchor` and identify the acceptance checks or outstanding risk with `--reason`.
  `--mode covered` accepts unchanged normal work. `--mode focus` requires independent review of the
  unresolved detail, including critical work and units marked for security review. Unreviewed plans
  retain full review. Code review and certification are separate in all cases.
- **Corrections** — One targeted recheck precedes escalation. A driver resolution permits a final
  check. Remaining blockers stop the unit. Only the owner's explicit decision can authorise
  `design-decision` on a separate corrected note. It binds one independent verification to
  that revision. The unit stays blocked until that check clears. Replace a lost unsubmitted registration through
  `retire-spawn --design`, keeping the reviewer minimum. A matching focus review can be reused
  on restart with `design-scope --mode focus --from-run OLD --design-note FILE` and the same
  anchor and reason. This requires identical reviewed inputs and clean source commit.
- **Parallel runs** — After starting a measured skill trial, repeat the same `trial` command with
  `--join` and another run ID for each sibling on the identical old and new skills. Each lock
  records the change. All share one measurement window.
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

**Deferred quality checks.** On a clean checkout the runner looks up the
unit's `Plan-Unit` commits since the run base and limits the comparison to
files those commits touched. Explicit `--base` or `--run-head` takes precedence.
Use a checkout containing those commits. An unresolved deferred unit needs
an explicit base.

**Go mutation batches.** Set `MUTATION_BATCH_LINES=on` when the test command
can select the union of tests covering the comma-separated `SHIP_MUTATION_LINES`
for a baseline. Each mutant still selects tests using its actual diff.
With `MUTATION_MAX_PER_LINE=1` the first ten sites use fresh test counts when
available. Remaining sites stay queued and appear as unreached if time runs out.
Coverage commands can read tab-separated file and line pairs from
`SHIP_MUTATION_REACH` and write those pairs plus a distinct test count to
`$SHIP_MUTATION_REACH.counts`. The ranking never excludes a site.
The runner supplies `SHIP_MUTATION_RUN` to mutation and complexity checks for
run-scoped profile reuse. Cache only successful profiles, key them on the
test binary, fixtures and environment, and verify integrity on read.

## Helpers (`ship-loop/tools/bin/`)

| Command | Use |
|---|---|
| `cpu` | One CPU token pool for nested parallel jobs. It counts affinity, cgroup quota and a budget, keeps a fair queue, and can hold heavy jobs while a host-health command fails. |
| `waitfor` | One blocking wait on a file pattern, a process or a file's removal, instead of polling. |
| `ship-checks` | Run trusted static checks with isolated fixture copies, affected-file selection and early timing estimates. |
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

### Shortening the test cycle

Use the project's dependency tracker for dynamic dependencies. For static suites,
run `ship-checks checks.json since "$BASE_SHA" --explain` at the repository root.
Use the full commit ID from before the changes. Inspect the selection and remove
`--explain` to execute. The selection includes staged, unstaged and untracked
non-ignored paths, plus both sides of moves. An empty delta, an unknown path or
a changed map runs every row. Keep acceptance and clean replay separate.

On rows with identical `setup` declarations, the setup command writes files under
`$SHIP_FIXTURE` once per invocation. Each check gets its own verified copy there.
List all input files including the producer, lockfile and configuration. Use this
only for deterministic files with stable tools and environment. Keep live services,
database resets and private data outside the fixture. See `ship-checks --help`.

Use `--budget-seconds` with `timing_group` on comparable serial rows. The runner
measures elapsed time including setup and projects remaining work for sampled
groups. Unsampled groups and future setup costs are unknown. Reserve time for them
and for cleanup. Keep the project's hard timeout. A native runner can calculate
the same projection inside an admitted run. For example, after 42 seconds including
setup, four cases took eight seconds with six left, and two took ten with four left.

```bash
ship-checks --forecast --elapsed-seconds 42 --budget-seconds 73 \
  --sample 4 8 6 --sample 2 10 4
```

The estimate is 74 seconds. Exit 3 on projected excess leaves the suite incomplete.
A forecast never counts as a pass.

## Requirements

- **Shell tools:** bash, git, jq 1.6+, flock, awk, coreutils.
- **Python 3.9+** for the controller and the quality runner (standard library only).
- **The `compound-engineering` plugin**, for `ce-plan`, `ce-work`, `ce-compound` and its reference files.
- **For the quality legs** (the installer sets them up):
  - `mutator`, `crapper` and `dryer` (github.com/unclebob), at pinned commits, through `ship-loop/tools/scripts/tools-sync.sh`;
  - `jscpd` for duplication in PHP and JavaScript, through `ship-loop/tools/scripts/jscpd-sync.py`;
  - a mutation adapter in `ship-loop/scripts/mutation_adapters/` for any language `mutator` does not read. One ships for PHP: `infection.py` runs the project's own Infection (`vendor/bin/infection`), narrowed to the unit's changed files and lines. `INFECTION_TESTS` can narrow it further to the tests that reach them. Another is opt-in for TypeScript, JavaScript and Svelte: `stryker.py` runs StrykerJS with its vitest runner, so each mutant runs only the tests that execute its line, with the test workers kept warm. Turn it on with `MUTATION_ADAPTERS_FIRST=stryker` and `STRYKER_HOME` (a folder with `@stryker-mutator/core` and `@stryker-mutator/vitest-runner` installed). It mutates a sandbox copy unless `STRYKER_IN_PLACE=1`.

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

### Reusing Go mutation baselines

With batch lines and a capped runner, set `MUTATION_PACKAGE_BASELINES=on`
only for a test command that supports exact package selections. The first
baseline in each box refreshes the selected packages. Later green selections
can be reused in the same run with matching compiled dependencies, stack and
test settings. The command appends the measured seconds for each hit to
`SHIP_BASELINE_CREDIT` for timeout calibration. If that path is absent, run
the tests. Mutants always execute tests. Coverage runs cannot certify an
uninstrumented baseline. Use `--no-cache` to force fresh measurements.

### Keeping a unit small

Plan preflight reports configured tools and suggests splits above 1,000 written
lines at the default limit. The target reserves room for the review growth factor.
Count fixtures, examples and new test helpers. During a run use
`plan-guard.py status --run-id R --workload` to see the estimate and current changes
without calling any project test command. The estimate is advisory. Existing lock
and review limits still apply. One orchestrator carries each unit through the gates
with separate builders and independent reviewers.

Use the existing project commands first. For a small set of checks lacking a runner,
`ship-loop/tools/bin/ship-checks --help` shows how to map each trusted argument list
to its units, input patterns and exact success line. Run from the project root.
`ship-checks checks.json related src/a.ts` runs each matching row once. A changed map
or unmapped file runs all mapped rows. Include shared dependencies on every affected
row. `--explain` only previews selection and must never serve as a check.
Keep the map and its commands under review like any other executable project code.

Plan preflight reports historical high-reach lines and missing Go maps under
`mutation_reach` when `MUTATION_PERTEST_MAP` is configured.

For independent Go tests, enable `MUTATION_TEST_TIMING=on` together with
`MUTATION_PACKAGE_BASELINES=on`, batch lines and one mutant per line. This
requires a test command that supports `SHIP_TEST_TIMING=1`. Reserve CPU
width for compilation separately from test lanes. A width of 16 permits up
to eight mutation workers with two build threads each. The Mates adapter
limits concurrent test groups independently using the stack slot count.
It keeps successful individual baseline times for this run. The outer
timeout allows at least 30 seconds for compilation plus 60 seconds per
wave of workers sharing the configured test lanes. The adapter still
enforces individual test limits and the overall run budget still applies.
Mutation timeouts remain open in `data.survived` and appear in `data.unresolved`.
Review those separately before interpreting the score.

With a per-line cap, the Go mutator inserts a separator into string joins
identified by literal operands or an unambiguous same-file string constant.
Other additions still use subtraction. Joins between variables with unknown
types can still produce compile errors.
