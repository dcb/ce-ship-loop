# The `ship` contract

What the parts of `ship` and the projects that use it rely on. Change it in a commit of its own and say who is affected.

Words: a **unit** is one planned piece of work that ends in one commit. An **area** is a group of units that together give a
result someone can use. The **lead** starts units and reviewers. The **builder** writes one unit.

## 1. Commands

`ship [--run RUN] [--json] COMMAND ...`. Without `--run`, the one open run of this repository is used; with several, the command
stops and lists them.

| Command | Who | What |
|---|---|---|
| `ship plan PLAN` | anyone | Check that the plan can be built in order; list units over the planned size |
| `ship start PLAN [--branch B] [--base COMMIT]` | lead | Open a run. `--base` is the run's start commit, default the branch tip |
| `ship next [UNIT]` | lead | Without a unit: what can start, and why the rest cannot. With one, also one that was set aside: open it, make its checkout, run setup, print its plan text and the requirements it cites |
| `ship review UNIT [--contract] [--replace ROLE]` | lead | Write the briefs for the review the unit needs now and print one key per reviewer. The tool decides which review that is. Refused inside a checkout `ship` made, because a builder must not see a reviewer's key |
| `ship review UNIT --core [FILE]` | lead | Pin the working core for its reader or record the reader's answer from FILE |
| `ship review UNIT --check [--sync]` | lead | Count written lines and run the project's optional quick check on the unit's checkout. With `--sync`, first move a conflict-free change onto the integration tip |
| `ship review UNIT --beside --tree TREE` | workflow | Run the optional wide check on the checked tree in its own checkout |
| `ship review UNIT --exit cut\|change\|builder\|set-aside --reason R` | lead | Choose the way out when both fix checks are used and a blocking finding is open: `cut`, `change` or `builder`. `set-aside` is offered once the last check has failed too. It is accepted at any time with a reason, for example to wait for an answer or for an open unit that is no longer in the plan, but never suggested before that |
| `ship submit --key KEY FILE` | reviewer | Hand in a result (section 4) |
| `ship commit UNIT --message-file F [--contract]` | builder | Rebase, check, commit. `--contract` commits only the unit's contract and does not finish the unit |
| `ship commit --lead --reason R --message-file F PATH...` | lead | Commit named plan, status or process files. The run's plan file alone needs no project check, only a plan that can be built in order |
| `ship area AREA` / `ship area --step` | lead | Run and record an area check or the end-of-step check. A step check that passes closes the run, unless something was committed or changed meanwhile |
| `ship status UNIT` | anyone | One unit, read-only: its state (not started, open and what it waits for, set aside and why, committed), its open findings in full, its plan text and the requirements it cites. This is how a builder reads its unit |
| `ship status [--close REASON]` | anyone | Progress, open findings, test minutes, postponed tests, the folder of the instructions this run follows, and installed files that were edited. `--close` ends a run that will not be finished |
| `ship upgrade VERSION` | lead | Move the run to another installed version. Open units go on under it |

Exit codes: `0` done, `1` refused, `2` wrong use or a broken environment, `3` a project check failed. Every refusal is one or two
sentences: what is missing, then `Next:` and a command that works as printed. Where no command can help, the sentence says what to do
and `next` is `null`. A refused `ship commit` never gives a review command: it says what is missing and "Tell the lead", with the `kind` of the
review that is due, the exits `offered` or the roles it is `waiting` for as fields. Waiting for a reviewer is no step either, so `ship review`
and `ship status` put the command that asks again into the sentence. With `--json`, stdout is one JSON object with
`ok`, `code`, `message`, `next` and the command's own fields.

Workflows pass `--writer ID` to reserve the checkout. Other writers wait until the unit lands or is set aside. Set-aside preserves work,
ends incomplete reviews and frees the opening. `--after-area` offers ready held units under `resume` in `ship --json next`.
`ship review --ticket ID --tree TREE` resumes an existing request without replacing a pending reviewer. It returns paths to private
key files for `ship submit --key-file FILE RESULT`. A valid second result of the active review adds only new findings and cannot close earlier ones. Ship removes key files at landing or set-aside. A workflow commit can require
the checked worktree via `--review-tree` and the approved integrated tree via `--pictured-tree`. It rechecks changes since review,
including the plan text. A lead commit with `--plan-edit FILE` applies JSON `before` and `after` text to the plan under the existing
landing lock, validates the result and leaves any other edits in the coordinator's checkout alone.

