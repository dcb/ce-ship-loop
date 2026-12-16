"""An earlier run's quality-run state never writes the tree: a file changed since its pre-run copy keeps its bytes (U11, 2026-12-16:
an earlier, interrupted run's copies overwrote a builder's live edits). The differing file is reported and its pre-run
copy kept aside."""
import importlib.util, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("quality_run", HERE.parent / "scripts" / "quality-run.py")
qr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qr)


class StaleState(unittest.TestCase):
    def test_a_later_edit_survives_and_the_old_copy_is_kept(self):
        with tempfile.TemporaryDirectory() as d:
            repo, state = Path(d, "repo"), Path(d, "state", "U1")
            (repo / "pkg").mkdir(parents=True)
            (repo / "pkg" / "a.go").write_text("old\n")
            (repo / "pkg" / "b.go").write_text("same\n")
            qr.save_copies(state, repo, ["pkg/a.go", "pkg/b.go"])
            (repo / "pkg" / "a.go").write_text("the builder's later edit\n")

            with self.assertRaises(qr.Stop) as stop:
                qr.stale_state(state, repo)

            self.assertEqual((repo / "pkg" / "a.go").read_text(), "the builder's later edit\n")
            self.assertIn("pkg/a.go", str(stop.exception.args))
            self.assertNotIn("pkg/b.go", str(stop.exception.args))
            kept = [p for p in state.parent.iterdir() if p.name.startswith("U1.kept-")]
            self.assertEqual(len(kept), 1)
            self.assertEqual((kept[0] / "copies" / "pkg" / "a.go").read_text(), "old\n")

    def test_nothing_changed_keeps_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            repo, state = Path(d, "repo"), Path(d, "state", "U1")
            repo.mkdir()
            (repo / "a.go").write_text("x\n")
            qr.save_copies(state, repo, ["a.go"])
            qr.stale_state(state, repo)
            self.assertEqual(list(state.parent.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
