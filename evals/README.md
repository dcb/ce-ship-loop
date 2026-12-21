# Replay: judging a version on recorded cases

A new version of `ship` is judged by replaying recorded first reviews and run histories. The harness calls no model.

Cases hold private code and findings. They live in `~/.local/share/ship-evals/cases/`, never in a repository; the harness
refuses a cases folder, a prepared tree or a questions folder inside one.

```
cases/<name>/case.json     kind, held_back, base commit, changed lines, recorded findings with their evidence
cases/<name>/plan.md       the unit's plan text
cases/<name>/change.diff   the change as it was reviewed
cases/<name>/record.json   the whole recorded review
cases/base.git             each case's base tree, one commit deep
cases/selections/          the input `make` built each case from
cases/histories/           recorded run histories
```

## Review cases

```
python3 evals/replay_review.py list
python3 evals/replay_review.py prepare NAME DIR     # DIR/repo: base tree, change staged. DIR/plan.md
python3 evals/replay_review.py judge NAME RESULT QUESTIONS
python3 evals/replay_review.py score NAME RESULT ANSWERS
python3 evals/replay_review.py self NAME            # the recorded review against itself: 100%, or the case is broken
```

1. `prepare`, then run the review on `DIR/repo`. The reviewer gets that folder and nothing else: the original checkout
   holds the fixes. Generated files are not in the recorded diffs, so run the project's code generation before building.
2. The reviewer's result is section 4 of `ship/CONTRACT.md`. A finding whose `failure` says fewer than six words besides
   file names cannot match anything and is listed as `ignored`.
3. `judge` writes `QUESTIONS/F<n>.md`, one per recorded finding. Give each to a judge and save its JSON answer as
   `ANSWERS/F<n>.json`. An answer belongs to one result: after a new review, ask again.
4. `score` prints found and total per severity, what was missed, and three lists for the lead to read: `not_blocking`
   (found, but not marked blocking), `extra_blocking` (blocking and not in the record: sort into real and false) and
   `shared` (one new finding matched several recorded ones: check the judge).

A recorded finding is one critical or high finding that led to a code change, duplicates merged. `about` is `behaviour`,
or `upkeep` for missing or duplicated tests and dead code; `high_behaviour` counts the first kind alone.

A held-back case is only for the final comparison: `prepare`, `judge` and `score` need `--final` for it.

To add a case, write a selection (see one in `cases/selections/`) and run `make`. It refuses a finding whose `changed`
files are the same in the `final` commit as in the reviewed tree, and a critical or high finding that is neither taken
nor listed under `dropped` with a reason.

## Histories

A history is section 6 of the contract. `python3 evals/replay_run.py` checks their form; `replay_run.play(history,
driver)` plays one and returns the first difference, or `None`. A driver is any object with `do(action, inputs)`,
returning a dict with `code` and, where a step expects them, `kind`, `offered` (the exits) and `next` (the `do` name of
the step that moves on). One history is about one unit, named in `open`.

| `do` | `with` | What the driver does |
|---|---|---|
| `open` | `unit`, `specialists` | Start a run with this unit and open it; its changes touch these specialists' paths |
| `edit` | `what`: `build`, `fix`, `after-clean` | Change the unit's code |
| `review` | `replace` (a role, optional) | Ask for the review needed now, or again for one role |
| `submit` | `role`, `blocking` (new, default 0), `still_open` (earlier ones left open, default 0), `key: "replaced"` | Hand in that reviewer's result; `replaced` uses the role's earlier key |
| `lose_reviewer` | `role` | That reviewer never hands in and its key is gone |
| `exit` | `exit`, `reason` | Choose the way out |
| `check` | `ok` | From now on the project check passes or fails (`code` 0) |
| `commit` | | Commit the unit |
| `rebase` | | Another commit lands on the branch; the unit's own change stays the same |
| `area` | `area` | Run the area check |

## Tests

`pytest evals`. They use invented data; one also plays this machine's recorded histories, when present, against a small
in-memory model of the rules.
