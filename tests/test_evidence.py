import unittest

from evidence import CHECKS, SEEDS, WITNESSES, verify


def row(name, **fields):
    definition = CHECKS[name][1]
    return {"definition": definition, "engine": "cranelift", "passed": True,
            "source": "executed", **fields}


class EvidenceTest(unittest.TestCase):
    def test_incomplete_or_reused_simulation(self):
        rounds = [row("transport", seed=i) for i in range(SEEDS)]
        for bad in ([], rounds[1:], rounds + rounds[:1], rounds[:-1] + rounds[:1]):
            with self.assertRaises(ValueError):
                verify("transport", bad)
        for change in (dict(source="cached"), dict(passed=False), dict(incomplete=True),
                       dict(engine="eval"), dict(definition="other")):
            with self.assertRaises(ValueError):
                verify("transport", [{**rounds[0], **change}, *rounds[1:]])

    def test_weak_observations(self):
        for name, strength, counts, witnesses in (
            ("protocol", "to depth", [29, 31, 10], dict.fromkeys(WITNESSES, 1)),
            ("protocol", "closed", [29, 31, 10], {"lost reply": 1}),
            ("protocol", "closed", [0, 0, 0], dict.fromkeys(WITNESSES, 1)),
            ("budget", "held", [271, 1], {}),
            ("budget", "truncated", [272, 0], {}),
            ("reopen", "conforms", [1], {}),
            ("reopen", "incomplete", [2], {}),
        ):
            law = {"class": strength, "numbers": counts, "witnessed": witnesses}
            with self.subTest(law=law), self.assertRaises(ValueError):
                verify(name, [row(name, law_strength=strength, laws=[law])])


if __name__ == "__main__":
    unittest.main()
