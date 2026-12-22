---
name: ship-models
description: Choose which model and account runs each role of a build, and show or change that choice. Use when asked which model a role uses, to change it, to set the order of accounts, or to choose the agent for a role.
---

# Models and accounts for each role

`scripts/ship-models.py` beside this file holds the choice of the owner and finds the newest version of it. Run it with `python3`.
It is the only place where models are chosen: no plan, project file or other skill names a version.

## Roles

| Role | Who |
|---|---|
| `orchestrator` | the lead of a build |
| `builder` | writes a unit |
| `reviewer` | reviews a unit, a fix or a plan |
| `exceptional` | the second builder, for one last attempt or when the first refuses. On another provider than the first |
| `alternate-reviewer` | a second opinion, or a review the first reviewer refused. On another provider than the author |
| `scout` | looks things up |

A role holds a list. The first entry is the normal choice, and `--step 2` gives the next one. When the list ends, stop there. Do
not take another role's model instead.

## Choose an agent

Do this each time you start one, because newer versions and limits show up between two starts.

**In T3 Code:**

1. Save the output of `orchestrator_capabilities` to a file. A saved one will do as long as nothing has changed. If the owner
   allows only some accounts, leave the others out.
2. `python3 scripts/ship-models.py resolve --harness t3 --role builder --roster FILE`
3. Give `target` from the answer to `delegate_task`: account, model and options. The start tool of your own harness will do too
   when `target` names your own account and that tool offers the model.

If the answer is `NO_MATCH`, ask `orchestrator_capabilities` again with the `search` it names. An account that has reached its
limit is left out with `--without ACCOUNT`.

**Without T3,** `--harness claude` in Claude Code or `--harness openai` in Codex gives a short name, which you pass to the start
tool as the model. It always means the newest version.

`family` in the answer is the provider's. For `exceptional` and `alternate-reviewer` take the first step whose `family` differs
from the one that wrote the code. Only when that agent refuses the task, take the next step after it, whatever its `family`. If no
step differs, that way is not open, and you say so in your report. A second opinion then comes from the role `reviewer`.

The newest version on any usable account wins. If several accounts offer the same one, the owner's order decides, and without an
order the one that T3 lists first. `accounts_not_in_catalog` names accounts of the order that T3 does not list: a wrong name or
one that is switched off.

## Show or change the choice

Only the owner's request changes it. A lead, builder or reviewer never does so on its own. HARNESS is `t3`, `claude`, `openai` or
`pi`.

| Asked for | Command after `python3 scripts/ship-models.py` |
|---|---|
| What is used now | `show`, or `show --harness t3` |
| What would start for a role | `resolve`, as above |
| Another model for a role | `set --harness HARNESS --role ROLE --model NAME`, with `--model` again for each further step |
| The same in T3 | NAME is `<driver>:<name>`, or `<driver>:<name>@<effort>`, for example `antigravity:neon@high` |
| Which account first | `accounts FIRST SECOND`, with the names T3 gives them. `accounts --clear` forgets the order |
| Back to the built-in choice | `reset`, or `reset --harness HARNESS --role ROLE`. The order of accounts stays |
| The provider of a model | `family --model NAME` |

The first line of an answer is one word, and the second the details. Tell the owner in plain words what holds now and what was set
by hand. If the script refuses, pass on what it says. Do not guess another name, and do not write its files by hand. `UNREADABLE`
is cured by `reset` without options.
