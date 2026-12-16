from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from evidence import CHECKS, PLAN_WITNESSES, SEEDS, WITNESSES, run, verify


def row(name, **fields):
    definition = CHECKS[name][1]
    return {"definition": definition, "engine": "cranelift", "passed": True,
            "source": "executed", **fields}


class EvidenceTest(unittest.TestCase):
    @patch("evidence.subprocess.run")
    def test_missing_report_preserves_exit_and_never_passes(self, invoke):
        for status in (0, 2):
            invoke.return_value.returncode = status
            err = io.StringIO()
            with tempfile.TemporaryDirectory() as work, redirect_stderr(err), redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit) as failure:
                    run("eval-budget", Path(work))
                self.assertEqual(failure.exception.code, status or 1)
                self.assertIn("without a complete JSON report", err.getvalue())
                self.assertIn(str(Path(work) / "eval-budget.json"), err.getvalue())

    def test_incomplete_or_reused_simulation(self):
        rounds = [row("transport", seed=i) for i in range(SEEDS)]
        for bad in ([], rounds[1:], rounds + rounds[:1], rounds[:-1] + rounds[:1]):
            with self.assertRaises(ValueError):
                verify("transport", bad)
        for change in (dict(source="cached"), dict(passed=False), dict(incomplete=True),
                       dict(engine="eval"), dict(definition="other")):
            with self.assertRaises(ValueError):
                verify("transport", [{**rounds[0], **change}, *rounds[1:]])

    def test_plan_requires_every_witness(self):
        for missing in PLAN_WITNESSES:
            law = {"class": "closed", "numbers": [128, 174, 7],
                   "witnessed": dict.fromkeys(PLAN_WITNESSES - {missing}, 1)}
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, "missing witness"):
                verify("plan-protocol", [row("plan-protocol", law_strength="closed", laws=[law])])

    def test_weak_observations(self):
        for name, strength, counts, witnesses in (
            ("protocol", "to depth", [29, 31, 10], dict.fromkeys(WITNESSES, 1)),
            ("protocol", "closed", [29, 31, 10], {"lost reply": 1}),
            ("protocol", "closed", [0, 0, 0], dict.fromkeys(WITNESSES, 1)),
            ("budget", "held", [271, 1], {}),
            ("budget", "truncated", [272, 0], {}),
            ("reopen", "conforms", [1], {}),
            ("plan-tools", "conforms", [2], {}),
            ("plan-interrupt", "conforms", [2], {}),
            ("reopen", "incomplete", [2], {}),
        ):
            law = {"class": strength, "numbers": counts, "witnessed": witnesses}
            with self.subTest(law=law), self.assertRaises(ValueError):
                verify(name, [row(name, law_strength=strength, laws=[law])])


if __name__ == "__main__":
    unittest.main()
