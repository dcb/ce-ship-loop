"""Mutation leg results: one mutant is counted once, a result is read only for the lines its call measured,
and a function's cached result is not reused once a test file the leg runs for the file has changed.

Step 2's U2 (2026-12-17) could not be cleared: `mutator` prints, at the end of every call, the status of EVERY site of
the file that has one: each uncovered site whatever --lines says, and each outcome it carries from its history in
.metrics/mutate (an earlier call of the same box, or an earlier run). With a per-test map a file is measured in two
calls (one per tier), so the second call printed the first one's sites again (survivors and uncovered sites doubled,
kills counted twice), and the first call printed a survivor remembered from a run before its killing test existed.
"""
import json, os, unittest
from unittest import mock

from test_mutation_speed import Repo, pertest_map

# What the real tool does on top of the stub's own lines: `history` holds line 8's outcome in an earlier run, which a call
# prints unless it measures line 8 itself (then it prints the new outcome).
CARRY = 'case "$*" in *"--lines 8 "*) ;; *) cat "$STUB_HISTORY" 2>/dev/null ;; esac'


class TwoTiers(Repo):
    """Add (line 8) is reached by 3 tests, Sub (12, 13, 15) by 1: two tiers, so two mutator calls for the one file."""

    def setUp(self):
        super().setUp()
        self.conf(MUTATION_PERTEST_MAP=".pertest/{file}.json")
        self.map(add_tests=3)
        self.history = self.repo.parent / "history"
        patcher = mock.patch.dict(os.environ, {"STUB_HISTORY": str(self.history), "STUB_HOOK": CARRY})
        patcher.start(); self.addCleanup(patcher.stop)

    def sites(self, leg, name):
        return ["%s:%d" % (s["file"], s["line"]) for s in leg["data"][name]]

    def test_a_site_the_second_call_prints_again_is_counted_once(self):
        # the second call (line 8) prints the first call's results again, as the tool does from its history
        self.history.write_text("")
        hook = 'case "$*" in *"--lines 8 "*) echo "KILLED pkg/f.go:12 x -> y"; echo "SURVIVED pkg/f.go:13 x -> y"; echo "KILLED pkg/f.go:15 x -> y" ;; esac'
        with mock.patch.dict(os.environ, {"STUB_SURVIVE": "13", "STUB_HOOK": hook}):
            word, leg = self.run_leg(run_id=False)
        self.assertEqual([self.lines_of(c) for c in self.calls()], ["12,13,15", "8"])
        self.assertEqual(self.sites(leg, "survived"), ["pkg/f.go:13"])
        self.assertEqual(leg["data"]["killed"], 3)  # 12, 15 and 8: none twice
        self.assertEqual(leg["data"]["timing"]["mutants_measured"], 4)

    def test_an_uncovered_site_is_listed_once_though_every_call_prints_it(self):
        self.history.write_text("")
        # the stub reports 15 as killed in its own call; make it the uncovered site the tool prints in every call
        hook = 'echo "UNCOVERED pkg/f.go:15 x -> y"'
        stub = self.tools / "venv" / "bin" / "mutator"
        stub.write_text(stub.read_text().replace('*) echo "KILLED    pkg/f.go:$n x -> y" ;;',
                                                 '*) [ "$n" = 15 ] || echo "KILLED    pkg/f.go:$n x -> y" ;;'))
        with mock.patch.dict(os.environ, {"STUB_HOOK": hook}):
            _w, leg = self.run_leg(run_id=False)
        self.assertEqual(len(self.calls()), 2)
        self.assertEqual(self.sites(leg, "uncovered"), ["pkg/f.go:15"])
        self.assertEqual(leg["data"]["killed"], 3)

    def test_a_survivor_remembered_from_an_earlier_run_is_not_reported_by_a_call_that_did_not_measure_it(self):
        # line 8 survived in a run before its killing test existed; the first call (12, 13, 15) prints it from the history,
        # the second measures line 8 and kills it
        self.history.write_text("SURVIVED pkg/f.go:8 x -> y\n")
        word, leg = self.run_leg(run_id=False)
        self.assertEqual([self.lines_of(c) for c in self.calls()], ["12,13,15", "8"])
        self.assertEqual(leg["data"]["survived"], [])
        self.assertEqual(leg["data"]["killed"], 4)
        self.assertEqual(word, "RAN")

    def test_a_function_is_stored_with_its_own_results_only(self):
        self.history.write_text("SURVIVED pkg/f.go:8 x -> y\n")
        with mock.patch.dict(os.environ, {"STUB_SURVIVE": "13"}):
            _w, first = self.run_leg()
            _w, second = self.run_leg()  # every function reused
        self.assertEqual(self.calls(), [])
        for leg in (first, second):
            self.assertEqual(self.sites(leg, "survived"), ["pkg/f.go:13"])
            self.assertEqual(leg["data"]["killed"], 3)


class FunctionCacheKey(Repo):
    def setUp(self):
        super().setUp()
        self.conf(MUTATION_PERTEST_MAP=".pertest/{file}.json")
        self.map()

    def test_a_changed_test_file_measures_the_functions_again_though_the_map_is_as_it_was(self):
        # U2: the follow-up commit added the killing test; the map on disk was still the one built before it (the prepare
        # command rebuilds it later, before the mutator call), so every function's key was unchanged and the survivor reused
        with mock.patch.dict(os.environ, {"STUB_SURVIVE": "13"}):
            _w, first = self.run_leg()
        self.assertEqual(len(first["data"]["survived"]), 1)
        (self.repo / "pkg" / "f_test.go").write_text("package pkg\n\nfunc TestSubKillsIt(t *testing.T) {}\n")
        _w, leg = self.run_leg()
        self.assertEqual([self.lines_of(c) for c in self.calls()], ["8,12,13,15"])
        self.assertEqual(leg["data"]["survived"], [])
        self.assertEqual(leg["cache"]["files"]["pkg/f.go"]["functions"]["reused"], [])

    def test_a_changed_test_command_measures_the_functions_again(self):
        self.run_leg()
        self.log.write_text("")
        argv_extra = ("--test-command", "true # another command")
        _w, leg = self.run_leg(*argv_extra)
        self.assertEqual([self.lines_of(c) for c in self.calls()], ["8,12,13,15"])

    def test_an_unchanged_tree_still_reuses_every_function(self):
        self.run_leg()
        _w, leg = self.run_leg()
        self.assertEqual(self.calls(), [])
        self.assertEqual(len(leg["cache"]["files"]["pkg/f.go"]["functions"]["reused"]), 2)


if __name__ == "__main__":
    unittest.main()
