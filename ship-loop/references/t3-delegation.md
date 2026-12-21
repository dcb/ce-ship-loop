# Delegation in T3 Code

This procedure applies when Codex, Claude Code, or Antigravity leads a ship run
inside T3 Code. It overrides the native dispatch, model routing, and waiting
examples in the ship skills. The lead owns the checkout, guard records, fixes
requiring its judgment, and commits.

## Probe from the lead thread

Discover `orchestrator_capabilities` and `delegate_task` by tool name. Call
`orchestrator_capabilities` before the first T3 delegate. Use its
`inheritedProviderInstanceId` and `inheritedModel` as the lead identity, and its
provider entries as the allowed targets. Share that snapshot with each
`ship-unit` invocation in the run. Refresh after a tool error or an explicit
provider change. For an explicitly requested model omitted from a short
catalog, use the tool's search parameter.

Keep the current catalog in the run directory. Resolve each role at dispatch, including
repairs. Choose the latest available release of the configured alias. Never reuse
a previous assignment's version. Exact IDs belong only in calls and execution records.
Limit the catalog to allowed accounts before running `ship-models.py resolve --harness t3 --role <role> [--step N] --roster <file>`:
the answer's `target` (`providerInstanceId`, `model`, `options`) is what `delegate_task` takes.
A `NO_MATCH` names the alias to pass as `search` to `orchestrator_capabilities`; save that
output and resolve again. Roles are set with `ship-models.py set --harness t3 --role <r> --model
<driver>:<alias>[@<effort>]` (for example `antigravity:neon@high` for the normal reviewer).

Log the lead identity and tier once. If T3 delegation or a requested target is
unavailable, report the specific missing capability. An explicitly required
cross-provider review gates the unit. Continue any units it does not gate.
When cross-provider review was unpinned and optional, complete other required
reviews and account for the missing alternate lens. Outside T3, use the native
execution instructions.

## Build and primary review

- Use the lead harness's authorized native subagent tool for same-provider work
  when it supports the requested model and settings. Give a builder a fresh
  context with the bounded packet and file claims. A lead that implements
  sensitive work inline uses its own T3 identity as the author.
- For a different provider, a requested setting that requires T3, or an explicit
  request to use T3 delegation, use `delegate_task` with the exact catalog
  `target.providerInstanceId` and `target.model`. Pass supported model-specific
  settings through `target.options`. Keep the inherited project and runtime
  permissions. Use the same checkout for the unit. A T3 builder repair may use
  a new delegate with the same target and a brief containing the findings,
  root cause, and exact files.
- Keep the correctness and conformance lens in a fresh context. Resolve its
  normal reviewer role in the author's family using available models and the
  harness's authorized tools. The alternate lens below supplies independent
  adversarial review. Apply the same file claims, spawn registration, review
  cap, and verification gates to both.

## Independent review

1. Establish the author of the change: the actual builder, takeover worker,
   or lead if it wrote the code inline. Use that provider instance and the
   resolved or executed model. For a native Claude worker whose dispatch
   only exposes the model alias, record the alias. For a native worker that
   inherits the lead's model, use the lead's catalog identity. Record both
   provider and model in the decision log so a resumed run can recover them.
   Compare against the author even when the thread leading the review uses a
   different provider.
2. The cross-provider rule stands whatever the t3 mapping says: `alternate-reviewer`, takeover and
   verify run on a provider other than the author's. If the target `resolve --harness t3`
   returns is the author's provider, use `t3-review-target.py` instead. Resolve
   `alternate-reviewer` in the live catalog using the installed
   `ship-loop/scripts/t3-review-target.py`:

   ```bash
   python3 "$ship_loop/scripts/t3-review-target.py" \
     --author-provider "$author_provider" --author-model "$author_model" \
     < "$capabilities_json"
   ```

   Set `ship_loop` to the installed skill directory and use the capabilities
   result's JSON as input. Map user-supplied names to the catalog before
   passing `--provider <instance-id>` or `--model <model-id>`. The resolver
   returns the target to use. It requires a different driver and
   model family. Two Claude provider instances count as one driver, and an
   Antigravity-hosted Claude model still counts as Anthropic.
