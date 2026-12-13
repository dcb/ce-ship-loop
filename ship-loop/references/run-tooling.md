# Run tooling: measure the run, and build the project's own tools

`ship-loop` Step 2b and the between-rounds step read this file. It applies to every project, in any language. The skill ships only the generic helpers in `ship-loop/tools/bin/`: `cpu`, `waitfor`, `show`, `replace`, `mine` and `breakred`. Everything project-specific in this file is something **you build for the project you are in**, in its own tools folder, in its own languages and conventions. The project's rules (languages allowed, host limits, what may be installed) bind these tools like any other code. A new technology that the project's rules say needs the user's yes still needs it.

**Why this file exists.** In a measured run of 785 agents over 19 hours:
- every tool call re-read about 75 k tokens of context;
- 87% of agents hit the same hook refusals;
- 109 agents ran the same three-step test sequence by hand;
- 17% of test minutes ran tests that depended on nothing the agent changed;
- about 920 databases were built, each in a median of 68 s against 18 s when one was reused;
- nested parallelism drove the host's load to 70-95.

None of it was measured while the run was going. A build that does not measure itself repeats the same waste in every agent.

## 1. Measure every round, and turn repeated actions into tools

A **round** is a batch of agent reports you have integrated, such as a wave of builders or a set of reviews and repairs.

In Codex and Antigravity, review the round’s available worker reports and controller events for repeated work, failed commands and waits. Log the resulting tooling or brief changes in the decision log and check their adoption in the next round.

In Claude Code, after each round:

1. Run `mine` on the transcripts of the agents that finished in that round, with `--compare` pointing at the previous round's output. In Claude Code they are the `*.jsonl` files in `~/.claude/projects/<project-slug>/<session-id>/subagents/`. `mine` is a script, not an agent: its output is a report, so your context doesn't fill with transcripts.
2. Read the report's **Proposals** and act on each one:
   - **`make a tool`**: one command in the project's tools folder that does the repeated sequence in one call, with output cut to what an agent needs. Add one line to the brief's tool table (section 7).
   - **`fix the brief`**: a refusal or mistake that most agents make goes as one line at the top of the brief.
   - **`make the hook rewrite the call`**: when a hook refuses a call that has a right equivalent, change the hook to rewrite the call (where the harness allows it) instead of refusing it.
   - **`run it in the background with waitfor`**: waiting by `sleep` and `cat`, or calls cut by the tool time limit, become one background run plus one `waitfor`.
3. Log each action: `plan-guard.py log --kind decision --text "<tool made / brief line>" --because "<the measure>"`.
4. Next round, check adoption in the `--compare` column. A pattern made into a tool should fall by 80% or more. If it doesn't, the brief line is not being read or the tool doesn't fit: fix that, not the agents.

Watch throughput, not only failures. A tool call that is slow, a test that runs for minutes, or an agent idle for half an hour is a defect even when it ends green.

## 2. The project tools to build early

Build these before the first wave of builders, or as soon as the first round shows the need. They are named here by their job. Give them the project's own names, and write them in the project's languages.

| Tool | What it does | Why |
|---|---|---|
| **lookup** | A symbol, method or SQL object: its definition with line numbers, and its callers, in one call. | Most agents spend their first 15 calls finding what a review already located. |
| **test runner** | Runs exactly the tests that depend on the given changed files (section 4). It reuses the agent's throwaway database (section 3). It prints the cause of a failure (file:line, the source line, the first diff), not only a red line. `--prove-red` runs the changed tests against mutants of the changed lines. `--bg` returns a result path for `waitfor`. | Test runs were the largest single cost; a red line without its cause costs another call to read the log. |
| **finish** | Style, lint and types on the changed files only, drops the agent's throwaway databases, prints the diff stat and the test lines for the report. | One call at the end instead of five. |
| **break-to-red helper** | Shipped as `ship-loop/tools/bin/breakred`, generic: `breakred FILE --old TEXT --new TEXT [--copy] -- CMD`. It changes one line, runs the command, restores the file on every exit (a trap), refusing if someone else wrote the file meanwhile, and says "red as expected" or "STILL GREEN". With `--copy` it works in a temporary worktree and never touches the shared tree: use that whenever other agents work in the tree. | A stopped agent once left a deliberately broken line in shared code, and other agents' lint saw the broken line. |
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
- **Breaking a line to see a test go red** happens only through `breakred` (below), never by hand in a shared tree.
- **Copies for measurement:** a tool that copies a shared tree to measure it (a mutation or coverage run in a copy, a test run in a temporary worktree) copies a consistent state. Either it holds the tree lock shared while it copies, as `breakred --copy` does, so no lock holder's write is half-copied; or it copies only the unit's own files (declared and claimed) and takes every other file from `HEAD`. A builder's editor does not take the lock, so a copy of the whole working tree can catch another agent's half-written file: when other agents work in the tree, use the second way.
- **The tree lock:** `<git common dir>/ship-tree.lock` is one `flock` file for the repository. A tool that changes shared files for a moment (`breakred`) holds it exclusively. A tool that reads the tree for a check takes it shared: `flock -s "$(git rev-parse --git-common-dir)/ship-tree.lock" <check>`, so it never sees a broken line. `show` does this itself: it waits `SHOW_LOCK_WAIT` seconds (default 5), then goes on and says so.
- **`breakred`:** `breakred FILE --old TEXT --new TEXT [--copy] -- CMD [ARGS...]`. The default mode takes the lock, applies the one-match change, runs CMD, and restores the file on every exit: a normal end, INT, TERM and HUP. It will not restore over a file somebody else changed meanwhile: it prints where the saved original is and exits 2. `--copy` never touches the shared tree: it makes a temporary worktree at HEAD, copies in the tree's uncommitted changes (tracked diffs and untracked files that are not ignored), applies the change there, and runs CMD in it (`BREAKRED_TREE` names it). Dependency folders (`node_modules` and `vendor`, or the names in `BREAKRED_LINK`) are symlinked from the main tree when present. Use `--copy` whenever other agents work in the same tree. It exits 0 when CMD fails ("red as expected"), 1 when CMD passes ("STILL GREEN: the test does not see this line"), 2 on an error.
- **Stopping an agent:** stop the agent before you end its child processes, so it cannot restart them or write after the stop.
- **Operations that rewrite the whole tree** (a folder move, a mass rename, a formatter over everything):
  1. hold the commit lock;
  2. pause the syncs and copies that read the tree;
  3. tell the other sessions working in it;
  4. check the tree is unchanged since your snapshot before switching;
  5. update the run's records (claims, result files) to the new paths;
  6. check the committed branch still builds alone (`ship-loop` Step 3).

## 7. Briefs are files

Write every brief to a file, and spawn the agent with one line that names the file. A brief opens with:

1. **The tool table:** each tool's exact syntax and one line on when to use it. It holds the project's tools and the generic helpers, and grows with each round's proposals.
2. **The output rules:**
   - cut long output;
   - never print files that hold secrets;
   - no `sleep` and `cat` polling (use `waitfor`);
   - never read the same range twice;
   - don't edit lint or analysis config to pass a check;
   - run **finish** at the end.
3. Then the task: the packet path, the claim rule, and the checks to run before reporting (`ship-unit` Step 4).

The same table and rules go into review and repair briefs. A reviewer that has a lookup tool reads the code in fewer calls than one that greps.
