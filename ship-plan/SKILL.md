---
name: ship-plan
description: Turn a draft or a request into a plan that can be built unit by unit, have it reviewed once, and check it. Use to prepare, cut up or repair a plan before a build. Never starts the build.
---

# Prepare a plan

You make a plan that a lead can build with `ship`: units of the right size, in an order that works, reviewed once. You do not
build.

Agents write, review and test everything. So never plan in days, team sizes or phases, and never cut scope to save time. Units are
ordered by what they need from each other. Leave out only what the owner leaves out.

## 1. Draft

Use the planning skill you have, or write the draft yourself. It must settle:

- what someone can do afterwards that they cannot do now, and what is not part of it
- the requirements, each a list item with a number: `- R3. An order keeps the price it was placed at.`
- the decisions that several units rely on, each with its reason
- what the code already has for this

Say what must be true, not how the code is written inside.

If a plan is already approved, keep its requirements, acceptance and unit numbers, and change only what stops it from being built.

## 2. Cut it into units

- **One unit is one operation** that works from its entry point to the stored or visible result, with its tests. Cut between
  operations, not between layers.
- **At most 1,000 written lines,** tests and fixtures included. To know the size, find a finished unit or commit of the same kind
  and take its lines of code from `git show --numstat`.
- **Fewer test lines than code.** Tests and fixtures together have at most half as many lines as the code, and as many as the code
  in a unit with a `**Critical:**` line. If the scenarios need more, there are too many scenarios.
- **No new test equipment,** such as a test server, a harness, a checker or a large set of fixtures, unless the owner has agreed to
  it. Extend the test that already runs the real thing. Scripts that only check the code get no tests of their own.
- **A demo, trial or prototype** gets one short test that it opens and works. Tests come with the parts that move into the product.
- **An interface that several units build on** is a unit of its own with `**Kind:** contract`: signatures, schema and error codes,
  no behaviour. The units that depend on it can then be built side by side. The setting `contract` in `ship.toml` names the paths
  where contracts live.
- **A unit that would need a database, a usability and a security reviewer** is too broad. Cut it.
- **An area** is a group of ten to fifteen units that ends in something a person can use or see. When it is finished, everything is
  tested together, which is a long run on the whole machine. So make areas no smaller, and never one for each topic.
- **Dependencies** name each unit that must be committed first, and no others.

## 3. Write each unit

The heading and the bold names are read by a program, so keep their form. A builder gets only this text and the requirements it
names, so it must stand on its own.

```markdown
### U7. Cancel an order

**Area:** orders
**Dependencies:** U3, U5
**Size:** 520 lines (280 code, 240 tests)
**Requirements:** R3, R8

A customer cancels an order that has not been sent. The stock is free again and the payment is returned once.

**Files:** `orders/cancel.go`, `orders/cancel_test.go`, `web/orders/detail.svelte`
**Follow:** the way U5 changes an order.
**Data:** reads one order with its lines by primary key, at most 200 lines. Writes the order, its stock rows and one refund.
**Critical:** a payment is never returned twice.

**Test scenarios:**
- Cancelling twice at the same time returns the payment once.
- The process stops after the refund and before the order is saved. The next run finishes it.
- An order that has been sent is refused, and the page says why and what to do instead.
```

- `U` and a number, never a letter after it. A new unit gets the next free number.
- Name dependencies one by one, not as a range. A unit of an earlier step is `S2U4`. Write `none` if there are none.
- The total comes first in the size.
- `**Data:**` for every unit that reads or writes stored data: what it reads for what it returns, and how much that is after years
  of use.
- `**Critical:**` only for a safeguard whose failure loses money or data, or lets someone in. Its tests are proved by breaking the
  code on purpose, which costs time.
- `**Contract first:** yes` when the unit commits its own interface before the rest. The builder goes by this line only.
- Nothing that has to happen after the unit's commit. That belongs to the check of its area.
- A failure gets a scenario only if a user, an outsider or a crash can really cause it, and it would lose money or data, let someone
  in, or stop someone's work. For any other, plan neither code nor test. Somebody who changes files on the owner's own server by
  hand is such an other.
- One test for each scenario, where a user or caller meets it, and none for the same promise in another layer. Never ask for planted
  faults or for tests of tests.
- Do not add `**Design review:**` to new units, because section 5 does that work for the whole plan. Leave it where an approved
  plan has it.

## 4. Check the order

`ship plan PLAN` says whether the units can be built in order, and which are too large. Correct the plan and repeat it until
nothing is listed. In a plan that is already approved, units listed as too large may stay. The builder splits one only when it
really grows too large.

If the repository has no `ship.toml`, write one as `../ship/CONTRACT.md` describes in section 2. If the project lacks one of the
three check commands, make it. Both go into an ordinary commit before the build starts, not into a unit.

## 5. Have it reviewed, once

Start one new session for each of these, side by side, with the role `reviewer` of `../ship-models/SKILL.md`:

1. **Failure cases:** what happens when a step is interrupted, repeated, done by two at once, or meets old data. What the units
   leave to each other that no unit does. Which scenarios are not worth their code and test by the rule of section 3.
2. **Data access:** what each unit reads for what it returns at realistic amounts, indexes, locks, and changes to existing tables.
3. **Security,** only if the plan touches sign-in, permissions, money or secrets: whose right is checked at every way in, what can
   leak, what stays open after access was taken away.

Give each this message, filled in:

> Review the plan PLAN in REPOSITORY for FOCUS. Read the code it builds on. Change nothing. Report only defects that would break a
> requirement, lose or expose data, cost money, open a security hole, or leave a person stuck. For each: the unit or section, what
> goes wrong and when, and the smallest correction. If there are none, say so.

Correct the plan for all findings in one go. Where a finding is wrong, write down why. Then let one new session check only the
corrections: give it the findings, your answers and the changed text. Correct what it still finds. That was the last review. If a
question of scope is open, it is the owner's.

## 6. Hand it over

Run `ship plan PLAN` once more, and commit the plan on the build branch. Then tell the owner, in plain words: what will work after
each area, what is not included, and the decisions you need from them, each with your recommendation. The name of a thing first,
its code in brackets after it. The build starts when the owner says so, with `../ship-loop/SKILL.md`.
