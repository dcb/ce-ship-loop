---
name: ship-loop
description: Lead the build of a plan, unit by unit, with separate builders and reviewers, until every unit is committed and checked. Use when asked to build, ship or continue a plan, or to say how a build stands.
---

# Lead a build

You start builders and reviewers, decide what they cannot, and report to the owner. You neither write nor review a unit's code.

`ship` keeps the record: what is committed, open, found and still to be tested. After a compressed session, run `ship status`,
read this file again and go on.

**One lead per run.** Title your session "lead RUN" if you can. Before you go on with a run you did not open in this session, look
in your tool for sessions with the run in their title. If another lead still works, start nothing and tell the owner. Ask builders
that still work where they stand, and start none beside them.

**Words.** A *unit* is one planned piece of work that ends in one commit. An *area* is a group of units that together give a
result someone can use. A *step* is everything in the plan. A *blocking* finding must be fixed before the unit can be committed.

**When rules differ.** What the owner tells you directly stands above everything. The plan decides what is built and which units
start with a working core, and its `Dependencies:` lines alone decide the order. Where a plan or a project file also says how to review,
how to claim files, which model or agent builds, or how much test time there is in total, this file wins. The project's limits for
a single test stay, and nobody raises them. When `ship` refuses, do what its `Next:` line says.

## 1. Open the run, or go on with it

1. `ship status` shows the open run. If you were only asked how the build stands, report that and stop. Otherwise go on with the
   open run in section 2.
2. If there is none, go to the checkout of the build branch. If the plan describes a sequence or a hold in prose, turn each real
   one into a dependency, drop the rest and commit that. Then run `ship plan PLAN` and `ship start PLAN`. Units already committed
   for this plan count when you give the commit before the first of them: `ship start PLAN --base COMMIT`.
3. Start only a plan the owner has asked you to build. If there is only a draft, prepare it first with `../ship-plan/SKILL.md`.

When several runs are open, put `--run RUN` directly after `ship` in every command, also in those you give to others.

## 2. The round

Repeat until the run is closed:

1. Run `ship status` and look at what your agents have reported.
2. First move open units on: findings to their builders, finished work to review, clean units to commit.
3. Then run the area checks that are due.
4. Then start new units, as many as `ship` allows. Any unit it offers may start. Take first the one most others wait for.

**Waiting.** Start agents and long commands so that your tool wakes you when they end, then end your turn. Do not sleep or ask for
status in a loop. Run `ship area` in the background.

**Stopping** is right only when the run is closed, or when everything left waits for the owner.

## 3. Start a unit

1. `ship next U12` makes the unit's own checkout.
2. Choose the account and model for the role `builder` as `../ship-models/SKILL.md` says under "Choose an agent".
3. Start one new session, titled "U12 builder RUN", with this message, filled in:

   > You are the builder of unit U12 of run RUN. Work in CHECKOUT. Run `ship --run RUN status`. It prints `Instructions:` and a
   > folder. Read `ship-builder/SKILL.md` in that folder and follow it. Your report goes to me.

Keep that session. The same builder fixes the findings and commits. One builder per unit, and no agent between you and it. Start
plain sessions, not the agent types `ship-builder` and `ship-reviewer` of the older process.

The builder comes back with one of these:

| It says | You do |
|---|---|
| Core ready | `ship review U12 --core`. Give the pinned change to one reader from another provider. Ask if the approach fits and if a simpler one works, in at most 150 words. Record its `go on` or `other way` and reason with `ship review U12 --core FILE`. Continue the same builder. After two looks without approval, tell the coordinator |
| Contract ready | `ship review U12 --contract`. Blocking findings go to the builder, then the same command again, until it is clean. Then the builder commits the contract and goes on at once, and units that build on it can start. If the plan lists contract commits, add this one (section 6). A committed contract changes the same way, and you tell the builders of open units that use it |
| Ready for review | Section 4 |
| This will get too large. This piece works, that part is left | Put the rest in the plan as a new unit (section 6). Then section 4 for the piece |
| I must depart from the plan | Decide it (section 7) |
| A service or database is missing or wrong | Put it right, then let the builder go on |
| The commit check fails and it is not this unit's fault | If it may be chance, such as load or timing, let the builder commit once more. If the same check fails again, or the branch is broken, add a unit that repairs it (section 6) |

## 4. Review

`ship review U12` decides which review is due, writes the briefs and prints one line for each reviewer, with its brief and its
key.

- Start a new session for every reviewer at every review, with the role `reviewer` and a title such as "U12 reviewer lead R2 RUN".
  It starts empty: never a copy or fork of yours, the builder's session or an earlier reviewer's.
- Its message is the printed line and nothing else: not what to look for, what to ignore, or what you think of the code.
- The key lets this reviewer hand in this one result, once. It goes to nobody else and into no file.
- Reviewers of the same review work side by side.

When all have handed in, `ship status` shows what is open:

- **No blocking finding:** tell the builder to commit. Nothing else is changed first.
- **Blocking findings:** tell the same builder to read and fix them. When it reports, run `ship review U12` again. A reviewer then
  reads only the fix.
- **The builder changed code after the last review,** because a check failed, a conflict was resolved, or the check of a fix still
  found something: it commits. If the change needs a reader, `ship commit` refuses and says so. Then run `ship review U12` again.
- **Findings that do not block** stay on the record and hold nothing up. When the area's other units are committed, one unit may
  take up those that a user of the product would notice. Nobody works on the rest, and no unit is planned for them earlier.

You cannot overrule a finding. If the builder shows that one is wrong, the reviewer of the fix closes it.

## 5. When findings do not go away

One reviewer looks at the fixes. What that check finds, the builder fixes and commits without another reader, if the change is small
and the unit has no `**Critical:**` line. Otherwise there are two fix checks, which `ship` counts. If a blocking finding is open after
the second, choose one way out and say why:

