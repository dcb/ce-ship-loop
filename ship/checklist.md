# Checklist for one unit

The lead reviewer answers each question with the place in the code or test that settles it. Builders read them before they start.

1. **Complete.** Does every test scenario, and the unit's part of every requirement, work from the real entry point to the result,
   with nothing stubbed? What in it could go without a person missing it?
2. **Few tests that can fail.** Does each promise have one test and not two, and would it fail if the behaviour broke? Look for a missing assertion, a replaced part that is
   the thing under test, data too small to show the fault, a selection that runs no test, and a race that is never forced.
3. **Interrupted or repeated.** If the process stops after any step, or the same request comes twice, is something lost, done
   twice, or left for nobody to finish?
4. **Two at once.** When two actors change the same thing, what keeps the decision true until it is stored? Are locks always taken
   in the same order, and never held while waiting for something outside?
5. **Data read.** For every query: how many rows does it read for the rows it returns, with realistic amounts and years of
   history? Which index serves it, how often does one request run it, and is every column used?
6. **Permission.** Whose right is checked, and is it checked on every way in: lists, previews, exports, background work, and
   access that has just been taken away? Can one customer ever reach another's data?
7. **Disclosure.** Can a secret, personal data or the existence of something private reach a log, an error, a link, a response or
   another user?
8. **Odd input.** What happens with missing, malformed, duplicate, too large and boundary values, with rounding and time zones? Is
   something that could not be read ever treated as empty?
9. **Refusals.** Does each failure have the right error code, and can the person see what was wrong, correct it and go on without
   losing what they entered, also with a keyboard and on a small screen?
10. **Before and after.** What happens to records made before this change, to the old version while both run, and when the change
    is taken back?
11. **Delivery.** Does it work in a fresh environment, with its migration, settings, routes, registration, generated files and
    documentation in the change, and not only in this checkout?
12. **Elsewhere.** For each new function, component, query and rule: does something do this already, or nearly? Search. Is the
    same mistake in other places, and did a fix break something next to it?
