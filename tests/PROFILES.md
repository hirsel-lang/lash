# Comparing notes profiles

Start with `python3 -B tests/test_profile_eval.py`. The tests use synthetic
charges and never call a model. The Fleet test
`law_matched_profile_trials` exercises real Places with the scripted model.

Use `notes.direct@1` for separate read operations and `notes.batch@1` for
a bounded list of queries. Both arms share the same write policy and budget.
The Hub records the measured result. The grader runs outside both Places.
A model saying it saved a note is insufficient. The saved rows must agree
with the expected final rows, including the ones it was supposed to leave alone.
Returning the expected save confirmation without the corresponding write
disqualifies the experiment. Reporting that the write failed counts as a miss.

The [screening fixture](paired_notes.json) includes 120 synthetic notes and
12 tasks. Use `profile_trials.screening_tasks()` to load them. Each expected
answer is exact, including punctuation. The delete task requires a held call
with the correct parsed arguments and no change to the notes. Reserve a
different, private set of tasks for confirmation.

## Submit a pair

Authenticate like the chat endpoint. Send the JSON from `paired_request` to
`POST /v1/trials`, then read `GET /v1/trials/{trial}` as the same tenant.
The Hub loads the fixture in a new root, forks two sessions at its recorded
version and verifies both cut IDs, profiles and session scopes before submitting.
A fork refuses submissions until its own Store has committed the binding,
even if its source uses the same profile. An empty fixture also fixes the
source version and cannot be replaced. The Hub records the original body hash in `input_sha256` for the external grader.
The separate `request` digest covers the parsed request and identifies
idempotent retries. A conflicting request with the same trial ID returns 409.
After interruption submit the same body again to resume. If a fork confirmation
is lost, the Hub preserves the root birth and exact cut and leaves the trial
`in_doubt` until reconciliation. The local client resubmits the same bytes
once within its original deadline. Keep the original body bytes for grading. A failed trial disqualifies the experiment.

The observed scope fingerprint covers the caller, model and session tool
narrowing. Independently record the actual deployment grants in the plan.
Forks share external services and provider caches. Run trials on a dedicated
deployment with scripted or isolated tools. The default `keep: false`
removes the trial's sessions after recording the results. Host retention
still applies to disk and the Hub retains trial records including prompts and notes.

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