`ship` refuses only these: a plan it cannot build in order; a unit whose dependencies are not committed or whose area check
failed; a unit's code without a finished review; a commit whose required checks did not pass on that exact code. A unit beyond `open_units` waits for one
of the open ones to finish. The step check is refused until every unit is committed and every area has passed its check since its last
commit, because it closes the run.

Opening a unit, closing and upgrading a run happen one at a time. Each looks at the run again once it is its turn. A setup or check
that outlives a killed `ship` keeps its place until it ends.

A run uses the version it started with: a call made with another version hands itself over to `~/.local/share/ship/<version>/ship/ship.py`.

## 2. Project settings: `ship.toml` at the repository root

```toml
branch = "main"                      # the build branch
check = "make check"                 # before every commit
check_area = "make check-area"       # end of an area
check_step = "make check-step"       # end of the step
setup = "tools/unit-setup"           # run in each new checkout; optional
checkouts = "../checkouts"           # where unit checkouts go; optional
tmp = "/var/tmp/ship"                # large temporary files; optional
contract = ["api/**", "gen/api/**"]  # all that a contract commit may hold: contracts and what is generated from them; optional
open_units = 4
check_minutes = 10
check_review = ""                    # optional quick check before a workflow review
check_beside = ""                    # optional wide check of changed parts during review
beside_minutes = 10                  # defaults to check_minutes when omitted
max_lines = 1500                     # written lines excluding generated files
min_free_mb = 0                      # stop opening units below this much free space on the checkout filesystem
builder_settings = ""                # optional path copied to the unit's ignored .claude/settings.local.json

[specialists]                        # path patterns that add a reviewer
database = ["db/**"]
usability = ["web/**"]
security = ["auth/**"]
```

Path patterns are git's: `*` stays within a folder, `**` crosses folders.

The settings and the plan are read from the tip of the run's branch, never from a checkout, so a unit cannot change its own checks.
`checkouts` and `tmp` are relative to the checkout the run was started from. `checkouts` defaults to `../checkouts`. `tmp` reaches every
command as `TMPDIR`.

`setup` runs at the root of the new checkout with `SHIP_SOURCE`, the checkout the run was started from. Files that are not in git, such
as the settings of that build's own database server, are copied from there. It must be safe to run again after a failure. Git must ignore what it makes, or it becomes part of the unit's change.

Every attempt to make a checkout gets a new path, recorded before it is made. `ship` removes only checkouts its own record names. One
that was given to a builder goes after the unit's commit, and only when it has no uncommitted files and no commits of its own. Files
that git ignores do not count and are deleted with it, because builds and setup leave many. Changes hidden from git with
`git update-index --assume-unchanged` are not seen and go too. A checkout that no builder was given goes at once.

An area or step check gets a checkout of its own at the tip of the branch, made and set up like a unit's and removed afterwards, so
units can commit meanwhile. So does the check of a lead commit, because other edits may lie in the lead's checkout. The check of a unit or
contract runs in the unit's checkout. Check commands run at the root of the checkout
being checked, with these variables. They must not call `ship`, which can be locked while they run. Exit `126` or `127` means the command could not be run, which is recorded as neither pass nor failure.

| Variable | Set for | Meaning |
|---|---|---|
| `SHIP_BASE` | all | Commit to compare with. The candidate's parent for `check` and `check_beside`, the area's first parent for `check_area`, or the run's base for `check_step` |
| `SHIP_UNIT` | `check`, `check_beside` | The unit, or `lead` |
| `SHIP_AREA` | `check_area` | The area |
| `SHIP_DEADLINE` | `check`, `check_beside` | Unix time at which the check must have ended. One still running then is stopped with all it started, and has failed |
| `SHIP_POSTPONED_OUT` | `check` | File to write postponed checks to, one per line, in the project's own words |
| `SHIP_POSTPONED_IN` | `check_area`, `check_step` | File with the collected lines from the units checked and from lead commits. All of them must run |

Exit `0` means everything required passed. A postponed check never makes `check` fail and is never reported as passed.
`check_beside` must pass on the landing tree. Ship also accepts its pass after a clean rebase when the unit's change is the same and none of its paths changed underneath it.

## 3. The run record

One repository has one state folder. The commit hook, shared by all its checkouts, looks into the folder of the `ship` that ran last, so runs in
another one would go unguarded.

