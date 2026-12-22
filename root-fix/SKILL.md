---
name: root-fix
description: Find the cause of a bug and explain it before anything is changed, and refuse fixes that only hide it. Use when someone reports or looks into a bug. It waits for approval before editing. With mode:pipeline it works unattended for the older ship-unit skill.
---

# Find the cause first

The bug is in the message or the arguments. The result is an explanation and a proposal, not a change.

If the arguments contain `mode:pipeline`, read `pipeline-mode.md` beside this file as well. It says what replaces step 5. Builders
of the `ship` process do not need this skill, because their own text covers fixes.

## 1. See it fail, then trace it

Make the bug happen, or say that you could not. Follow the code from the trigger to the symptom, and open each file on the way.
Find the line where what happens and what should happen part. Give `file:line` for every claim. If a claim rests on a guess, say
so and find out.

If the Compound Engineering plugin is installed, `references/investigate.md` of its `ce-debug` skill has a good method for bugs
that are hard to reproduce, depend on timing, or came with an earlier change.

After three ideas that did not hold, stop trying more of the same. Question what you took for granted: the environment, the
version that really runs, the data.

## 2. Explain it in plain words

- **What** happens, as someone sees it.
- **Why**: which assumption does not hold.
- **Where** the cause is, and how it gets from there to the symptom.
- **Where else** the same cause exists. Search for it.

If a step of the chain is missing, go back to step 1.

## 3. Refuse fixes that hide the cause

- an error that is caught, ignored or only logged
- a check for an empty value without knowing why it is empty
- a fixed value that steps in when the real logic fails
- a wider query, a higher limit or a longer timeout to make it pass
- a type assertion to quiet the compiler, or `!important` and a higher layer number in styles
- a fix for the one reported input when nobody decided what should happen with that whole kind of input

## 4. Propose

The smallest change that removes the cause in every place that has it, why each line is the right place, and the test that fails
now and will pass then.

If what should happen was never decided, say so. List the cases and what you would do in each, and ask. If the cause is in code
that is better left alone, such as a library or generated code, ask before you work around it.

## 5. Wait

Change nothing until the person says so. Then write the failing test, fix the cause everywhere, and show the result of the test.
