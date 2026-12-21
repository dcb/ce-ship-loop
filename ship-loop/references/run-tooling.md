# Reuse project tools and measure the run

Inspect existing project commands and installed helpers before adding any code. Respect
the project's language, installation and host constraints.

**Why this file exists.** In a measured run of 785 agents over 19 hours:
- every tool call re-read about 75 k tokens of context;
- 87% of agents hit the same hook refusals;
- 109 agents ran the same three-step test sequence by hand;
- 17% of test minutes ran tests that depended on nothing the agent changed;
- about 920 databases were built, each in a median of 68 s against 18 s when one was reused;
- nested parallelism drove the host's load to 70-95.

None of it was measured while the run was going. A build that does not measure itself repeats the same waste in every agent.

## 1. Measure every round, and turn repeated actions into tools

A **round** is a batch of agent reports you have integrated: a wave of builders, or a set of reviews and repairs. After each round:

1. Run `mine` on the transcripts of the agents that finished in that round, with `--compare` pointing at the previous round's output. In Claude Code they are the `*.jsonl` files in `~/.claude/projects/<project-slug>/<session-id>/subagents/`; add the session's own `<session-id>.jsonl` so the driver is counted. `mine` is a script, not an agent: its output is a report, so your context doesn't fill with transcripts. The report has a **Cost** section: per model and per agent (top 15) the input, cache-creation, cache-read and output tokens, the turns, the median and maximum context per turn and an estimated cost from `tools/prices.conf` (prices there are assumptions to update; the code holds none), and the driver's share of the total.
2. Read the report's **Proposals** and act on each one:
   - **`make a tool`**: one command in the project's tools folder that does the repeated sequence in one call, with output cut to what an agent needs. Add one line to the brief's tool table (section 7).
   - **`fix the brief`**: a refusal or mistake that most agents make goes as one line at the top of the brief.
   - **`make the hook rewrite the call`**: when a hook refuses a call that has a right equivalent, change the hook to rewrite the call (where the harness allows it) instead of refusing it.
   - **`run it in the background with waitfor`**: waiting by `sleep` and `cat`, or calls cut by the tool time limit, become one background run plus one `waitfor`.
   - **`move work out of the driver`**: the driver is over 35% of the run's estimated cost. Batch the driver's repeated steps into tools (section 9 has four), read summaries and findings files, not transcripts or full diffs, read a unit's diff once at the final round, and give a builder or a scout the mechanical work.
3. Log each action: `plan-guard.py log --kind decision --text "<tool made / brief line>" --because "<the measure>"`.
4. Next round, check adoption in the `--compare` column. A pattern made into a tool should fall by 80% or more. If it doesn't, the brief line is not being read or the tool doesn't fit: fix that, not the agents.

Watch throughput, not only failures. A tool call that is slow, a test that runs for minutes, or an agent idle for half an hour is a defect even when it ends green.

## 2. Reuse before building

Read `status --workload` even when setup is incomplete. Check missing launchers against
the checkout before writing one. Run the real command. A configured path alone proves
nothing. Reuse verified adapters when inputs, isolation and interfaces agree. Keep
separate fixtures and evidence.

For small static suites lacking a dispatcher, `tools/bin/ship-checks --help` shows
the map format. Bind `unit {unit}` to acceptance and `related {file}` to focused tests
where suitable. Declare shared inputs and test each selection with `--explain`.
Each command must emit its exact success line after assertions and exit zero. Prove a
fault fails. Unknown inputs run every mapped check, so keep maps bounded. Prefer native
dependency tracking for dynamic imports. Preserve coverage, candidate and replay gates.
For edit diagnostics use `edit FULL_BASE_SHA` with a trusted map. Assign broad
`tier` rows to feature or release owners. Include focused browser rows for
affected interactions. Formal `since`, `unit` and `all` never filter by tier. Use `setup`
for immutable file fixtures and fresh consumer copies. Group comparable cases with
`timing_group` and supply the remaining `--budget-seconds` after reserves. Native
runners can call `ship-checks --forecast --help` for the same calculation. Exit 3 on
projected excess means incomplete. Keep the hard timeout and every required case.

