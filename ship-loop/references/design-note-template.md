# Design note template (`<run dir>/notes/<UNIT>.md`)

Copy this to the run's notes folder and fill it in. It is read by the builder, by every
reviewer and by the takeover, so it is short and exact. A section that does not apply says
"none" and why in one line. A critical unit's note is written by the unit orchestrator on
the `orchestrator` model; any other note may be drafted by a `builder` and is checked
before the build.

## 1. Data
Every statement or store access the unit adds or changes: what it reads, the key or index
that leads to exactly those rows, what it writes, what is derived and when (on read over a
bounded set, or kept on write, and by which writer).

## 2. States
For anything with a lifecycle: the table of every state and event, with what happens, what
is refused, and what the person is told. Include retry and refusal states: what a second
attempt does, what a refusal leaves behind, how the person recovers.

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
