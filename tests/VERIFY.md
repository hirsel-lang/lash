# Verifying Lash

Run from the workspace root with the [pinned compiler and frozen packages](../README.md#the-hirsel-toolchain).
The ordinary CI suite compares the list of tests with fresh results on both
Cranelift and LLVM. The following focused checks also examine what
each law established.

```sh
out=$(mktemp -d)
for check in protocol budget eval-protocol eval-budget transport replay reopen deadline capacity; do
  python3 -B tests/evidence.py "$check" "$out" || exit 1
done
```

- **protocol** explores the [background job model](../harness/job_model.hirsel)
  to closure. It requires a witness for losing the create reply, publishing
  after another poll, reconciling cancellation, and charging a late answer
  without publishing it. The liveness check requires every accepted job
  in this model to reach a terminal state. The model covers one create,
  at most three polls, and a single cleanup call with a terminal reply.
- **reopen**, **deadline**, and **capacity** compare the fake provider's call
  journal and the final Store balances and publication decision against
  that model. The reopen law interrupts a running Place before and after
  saving the response ID. The concrete assertions also check exact call
  counts, amounts, history, and remaining work. These are selected traces.
  The separate crash matrix exercises disk faults.
- **budget** exhausts all 272 pairs of prior counts 0–33 and batch sizes
  1–8. The Store test `local/notes@1/main/test_read_budget` exercises the
  actual charge and refusal paths in the ordinary suite.
- **transport** runs seeds 0–15 against a simulated TLS peer. It checks
  create attempts and post-send ambiguity without provider credentials.
  These seeds drive the network fixture. They do not enumerate schedules.
- **eval-budget** and **eval-protocol** rerun both pure checks in the
  CoreIR evaluator. The other checks use Cranelift.
- **replay** records the unseeded simulated transport test and requires
  a sealed replay, using Hirsel's temporary recording.

## Guarded session forks

Run `python3 -B tests/fork_wire.py` from the workspace. It compiles a test
entry in a temporary copy of the Hub and attaches a scripted Places peer over
a socket pair. The peer checks the tenant prefix, both keys, source birth,
version, 16-byte request ID and physical cut on the actual native calls.
It returns `InDoubt` during both resolution and creation, then `Busy` during
creation. Every retry must send the original bytes. After the Hub decodes
the checkpoint, it must accept the same child and reject a different cut.

The harness law `hirsel.ai/lash@1/lash/test_class_fork_initialization`
runs child initialization on a real Store branch. It checks reader access,
inherited tools, the history boundary, separate meters and initialization
replay. Fleet placement and Catalog handoff require the Fleet suite. The
standard Places test helper denies fork creation.

## Background job crash matrix

Prepare the executable separately on hosts with a short command deadline.
Only the second command runs the sweep.

```sh
law=hirsel.ai/lash@1/laws/test_background_job_crash_matrix
hirsel test harness --frozen --backend cranelift -j 2 --link-only --exact "$law"
hirsel test harness --frozen --backend cranelift -j 1 --rerun \
  --exact "$law"
```

The [matrix](../harness/job_laws.hirsel) injects one I/O error per run,
starting at filesystem operation zero. It cuts the simulated disk after
the first Place ends and reopens it with the same provider. The sweep
continues until the operation falls past the clean run. It requires both
a published answer and an unresolved charge across the cuts, a resumed
poll, and no duplicate creates.

The test drives wall time and monotonic time together when all tasks
are waiting. A one-millisecond wake keeps the next poll reachable even
when only wall alarms remain. Each Place has five virtual seconds to stop
on its own. A timeout reports the operation number and which Place stalled.
The separate **reopen** check uses the host clock and interrupts a live
Place on each side of the ticket commit.

## Lean

Use a clean checkout of Hirsel at the commit in [hirsel.rev](../hirsel.rev).
With Elan installed, set `source_dir` to that checkout and run

```sh
elan toolchain install "$(cat "$source_dir/tools/lean/lean-toolchain")"
python3 -B proofs/check.py "$source_dir"
```

The check extracts [the production function](../notes/read_budget.hirsel)
with `hirsel lean extract` and compiles [both theorems](../proofs/BudgetProofs.lean)
in a fresh directory. For every unsigned 64-bit count, batch size and limit,
success returns exactly the mathematical sum within the limit. Refusal
is equivalent to exceeding the limit, including machine overflow. The
check audits the theorems' axioms. The proof assumes Hirsel's extraction
and Lean prelude. Store transactions and provider behavior are outside it.

## Diagnosing a failure

Keep the output directory private. Each check saves a JSON report. Use
`--explain` with the exact selection to inspect grants and recording eligibility.

```sh
law=hirsel.ai/lash@1/laws/test_job_protocol_closes
hirsel test harness --frozen --exact "$law" --explain
hirsel coverage diff "$out/protocol.coverage" --test "$law"
hirsel debug bundle harness/serve --entry local/lash_dev_serve@1/main/scripted --out "$out/scripted.hirsel-debug"
```

The last command writes the scripted gateway's source and debug map and
prints its code revision. Keep a bundle with its matching build. Use
`hirsel coverage diff BASE NEW` to compare compatible profiles. CI retains
the coverage profiles for seven days.

The pure and simulated checks request `--debug`. A determined failure
with a complete recording supplies `tape`, `replay` and `tape_release` in
its JSON row. Check `hirsel tape verify "$tape" --json` offline, then use
the row's replay command with the original build inputs. A sealed replay
reproduces the recorded outcome, including a failure. Verify a fix with
a fresh `--rerun`. Check `tape_unrecorded` if no recording was retained.
The Place tests use host grants. They rely on the journal and reopened
Store for diagnosis. Keep recording off for live provider sessions.

Recordings may contain inputs and outputs. CI uploads only coverage.
After diagnosis, the release command collects test reports in that cache,
so check for other reports you still need first.