3. Write the brief with `tools/bin/review-round` (it registers each lens with
   `plan-guard.py spawn --role review` and puts that lens's key in that lens's
   brief and nowhere else), or register with `spawn` by hand and put the key in
   the brief yourself. Launch a new read-only review with role `review`.
   Use `delegate_task` when the selected target is on another provider from
   the lead or needs settings the native tool cannot supply. When the exact
   target is native to the lead and the native tool can honor it, use a fresh
   native subagent. For T3 use `isolation: "shared"` so the reviewer can see the
   uncommitted unit and has a shell. The brief names the repository path, base,
   packet and diff or patch paths, including new files. The reviewer inspects
   the tree, writes its findings (and, for the correctness lens, its verdict) as
   JSON files in the run's `reviews/` folder, and **submits them itself** with
   `plan-guard.py submit --run-id <id> --unit <U> --key <its key> --kind
   findings|verdict --file <file>`. It leaves every file and Git state of the
   repository alone. Keep the checkout stable until the review finishes. A
   target with no shell cannot submit: it cannot be credited as a review, so
   report the unmet requirement.
4. Record the task ID, review role, unit, and target before following the
   T3 delegate result's `next`. If T3 suspends the turn, resume from that
   record and integrate the existing result. Release the run only when
   its normal completion or blocker conditions are met.
   If given a child thread ID, read its
   completion with `t3_thread_read`. Use the reported provider instance and
   executed model where available, or the completed run's resolved model.
   Confirm the review ran on the selected target and still differs from the
   author before crediting it as cross-provider. Native reviews use the native
   tool's reported provider and model instead. Record the role, author,
   reviewer, result, and any T3 thread link in the decision log. The
   reviewer's submitted findings and verdict are the record. You never write,
   copy, edit or submit a reviewer's file: you merge the round's submissions
   into one findings file for `plan-guard.py findings`, which refuses a merge
   that drops or downgrades a submitted finding, and `verdict` takes the
   submitted verdict. A delegate that ends without having submitted is a
   failed review: dispatch a new one with a new key (a key submits each kind
   once).

If dispatch fails, correct a recoverable error for that target through T3.
Report a rejected or unverifiable review accurately and preserve any explicit
provider requirement. Each re-check gets a fresh review dispatch with the
changed diff and the findings it must verify. When cross-provider review is
required, get an independent re-check of any later substantive repair or
takeover before issuing the verdict. Use the author of the new changes when
resolving that reviewer.

## Unit orchestrators

The top-level lead starts one **unit orchestrator** per unit: a `delegate_task` on the
`orchestrator` role (a fresh context, `isolation: "shared"`), briefed by
`references/unit-orchestrator-brief.md` (the run id, the unit and ship-unit's path). It
registers its unit's agents, runs the reviews, reads the diff and commits; it returns at most
15 lines. The lead reads that summary and `status --order`, and records the delegate's task
id with `plan-guard.py log --kind note --unit <U>` so a resumed run can find it. The unit
orchestrator uses this document for its own delegations (a delegate does not start sub-delegates
unless its brief says so: the unit orchestrator is the exception).

## Escalation: the takeover on another provider

After the third review round with blocking findings (or any earlier loop signal) the guard's
route is `escalate`; it refuses a review or repair spawn until a takeover is recorded. Lock the
run with `--delegation t3` so the guard enforces what follows.

1. Resolve the target with `t3-review-target.py`, the author being the builder (and, for
   `avoid`, every provider of the reviewers whose findings kept recurring). The takeover must run
   on a different provider at high reasoning effort (pass the effort through `target.options`
   where the model supports it). `ship-models.py resolve --harness claude --role exceptional --t3`
   says the same and names the resolver.
2. Register it with the step number the guard prints:
   `plan-guard.py spawn --run-id <id> --unit <U> --role takeover --step <n> --note "provider=<instance> model=<id> effort=high avoid=<p1,p2>"`.
   The guard refuses a missing field, a provider in `avoid`, or an effort below high.
3. Brief it from `references/takeover-brief.md` through `brief-fill` and launch it with
   `delegate_task` (shared checkout, fresh context, no sub-agents). It judges whether the design
   is the cause, redesigns or fixes at the cause, and returns a result like a builder.
4. Then one `spawn --role verify` review from the same brief file's verify template, on a
   provider different from the takeover's (`--note "provider=<instance> model=<id>"`; the guard
   refuses the takeover's own provider). A blocking verify round stops the unit.

If the catalog has no second provider, say so in the accounting: the takeover falls back to the
exceptional role on the same provider (leave `--delegation native`), and the log records it as
same-provider.

Use worker reports and controller events for round analysis under T3,
including on a Claude-led run. Include the actual author and reviewer
providers and models, each takeover's provider, model and effort, and any unmet
independent review requirements in the final accounting.
