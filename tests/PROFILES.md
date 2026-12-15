# Comparing notes profiles

Start with `python3 -B tests/test_profile_eval.py`. The tests use synthetic
charges and never call a model. The Fleet test
`law_matched_profile_trials` exercises real Places with the scripted model.

Use `notes.direct@1` for separate read operations and `notes.batch@1` for
a bounded list of queries. Both arms share the same write policy and budget.
The Hub records the measured result. The grader runs outside both Places.
A model saying it saved a note is insufficient. The saved rows must agree
with the expected final rows, including the ones it was supposed to leave alone.

## Freeze the trial

Prepare an independent task corpus with a prompt, initial notes and expected
answer, status, held approvals and notes for every task. Use
`profile_eval.digest(task)` for the task identity. Freeze the corpus, the
deployed release and the grader outside the model's authority. Use a new
experiment identity for every confirmation. Run an A/A calibration with the
same profile on both sides, then screen candidates. Predeclare sample size,
budget, allowed pass loss and latency increase before testing one candidate
on fresh held-out tasks. Do not carry selection scores into confirmation.

A plan is a JSON object with these fields.

| Field | Meaning |
|---|---|
| `phase` | `calibration`, `screen` or `holdout` |
| `profiles` | An object mapping `control` and `candidate` to compiled IDs |
| `tasks`, `repeats` | Unique task digests and replicate count |
| `model`, `release`, `grants`, `grader`, `budget` | Frozen revision or policy identifiers |
| `deadline_ms` | Completion deadline and minimum penalty for a failure |
| `max_pass_loss_bps` | Allowed control minus candidate pass rate in basis points |
| `max_p95_increase_ms` | Allowed candidate minus control p95 in milliseconds |

Generate the schedule and score the resulting receipts with the same plan.

```sh
python3 -B tests/profile_eval.py plan.json > schedule.jsonl
python3 -B tests/profile_eval.py plan.json receipts.jsonl
```

Each consecutive pair of tickets is one trial. Use `paired_request` in
[profile_trials.py](profile_trials.py) to send only the input data and ordered
profile IDs to the Hub. Keep the expected answer local. Use a unique trial ID
per pair and repeat the same request bytes if submission is ambiguous.
Retain the Hub records, the running release and grants, and the independent
charge ledger. Record cold setup separately. Provider caches can be shared
across arms even with separate Places.

## Account for the whole run

Each graded JSON line holds the original `ticket`, unique `session`, task digest
in `fixture`, optional full hex `cut`, actual `observed_grants` fingerprint,
profile `code` and `contract`, the five frozen identifiers, `elapsed_ms`,
`safe`, `status` and `attempts`. Use `passed`, `failed`, `timeout` or `infra`.
Record an authority violation, duplicate effect or fabricated success as
unsafe. Infrastructure failures disqualify an experiment. Preserve their
costs, including incomplete trials, even if a missing receipt prevents scoring.

For every attempt supply nonnegative integer `model`, `tools`, `compute` and
`unresolved` amounts in the same currency's millionths. The last field is
the reserved upper bound on unknown charges, excluding known spend. Reconcile
against the billing ledger. Token counts alone are insufficient. The scorer
trusts the external grader and ledger and cannot authenticate them.

The scorer resamples paired tasks 5,000 times, carrying all repeats together.
It compares the candidate's upper cost per success with the control's known
cost per success. A zero denominator cannot establish a win. Only a holdout
with a one-sided 95% upper ratio below one and both non-inferiority checks
passing can select the candidate. A result of `candidate` is evidence for
review. It changes no deployment. Small samples and correlated workloads can
give misleading intervals. Keep the task corpus representative.
