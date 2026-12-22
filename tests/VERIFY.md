# Verifying Lash

Run from the workspace root with the [pinned compiler and frozen packages](../README.md#the-hirsel-toolchain).
The ordinary CI suite compares the list of tests with fresh results on both
Cranelift and LLVM. The following focused checks also examine what
each law established.

```sh
out=$(mktemp -d)
for check in protocol plan-protocol budget eval-protocol eval-plan-protocol eval-budget transport replay plan-transport plan-replay plan-reopen plan-failed plan-tools plan-interrupt reopen deadline capacity; do
  python3 -B tests/evidence.py "$check" "$out" || exit 1
done
```

- **protocol** explores the [background job model](../harness/job_model.hirsel)
  to closure. It requires a witness for losing the create reply, publishing
  after another poll, reconciling cancellation, and charging a late answer
  without publishing it. The liveness check requires every accepted job
  in this model to reach a terminal state. The model covers one create,
  at most three polls, and a single cleanup call with a terminal reply.
- **plan-protocol** explores the [ChatGPT plan effect model](../harness/plan_model.hirsel)
  to closure under finite bounds (depth 16, 512 states; closes at 128 states,
  174 edges, depth 7 across both non-zero and zero configured reservations).
  It tracks attempt starts, wire POSTs, and accounting postings independently,
  and checks invariants of at most one attempt and one POST, pre-send fence
  recheck before dispatch, at most one charge posting with exact reservation
  conservation (including an explicit unknown-spend flag when reserve is zero
  and non-double-counted cached/reasoning subtotals), no executable call
  derivation without a committed answer, and no retraction or second charge
  on post-commit cancellation or stale settlement. It requires discriminating
  witnesses for cancel before start, local access refusal, crash before access
  reply, cancel before POST, free admission rejection, crash after receiving a
  complete call item, failure after output with measured usage and account
  pause, completed measured derivation, completion without usage, zero-reserve
  unknown spend, post-commit cancellation, reopen derivation after lost
  acknowledgement, and stale completion rejected after cancellation or fence
  expiry. Three liveness checks verify that every sealed effect settles, every
  started attempt releases its reservation and retires its worker, and every
  committed answer derives or closes without retraction. The companion test
  `hirsel.ai/lash@2/laws/test_plan_protocol_conformance_and_boundaries` checks
  boundary conformance and divergence against the same model.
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
- **eval-budget**, **eval-protocol**, and **eval-plan-protocol** rerun the
  pure checks in the CoreIR evaluator. The other checks use Cranelift.
- **plan-transport** runs seeds 0–15 against the fixed ChatGPT origin on
  simulated TLS. It checks request bytes, one POST, protected headers,
  admission refusals and interrupted sends.
- **replay** and **plan-replay** require sealed replay of the corresponding
  unseeded simulated transport test. Use a kit with the matching recording
  runtime for replay, coverage and law witnesses.
- **plan-reopen** and **plan-failed** compare the POST count observed at
  the simulated origin and the first model effect read from the reopened
  Store with the plan model. They also check a mismatched account grant,
  a streamed usage limit after finalized calls, the queue, pause and token totals.
  The peer must observe zero tool executions on stream failure.
- **plan-tools** and **plan-interrupt** run a real disk-backed Runner against
  a simulated TLS origin. The model asks for two calls. The second runs
  while the first waits for approval. The interrupted case stops the Runner
  after the peer records the second tool's effect but before it replies.
  On reopen the owner repeats an approval and a different issuer is refused.
  Each case requires three observations in the protocol model (POST,
  settlement, tool derivation), one execution per tool, exact replay bytes
  in model order and correct usage after a final reopen. The interrupted
  tool must be reported as uncertain. Its effect must never run twice.

The recovery checks draw on [Pi Durable's interrupted tool cases](https://github.com/earendil-works/pi/blob/4f0708b71853160954a644d633ccb233a7b350e4/packages/durable/test/harness-tools-recovery.test.ts)
and [Nanocode's cold-resume wire comparison](https://github.com/nanocodexyz/nanocode/blob/217e037f7f57de4a8bcc052fb97a5f1bec06b101/bin/nanocode-sim/src/cold_resume_wire.rs). Lash checks the full request
after restart, including message phase, encrypted replay and tool outputs.
The synthetic peer exercises the plan contract without a paid request.
It cannot establish eligibility or tool support on a particular live model.

## TLA+ crash and approval checks

Run with Java 17 or newer and Python 3. CI uses the same TLC release and checksum.

```sh
jar=$(mktemp)
curl -fsSL -o "$jar" https://github.com/tlaplus/tlaplus/releases/download/v1.8.0/tla2tools.jar
echo "b6cd3c359d6b9f5ee8af6699fb8e0e87606cbbff644954fbe79fd8f4b68da6f7  $jar" | sha256sum --check && python3 -B proofs/check_tla.py "$jar"
```

[Plan.tla](../proofs/Plan.tla) models one request, two tool calls, one approval
and up to two process crashes. Settlement and its charge commit atomically.
TLC checks deadlocks, eventual settlement, late replies, cancellation and
at-most-once dispatch. The [checker](../proofs/check_tla.py) requires all 21
witness states and five specific transitions to be reachable. It then injects
12 faults into temporary copies and checks which property catches each one.
This checks the bounded protocol. The disk-backed tests above separately
exercise the implementation at selected failure points.

## Guarded session forks

Run `python3 -B tests/fork_wire.py` from the workspace. It compiles a test
entry in a temporary copy of the Hub and attaches a scripted Places peer over
a socket pair. The peer checks the tenant prefix, both keys, source birth,
version, 16-byte request ID and physical cut on the actual native calls.
It returns `InDoubt` during both resolution and creation, then `Busy` during
creation. Every retry must send the original bytes. After the Hub decodes
the checkpoint, it must accept the same child and reject a different cut.

The harness law `hirsel.ai/lash@2/lash/test_class_fork_initialization`
runs child initialization on a real Store branch. It checks reader access,
inherited tools, the history boundary, separate meters and initialization
replay. Fleet placement and Catalog handoff require the Fleet suite. The
standard Places test helper denies fork creation.

## Background job crash matrix

Prepare the executable separately on hosts with a short command deadline.
Only the second command runs the sweep.

```sh
law=hirsel.ai/lash@2/laws/test_background_job_crash_matrix
hirsel test harness --frozen --all --backend direct -j 2 --link-only --exact "$law"
hirsel test harness --frozen --all --backend direct -j 1 --rerun \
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
law=hirsel.ai/lash@2/laws/test_job_protocol_closes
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
