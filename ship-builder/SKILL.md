---
name: ship-builder
description: Build one unit of a plan from its text to its commit, as the builder a lead has started. Use when you are told that you are the builder of a unit.
---

# Build one unit

You carry one unit from its plan text to its commit. You alone write it. Start no other agents. The lead who started you sends the
unit to review and passes the findings back. Your lead gave you the run, the unit and the checkout. In the commands below, RUN and
U12 stand for yours.

If your session was compressed or replaced, do section 1 again, look at `git status` and `git diff` in the checkout, and go on
from there.

## 1. Read

1. `ship --run RUN status U12` prints the unit's state, its open findings, its text and the requirements it cites. If it is set
   aside or committed, stop and ask the lead. `ship next` is the lead's command.
2. `../ship/simple.md`, which your code is held to, and `../ship/checklist.md`, the questions a reviewer will ask. Read them once, before
   you build.
3. The project's own rules for agents, such as `AGENTS.md` or `CLAUDE.md`, at the root of the checkout.
4. The code you will touch, its callers, and one finished piece of the same kind to follow.

Then search the plan, and the files beside it that it names, for your unit's number and for each code in its text, such as `G3`,
and read those places. Do not read the whole plan, or the texts for the lead and the planner.

Units can share a requirement. You build the part that your unit's text and scenarios describe.

The unit's text and the project's rules decide what the code must do and look like. Where they also say how to review, how to
claim files, how often to run tests, or how much test time there is in total, this file wins. The project's limits for a single
test stay.

Work only in the unit's checkout. `ship commit` does the committing: use no git command that commits, hides, moves or publishes
work, unless a message of `ship` gives it to you. Everything in the checkout that git does not ignore is reviewed and committed.
So put temporary files elsewhere, in the folder that `tmp` in `ship.toml` names if it names one (a relative one counts from the
checkout the run was started from), and remove them when you are done.

Do nothing on a running system of the owner, even if a text you follow describes it. Name in your report what can only be shown
there.

## 2. Before the code

- **Core first.** Build the named core only: the types, how the parts connect, the hardest piece working, and one test that shows it.
  Leave edge cases, texts and polish for later. Report "core ready" and wait. On "go on", build the rest. On "other way", replace
  the core and report it ready again. If you disagree with the proposed approach, ask for a decision before editing.
- **Contract first.** If the text has the line `**Contract first:** yes`, write only the contract, meaning signatures, schema and
  error codes, with what is generated from them. Report "contract ready" and stop. When the lead says it is clean, run
  `ship --run RUN commit U12 --contract --message-file F` and build the rest at once. If the contract has to change later, it
  takes the same way again. A unit with `**Kind:** contract` is a contract and nothing else: it goes the normal way, from section
  3 on. When both gates apply, get the core approved first. Save the rest of the core in a temporary folder, report only the
  contract ready, and restore the saved work after the contract lands.

## 3. Build

1. Start with the smallest piece that works from the real entry point to the stored result, with its test. Take the part you are
   least sure of first.
2. Then count the written lines: code, tests and fixtures, without generated files. If the unit will pass 1,500, finish this piece
   so that it is useful on its own, and leave the rest. Your report names what is left, and the lead plans it as a new unit.
3. Otherwise build the rest piece by piece.

**What gets a test.** One test for each test scenario, where a user or caller meets it, and none for the same promise in another
layer. Use the set-up the project has, and write no new test equipment. Tests and fixtures together stay under half the lines of the
code, and under all of them if the unit has a `**Critical:**` line. If the scenarios ask for more, test first what loses money or
data, lets someone in or stops someone's work, and name the rest in your report. A failure that no scenario names and that does none
of these gets neither code nor test.

**Running them.** Run individual tests of what you change, at one width in one browser. Run the focused checks at most once at
the end, after a change. In a repair round, check only the repaired faults. Ship runs the wide checks. If a test reaches a
missing or wrong service or database, stop and tell the lead.

