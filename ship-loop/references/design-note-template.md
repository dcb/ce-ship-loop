# Design note template (`<run dir>/notes/<UNIT>.md`)

Copy this to the run's notes folder and fill it in. It is read by the builder, by every
reviewer and by the takeover, so it is short and exact. A section that does not apply says
"none" and why in one line. A critical unit's note is written by the unit orchestrator on
the `orchestrator` model; any other note may be drafted by a `builder` and is checked
before the build.

## 1. Data
Inventory every added or changed query and store access, including jobs and cleanup.
Name writes and who derives each value when. Select only columns the caller uses.

| access and caller | columns used | expected rows | calls per request | limiting index | measured work on realistic data |
|---|---|---|---|---|---|

Plan the measurement here. The builder fills the last column before review and repeats it
after rewrites. Gather statistics on mostly finished history, then add a burst of live rows.
Check sparse and busy cases with default settings. Record actual calls, index, rows read
and filtered, loops and sorts against budget.

## 2. States
For each state and event give the outcome, retry behaviour and what remains. For every
refusal record the server error number, web mapping, exact text, retained input and next
action. Link each refusal in 2a to this row and its test.

### 2a. Failure table (required for every write, job and stream; "none" is not an answer)
One row per operation, one column per event; each cell says what is stored, what is refused,
what the person is told, and the test that shows it (or the existing test's name):

| operation | same request twice at once | crash after each commit | retry / second call | timeout or last attempt | database, queue or listener down |
|---|---|---|---|---|---|

For every risky write name the competing event, both paths' lock and connection acquisition
order (including indirect calls), and what an older server does during rollout. Recheck
each decision in the write's transaction under its lock. For abandoned jobs name who notices
and how the person recovers.

### 2b. Lifetimes table
Every TTL, timeout, expiry and retention the unit adds or depends on (cookies, sessions,
codes, ceremonies, jobs, streams, snoozes), its value and source, and which must outlive
which (for example, the anti-forgery cookie outlives the session; a handoff outlives the
slowest flow that ends in it). Each ordering is one assertion in a test of the configured
values.

## 3. Edges
The cases the tests must cover (each traces to a row above, R1) and the budgets the
acceptance check holds the unit to.

## 4. Business rules
Only those the plan or the user stated, each with its source. A rule the unit needs that
nobody stated is a question for the user.

## 5. Traps this unit must answer
Answer each in one or two lines, or write "not applicable: <why>". A reviewer checks the
code against these answers; a missing answer is a finding.

1. **Concurrent writes to one catalog object.** Two sessions run `GRANT`, `REVOKE`,
   `DROP OWNED`, `CREATE ROLE`, `ALTER DEFAULT PRIVILEGES` or DDL on the same role,
   schema, table or extension at once: what serialises them (a lock, one writer, a retry
   on `tuple concurrently updated`), and what a test with two sessions shows.
2. **Connection-pooler memory per login.** What each distinct login, database or
   pool-mode combination costs the pooler (server connections, prepared statements, memory
   per client) and the bound on how many exist; what happens at the bound.
3. **Checks that can pass while checking nothing.** For every guard, assertion, selftest
   and gate the unit adds: the planted fault that turns it red, and that the check fails
   when its own tool errors, finds no files, or reads an empty set.
4. **Privilege and trust boundaries.** Who can write what a privileged process later
   reads (a table, a file, a queue, an environment variable, a config); what a caller
   with the lowest role can make the privileged side do; advisory locks, lock names and
   channel names anyone connected can take or listen on; identifiers that reach SQL,
   shell or paths.
5. **Retry and refusal states.** Each operation after a crash between any two steps and
   on a second call: is it idempotent, what is the half-done state, and what does the
   person see; a refusal that keeps what was typed and says the next step.
6. **Tests that touch shared logins or shared state.** Every test that uses a login,
   database, port, file or schema other tests use: why it cannot collide with a parallel
   run, or the throwaway copy it uses instead (R7).