| Tool | What it does | Why |
|---|---|---|
| **lookup** | A symbol, method or SQL object: its definition with line numbers, and its callers, in one call. | Most agents spend their first 15 calls finding what a review already located. |
| **test runner** | Runs exactly the tests that depend on the given changed files (section 4). It reuses the agent's throwaway database (section 3). It prints the cause of a failure (file:line, the source line, the first diff), not only a red line. `--prove-red` runs the changed tests against mutants of the changed lines. `--bg` returns a result path for `waitfor`. | Test runs were the largest single cost; a red line without its cause costs another call to read the log. |
| **finish** | Style, lint and types on the changed files only, drops the agent's throwaway databases, prints the diff stat and the test lines for the report. | One call at the end instead of five. |
| **break-to-red helper** | Use `ship-loop/tools/bin/breakred` with the test run line and expected assertion (section 6). Use `--copy` whenever other agents share the tree. | A stopped agent once left a deliberately broken line in shared code, and other agents' lint saw the broken line. |
| **mutation adapter** | If the project's language has no mutation leg, write `ship-loop/scripts/mutation_adapters/<tool>.py` for its mutation tool (the contract is in `quality-run.py`). | Without it every unit in that language skips mutation and bounces late. |

The generic helpers cover the rest:
- `breakred` to prove a test goes red (section 6);
- `show` for several file ranges in one call;
- `replace` for an exact edit that fails unless it matches once;
- `waitfor` for blocking on a file, a pid or a pattern;
- `cpu run` for any job that uses more than one core.

## 3. Throwaway databases, in tiers

Use the cheapest database that proves the point:

1. **In memory:**
   - a data directory on tmpfs;
   - unlogged tables;
   - an embedded engine;
   - or one transaction per test, rolled back.

   This tier is for unit and module tests.
2. **A small template:** the schema plus a small base data set, loaded once, copied per agent. Most area tests use this tier.
3. **A full copy:** only for tests that need real volume or the whole schema.

