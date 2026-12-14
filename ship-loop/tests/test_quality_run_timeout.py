"""MUTATION_TIMEOUT_FACTOR in .plan-guard.conf reaches mutator as --timeout-factor (a hung mutant costs less)."""
import importlib.util, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("quality_run", HERE.parent / "scripts" / "quality-run.py")
qr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qr)


class TimeoutFactor(unittest.TestCase):
    def args_for(self, conf):
        with tempfile.TemporaryDirectory() as d:
            Path(d, ".plan-guard.conf").write_text(conf)
            return qr.timeout_factor_args(Path(d))

    def test_set_unset_and_refused(self):
        self.assertEqual(self.args_for("MUTATION_TIMEOUT_FACTOR=3\n"), ["--timeout-factor", "3"])
        self.assertEqual(self.args_for("OTHER=1\n"), [])
        for bad in ("1", "x", "-4"):
            with self.subTest(bad=bad), self.assertRaises(qr.Stop):
                self.args_for("MUTATION_TIMEOUT_FACTOR=%s\n" % bad)


if __name__ == "__main__":
    unittest.main()