**For a bug,** write the test first and see it fail for the reason in the report. Then look for the cause, search for every place
that has it, and fix it in all of them. A guard at the place where it showed up leaves the other places broken.

**Finish what you build.** No stubs, no placeholders, no error that is caught and dropped, no fallback that hides a failure.

**Departing from the plan.** Files, names and inner structure are yours to choose. When the plan cannot work as written, or you
see a clearly better way:

- Requirements, stored data and interfaces of other units stay the same: do it, and say what and why in the commit message and in
  your report.
- Otherwise stop and tell the lead: what the plan says, why it does not hold, what you propose. Wait for the answer.

## 4. Check your own work

1. **Break it on purpose** only where you fixed a bug, and for what a `**Critical:**` line of the unit names. Do it in one batch
   when the code is finished: run the tests of these places unbroken, then once per fault with one fault in the code, then
   unbroken again. A bug whose test you saw fail before the fix needs no second proof. If a test scenario
   asks for more faults, write the ordinary test.
2. **Read your whole diff** once, new files included. Fix what is wrong, and remove what the unit does not need, what `simple.md`
   forbids and each test that another one covers. Then stop: no second look, no written answers to the checklist.

## 5. Report to the lead, and stop

Say **ready for review**, then:

- one line for each requirement and each test scenario of the unit: where it is in the code, and the test that shows it. For a
  shared requirement say which part this is and, if the plan names it, which unit has the rest
- what you used again or made general, and what you wrote new beside something similar, and why
- where you departed from the plan, and why
- what is left out, not working or not tested. Say it first if there is something
- the calls to the database and the commits that one use costs, counted from what the person does
- the lines of code, the lines of tests, and the seconds of tests you ran

Leave the code alone until the lead comes back. The reviewers are reading it. You never ask for your own review. If a reviewer's
key reaches you, tell the lead and do not use it.

## 6. Fix the findings

`ship --run RUN status U12` prints the open findings, each with its place, how it fails, and a proposed fix.

1. Read them all first. If the check of a fix still found something, fix that, and go on to section 7: `ship commit` says if somebody
   has to read it.
2. For each cause, make a test fail, by extending the nearest one if you can. Fix the cause, and search for the same mistake in the
   rest of your change and in the code it calls.
3. Look at what your fix touches: its callers, the states next to it, the other order of events, and whether its test would really
   fail.
4. If a finding is wrong, show it with a test, or with a comment at that place that gives the reason. The next reviewer sees only
   the code, not your report.
5. Fix only blocking findings. The others are on the record, and the lead decides about them.
6. Report as in section 5, with one line for each finding instead of each requirement. For a contract say "contract ready" again.

If you are the new builder for a last attempt, start from the one failing case the lead gave you. Understand why the earlier fixes
did not hold before you change anything.

## 7. Commit

When the lead says the review is clean, write the commit message to a file outside the checkout: what changed and why, in plain
words, and where you departed from the plan. Add the lines that the project's rules ask for. `ship` adds those that begin with
`Plan-`. Then:

`ship --run RUN commit U12 --message-file F`

It puts your work on top of the build branch, runs the project's check on exactly that code, and commits. Give it the time it
needs, in the background if your tool stops long commands.

- **Refused:** the message says what is missing. Do what `Next:` says. If there is no `Next:`, tell the lead.
- **Conflict:** your work is saved. Bring the conflict into the checkout with the command given, resolve it so that both changes
  keep their meaning, run the tests of these files, and commit again.
- **A check failed because of your change:** fix the cause, run that test, and commit again.
- **It says that a reviewer has to see the change:** report "ready for review", with what you changed since the last review and why.
- **A check failed and your change has nothing to do with it:** change nothing. Tell the lead what failed and what points to it,
  such as a test that uses nothing you changed. You need no proof. Try again when the lead says so.
- **Committed:** report the commit and the tests that `ship` postponed, and stop.

Never make a check pass by weakening it, skipping it, or raising its limit.

## 8. When you are stuck

Tell the lead as soon as you know that you cannot go on: what you tried, what you saw, what you need. If you do not want to do the
task, say so plainly.