Rules for the tool that hands them out:
- **A pool.** Ready copies are leased from a pool, never built per test run. The test runner reuses the agent's copy and brings it up to the tree's schema by itself.
- **Template names.** A template is named by its purpose and its version: built from the whole working tree, or from committed code only. A stale template (its schema version older than the tree's) is refused, with the reason.
- **Only the driver builds templates.** Agents only lease.
- **Shared disks.** When the disk is shared with production, the number of simultaneous copies is limited by the disk's throughput, not by the cores.

Target: a median setup under 5 s for unit and area tests, and no failures caused by a template.

## 4. Test impact: run exactly the tests that depend on the change

- **The map:** a map from each test file to everything it reaches. That means its imports and the classes or modules it uses, and also the SQL objects, templates, fixtures and config it reads. It is built per tree state, cached, and updated incrementally from the changed files.
- **The selection:** the runner takes the changed files and runs exactly the dependent tests.
- **Hub files:** a file with very many dependents gets its direct tests at build time, and the full dependent set at the commit gate.
- **The result cache:** keyed by (test file, hash of its dependency closure). An identical rerun is skipped and reported as cached.
- **The quality legs' result cache:** `quality-run.py mutation|crap|dry --run-id <id>` keeps each file's complete result in the run's state folder (`<runs root>/<id>/quality-cache/<leg>/`, outside the repository). A rerun measures only the files whose key changed and reuses the rest, and the leg says which (`cache.files.<file>.cached`, `reused`, `measured`); its totals combine both. A file's key is its content and the lines measured, the set and the content of the tests the leg runs for it, the `commands` settings digest, and the tool's version (the pin in `installed.pins`, an adapter's module and its `version`). The tests come from `RELATED_TESTS_COMMAND` in `.plan-guard.conf` (`{file}`: one test path per line; `{files}`: `<file><TAB><test>` lines), else from the runner's own list when the leg runs the vitest or jest related-tests default, else the package's tests (Go, Rust), else every test file of the language, which `cache.notes` says. A project with its own `MUTATION_TEST_COMMAND` sets `RELATED_TESTS_COMMAND` too, or one changed test invalidates every file of its language. An adapter names its covering tests with `related_tests(repo, files)`, and per-file kills with `killed_by_file` in its report. A partial, failed or stopped result is never stored; `--no-cache` measures everything. The mutator's own cache stays off: it keys on a function's source only.
- **Mutation and CRAP legs:** `quality-run.py mutation --test-command "<related-tests command> {file}"` replaces `{file}` with the file being mutated, per file, so the baseline and every mutant run only the tests that depend on it (vitest `npx vitest related --run {file}`, jest `--findRelatedTests {file}`). `--coverage-command "<related-tests coverage command> {files}"` (mutation and crap) collects coverage once for all the files, from the related tests only; mutation then reuses it for every per-file mutator call. A project sets both once, in `.plan-guard.conf`, as `MUTATION_TEST_COMMAND` and `COVERAGE_COMMAND`. Without them, the runner defaults below apply.
- **Whole suites** run only at gates: the commit batch, nightly, release. They never run as a "health watch" beside running certifications.
- **Enforcement:** before any quality leg, run `plan-guard.py equip-check --run-id <id> --sample <changed file> [--measure]`. It prints the real command of each leg and refuses a whole-suite or unclassified selection. When `CPU_AFFINITY` is set, it checks that the `cpu` pool is pinned to it. With `--measure`, it runs the mutation leg's command once on the sample and refuses when it uses more than 1.5 cores per token. `plan-guard.py quality` refuses to record a leg (`EQUIP_REQUIRED`) until `equip-check` has passed. It refuses again when the leg settings change after that: the two commands, `CPU_AFFINITY` and `CPU_BUDGET`. `quality-run.py commands` shows what a leg would run and whether its selection is `related`, `package`, `whole-suite` or `unknown`.
- **Runner defaults:** when the project sets no command, the tools pick one from the runner: vitest `related --run {file}`, jest `--findRelatedTests {file}`, and for go and cargo one package or crate at a time. A project whose runner has no way to narrow the run, or whose tests really all depend on every file, sets `WHOLE_SUITE_REASON` in `.plan-guard.conf` to one sentence saying why; without it a whole-suite selection fails the check.
- **What is still slow:** a mutation tool that restarts the test runner for every mutant, and that runs every test that imports a shared file instead of only the tests that execute the mutated line. Such a run stays slow even with a narrowed command. For this kind of code prefer a mutation tool that records per-test coverage and keeps the test runner warm (for TypeScript, an adapter in `ship-loop/scripts/mutation_adapters/` for a tool that has both). Measure with `mine` before and after, and keep the change only if the leg's minutes fall.
- **StrykerJS for TypeScript and Svelte (opt-in):** `mutation_adapters/stryker.py` runs Stryker with the vitest runner: every mutant is instrumented once, the vitest workers stay alive, and with `coverageAnalysis: perTest` a mutant runs only the tests that execute its line. Stryker's incremental mode is off (it cannot see changes outside the mutant and the killing test); the runner's own result cache makes an identical rerun almost free. A Stryker ignore comment does not hide a survivor: it counts as survived with its reason. A project chooses it in `.plan-guard.conf` with `MUTATION_ADAPTERS_FIRST=stryker` (the adapter then takes .ts, .js and Svelte files before `mutator`) and `STRYKER_HOME=<folder>` where `@stryker-mutator/core` and `@stryker-mutator/vitest-runner` are installed, outside the project; without them nothing changes. Optional: `STRYKER_VITEST_CONFIG`, `STRYKER_TIMEOUT_MS`, `STRYKER_TIMEOUT_FACTOR`, `STRYKER_IGNORE_STATIC=1`, and `STRYKER_SUFFIXES=.ts,.mts,.js,.svelte.ts` (the suffixes the adapter takes, matched against the end of the file name, each starting with "."; default: all JS/TS suffixes and `.svelte`; other files go on to the next adapter). By default Stryker mutates a sandbox copy of the project in the run's output folder; `STRYKER_IN_PLACE=1` mutates the project's own files instead (faster, no copy), and is only for a tree no other agent reads while the run lasts, such as a certification copy: in place, other agents' lint, tests and builds see the mutants. Being a linked git worktree does not make a tree private, so the adapter never guesses this. The runner's `MUTATION_TEST_COMMAND` is not used by it. Its operators differ from `mutator`'s: compare kill rates, not site counts.

Check the map by replay before trusting it. Take recorded changes, compare the selected tests with the tests that actually failed, and require no missed failure.

## 5. Parallel work within a CPU budget

- **The budget:** `cpu cores` is what the run may use. It counts affinity, cgroup quota and `CPU_BUDGET`, never the machine's total. Every job that runs more than one process goes through `cpu run --width N`.
- **A job's width** is the product of its levels: mutation workers × test-runner workers × browser workers. Only one level runs in parallel. An inner runner reads `SHIP_INNER_WORKERS`, set to 1, so the project's test command must honour it.
- **Lanes:** split checks into focused jobs (style and types, unit, area, browser per screen size, mutation). Balance the parallel lanes by the measured duration of each test file: longest first, into the least loaded lane. Browser screen sizes run as parallel lanes.
- **Host health:** when production shares the host, set `HOST_HEALTH_CMD` in `.plan-guard.conf` to a command that exits non-zero while production is suffering (for example, its request-time 95th percentile over a threshold). `cpu run --heavy` holds heavy jobs until it passes.
- **Pinning:** `CPU_AFFINITY` (a `taskset` list such as `24-47`) pins every `cpu run` job to those cores, and `cpu cores` counts only them. The pool's size and its pinning are fixed when the pool is created (the first `cpu run`, or `cpu reset`); later callers use the stored values, and `cpu status --json` reports them (`pool`, `affinity`). Change them with `cpu reset`, which refuses while any job holds tokens.
- **Watch the pool:** `cpu status` marks a job `OVER` when it uses more than 1.5 times its width in cores, and `LONG` when it is older than `CPU_LONG_MINUTES`. An `OVER` job is declared too narrow: run it again with its real width. A `LONG` job is a defect to look at, not to wait for. `status --order` raises both marks (see `plan-guard.py status`).
- **Calls that outlast the tool time limit** run in the background and are waited on with one `waitfor`, never polled.

