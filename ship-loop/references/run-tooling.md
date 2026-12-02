# Run tooling: measure the run, and build the project's own tools

`ship-loop` Step 2b and the between-rounds step read this file. It applies to every project, in any language. The skill ships only the generic helpers in `ship-loop/tools/bin/`: `cpu`, `waitfor`, `show`, `replace` and `mine`. Everything project-specific in this file is something **you build for the project you are in**, in its own tools folder, in its own languages and conventions. The project's rules (languages allowed, host limits, what may be installed) bind these tools like any other code. A new technology that the project's rules say needs the user's yes still needs it.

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
| **break-to-red helper** | Changes one line, runs the given test command, and restores the file on exit (a trap), refusing if someone else wrote the file meanwhile. | A stopped agent once left a deliberately broken line in shared code. |
| **mutation adapter** | If the project's language has no mutation leg, write `ship-loop/scripts/mutation_adapters/<tool>.py` for its mutation tool (the contract is in `quality-run.py`). | Without it every unit in that language skips mutation and bounces late. |

The generic helpers cover the rest:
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
- **Whole suites** run only at gates: the commit batch, nightly, release. They never run as a "health watch" beside running certifications.

Check the map by replay before trusting it. Take recorded changes, compare the selected tests with the tests that actually failed, and require no missed failure.

## 5. Parallel work within a CPU budget

- **The budget:** `cpu cores` is what the run may use. It counts affinity, cgroup quota and `CPU_BUDGET`, never the machine's total. Every job that runs more than one process goes through `cpu run --width N`.
- **A job's width** is the product of its levels: mutation workers × test-runner workers × browser workers. Only one level runs in parallel. An inner runner reads `SHIP_INNER_WORKERS`, set to 1, so the project's test command must honour it.
- **Lanes:** split checks into focused jobs (style and types, unit, area, browser per screen size, mutation). Balance the parallel lanes by the measured duration of each test file: longest first, into the least loaded lane. Browser screen sizes run as parallel lanes.
- **Host health:** when production shares the host, set `HOST_HEALTH_CMD` in `.plan-guard.conf` to a command that exits non-zero while production is suffering (for example, its request-time 95th percentile over a threshold). `cpu run --heavy` holds heavy jobs until it passes.
- **Calls that outlast the tool time limit** run in the background and are waited on with one `waitfor`, never polled.

Done when the load stays within the budget with the queue full, and the slowest lane is within 20% of the mean.

## 6. Shared tree safety

- **One worktree per builder** when builders run in parallel. When that is impossible, snapshot the files an agent may touch before it starts, and compare them after it stops.
- **Breaking a line to see a test go red** happens only in a copy, or through the break-to-red helper. Never by hand in a shared tree.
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