`${SHIP_STATE:-~/.local/state/ship}/runs/<run>/record.jsonl` (use an absolute path for `SHIP_STATE`): one JSON object per line, only ever appended to, each with `seq`,
`at` (UTC) and `event`. Progress is computed from it and from the `Plan-Unit:` trailers of commits after the run's base. Commits
that a merge brought in do not count: another plan can use the same numbers. So the run's branch is the first parent of a merge. An
entry counts once its line is ended, so what a crash cut short is ignored. Briefs, submitted results and check logs are files beside it, named in the events.

| `event` | Fields besides the unit |
|---|---|
| `run_started` | `version`, `repo`, `branch`, `base`, `plan` |
| `checkout_added` | `checkout`, `for` (the unit, or `check`); written before the checkout is made |
| `unit_opened` | `checkout`, `base`; written when setup is done |
| `builder_started` | `writer`, `reused` |
| `builder_session` | `commit`, `session`; usable once its commit finishes the unit |
| `review_asked` | `review` (number), `kind`, `change`, `reviewers`: `[{role, key_sha256, brief}]`, `replaces` |
| `review_submitted` | `review`, `role`, `result` (file), `blocking` (count of new blocking findings), `offset` (prior findings, for a second result) |
| `exit_chosen` | `exit`, `reason` |
| `check_run` | `scope` (`unit`, `contract`, `lead`, `area`, `step`), `tree`, for a unit, contract or lead also `parent` (the commit it goes on top of), `ok`, `seconds`, `postponed` (list of lines), `log`, `why` if `ship` itself failed it (past its deadline, or files changed while it ran); for an area also `area`; for an area or step also `commit` (the commit checked) and `covers`: the `seq` of each `check_run` whose postponed lines it was given |
| `contract_committed`, `unit_committed`, `lead_committed` | `commit`; `checked`, false for a lead commit of the plan alone, which runs no check; for a unit also `written_lines` (added lines without files that git attributes mark `linguist-generated`), `reviews` (passes, without those of its contract), `minutes` (of its checks; the project counts other test runs) |
| `upgraded` | `from`, `to` |
| `run_closed` | `reason` |

One check is one event, and it alone says whether an area or the step passed. The check of a unit, contract or lead commit runs before
the commit exists, so `parent` and `tree` together tie them: they must be those of the resulting commit. A tree alone does not do, since a
revert brings an earlier one back. Postponed lines are owed once that commit is on the branch, and an area or step check covers only
those whose commit is in what it checked.

What is open and what is owed comes from the record, not from the plan's present units. An open unit that is gone from the plan stays
open until it is back in the plan and committed, or set aside. An area whose check failed stays failed when it is gone from the plan.

Review `kind`: `full`, `fix`, `edit` (code changed after a clean review, and it needs a reader), `contract`, `last` (after an exit was chosen). Only `fix`
counts towards the two fix checks. `change` is a commit that holds the reviewed change, on top of the commit it was made on. After a
clean rebase the unit's change still counts as this one. A review asked again for one role (`replaces`) keeps its number, kind and
change, and only the newest key of a role counts.

## 4. A review result

```json
{
  "read": ["path", "path"],
  "findings": [
    {"title": "one sentence", "where": "path:line", "blocks": "data", "failure": "input or state, then what goes wrong",
     "fix": "what to change", "from_fix": false}
  ],
  "earlier": [{"id": "R1-lead-2", "closed": true, "why": "..."}]
}
```

`blocks` is `requirement`, `data`, `cost`, `security`, `stuck` (a person cannot go on) or `null`. A finding with `null` is
recorded and never reopens a review. The lead reviewer's `earlier` answers every blocking finding that was open when the review was
asked, whatever its kind; the brief lists them.
`ship` gives each finding its id: `R<review>-<role>-<n>`, with `n` counted from 1 in the order of the result. Roles are `lead`, `database`, `usability` and `security`.
Fields a reviewer adds are kept, but never replace those of `ship`.

## 5. Plan files

A unit is a heading `### U<number>. Title`. Below it, `**Area:**`, `**Dependencies:**` and `**Size:**` lines are read, with or
without a leading list dash. `**Kind:** contract` marks a unit that is nothing but a contract, finished also when it was committed with `--contract`.
A field that `ship` reads may stand only once in a unit. `S<step>U<number>` names a unit of an earlier step and counts as done. A unit heading the reader does not understand, such as
`U8a`, is refused by name.