Done when the load stays within the budget with the queue full, and the slowest lane is within 20% of the mean.

## 6. Shared tree safety

- **One worktree per builder** when builders run in parallel. When that is impossible, snapshot the files an agent may touch before it starts, and compare them after it stops.
- **A unit in its own worktree (legacy runs):** `git worktree add -b <branch> <path> <run branch>`, then `plan-guard.py packet --run-id R --unit U --worktree <path>`. The unit's packet no longer waits for units in the main checkout, and they no longer wait for it (`--wave` is not needed); `MAX_PARALLEL_UNITS` still caps all open units together. Claim, result, read, verdict and the commit-msg hook then read the unit's files in that worktree. Commit there with `Plan-Unit` and `Ship-Token`, then `git cherry-pick` the commit onto the run branch; the hook accepts it while the declared files still match what the verdict saw, and `audit` counts the unit once, on the run branch. `status --order` shows each unit's worktree.
- **Breaking a line to see a test go red** happens only through `breakred` (below), never by hand in a shared tree.
- **Copies for measurement:** a tool that copies a shared tree to measure it (a mutation or coverage run in a copy, a test run in a temporary worktree) copies a consistent state. Either it holds the tree lock shared while it copies, as `breakred --copy` does, so no lock holder's write is half-copied; or it copies only the unit's own files (declared and claimed) and takes every other file from `HEAD`. A builder's editor does not take the lock, so a copy of the whole working tree can catch another agent's half-written file: when other agents work in the tree, use the second way.
- **The tree lock:** `<git common dir>/ship-tree.lock` is one `flock` file for the repository. A tool that changes shared files for a moment (`breakred`) holds it exclusively. A tool that reads the tree for a check takes it shared: `flock -s "$(git rev-parse --git-common-dir)/ship-tree.lock" <check>`, so it never sees a broken line. `show` does this itself: it waits `SHOW_LOCK_WAIT` seconds (default 5), then goes on and says so.
- **`breakred`** changes one unique match under the lock and restores on exit, including INT, TERM and HUP. A concurrent edit leaves the original saved and reports its path. `--copy` works in a detached copy (`BREAKRED_TREE`) with tracked changes, nonignored new files and links to `BREAKRED_LINK` dependencies (default `node_modules vendor`). For proof, run just the target with `--ran` (exact output line identifying its execution) and `--assert` (unique literal from the failure). Require green, failed assertion, restored green in the same tree. Exit 0 confirms this sequence, 1 means still green and 2 means no proof. Omitting both flags preserves the legacy exit-code probe.
- **Stopping an agent:** stop the agent before you end its child processes, so it cannot restart them or write after the stop.
- **Operations that rewrite the whole tree** (a folder move, a mass rename, a formatter over everything):
  1. hold the commit lock;
  2. pause the syncs and copies that read the tree;
  3. tell the other sessions working in it;
  4. check the tree is unchanged since your snapshot before switching;
  5. update the run's records (claims, result files) to the new paths;
  6. check the committed branch still builds alone (`ship-loop` Step 4).

## 7. Briefs are files

Write every brief to a file, and spawn the agent with one line that names the file. A brief opens with:

