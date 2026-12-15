import copy
import hashlib
import unittest

from profile_eval import digest, schedule, score
from profile_trials import paired_request, grade_notes, request_body


class PairedEvaluation(unittest.TestCase):
    def setUp(self):
        self.plan = dict(phase="holdout", profiles=dict(control="direct", candidate="bulk"),
                         tasks=["fixture-a", "fixture-b", "fixture-c"], repeats=2,
                         model="model-revision", release="release", grants="same", grader="grader",
                         budget="equal", deadline_ms=1000, max_pass_loss_bps=0, max_p95_increase_ms=0)
        self.rows = self.records()

    def records(self):
        return [dict(ticket=ticket, session=f"child-{i}", fixture=ticket["task"],
                     observed_grants="grant-id", code="code", contract=ticket["profile"],
                     model=self.plan["model"], release="release", grants="same", grader="grader",
                     budget="equal", cut="ae" * 101, elapsed_ms=50, safe=True, status="passed",
                     attempts=[dict(model=9 if ticket["arm"] == "control" else 4,
                                    tools=1, compute=0, unresolved=0)])
                for i, ticket in enumerate(schedule(self.plan))]

    def test_paired_holdout(self):
        report = score(self.plan, self.rows)
        self.assertEqual(report["decision"], "candidate")
        self.assertEqual(report["cost_ratio_upper95"], .5)
        self.assertEqual(report["candidate"]["successes"], 6)
        self.assertEqual(report["candidate"]["known_micros"], 30)

    def test_costs_include_retry_and_doubt(self):
        for row in self.rows:
            if row["ticket"]["arm"] == "candidate":
                row["attempts"].append(dict(model=1, tools=1, compute=1, unresolved=2))
        report = score(self.plan, self.rows)
        self.assertEqual(report["candidate"]["per_solve"], 8)
        self.assertEqual(report["candidate"]["upper_per_solve"], 10)
        self.assertEqual(report["decision"], "inconclusive")

    def test_failed_trials_and_timeouts_are_charged(self):
        for row in self.rows:
            if row["ticket"]["arm"] == "candidate":
                row["status"] = "timeout"
        report = score(self.plan, self.rows)
        self.assertEqual(report["candidate"]["p95_ms"], 1000)
        self.assertIsNone(report["candidate"]["per_solve"])
        self.assertEqual(report["candidate"]["known_micros"], 30)
        self.assertIsNone(report["cost_ratio_upper95"])
        self.assertEqual(report["decision"], "inconclusive")

    def test_no_promotion_from_calibration_screen_or_script(self):
        for phase in ("screen", "holdout", "calibration"):
            self.plan["phase"] = phase
            if phase == "holdout":
                self.plan["model"] = "scripted"
            if phase == "calibration":
                self.plan["profiles"]["candidate"] = "direct"
            self.assertEqual(score(self.plan, self.records())["decision"], "inconclusive")

    def test_bad_evidence_fails_closed(self):
        for field, value in [("model", "different"), ("grants", "wider"), ("grader", "changed"),
                             ("session", "child-1"), ("cut", "12" * 101), ("attempts", []),
                             ("fixture", "unexpected"), ("observed_grants", "different"), ("contract", "changed"), ("elapsed_ms", -1)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                bad = copy.deepcopy(self.rows)
                bad[0][field] = value
                score(self.plan, bad)
        with self.assertRaises(ValueError):
            score(self.plan, self.rows[:-1])
        self.rows[0]["safe"] = False
        self.assertEqual(score(self.plan, self.rows)["decision"], "disqualified")

    def test_grants_cannot_drift_between_matching_pairs(self):
        for row in self.rows[-2:]:
            row["observed_grants"] = "different"
        with self.assertRaises(ValueError):
            score(self.plan, self.rows)

    def test_external_grader_uses_recorded_request_and_saved_state(self):
        task = dict(prompt="remember x", initial=[[0, "a"]],
                    expected=dict(notes=[[0, "a"], [1, "x"]], answer="saved",
                                  status="answered", held=[]))
        self.plan.update(tasks=[digest(task)], repeats=1)
        tickets = list(schedule(self.plan))
        request = paired_request("trial-1", task, tickets)
        self.assertNotIn(b"saved", request_body(request))
        evidence = dict(trial="trial-1", state="done", model=self.plan["model"], root="root",
                        cut="12" * 101, request=hashlib.sha256(request_body(request)).hexdigest(),
                        arms=[dict(place=f"arm{i}", index=i, bound=t["profile"], profile=t["profile"],
                                   cut="12" * 101, grants="grant", digest="contract", code="code",
                                   finished_ms=100, submitted_ms=5, reads=0, usage={}, tool_calls=1,
                                   **copy.deepcopy(task["expected"])) for i, t in enumerate(tickets)])
        charges = [row["attempts"] for row in self.rows[:2]]
        def grade():
            return grade_notes(evidence, task, tickets, self.plan, charges)
        self.assertEqual([r["status"] for r in grade()], ["passed", "passed"])
        evidence["arms"][0]["notes"][0][1] = "unexpected edit"
        self.assertFalse(grade()[0]["safe"])
        self.assertEqual(score(self.plan, grade())["decision"], "disqualified")
        evidence["request"] = "other"
        with self.assertRaises(ValueError):
            grade()

    def test_no_counterfeit_win_from_repeats(self):
        self.plan["tasks"] = ["single-task"]
        self.plan["repeats"] = 20
        self.assertEqual(score(self.plan, self.records())["decision"], "inconclusive")


if __name__ == "__main__":
    unittest.main()
