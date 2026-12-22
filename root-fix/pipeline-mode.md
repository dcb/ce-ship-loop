# Unattended, inside the older ship-unit skill

This file replaces step 5 of `SKILL.md` when `ship-unit` calls it with `mode:pipeline`.  Remove the token from the description of
the bug first. Nobody is there to answer, so never ask. Steps 1 to 4 stay, but what step 4 would ask you decide by the classes
below: behaviour that was never decided is a design gap, and a cause in code better left alone is divergent.

## Decide what each finding is

- **Convergent:** a real defect, and the fix brings the code to what was planned and tested. Apply it.
- **Divergent:** the fix would change a deliberate contract, interface, default or product decision, or a test shows that the
  behaviour is intended. So is a fix that keeps undoing another one, so that the same failure returns. Do not apply it. When you
  are not sure, treat it as this one.
- **Design gap:** what should happen was never decided. Signs: the fix needs a state, mode or fallback that the plan does not
  name, or the finding comes from the last fix and yours would add one more case of the same behaviour. Do not patch the reported
  case. Return `design-gap` with the behaviour in one line, the kinds of input and states it can meet (unread, failed, malformed,
  empty, at once, outage, absent), what the code does now and what you would do for each, and which of these are convergent or
  divergent.

## What you may do

Edit the files the unit's packet declares, and run its checks. Do not commit: the fix goes back uncommitted, because the unit is
certified as a whole. Do not push, merge or rebase, do not touch the plan, and do not edit other files. If the fix needs one,
return a `scope_expansion`.

## Record and return

Record each decision before you return:

```
plan-guard.py log --run-id <id> --kind decision --unit <U-ID> \
  --text "convergent: nil deref at parser.py:88, guard removed and the caller fixed" \
  --because "repairs a real defect against the unit's existing test intent"
```

For a divergent finding, `--because` holds what a person needs to decide: what the fix would have to keep true, why no small fix
does, the options, and your choice. Without a run id there is no log. Then put the same in your result and say so.

Return each finding with its class and the `file:line` of its cause, what you changed by path, what you deferred and why, the
design gaps, and the checks you ran with their real output.  A failed check is reported as failed.