1. **The tool table:** each tool's exact syntax and one line on when to use it. It holds the project's tools and the generic helpers, and grows with each round's proposals. The generic helpers, with the exact call (an agent that has to run `--help` to learn a tool has cost a call and context; in a measured run, 16 such calls):

   | tool | exact call | use |
   |---|---|---|
   | `waitfor` | `waitfor /tmp/job.log '^DONE' --max 540` (REGEX is `grep -E`; also `waitfor --pid 1234`, `waitfor --gone FILE`) | block until a line matches, a process ends or a file is gone; one call instead of `sleep` and `cat` |
   | `breakred` | `breakred src/a.go --old 'x > 0' --new 'x >= 0' --copy --ran '=== RUN   TestZero' --assert 'zero admitted' -- go test -count=1 -v -run '^TestZero$' ./pkg/a` | prove the named assertion goes red (R8) |
   | `show` | `show src/a.go:10-60 src/b.go:1-40 docs/x.md` | several file ranges, with line numbers, in one call |
   | `replace` | `replace src/a.go --old 'foo(1)' --new 'foo(2)'` | an exact edit that fails unless the old text matches once (`--all` for every match) |
   | `cpu` | `cpu run --width 4 -- CMD` | any job that uses more than one core |

2. **The output rules:**
   - cut long output (`| tail -n 40`, `| head -n 40`);
   - never print files that hold secrets;
   - **wait by notification**: where the harness calls you again when a background command exits (Claude Code: `run_in_background`), start any job of more than a minute that way and end your message;
   - **never sleep-poll**: no `sleep` and `cat` loops (in a measured run, 11 builders lost 77 minutes to them): start the job in the background and block with `waitfor`;
   - **never `pkill`, `killall` or kill by name**: stop only a process you started, by the pid you were given;
   - **never run a test over the whole module** (`go test ./...`, a bare `pytest`, `npm test` at the root): name the packages or files, or use the project's make targets; a project hook may refuse the whole-module call;
   - temporary files and scratch copies go under `$SCRATCH_DIR` when the project sets it (else `$TMPDIR`), never a hard-coded `/tmp`; run commands with `TMPDIR=$SCRATCH_DIR`, and remove your scratch copies when you finish;
   - never read the same range twice;
   - don't edit lint or analysis config to pass a check;
   - run **finish** at the end.
3. Then the task: the packet path, the claim rule, and the checks to run before reporting (`ship-unit` Step 4).
4. **The closing line, on every brief template** (builder, repair, review, takeover, verify, scout, unit orchestrator): "Return at most 15 lines; the detail goes in your result/findings file." The driver reads a file only when a summary is not enough. Templates: `references/` (`role-briefs`, `review-brief`, `design-review-brief`, `takeover-brief`, `unit-orchestrator-brief`, `design-note-template`).

The same table and rules go into review and repair briefs. A reviewer that has a lookup tool reads the code in fewer calls than one that greps.

## 8. The acceptance command: the unit works on realistic data

Exercise real entry points on realistic data. Include query counts, work per row,
response size and the project's budgets. Reuse the project's acceptance command or
bind the smallest missing check in `.plan-guard.conf`.

```
ACCEPTANCE_COMMAND=<project tool> {unit}
ACCEPTANCE_TIMEOUT_SECONDS=1800
```

`quality-run.py acceptance` runs it with `{unit}` replaced by the unit id; exit code 0 passes. What it does, for the unit it is given:

1. **Finds the unit's entry points**: the routes, screens, commands, jobs or public functions the unit adds or changes (from the unit's declared and claimed files, or a map the project keeps).
2. **Runs each one on realistic data**: a copy of production with personal data removed, or generated data at production volume and shape. Never the small test fixtures. The database tier of section 3, "a full copy", is what it uses; it leases a copy and does not build one per run.
3. **Checks the project's budgets**, which the project states once (in its docs or the plan's Verification Contract), for example:
   - time per request or job (a percentile, measured warm, without debugging extensions);
   - **data read against data returned**: rows or documents read, from the store's own plan or statistics tool, against rows or items returned, with a small fixed allowance for the request's constant lookups. A list that reads thousands of rows to show fifty fails, however fast it is today;
   - no access to a store inside a loop over items, and no function that queries per row, as seen in the store's statistics for the run (call counts per statement), not only by reading the code;
   - writes: the cost of the actions a person does most (placing, paying, receiving), measured the same way.
4. **Prints the cause of each failure**: the entry point, the statement, its numbers against the budget.

Prove it both ways before any unit relies on it: plant a known fault (a query in a loop, a full scan behind a limit, a read of all history) in a throwaway copy and see it fail; run it on correct code and see it pass. Keep the planted cases as its self-test and run them when the command changes.

Units with no entry point of their own (a library, a schema object used by others) pass by checking the entry points of the units that use them, once those exist; until then the command says so and passes, and the area checkpoint (`ship-loop` Step 5) runs them all.

A project that truly cannot run its code on realistic data (no data, no copy allowed) states why as `ACCEPTANCE_GAP_REASON`; the accounting reports every unit accepted without it.

