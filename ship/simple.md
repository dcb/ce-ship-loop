# The simplest way

Every plan, every unit and every fix is held to this. The planner, the builder and the reviewer read it.

1. **Do exactly what was asked, in the simplest and most efficient way there is.** Of two ways that both do all of it, take the one
   with fewer parts: fewer states, tables, jobs, layers and calls. Then the one with less code. Short means less to understand, not
   lines packed together.
2. **Remove before you add.** See first whether changing or deleting what is there does the job. An abstraction, an option or a
   setting needs two real uses today, not one and an idea. Every change leaves the code it touches at least as simple as it was.
3. **Nothing is written twice.** Before a function, a component, a query, a type, a rule, a style or a test helper is written, look for
   what does it already: in this repository, on the branches built beside yours, in the standard library, in the libraries that are
   installed. Search for what it does, not only for the name you would give it.
   - It fits: use it as it is.
   - It nearly fits: generalise it where it stands, and let the old use and the new one both go through it, in the same change. Never
     a copy with small differences, and never a second way beside the first.
   - Nothing fits: write it so that the next one can use it, in the place where both can reach it, named for what it does. It handles the
     uses there are, and is made general when the second one comes.
   - The same thing is there twice already: make it one if you touch it. Otherwise name both places in your report.
   - Two pieces are the same when they have to change together. Pieces that only look alike stay apart, and a shared one that needs a
     switch for each caller is cut in the wrong place.
4. **A call to the database is expensive.** Count the calls and commits of each flow, from what the person does to the result. The best
   number is none. What is needed together is read in one statement and written in one. No statement in a loop, and none whose answer
   the program already has. Putting needless work into fewer calls is no gain: leave the work out.
5. **Never read again what is in memory, or could easily be kept there.** Hand on what was read. What many requests need and what seldom
   changes stays in memory, has a limit on its size, and an event replaces it when it changes. A right that is taken away has to
   reach that memory too.
6. **One copy of everything.** A second one, in a table, a column, a file, a cache or a second piece of code for the same rule, needs a
   clear reason written beside it: what does not work without it, and what keeps the two the same.
7. **Large data flows through and is never loaded whole.** Large is whatever has no small limit that we set ourselves: files, uploads,
   imports, exports, replies of other systems, and every set of records that grows with use. It goes from source to destination in
   pieces, so that ten gigabytes need no more memory than one megabyte.
   - Records: a database cursor, or a driver that hands over the rows as they arrive. Each is dealt with and let go, never collected
     in a list first.
   - Files: copied from reader to writer. JSON, XML, CSV and archives: a streaming parser, one record at a time. A parser that takes a
     stream and returns the whole document is not one.
   - A cursor keeps its connection and its transaction. What waits meanwhile for a person or for another system reads in pages, each
     from the last key on, never by offset.
   - A format that cannot be read in pieces goes to a temporary file, with a largest size that is enforced while it comes in.
8. **What is many goes in batches.** The same work for many things is one call for all of them, wherever the other side can take it:
   - Written: `COPY` or one insert of many rows, one update or delete for a whole set. Read: all ids in one query, not one query each.
     Different statements that do not wait for each other's answer: sent together.
   - The same outside the database: jobs queued and taken several at a time, texts for a model that makes embeddings, objects deleted
     in a file store, documents for a search index, rights checked for a whole list, events and pieces of text sent to a screen.
   - A batch has a largest size, in number and in bytes. More than that is several batches, each with its own commit, so that no lock
     is held for long and a stop loses one batch at most.
   - Nobody waits for a batch to fill. The first goes at once, and what arrives meanwhile goes together as the next one.
   - One bad item does not take the others with it: it is named, the rest go through, and a repeated batch does nothing twice. What
     has to happen all or nothing stays one commit.
9. **Nothing waits while it holds something that others need.** That is a thread, a process, a connection to the database, a
   transaction, a lock, a worker's place, the screen. The goal is no blocked thread at all:
   - Calls over the network and to the database are asynchronous: the task waits, its thread does other work. Where the language does this
     by itself, as Go does, plain code one line after the other is right. In async code never a blocking library or a blocking call.
   - No call to another system, such as a model, a file store or mail, while a connection, a transaction or a lock is held. Read, let
     go, call, then write.
   - Nobody queues for a lock: take it late, hold it for one statement if possible, always in the same order, with a limit to the
     wait. Of rows that are waiting for work, take one that is free.
   - What does not need each other's result runs at the same time. What a person need not wait for happens after their answer.
   - Every wait has a limit and can be cancelled. Waiting for something to change is done by its event, never by asking again.
   - Files on a disk and heavy computing hold a thread by nature: streamed in pieces, on a small fixed number of threads of their own.
   This asks for no queue, callback or layer that the language or the driver already is.

Point 5 is for what is small and has a limit, point 7 for everything else. Large data that is written flows in batches: 7 and 8 together.

Simpler never means less good or less complete. This never cuts what was asked for, a case that really happens, the check of who may do
something, data that must not be lost, or an error a person has to see. Nor is code simpler when it is shorter and harder to read.

# Sound and fast

What experienced developers do without being told. The same three people hold the work to it.

1. **An error is never hidden.** It is handled where something can be done about it, or handed on with what was being tried; never both,
   never neither. "Done" is said only when it is done and stored. What could not be read is not empty, zero or a default. Catch only the
   error you can deal with. Writing a warning away without solving its cause is a fault of its own.
2. **Whatever starts has an end.** Every call to another system has a time limit. Every task, stream, file and lock says who ends it, also
   after a crash or when the person has left. Work that nobody waits for any more is cancelled. Of two answers the newer request counts,
   whichever comes last.
3. **A second try is safe or does not happen.** Only for what can succeed the second time, at one layer only, a few times, with a growing
   and random wait. What changes something carries a key, so that twice is once.
4. **Whatever can grow has a limit:** lists, queues, caches, uploads, tries, tasks at the same time. What happens at the limit is decided,
   and the person or the log learns of it.
5. **What comes in is checked once, at the edge,** and is a type of its own from there on, so that a wrong state cannot be written
   down further in. The server checks also what the screen has checked.
6. **Code reads at first sight.** A name says what a thing is or does. A function does one thing. It looks like the code beside it. A
   comment says why, never what, and one that is no longer true is a fault. No number or text without a name when its meaning is not plain.
7. **Rules apart from input and output.** What decides or calculates takes values and returns values; the clock and chance are handed in.
   That is what makes it testable without a database.
8. **The cause is mended, not the symptom,** in every place that has it. A check, a test or a limit is never loosened to get past it.
   Then the same mistake is made impossible, before the commit and not by a test afterwards. Ask what in the code would have shown it, and
   take the first that works: a type or an interface with which it cannot be written, a rule of the database, a check that runs
   already (lint, a check of the code's structure). Try the check on the whole code: it refuses the fault as it stood, gives few false
   alarms, and what else it finds is mended too. A test is for what no reading of the code can show, such as whether the behaviour is
   right. "This can't be seen in the code" is said only after it was tried.
9. **Times are kept in UTC with their zone where it matters, money in whole smallest units with its currency.** Only the screen turns them
   into the person's form.
10. **Fast is measured where the person sits,** from the press to the result, with the amounts of years of use, and once on a slow line.
    A number before and a number after; without one nothing is made faster. For each query that a growing table serves, its plan is
    looked at: an index that fits, only the columns needed. A reference to a row that can be deleted or searched for has an index too.
11. **What goes to a browser is small and few:** only the code this page needs, in a few files that load together and not one after the other,
    compressed, kept for good when the name holds the content, pictures in the size they are shown.
