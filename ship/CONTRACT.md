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
| `ship next [UNIT]` | lead | Without a unit: what can start, and why the rest cannot. With one: make its checkout, run setup, print its plan text and the requirements it cites |
| `ship review UNIT [--contract] [--replace ROLE]` | lead | Write the briefs for the review the unit needs now and print one key per reviewer. The tool decides which review that is |
| `ship review UNIT --exit cut\|change\|builder\|set-aside --reason R` | lead | Choose the way out when both fix checks are used and a blocking finding is open |
| `ship submit --key KEY FILE` | reviewer | Hand in a result (section 4) |
| `ship commit UNIT --message-file F [--contract]` | builder | Rebase, check, commit. `--contract` commits only the unit's contract and does not finish the unit |
| `ship commit --lead --reason R --message-file F PATH...` | lead | Commit named plan, status or process files |
| `ship area AREA` / `ship area --step` | lead | Run and record an area check or the end-of-step check. A step check that passes closes the run |
| `ship status [--close REASON]` | anyone | Progress, open findings, test minutes, postponed tests. `--close` ends a run that will not be finished |
| `ship upgrade VERSION` | lead | Move the run to another installed version while no unit is open |

Exit codes: `0` done, `1` refused, `2` wrong use or a broken environment, `3` a project check failed. Every refusal is one or two
sentences: what is missing, then `Next:` and the exact command that moves on. With `--json`, stdout is one JSON object with
`ok`, `code`, `message`, `next` and the command's own fields.

`ship` refuses only these: a plan it cannot build in order; a unit whose dependencies are not committed or whose area check
failed; a unit's code without a finished review; a commit whose required checks did not pass on that exact code. An `upgrade`
with a unit open is refused because it would change the rules halfway through a unit, and a unit beyond `open_units` waits for one
of the open ones to finish.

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
open_units = 4
check_minutes = 10

[specialists]                        # path patterns that add a reviewer
database = ["db/**"]
usability = ["web/**"]
security = ["auth/**"]
```

The settings and the plan are read from the tip of the run's branch, never from a checkout, so a unit cannot change its own checks.
`checkouts` is relative to the checkout the run was started from, and defaults to `../checkouts`. `tmp` reaches every command as `TMPDIR`.

`setup` runs at the root of the new checkout with `SHIP_SOURCE`, the checkout the run was started from. Files that are not in git, such
as the settings of that build's own database server, are copied from there. It must be safe to run again after a failure.

An area or step check gets a checkout of its own at the tip of the branch, made and set up like a unit's and removed afterwards, so
units can commit meanwhile. The other checks run in the unit's or the lead's checkout. Check commands run at the root of the checkout
being checked, with these variables. Exit `126` or `127` means the command could not be run, which is recorded as neither pass nor failure.

| Variable | Set for | Meaning |
|---|---|---|
| `SHIP_BASE` | all | Commit to compare with: the parent for `check`, the area's first parent for `check_area`, the run's base for `check_step` |
| `SHIP_UNIT` | `check` | The unit, or `lead` |
| `SHIP_AREA` | `check_area` | The area |
| `SHIP_DEADLINE` | `check` | Unix time at which the check must have ended |
| `SHIP_POSTPONED_OUT` | `check` | File to write postponed checks to, one per line, in the project's own words |
| `SHIP_POSTPONED_IN` | `check_area`, `check_step` | File with the collected lines from the units checked and from lead commits. All of them must run |

Exit `0` means everything required passed. A postponed check never makes `check` fail and is never reported as passed.

## 3. The run record

`${SHIP_STATE:-~/.local/state/ship}/runs/<run>/record.jsonl`: one JSON object per line, only ever appended to, each with `seq`,
`at` (UTC) and `event`. Progress is computed from it and from the `Plan-Unit:` trailers of commits after the run's base. A last
line cut short by a crash is ignored. Briefs, submitted results and check logs are files beside it, named in the events.

| `event` | Fields besides the unit |
|---|---|
| `run_started` | `version`, `repo`, `branch`, `base`, `plan` |
| `unit_opened` | `checkout`, `base` |
| `review_asked` | `review` (number), `kind`, `change`, `reviewers`: `[{role, key_sha256, brief}]`, `replaces` |
| `review_submitted` | `review`, `role`, `result` (file), `blocking` (count) |
| `exit_chosen` | `exit`, `reason` |
| `check_run` | `scope` (`unit`, `contract`, `lead`, `area`, `step`), `tree`, `ok`, `seconds`, `postponed` (list of lines), `log`; for an area or step also `covers`: the `seq` of each `check_run` whose postponed lines it was given |
| `contract_committed`, `unit_committed`, `lead_committed` | `commit`; for a unit also `written_lines`, `reviews`, `minutes` |
| `area_checked`, `step_checked` | `area`, `ok`, `seconds`, `commit` (the commit checked) |
| `upgraded` | `from`, `to` |
| `run_closed` | `reason` |

Review `kind`: `design` (before the build, one pass, only for a unit whose plan names its own design review), `full`, `fix`, `edit` (code changed after a clean review), `contract`, `last` (after an exit was chosen). Only `fix`
counts towards the two fix checks. `change` identifies the unit's own change and stays the same through a clean rebase.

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
recorded and never reopens a review. `earlier` is required for `fix`, `edit` and `last` and answers every open blocking finding.
`ship` gives each finding its id: `R<review>-<role>-<n>`, with `n` counted from 1 in the order of the result. Roles are `lead`, `database`, `usability` and `security`.

## 5. Plan files

A unit is a heading `### U<number>. Title`. Below it, `**Area:**`, `**Dependencies:**` and `**Size:**` lines are read, with or
without a leading list dash; `**Kind:** contract` marks a contract unit and `**Design review:**` a unit that keeps its own.
`S<step>U<number>` names a unit of an earlier step and counts as done. A unit heading the reader does not understand, such as
`U8a`, is refused by name.

A commit belongs to a unit through its trailer `Plan-Unit: U12`, on a line of its own anywhere in the message. A contract commit carries `Plan-Contract: U12` instead, a lead
commit `Plan-Lead: yes`.

## 6. Recorded histories

A history for the replay is a JSON file: `{"name", "why", "steps": [{"do", "with", "expect"}]}`. `do` is `open`, `edit`, `review`,
`submit`, `exit`, `commit`, `rebase`, `check`, `area` or `lose_reviewer`; `with` holds its inputs; `expect` holds `code` (section 1)
and, where it matters, `kind`, `offered` or `next`. Histories describe what happened, never a command line.