## 9. The driver's tools, and the `.plan-guard.conf` keys they read

Each is a bash script in `ship-loop/tools/bin/`; each prints a usage text with `-h` and, with no arguments, exits 64.

| tool | call | what it replaces |
|---|---|---|
| `ship-commit` | `ship-commit --run-id R --unit U --message-file F [--coauthor "Name <email>"]` | the commit token, the path list, the temporary index, the trailers and the index reset: refuses and lists a changed path the unit's claims do not cover, commits exactly the others, prints `<sha> <n> files`, never pushes |
| `reaccept` | `reaccept --run-id R [--rev HEAD] [--area|--step-end] [--all] [--entry E]...` | The driver runs it after every commit when the stack is free. One clean tree, setup and restore, one log per entry in the run directory. Runs owed entries, continues after failure. Use `--area` for the default full sweep or `--step-end` for a run with a single final sweep. `--all` includes current passes. A budgeted repeat needs an owner decision via `--reason`. Repeated `--entry` limits the selection. |
| `standalone-check` | `standalone-check --units "U1 U2" [--rev HEAD] [--times FILE --prev FILE]` | the clean-worktree check after a commit, and the CI timing at an area check: a detached worktree, the configured steps with seconds, the restore always run, the worktree removed |
| `review-round` | `review-round --run-id R --unit U --round N --lens L [--lens L...] [--model-note TEXT]` | the unit's diff (generated paths left out), the interdiff from round 2, and one keyed brief per lens from `references/review-brief.md` (placing the Test discipline from `ship-unit` and each lens's key in its own brief only) |
| `brief-fill` | `brief-fill TEMPLATE --out FILE [--role builder --run-id R --unit U] [--set N=V] [--file N=PATH] [--list N=GLOB] [--flag F]` | fills placeholders, `@@if` blocks and file lists. Give the role (`builder` or `repair`), run and unit for checklist rows. Missing values and unused options refuse the brief. |
| `ci-status` | `ci-status [BRANCH]` | the `gh run list` and `gh run view` calls that say whether the branch is green: one JSON line for the newest commit whose runs have all finished, with the failed job names |
| `quality-legs` | `quality-legs --run-id R --unit U --rigor L [--equivalents FILE] [--width N] [--legs LIST]` | the four quality-run commands, each leg's `.out` and `.json`, and `quality.json`. It does not record: `plan-guard.py quality` is one round per call, so the driver records once per real round |

Keys in `.plan-guard.conf` default to empty and may use one pair of quotes. The environment
wins except for candidate and reaccept commands, which the controller reads directly from the file.