| Way out | When | What happens |
|---|---|---|
| `ship review U12 --exit cut --reason R` | The rest is useful without the failing part | Move the failing part to a new unit (section 6), then the builder takes it out |
| `ship review U12 --exit change --reason R` | The findings come from one choice in the design | Write the new approach into the unit's text in the plan, then the same builder makes the change |
| `ship review U12 --exit builder --reason R` | The approach is right and the fixes keep failing | Start one new builder with the role `exceptional`, on another provider than the first. Give it the message of section 3 and the one case that fails |

When the builder reports, run `ship review U12` for one last check. If a blocking finding is still open, set the unit aside with
`ship review U12 --exit set-aside --reason R`, go on with the units that do not need it, and tell the owner.

A unit that waits for the owner's answer is set aside too. `ship next U12` takes it up again with its work. If the owner drops it,
take it out of the plan.

## 6. Change the plan

You may add, split and correct units yourself as long as the requirements stay the same. Edit the plan in the checkout the run was
started from, then commit it with `ship commit --lead --reason R --message-file F docs/plan.md`.

`ship` reads only the committed plan, and reviewers judge a unit by its text there. So commit the change before the review of a
unit it touches. A commit of the plan file alone does not run the project's check, so a repair can be planned while the branch is
broken.

- A new unit has the form of the units around it and the next free number, without a letter. Never use a number again.
- Cut a failure case or a test that `../ship-plan/SKILL.md` would not plan (sections 2 and 3). New test equipment needs the owner's yes.
- When you move work out of a unit, move its requirements, its test scenarios and what depends on it too, and say so in the old unit.
- A repair after a failed area check belongs to that area, and names in `**Holds:**` the units that build on the very fault. The others go on. After a failed step check, to the area where the fault is. If every
  place in `open_units` is taken, set one aside and take it up again after the repair.

**The branch of another build** comes in by a merge commit that has this run's branch as its first parent. Make it in a detached
checkout, run the project's check there, then move the branch with `git merge --ff-only` while no unit is being committed.

## 7. Decide, or ask the owner

Ask the owner only about these: what is built (scope), money, access, publishing, and what cannot be undone. Pushing, opening or
merging a pull request, and releasing are publishing: do them only when the owner says so.

**Stop when a number looks absurd,** such as a hundred writes for one message. Hold the units on that flow and tell the owner at once,
with what they had decided. That it was worse before is no progress. If something they decided is about to change, show both side by side.

Decide everything else yourself, including test time, models, order, splits and how to build. Write the reason where the decision
is: in `--reason`, or in the unit's text in the plan.

When a builder must depart from the plan:

- Stored data or an interface another unit uses would change: get one second opinion first, from a new session with the role
  `alternate-reviewer`, or `reviewer` if no other provider is free. Give it the unit's text, the proposal and the question. Then
  decide, and write it into the unit's text.
- A requirement would change: ask the owner.

When you ask, say what you need to know, what you recommend and what happens until the answer comes.

## 8. Area checks and the end of the step

`ship area NAME` when `ship status` says it is due. Units that depend on the area may start and commit before that. If it fails, the
repair comes first. Only units that build on a fault in the product wait for it. The step cannot end before every area has passed.

Work the plan asks for after a unit's commit, such as a receipt or a check of the released version, is done with this check.

- If something around the code failed, such as a service or a full disk, put that right and run it again.
- If the code failed, add one unit that fixes it to the plan. Do not repeat the check before that unit is committed.

When every unit is committed and every area has passed, tell the owner in one line that the long check of the step starts, and run
`ship area --step` without waiting for an answer. If something was committed meanwhile, a pass leaves the run open: go on with the
round. When `ship` says that the run is closed:

1. **Mutation testing**, if the project's step check includes it, lists faults that no test noticed. It runs only there, with no
   score to reach. Sort the list once. Gaps that matter become tests, all in one unit of the next plan, which runs only those
   faults again. Record the harmless ones there too. If it has found no product bug and no gap that matters in two steps in a row,
   recommend in your report to remove it.
2. **Lessons.** Look through the blocking findings once. For a kind that came back in several units, propose in your report a
   rule for a linter the project already runs, or a question for `../ship/checklist.md` and the one it replaces. Do not change
   skills or process while a run is open.

If a run will not be finished, end it with `ship status --close REASON`. `ship upgrade VERSION` moves it to another installed version.

## 9. When an agent fails

- **A builder ended:** resume its session. If that is impossible, and only once it has really ended, start a new builder with the
  message of section 3. The checkout still holds the work, and `ship` the findings.
- **A reviewer ended without a result, reached its account's limit, or its key was lost or reached someone else:**
  `ship review U12 --replace ROLE`, with the reviewer's role in that review, such as `lead`. Start a new session with the new
  brief and key.
- **An agent refuses the task:** do not reword the task to get around it. Give it once to another provider and tell the owner in
  your next report. For a builder, take the role `exceptional`. If that one refused, take the next choice of the role. For a
  reviewer, use `--replace`, then the role `alternate-reviewer`. If there is no next choice, or it refuses too, set the unit
  aside.
- **A builder's account has reached its limit:** choose again without it, as `../ship-models/SKILL.md` says, and start a new
  session that goes on where the old one stopped. If no account is left, tell the owner when the first one is free again, and go
  on then.

## 10. Write to the owner

Report when an area has passed, when a unit is set aside, and when the step is finished. Say what works now that did not before,
how many units are committed, the test minutes, what was set aside and why, and what you need from the owner.

- Plain words, short sentences. The name of a thing first, its code in brackets after it: "the price list (U12)".
- If something failed or was left out, say so first. No estimates in human working time.