Workflow fields are `**Builder:** neon|sol|sonnet|opus: reason`, `**Pictures:** yes`, and `**Review:** database, security, usability`.
`**Continues:** U12` can reuse a short, available session from a committed unit. Without it, that is the newest committed unit of the same
area that the unit depends on. `**Holds:** U12, U13` makes the unit a dependency of these: for a repair that they need.
`**Core first:**` names the working core that needs approval before the rest is built.

A commit belongs to a unit through its trailer `Plan-Unit: U12`, on a line of its own anywhere in the message. A contract commit carries `Plan-Contract: U12` instead, a lead
commit `Plan-Lead: yes` and `Plan-Reason:` with the reason. `ship` adds these lines, and takes out any the message already has. It refuses the
commit when git's own settings for trailers would change them.

## 6. Recorded histories

A history for the replay is a JSON file: `{"name", "why", "steps": [{"do", "with", "expect"}]}`. `do` is `open`, `edit`, `review`,
`submit`, `exit`, `commit`, `rebase`, `check`, `area` or `lose_reviewer`; `with` holds its inputs; `expect` holds `code` (section 1)
and, where it matters, `kind`, `offered` or `next`. Histories describe what happened, never a command line.

## 7. What a review and a commit look at

**The working core** of a marked unit needs a `go on` answer before the full or contract review and commit. To record the answer,
give `--core` the `core`, `round`, `tree` and `plan` fields of the pinned snapshot plus `answer` and `reason` in JSON. The answer is
`go on` or `other way`. Ask the reader to give its reason within 150 words. Two looks at the named core lead to approval or a coordinator decision.

**Which review comes next** follows from the record and the unit's checkout. The first is `full`, or `contract` for a contract that lands separately.
With a blocking finding open the next one is `fix`, twice at most, then the lead's choice and `last`. Without one it is
`edit` if the code changed since the last review, and none if it did not or only generated files did. None is due either, after a clean review or after a `fix`, for a change
of up to 100 written lines since then. What that `fix` left open then stays on the record as open. A review is still due for
the first fix of a finding, after a way out was chosen, for a change to the paths of a specialist who has not seen the unit, and, where the last
review was a `fix`, for a unit with a `**Critical:**` line or of `**Kind:** contract` and for a change to the paths of `contract`. A unit set aside after its `last` review and taken up again gets two new fix checks. A review
of findings, also of a contract's, is refused while neither the code nor the unit's plan text has changed. A finding that is wrong is answered
with a test or a comment in the code.

**Specialists** join the `full` review by the paths of the change. A repair needs only the lead and the specialists whose paths the repair touches.
Replacement readers get the same repair diff.

**A dependency** is met when the unit's own commit or its contract commit is on the branch. A failed check of an
area holds only the units that its repair names in `**Holds:**`, those already open too: they can be reviewed, but not committed. The
check of the step needs every area to have passed.

**A contract** is told from other code by its paths: all of the change must match `contract` in `ship.toml`. Other work in the checkout
has to be put away first, and the refusal gives the command. A contract with a blocking finding gets another `contract` review. One
that has to change after its commit goes the same way a second time.

**The tree that is reviewed and committed** is everything in the unit's checkout that git does not ignore, plus ignored files the builder
added. The checked tree has to be the committed one, so a check during which files changed has failed. `ship commit` moves the unit on top of the
branch first. On a conflict it saves the builder's work as a commit, names the files and gives the command that brings the conflict into
the checkout. Where the build branch is checked out, that checkout moves along with it. Edits there stay, and
a commit that would touch an edited file is refused before the check. A file there that already is as the commit has it is no edit, and one that is
missing is put back. git finishes such an update also when `ship` is killed, and the next try waits for it. Only if git itself was killed, or the machine went
down, its `index.lock` stays behind. The refusal then names the file to remove. No commit may leave a `ship.toml` or a plan that `ship` cannot read.
A lead commit that changes `ship.toml` is checked with the new settings. One of the plan alone is not checked, so that a repair can be planned
while the branch fails its check. It counts as no passed check for anything.

**The commit hook** (`commit-msg`, in the hook folder all checkouts share) refuses a plain `git commit` on the branch of an open run and in the
checkouts it made. Every other commit goes to the hook that was there before, kept as `commit-msg.before-ship`. `ship start`, `ship status` and `ship commit` put this hook back when it was replaced. If the tool or its record cannot be read, the hook says so and lets the commit pass to that other hook.
`ship commit` itself starts no git hooks: what must hold belongs in `check`.