| key | meaning |
|---|---|
| `GENERATED_PATHS` | comma-separated globs of generated files (fnmatch: `*` crosses `/`; a glob ending in `/` is a directory). `review-round` leaves them out of the diff; `quality-run.py` leaves them out of mutation, dry and crap, so a language whose only changed files are generated is not "missing coverage tooling". When unset, `AUTO_ALLOW_GENERATED` is used. |
| `REVIEW_CHECKLIST` | Repo-relative file, one row per line. Include untagged rows and rows whose `(applies: src/**, web/*.ts)` globs match a declared or claimed path from the repo root. Only `**` crosses directories. A missing configured file blocks brief generation. |
| `UNIT_MAX_LINES` | The most hand-written lines a unit may plan in `**Size:**` (default 1500); the first code review refuses a unit past one and a half times it. |
| `REVIEW_CHECKLIST_MAX` | The most rows the review checklist may hold (default 12). Over it, no run is locked and no unit starts. |
| `CANDIDATE_GAP_REASON` | Why this project has no `CANDIDATE_CHECK_COMMAND`. Without the command or this reason, a run locked with the `candidate` gate starts no unit. |
| `CI_STATUS_COMMAND` | Prints one JSON line, `{"state": "green"\|"red"\|"pending"\|"none", "sha", "failed": [job names], "url"}`, for the newest commit of the branch whose CI runs have all finished. Unset, `tools/bin/ci-status` asks GitHub when the repo has `.github/workflows`. Any other answer, a failure or 120 s of silence is `CI_UNKNOWN`, never green. |
| `CI_GAP_REASON` | Why this run has no CI to ask (no service, or the user said no pushes). Turns the `ci` gate off. |
| `CI_MAX_UNITS_BEHIND` | How many committed units may wait for their first CI run before `packet` starts no new one (default 2). |
| `DESIGN_REVIEW` | `on` by default: requires DESIGN_COVERED or DESIGN_CLEAR for nontrivial units. `off` for a project whose units have no design to review. |
| `DESIGN_REVIEWERS` | Initial minimum (full 2, focused 1). Corrections need one. |
| `METRICS_DIR` | Where `metrics` and `trial` keep a project's numbers across runs (default `~/.local/state/ship-loop/metrics/<project>`; the environment's `SHIP_LOOP_METRICS_DIR` wins). |
| `CANDIDATE_SETUP` | Optional `sh -c` before the check, e.g. `cp "$CANDIDATE_SOURCE/.test-env" .` for ignored inputs. Use only disposable resources. A failure stops the commit. |
| `CANDIDATE_CHECK_COMMAND` | Run via `sh -c` at a clean detached candidate's root under `SCRATCH_DIR`. Both steps get `CANDIDATE_BASE`, `CANDIDATE_COMMIT`, `CANDIDATE_TREE` and the original checkout `CANDIDATE_SOURCE`. Only exit 0 passes. The hook requires the same unit, parent, tree, command and config. For driver fixes, `ship-commit --unit FIX-<n>` takes only the recorded paths. Exceptions are overrides and emergency `fix-commit --no-candidate "<why>"`, logged and audited. |
| `REACCEPT_LIST_COMMAND` | From the repo root, print one affected entry per line for `REACCEPT_BASE..REACCEPT_REV`. Empty base requests the full list. A failed command or empty full list blocks progress. Set both reaccept keys or neither. |
| `REACCEPT_FULL_AT` | `area` by default. With `run`, the last area in plan order requires the full list. Earlier checkpoints and `--area` follow commit scheduling. After all units land, use `--step-end` to settle the accumulated list. Status lists each deferral with its minutes and reason. |
| `REACCEPT_AREA_ENTRIES` | Optional space-separated checks held for the configured full sweep. One whose last run failed holds commits too. Keep the list short and write each entry's measured minutes beside it. |
| `REACCEPT_BUDGET_SECONDS` | Set with `REACCEPT_BUDGET_COMMAND`. The runner charges commit attempts against this limit, including failures. It records the full sweep separately. Unknown costs and explicit batches over the remaining commit time are refused before setup. |
| `REACCEPT_BUDGET_COMMAND` | Project executable shared with direct runs. Receives an action, revision and optional arguments. `validate` takes the candidate parent, `plan` takes entries and `standalone` takes units and targets. Refuse by exiting nonzero. `summary` returns JSON with commit and daily minutes and the slowest check. `status` adds current, recorded and failed entry lists and expected seconds. For automatic scheduling it also returns per-entry `direct_counts` (changed file count), `direct_keys` (content hashes), `remaining_seconds` and `limit_seconds`. Include remaining seconds in `summary` too. For the full sweep, `area-plan` checks entries without the commit limit and the runner receives `REACCEPT_AREA_REV` set to the pinned commit. `REACCEPT_SWEEP_ENTRIES` is the JSON list admitted for this invocation. `REACCEPT_BATCH_DIR` is a fresh directory for sharing evidence inside that batch. `audit` emits the override list. The runner receives the owner's reason in `REACCEPT_OWNER_REASON`. |
| `REACCEPT_COMMAND` | Run in the detached revision with `{entry}` replaced by one shell-quoted argument. Only exit 0 passes. |
| `STANDALONE_SETUP` | run once, first, in the clean worktree: build from scratch (a fresh database from the committed migrations, dependencies). A failure skips the rest. |
| `STANDALONE_CHECK` | run once per unit with `{unit}` replaced: the acceptance command. Required with `--units`. |
| `STANDALONE_COMMANDS` | space-separated; each word is a make target, except a word containing `/`, which is run as a command. Run once each, timed: they are the project's CI targets. |
| `STANDALONE_RESTORE` | run last, from the main tree, always: puts back what the setup took (a database, a port). |
| `CI_BUDGET_SECONDS` | optional: a step that takes longer is marked `OVER-BUDGET`. |
| `SCRATCH_DIR` | where the run's temporary files go: the tools and `quality-run.py` export it as `TMPDIR` for everything they start, and every brief tells its agent to use it. Set it when `/tmp` is on a small system disk (a full disk fails builds with "no space left"); unset, `TMPDIR` or `/tmp` as usual. |
| `MUTATION_TIMEOUT_FACTOR` | how long a mutant may run before it counts as killed by timeout, as a multiple of the baseline (`mutator --timeout-factor`, at least 2; default 10). Lower it when a broken mutant makes tests wait out their deadlines (polling for a state that never comes): each such mutant otherwise costs ten baselines. |
| `MUTATION_MAX_PER_LINE` | at most this many mutants per source line (unset: every site, as before). The pick is deterministic: boundary and logic operators (relational, equality, `&&`/`||`, `!`) before arithmetic and constants, then the first on the line. `mutator`'s CLI selects whole lines only, so the runner starts it through `scripts/mutator_capped.py`, which filters the site list of the pinned tool's engine (read-only use of its Python modules). |
| `MUTATION_ARID_PATTERNS` | extra regexes, separated by `;;`, matched against a source line: a matching line is never mutated. Always skipped, per language (`ARID_TABLE` in `quality-run.py`, one reason per row): log calls, error-message construction (`fmt.Errorf`, `errors.New`, `apierr.*`), metric updates, `String()`/`GoString()`/`LogValue()`/`Error()` methods (Go), `defer x.Close()`, and (Go) a `return <zero literals>, err` right under `if err != nil {` (kind `after`: the line and the previous non-blank line both match). The leg reports `data.skipped_arid` and `data.skipped_per_line_cap` (sites, never counted as killed) and `arid_lines` (line to reason). |
| `MUTATION_PERTEST_MAP` | path of the per-test coverage map written by the project's related-tests tool, `{file}` replaced by the mutated file's repo-relative path and `{file_sha256}` by its hex sha256 (for example `server/target/pertest/map-{file_sha256}.json`); unset or absent: no map. A function no mapped test reaches (only tests of unknown coverage, which the map leaves out and which always run) is never reused. With a map, a Go file's results are cached per function: a function's result (its kills, survivors and uncovered sites) is reused while its source text, the covering tests' source (the map's `src_sha256`), the content of every test file the leg's selection runs for the file (the same list as the per-file key: `RELATED_TESTS_COMMAND` narrows it, and without it a Go file takes every Go test file), the test command and the tool are unchanged. The map alone does not decide it: the one on disk is from an earlier run until the prepare command rebuilds it, so it cannot show a test added since; `cache.files.<file>.functions` lists what was reused and measured. Without a map the per-file rule applies. The map also orders the run: sites reached by at most 2 tests run first, then the rest (one `mutator` call, and so one baseline, per tier). Each call's results are read for the lines it was given only: `mutator` also prints the file's other sites (every uncovered one, and each outcome it remembers in `.metrics/mutate`). |
| `MUTATION_TIME_BUDGET_SECONDS` | the time box of the mutation leg. When it ends the leg is `partial` and lists every unreached site in `data.unreached`. Under critical rigor, a partial run is not blocking by itself when every reached site is killed or declared equivalent and the unreached sites are listed: it records one low finding, "N sites not measured in the time box", shown in the audit and the accounting. A reached survivor or uncovered site stays blocking, and a partial run that lists no unreached site stays blocking. |

