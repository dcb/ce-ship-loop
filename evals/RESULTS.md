# Results

**Version 2.6 was not replayed.** A unit of the kind `contract` whose contract was committed with `--contract` counts as finished. Before,
nothing was left to commit, so it could not be finished at all.

**Version 2.5 was not replayed.** After a clean review, a change of generated files alone needs no reader, also in a contract. With
four contracts open at once, each one that was committed made the others generate their files again, and each time a new reviewer
was asked to look at lines that no reviewer is shown.

**Version 2.4 was not replayed.** It takes out reviews that found nothing. In 32 units built with the versions before, the first
look at the fixes found 5 blocking faults in 21 reviews, the second look none in 6, and the look at a small edit after a clean review
none in 11. So small late changes go straight to the project's check, except in a unit with a critical safeguard, in a contract, or
where a specialist has yet to look. Builders also stop answering the checklist in writing. That part is on trial: the first full
review found 2.0 blocking faults per unit before, and if it finds more now, the written answers come back.

**Version 2.3 was not replayed.** It makes plans order fewer tests. In 26 units built with the versions before, tests had about
two and a half times the lines of the code, and test tooling as many as the code. The plans had asked for it, and the example unit in
`ship-plan` had 260 lines of code and 400 of tests. Reviewers were not the cause: 27 of their 354 findings were about tests. The
price: a failure that costs no money, data or access and stops nobody shows up in use, not in a test.

**Version 2.2 was not replayed.** It only takes work away: reviewers no longer run the project's existing tests, plant faults or
repeat runs, and builders run long suites twice at most. In 24 units built with version 2.1, nearly half of the reviewers' time went
into such runs, and more than half of the builders' time into tests. The price: findings of the kind "no test would notice this",
five in those units, will become fewer. The blocking findings per unit are compared on the next units that are built.

## Version 2.1

Eight recorded units were reviewed again with the new briefs, by one to three reviewers instead of the original four or five. A
separate judge matched the findings and checked the new ones against the code. The cases are private, so the units are letters.

The aim was every critical finding and 80% of the critical and high ones in a single review.

| Unit | Kind | Added lines | Critical found | Critical and high found |
|---|---|---|---|---|
| A | rights, small | 1,314 | none on record | 3 of 4 |
| B | rights and queries, large | 4,363 | none on record | 4 of 14 |
| C | screens, small | 1,859 | none on record | 3 of 6 |
| D | a checker of recorded runs | 1,234 | none on record | 1 of 7 |
| E | settings and migrations, large | 4,022 | none on record | 4 of 7 |
| F | screens, large | 5,109 | 2 of 2 | 11 of 12 |
| G | rights and data model | 2,106 | none on record | 3 of 5 |
| H | deployment scripts | 1,824 | 3 of 3 | 12 of 16 |
| All | | 21,831 | **5 of 5** | **41 of 71 (58%)** |

The table has the latest review of each unit. **The aim of 80% was not reached.** Version 2.1 is used all the same, and is compared
again on the first real units.

What stands behind the number:

- **New findings:** the reviews also found 95 real faults that the record does not have, and reported one false one.
- **Unit D** found 4 of 7 with one model. That model refused the second time, and the one that stepped in found 1 of 7 (matched by
  hand, not by the judge). With the first result the total is 44 of 71, 62%. A model that steps in finds other things. One case is
  too little to say more.
- **Slow queries** are much of what is missed in units B and E. The copies had no database, so nobody could ask it how it runs a
  query. In a real build the reviewer can.
- **Unit B** is about four times the size a unit is planned at now.

Between the rounds the briefs were changed: block only what goes wrong in real use, list every statement with the rows it reads,
make checks after the lock, think of events in the wrong order, ask what a destructive command could be pointed at, and block a check
that passes without looking.