Use `plan-guard.py reaccept --run-id R --status` for owed entries and last results.
The scheduler fits failures first, then checks ranked by changed direct files per minute.
Each deferred check stays owed with its cost and reason. Only scheduled checks, individual
oversized direct checks and unresolved failures hold a commit. Without direct counts,
every owed entry outside `REACCEPT_AREA_ENTRIES` holds a commit. The configured full checkpoint requires
the entire list. Through that checkpoint a sweep pass survives indirect repair changes.
A changed direct hash or a failure reopens it. Fixes and overrides can still land. With a budget use the shared runner to capture seconds and input hashes. Otherwise record an external run with
`--record --entry E --rev SHA --exit N --log FILE` or an audited exception with
`--waive E --rev SHA --reason "<why>"`. The next affecting change ends the waiver.

**CI in the loop.** At each area check `standalone-check` times every CI target in the clean worktree (`--times`, compared with the previous area through `--prev`). A target 20% slower than at the previous area, or over `CI_BUDGET_SECONDS`, is a finding for the driver with a proposed fix: a cache, a path filter, a split job, an affected-only run. When a unit changes CI configuration, its review also runs the `ci` lens.

**Mutation timing.** The lower of the project budget and 300 seconds for normal
or 900 seconds for critical applies across attempts on the same unit and tree.
Use `status` or `metrics` to check `test_performance`. Investigate errors above
2% by stage before attributing them to infrastructure. Inspect repeated sites
above 5% for cache misses. This measure covers single-site-per-line native
mutations with cache keys. A package is flagged when throughput falls more
than 20% below its prior average with at least ten mutants in each sample.
Calibrate forecasts after the first ten sites. Track the actual wait from
the last implementation commit through the final checks against 30 minutes.
