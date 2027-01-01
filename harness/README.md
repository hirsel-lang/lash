# Lash

A durable agent harness written in Hirsel. One Place holds one session: a model, a narrowed tool
set and an append-only list of entries. A turn is rows and short `store.Tx`
transitions, and no code runs between effects, so a place that stops or dies
at any point reopens and carries on from its rows.

The gateway can fork a session at a transcript cut. With
[agent tools](#agents-that-reach-each-other), an agent creates, messages and
reads other agents by name.

## Quickstart

Use Bash, Node.js 24 or later and the Hirsel launcher with the
[workspace toolchain and dependencies](../README.md#the-hirsel-toolchain).
Set `lash` to the absolute path of your checkout. The launcher uses `-C` for
the build so you can run these examples from any directory. With a compiler
binary that lacks `-C`, use `(cd "$lash" && hirsel build …)` for that step.
The [development gateway](serve/main.hirsel) runs locally. The repository's
[app.hirsel](../app.hirsel) describes the separate Fleet Hub and session Places.

```sh
lash=/absolute/path/to/lash
out=$(mktemp -d) && out=$(cd "$out" && pwd -P) && mkdir "$out/data"
grants=(--dir "$out/data" --grant Stdin --grant Stdout --grant Clock --grant Random
    --grant Tasks --grant Telemetry)
loopback='Listen 127.0.0.0/8 0-65535;Connect 127.0.0.0/8 0-65535'
```

Run the offline check first. It builds the scripted gateway with a 2 GiB build
root limit, and the TypeScript client starts it on loopback, sends a chat,
forks it, pins the fork before submit, projects a cache diff, and settles a
release proposal.

```sh
hirsel -C "$lash" build harness/serve --frozen --entry local/lash_dev_serve@1/main/scripted \
    "${grants[@]}" --grant "Net=$loopback" -o "$out/gateway"
node "$lash/harness/ts-client/demo.ts" "$out/gateway" --scripted
```

Expect a passing Store check for the saved note, `Chat SAVED`, `Fork 1 FORKED`,
a cache diff whose first changed section is `release-preview`, and
`Release approved, not deployed`. The diff compares
the current notes agent with the example candidate on the same pinned
pre-submit snapshot. The development gateway has no launcher. Selecting Publish
settles the proposal and returns `approved, not deployed` to the tool.

For the live chat and fork against OpenRouter, export `OPENROUTER_API_KEY`
(for example by sourcing `~/.config/hirsel/openrouter-dev.env`) and build the
live gateway. The key reaches only the gateway's Secret grant, scoped to
`openrouter.ai`.

```sh
openrouter="$loopback;Resolve openrouter.ai;Connect 0.0.0.0/0 443-443;Tls openrouter.ai 443-443 System"
env -u OPENROUTER_API_KEY hirsel -C "$lash" build harness/serve --frozen \
    --entry local/lash_dev_serve@1/main/main \
    "${grants[@]}" --grant "Net=$openrouter" --grant 'Env=OPENROUTER_MODEL' \
    --grant 'Secret:api_key=env:OPENROUTER_API_KEY to openrouter.ai' -o "$out/gateway"
node "$lash/harness/ts-client/demo.ts" "$out/gateway" --live
```

The chat asks the model to save one note and reply with `SAVED`. The demo reads
the session's notes before and after the chat to check that exactly one row
was added with the requested text and that prior notes were preserved. It
reports the reply check separately. The fork asks the model to reply with
`FORKED`. The client prints both answers, the same cache diff, and the
provider's request and prompt-token counts. Append a quoted prompt to
change the chat. Set `OPENROUTER_MODEL` before the command to
choose a model listed by OpenRouter.

If the model ID is refused, check it at `https://openrouter.ai/models`.
For provider HTTP errors, the client prints the status and the provider's
message when available.

For a gateway you can call from your own Node.js client, start the live
gateway with `hirsel launcher run "$out/gateway"` and use
`http://127.0.0.1:<port>` from its `port` line. Closing stdin stops it.
Create a session with a bearer credential and use the same credential to
send a message, fork or decide a release.

For manual debugging with `curl`, the bearer credential must be the standard
base64 encoding of exactly 16 random bytes, and each `POST` to `/messages`,
`/decisions`, or `/releases` must include `Idempotency-Key: "<32-hex>.<pos>"`
(16 hex of wall-clock ms + 16 random hex, followed by a sequential 0-based
position):

```sh
TOKEN=$(openssl rand -base64 16)
STREAM="$(printf '%016x' "$(date +%s%3N)")$(openssl rand -hex 8)"
SESSION=$(curl -fsS -X POST "http://127.0.0.1:$PORT/sessions" \
  -H "Authorization: Bearer $TOKEN" --data "manual")
curl -fsS -X POST "http://127.0.0.1:$PORT/sessions/$SESSION/messages" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: \"$STREAM.0\"" \
  --data '{"client_key":"m0","text":"Reply with READY and nothing else."}'
curl -fsSN "http://127.0.0.1:$PORT/sessions/$SESSION/events" \
  -H "Authorization: Bearer $TOKEN"
``` The agent can call
`write_source` to prepare a file and `propose_release` to file it. Read the
filed ID with `client.releases()`, then call `client.settle(id, "Publish")`
or `client.settle(id, { Reject: "your reason" })`. To compare the example
candidate, send the gateway's stdin a line beginning with `pin-submit `
followed by a JSON object with `session`, `bearer` and `text`. It pins the live Place through the platform writer hook and submits over the
credential-bound wire connection. The submit refuses if its actual base has
advanced. After the fork answers, `diff SESSION_ID` verifies
the accepted base, compares the two projections and releases the pin.

## What a harness author writes

An agent is a plain value built by `lash.agent(name, backend, app)`. Tools
are added with `lash.outside` or `lash.inside`, and limits are set on
`agent.limits`. The agent is never stored: each entry below builds it again,
so a new release changes the agent without a migration.

```
fn my_agent() -> lash.Agent[Grants, ()] {
    let mut a = lash.agent("notes", lash.custom("scripted", code.describe(model)), ())
    list.push(mut a.tools, lash.outside("bump", "adds one", "{}", Once, code.describe(bump)))
    a
}
fn wired() -> Result[lash.Wiring, lash.Refused] { lash.wiring(code.describe(advance), code.describe(effect)) }
```

`../notes` is a complete program built on the harness: every part an app
composes, wired into one agent, built with `hirsel build` and run. `laws.hirsel`
holds the places the laws run.

## The four forwarding entries

A place registers four entries. Each one forwards to the harness with the
agent and the wiring:

| entry | kind | forwards to |
| --- | --- | --- |
| `advance(tx, h, caller, wake)` | transact trigger target | `lash.advance` |
| `effect(grants, caller, key)` | granted trigger target | `lash.effect` |
| `begin` | fenced attempt entry | registered by `lash.register_standard` |
| `settle(tx, h, attempt, m)` | fenced attempt entry | `lash.settle` |

The place's `schema` calls `lash.declare_tables` and passes the returned
handles to its transactions and trigger workers. `lash.entries(wiring)`
is its `TriggerConfig.entries`.
`lash.open_session` and `lash.submit` run in any write transaction;
`lash.window` reads the transcript under the session ACL when registered with `query_as`.
Use `lash.read_entry` for a complete entry at a snapshot and `lash.entry_in`
within a transaction. These readers resolve transcript content and find entries
covered by earlier frames. `lash.read_effect` resolves settled receipts the same
way.

## How a turn runs

- `submit(when)` and `command` lodge one row in `harness.ingress`, keyed by
  a monotonic `enqueue_seq`, answer `Queued(seq)` and call `advance`. A
  repeated client key with the same bytes returns its current disposition.
  At a turn boundary (no active run, on `Kick`) every queued command applies
  first (`Applied`), then the earliest input starts the next run
  (`Placed(run)`). An `Early` input from the run's caller joins the active
  run at its next `prepare` (`Joined(run)`); `NextTurn` input waits for the
  boundary. `finish` arms a `Kick` when the ingress is non-empty.
- `advance` reads the session row and the active run. To prepare a model
  call it seals an effect row with only a cutoff, `(frame, tail_pos,
  route, policy, omit)`, and writes the effect trigger and a deadline trigger. No
  request body is stored or passed as a trigger argument.
- History is append-only. `prepare` asks `Agent.pressure` once (bounded,
  read-only). A valid `OpenFrame(base)` writes `harness.frames[base]` and
  moves `Session.frame`. The same transaction archives covered entries and
  settled effect receipts in the newly covered suffix. Earlier releases'
  compacted rows remain readable in their original tables. The next request
  renders the full instructions and context before the frame seed.
  A repeated open of the same base is a no-op.
  `Agent.prompt_view` seals up to 8 omit ranges into the cutoff for one
  request. Before each model round, Lash estimates the request's JSON size and
  reserves headroom against `Limits.context_window` (200,000 tokens by default).
  Under pressure it summarizes a prefix that ends before the new input or the
  latest completed tool round, then prepares the pending request again from the
  new frame. `Compact(Some(cut))` requests an explicit summary before the
  exclusive cut. `Compact(None)` uses the tail at the turn boundary. Both use
  the selected foreground backend without tools. Ticketed jobs cannot summarize. Only a complete text answer
  opens the frame.
- A tool result entry is `ToolResult(id, outcome, presented)`. `present`
  words each settled outcome once, with `Agent.presenter` (bounded like a
  gate) or the standard `lash.worded`, and records it in the same
  transaction. Providers send the recorded text or image, so resume, resend, forks and
  releases never change prompt bytes.
- `Limits.no_progress` (default `Bounded(3)`) stops a run after that many
  consecutive tool rounds with no `Returned` outcome. A direct backend
  defaults to `Once`. The project constructor `lash.repeatable` allows
  up to the requested number of duplicates. `lash.raced` and `lash.warmed`
  opt eligible project backends into hedging and idle calls respectively.
- `effect` is the granted worker. It calls `begin`, which records the
  dispatch durably. It then reads the frame seed and `entries[frame..=tail_pos]` through
  `runner.trigger_snapshot`, makes the one outside call, and calls `settle`.
- `settle` is first-writer-wins. The transaction records the `Assistant` entry
  and can finish the run or derive ungated outside tools in the same commit.
  Gated calls, Inside tools and Cells derive in `advance`. If inline derivation
  refuses, the committed answer and a `Kick` let the next `advance` continue.
  An outside call starts after its own durable `begin`.
- Each tool call becomes one member row. An advance runs at most one Inside
  tool, under `bound bytes`, and schedules itself again when more remain.
  Outside members are sealed like a model call. When every member is
  settled, the results are appended in model order and the next request is
  prepared.

## MCP tools

Use `lash.mcp_tools.discover` outside the transaction to list a configured
MCP server. Inspect `lash.mcp_tools.rejected` for malformed definitions and
their field paths. Publish the accepted definitions with
`lash.mcp_tools.replace` against `h.mcp_catalog` in a trusted write
transaction. Each refresh replaces only that server's rows. Use a new server
ID when changing the endpoint or account behind it.

Discovery and tool calls negotiate the protocol version with `mcp.client.connect`.
If a session expires, the harness reconnects once and retries within the same
deadline. Discovery restarts at the first page.

Set `agent.mcp_peer` to a static resolver that maps catalog server IDs to
the endpoints and grants available to the worker. Keep its server IDs scoped
to the agent. The next request offers catalog tools under their stable
`lash.mcp_tools.offered_name(server, name)` names, subject to the session's
tool narrowing. The `mcp__` prefix is reserved for those names.

A schema or description change produces a tools-only System patch when the
sections have stayed the same. Approvals cover the full catalog fingerprint
and the arguments. A stale approval conflicts. The worker checks the catalog
against the pinned request before using the one static MCP call body. Calls
use the Once policy and return text content.

## Large Outside results

Outside tool results up to 64 KiB go in the journal. Above that size the
worker calls the agent's `store_result` function before it settles. The
assembly gives that function access to its `std.object.Client` and uses
`lash.store_payload` to write the body with a conditional PUT at
`sha256/<hex digest>` under the client's bucket prefix. Only the reference
is settled and appended. A write failure is a tool failure.

`lash.read_blob` takes a caller-supplied byte budget and verifies the
length and SHA-256 before returning bytes. Use the same bucket and prefix for
as long as any journal entry can refer to them. If a Once worker dies after
the object write, the object can remain unreferenced and the effect becomes
InDoubt on recovery, just as it would after any interrupted dispatch.

An assembly can also stage the result of a parked Inside tool before calling
`lash.resume`. An Inside tool's direct `Now` result has a 64 KiB limit.

## Prompt sections and reactions

Set `agent.base_prompt` to the application's fixed instructions. Each keyed
`Section` has a `placement` and a bounded `render` callback. On first prepare
and after opening a frame, Lash records the complete prompt in this order.

1. Narrowed tool definitions, as a developer `additional_tools` item on ChatGPT.
2. The base prompt, then `HostInstructions` (permissions and application rules)
   in a second developer message.
3. `ProjectInstructions` and `Environment` in a user message.
4. The frame seed and conversation.

Sections retain declaration order within each group. Use an environment
section per independently changing value. Include its label in the text.
A render returning `None` removes the section. Failure or overrun retains the
last shown text. Later changes append a full host or project replacement,
a removal notice, or just changed environment entries. The next request uses
the original prefix. A resend reads only the sealed log. Tool, base prompt,
frame and prompt view changes invalidate earlier encrypted reasoning.
Chat Completions uses system messages for developer text. Anthropic uses
top-level system text initially and user messages for later notices.
Notes stay out of requests.

## Built-in tools

Call `lash.add_base_tools(mut agent, files, image, shell, stdin)` with optional
static host functions. `update_plan` records the steps and optional explanation
in the session. Read them with `lash.current_plan`. The model sees only the
ordinary call and its “Plan updated” reply. A shell enables `exec_command`.
Supply stdin only for a shell that retains sessions. The image callback loads
a base64 PNG, JPEG, GIF or WebP data URL at the requested detail. Keep the
encoded result within the 64 KiB inline limit. Responses and Anthropic
receive image blocks inside the tool result. Chat Completions receives a
high-detail user image after all tool results in that group.
Shell and stdin callbacks enforce the
host's execution policy and return captured output and session information.

A file host enables `apply_patch`. Responses uses a freeform grammar tool.
Other transports accept a JSON object with a single string field `patch`.
The same JSON reaches gates and approvals. Call `lash.apply_files` with a
reader pinned to one revision, then commit the returned edits together
against that revision. Adds and moves refuse existing targets. Every hunk
needs a unique exact match in order. A failure returns no edit set.
File and shell mutations use Once delivery. An uncertain result stays in doubt.

`agent.reactions` is a list of `After{name, run}`. Every reaction runs in the
transaction that appends an entry, with the entry and its position, under
`bound bytes limits.inside_bytes` and `limits.inside_steps`. It may write its own rows and triggers. It
cannot veto or edit the entry: a failing reaction has its writes rolled back,
and a `Note("reaction failed", name)` is appended. Reactions do not run for
that note. Appending entries from a reaction is not built yet.

## Repair, gates and approvals

Each derived call passes, in order:

1. The limits. A call past `limits.calls` fails, and a tool that is narrowed
   out or unknown is `Gone`.
2. The tool's `repair`, if it has one. It is a pure function from argument
   bytes to argument bytes, run isolated under `bound bytes limits.gate_bytes`
   (default 256 KiB) and `bound steps limits.gate_steps` (default 1,048,576).
   A fault or an overrun fails the call with a typed fault naming the
   exhausted limit. Everything after this step sees the repaired arguments,
   and the member row stores them. Argument schema validation runs under the
   same isolated gate bounds and fails the call naming `limits.gate_bytes` or
   `limits.gate_steps` if either is exhausted.
3. The agent's `gates`. A gate is `fn(store.Tx, Ask) -> Verdict`: it gets a
   read-only transaction and `Ask{caller, call}`, where `caller` is the
   submitter of the run, never the trigger's caller. Each returns `Pass`,
   `Hold(reason)` or `Deny(reason)` under the same isolated bounds. The verdict
   is the greatest one under `Pass < Hold < Deny`, so adding a gate can only
   make a call stricter, and gate order never matters. A gate that overruns
   denies and names the exhausted limit.

A held call waits under the approval key
`sha256(tool name, tool rev, repaired arguments)`. `lash.decide` approves
or refuses it. Only the run's caller may decide, and only with the key the
call is held under. A key for other arguments or another revision is refused
`Conflict` and changes nothing, so an approval can never carry over to a
call it was not shown. The first decision wins: repeating it returns its
`Ruling`, and the opposite decision conflicts. A hold expires
`limits.hold_ms` after it is written. A timer then denies the call with
"approval expired". A decision at or after expiry is `Lapsed` even if that
timer has not run.

An Inside tool is `fn(mut store.Tx, Invoke{key, args}) -> Result[Reply, Fault]`.
`Reply` is `Now(bytes)` or `Later`. With `Later` the tool has written
whatever row will wake it (a timer, a webhook row, another place's reply),
and its call stays `Parked`. The app's entry for that wake calls
`lash.resume(key, outcome)` after authorizing its caller. Only the first
resume of a parked call in the active run counts. The call expires
`limits.tool_ms` after it parks. A resume at or after that deadline yields
`Ignored` and the call settles as `Failed("tool deadline")`.

Harness wake entries take a `runner.park.ParkId`. The action behind that id
is stored in `harness.wakes` and claimed in the wake transaction.

`lash.cancel(caller, run)` revokes the caller's open approvals and parked
calls, cancels outstanding effect triggers and releases the session. A
dispatched effect without a receipt is in doubt. Cancelling a terminal run
returns its recorded outcome.

An Inside tool runs inside `advance`'s transaction under
`bound bytes limits.inside_bytes` and a step bound of `limits.inside_steps`
(`store.rollback_writes_on_overrun`). If it returns an error or overruns
either bound, its staged writes are rolled back and the failure is
committed. Its reads still count in the transaction's read set.

## Effects after a crash

- **Once.** If an attempt began and never settled, the next attempt is told
  `Doubt` by `begin` and records `InDoubt`. It never sends again, and it
  does not wait for the deadline.
- **Repeatable(n).** The effect resends with the same key, up to n
  dispatches, before its deadline. The earlier dispatch's reservation is
  counted as unresolved spend.
- **Deadline.** If an effect is not settled by its deadline, its trigger is
  cancelled. A dispatched effect is recorded as in doubt; an undispatched one
  is recorded as failed. Settlement disarms the effect deadline in the same
  transaction.
- **Spend.** Spend is kept as `known` (settled usage), `reserved` (calls in
  flight) and `unresolved` (calls that may have been charged).

## Live preview on the gateway

Start a `lash.preview` hub and pass its door to the HTTP front and the
worker grants. In the worker, pass `lash.effect` a target for the
session's place name. The model then gets a draft source, which a streaming
model can pass to `provider.ask_with_preview`. Outside tools publish
a running status keyed by their call ordinal. They never publish arguments
or results.

On a preview-enabled front, a browser connects to `/sessions/{id}/events`
with its bearer credential. The place binds it to a Caller. Only the run's
Caller receives its draft. When an application revokes read access, it can
call `lash.preview.revoke` to clear that Caller's existing watchers.

A named `preview` event replaces the draft with a bounded snapshot: its
`offset` is where `text` sits in the attempt's draft. The key contains the
store identity, run, transcript entry, dispatch and attempt. The front sends a
snapshot only when a stream joins, after a lost delta, when the hub dropped
text the browser had not received, or for a new key. Otherwise it sends
`preview-delta` events (`seq`, `at`, `text`) that append at the draft's end,
coalesced up to 2 KiB or 100 ms. A delta whose `at` is not the held end means
the reader lost its place: reconnect. A `preview-clear` event removes the draft. A committed row at
`key.entry + 1` supersedes the draft. Reconnecting starts from the current
snapshot, if any. Connect without a bearer credential for transcript rows
alone.

The hub retains at most the configured text bytes for each observed
dispatch, and each SSE connection pulls one snapshot at a time. Deltas can
be dropped under load. A gap starts a fresh draft; a full draft keeps its
newest bytes and moves its offset.
Dropping the last observer clears the draft. Preview adds no journal writes,
and the front and workers can be configured without it.

## Agents that reach each other

`lash.add_agent_tools(mut agent, call, deliver)` gives an agent seven tools:
`agent_create`, `agent_send`, `agent_ask`, `agent_read`, `agent_list`,
`agent_stop` and `agent_fork`. An agent is addressed by name. One that another
agent created is an ordinary agent: nothing links the two, and stopping or
deleting the creator leaves it running.

Lash owns the tools, their inputs and the reply. The app supplies the host:

- `call(g, key, request) -> Result[Bytes, Fault]` performs one `AgentCall` and
  returns the tool's result. The host decides which agents the session may
  reach, keeps names unique and sets any limit it wants. Every attempt of one
  tool call carries the same `key`, and no other call of that session does. Use
  it with the calling session's name to make a repeated create, send, ask or
  fork the same one.
- `deliver(g, reply) -> Result[(), Fault]` puts an `AgentReply` into the
  asker's session. Submit `reply_text(from, reply)` under `reply_key(reply.to)`,
  so a second delivery is the first. Return `Unavailable` to be asked again
  later, and any other fault when the asker is gone.

`agent_ask` returns at once. The host admits the question with `submit_ask`,
which records that the run answering it owes a reply. That run commits the
reply in the transaction that finishes it, whether it answered, stopped or was
cancelled. A worker then hands it over until the host takes it, waiting from one
second up to five minutes between attempts. The reply arrives as a message and
wakes the asker. `agent_create` with `reply: true` treats its first message the
same way. A fork of the asked session does not answer for it.

## Publishing releases to another Place

A Place that publishes to others keeps its agent, source rows and proposals in its own store. After
selecting a filed proposal, it calls `lash.release.publish_step` with its open
`Places` grant, the target's key, the birth and activation from `places.inspect`,
a saved `places.Intent`, the required Runner entries and the fates for
held runs. Persist these inputs before the move. Replay an outstanding
`Moving(InDoubt)` with the original inputs, even if the target has since moved. It must include the workspace lockfile in
the proposed source. The target's approved grants and package roots govern
admission.

The step checks the published template's entry kinds and keys, including both
codec fingerprints, before it moves the target. It records a completed move or
terminal refusal in the publisher's store and resumes the parked tool call. For an
outstanding move with `Unsettled`, the publisher can choose fates under a fresh
intent or settle the proposal as rejected. Serialize attempts for each target and keep
the proposed source available until the step settles.

## Provider wire formats

`provider.hirsel` turns a `lash.Request` into the request body of the
Anthropic Messages API or the OpenAI Chat Completions API, and reads the
streamed reply back into a `lash.Answer`. It is pure: the transport passes
each response chunk to `provider.feed` and asks `provider.answer` at the end.

- **An answer needs its terminator.** `answer` succeeds only after Anthropic's
  `message_stop` event or OpenAI's `data: [DONE]`, and only with a stop
  reason. A stream that ends sooner, or carries an error event, has no answer.
  The worker never seals a partial reply.
- **Deltas stay in memory.** Text and tool-argument pieces build up in a
  `Stream` held by the worker, under `Bounds` on event bytes, body bytes, text
  bytes, call count and argument bytes. Only the finished answer is stored.
- **Usage.** Anthropic reports input tokens in `message_start` and cumulative
  output tokens in `message_delta`, so the last value wins. The OpenAI body
  asks for `stream_options.include_usage`, and the usage arrives in a final
  chunk with no choices. `Answer.usage` includes cache reads, cache writes
  and reasoning tokens when the provider reports them.
- **Bodies.** Anthropic gets the system text at top level and every tool result
  of one assistant turn as `tool_result` blocks in one user message, with
  `is_error` set for failures. Anthropic models configured with `Ephemeral`
  add a cache breakpoint after the system prompt, the final tool definition
  and the final message block. OpenAI gets a system message, assistant
  arguments as a JSON string, and one `tool` message per result. Both send the
  recorded `Presented` text and error flag; the provider never words an
  outcome. Stored UTF-8
  tool results carry a head-and-tail excerpt of at most 4,096 bytes.
- **Signed thinking.** The native Anthropic transport keeps thinking with its
  signature and redacted blocks in the original assistant block order. Both
  buffered and streamed responses survive a restart and replay with tool
  results. A model change or same-prefix Store fork preserves them. Compaction,
  a changed prompt view or tool prefix, summary requests and portable exports
  discard them. Thinking is never a cache breakpoint or preview. Use
  `lash.portable` before exposing raw history outside the session.
- **Checked fragments.** Tool input schemas and call arguments are raw JSON
  embedded in the body, so `body` checks each one before writing.

- **Transport.** `provider.ask(net, clock, provider, request)` returns a typed
  `ModelFault`. A run with a repeatable model may retry throttling and
  transient failures at the `Retry-After` time. The default delay is two
  seconds and the cap is 60 seconds. If the stream drops after send, the
  failed call may have been charged. The harness accounts for that call as
  unresolved and, if the repeat budget and deadline allow, sends one
  non-streaming request. The key is a `Secret` sent as a protected header
  over verified TLS.

For a standard provider, use `lash.prepared(route, model, send)`. The [notes agent](../notes/jobs.hirsel) uses this path for
OpenRouter. Lash reads the sealed frame from one snapshot, reads the sealed prompt and
tool changes and encodes visible messages in order. The callback receives a
validated `provider.Prepared` body. Call `provider.send` with the same model.
The sender checks the model and fixed length before sending the fragments.
Custom model callbacks and hedge races can still consume
a structured request. No encoded history is persisted or shared across Places.

Use `provider.wire_diff` to compare two Chat Completions or Anthropic
requests offline. It returns the common prefix length, total byte lengths and
first differing provider field and array index on either side. Indexes reflect
provider grouping. The result contains no prompt or response text.

## Optional reasoning for compatible Chat Completions models

Set `lash.provider.Model.reasoning_enabled` to `None` to omit the field.
For a compatible endpoint such as OpenRouter, `Some(false)` requests
`{"reasoning":{"enabled":false}}` and `Some(true)` enables it. Use the same
setting when preparing and sending the body. This applies only to the OpenAi
Chat Completions dialect. Leave it at `None` for standard OpenAI endpoints,
Anthropic and project jobs. The ChatGPT plan codec has its own field allowlist.

## Using a ChatGPT plan after sign-in

Your application owns [sign-in and consent](https://developers.openai.com/siwc/token-sharing-open-source/sign-in),
refresh, revocation and account-wide pauses. Require the granted
`chatgpt.tokens.use.direct` scope. Bind a verified `store.Caller` and an opaque
1–128 byte reference to a single user, workspace and issued client registration.
Never reassign that reference. A refreshed credential keeps the same reference.
A different registration needs a fresh session.

1. Call `lash.models(grants, account, deadline, code.describe(authorize))` for
   the account's visible models in server order. Deadlines are absolute wall
   clock milliseconds. Display `label` and select by `slug`. Choices start
   with `tools: false`. Enable tools only after confirming that the selected
   model supports developer `additional_tools` with client functions.
2. Build the agent with the selected choice. The example uses the same
   `Grants` type for tools, with the account service removed by `tools_only`.
3. Inside a trusted initialization transaction call
   `lash.open_plan_session(mut tx, h, identity, agent.backend, narrow)`.
   Sessions in their own Places instead take `SessionSeed.plan: Some(choice)` with
   matching model and reader. Use `lash.session_plan(child)` to reconstruct
   the backend. Omit the display label from enrollment. The session binds
   the account to its owner, Store and branch. Use ordinary submit, preview,
   approval and cancellation after opening.

```hirsel
fn session_agent(take choice: lash.provider.Choice) -> Result[lash.Agent[Grants, ()], lash.Refused] {
    let backend = lash.chatgpt(take choice, code.describe(authorize), code.describe(tools_only))?
    Ok(lash.agent("assistant", take backend, ()))
}
```

For the in-process gateway, call
`lash.gateway.create_plan(door, key, identity, agent.backend, narrow, verified_reader)`
from trusted application code after selection. The verified reader must be
the account owner. The gateway commits the binding and reader before listing
the session. The same key, identity, selection and tool narrowing return the
same numeric ID across restart. Changing any of these creates a distinct
session. Give each new application session a fresh identity. Reconstruct the
same backend on wake from the saved `Session.binding.selection` and your
compiled callbacks. The HTTP session creation route, ordinary forks and
agents created by agents never enroll a plan.

The [disk-backed example](plan_laws.hirsel) exercises the complete path with
a simulated origin. Supply a static function with signature
`fn authorize(g: Grants, request: lash.AccessRequest) -> Result[lash.Access, lash.AccessFault] waits`.
On `Catalog(account, deadline)` or
`Generate(choice, identity, trigger, effect, deadline)`, check the requested
registration and current permission. Return a fresh `Access` with that account,
Net, Clock and a `Secret` scoped to `tls_send(api.openai.com)`. Return
`Disconnected`, `ConsentRequired`, `Paused` or `Unavailable` if access is unavailable.
The app must verify the token belongs to the account. Lash compares the
account names and never decodes a token. The shipped notes gateway has no
OAuth resolver and refuses plan enrollment.

For a separate credential service, use `lash.hosted_chatgpt(choice, deliver, tools_only)`.
Lash checks the attempt boundary and passes `deliver` a codec-encoded
`lash.PlanRequest` containing the selection, session identity, effect key,
absolute deadline and bounded body. Authenticate the sending session, recheck
the registration and model, and claim the effect durably before calling
`lash.provider.deliver_plan` in the service. Resolve the catalog there with
`lash.provider.models`. Only the service needs credentials. Treat a missing
reply as unresolved. A tool result in doubt stops dispatch until fresh user input.

The backend uses only GET /v1/models and POST /v1/responses on the verified
public origin. It always streams with `store: false`. Only a completed response
with all items finalized can publish an answer or start tools. The private
history stores bounded replay fields, including encrypted reasoning when
returned. Exports, reactions and public views exclude encrypted replay.
A changed prompt prefix or a new branch excludes earlier private replay.
A fork into another Place requires fresh enrollment for the same owner, account and model.
Summaries use that account too. There is no idle call, race, automatic resend
or alternate payer.

Read `lash.plan_stop(tx, h, caller, Some(effect))` for a typed fault and charge,
or pass `None` for a pending account pause. `plan_stop_query` adapts this
to Runner. Apply `PausePlan` durably in your account service across sessions,
keyed by registration, session and effect. The local queue stays stopped until
the app calls `lash.resume_plan` with the same owner, account and effect after
the restriction clears. Reconcile pauses on restart. A separate Place cannot
retract a request already authorized. For `RetryLater`, use bounded backoff
and a fresh client key for an explicit new request. An ambiguous send stays
unresolved. Never infer revocation from an inference error.

`Usage.known == false` marks missing usage, including when the reserve is zero.
The gateway omits the streaming usage chunk for unknown usage. The 8 MiB
request bound and estimated token reserve are local limits. A server may
charge for generation that exceeds local acceptance limits. Responses allow
64 MiB total, 8 MiB per SSE event, 256 KiB text, 32 calls of 64 KiB arguments
each, 256 KiB reasoning, 96 items and a combined 1 MiB receipt payload.
Configure Runner entry and worker budgets for the workload.

**Storage change.** This revision changes session, enrollment, usage and
assistant codecs. Start a fresh Store for this version. Never open older
sessions with these codecs.

## Recovering an accepted model request

For the [Responses background API](https://developers.openai.com/api/docs/guides/background/),
set `lash`, `out` and `loopback` as in the [quickstart](#quickstart). Set
`OPENAI_PROJECT`, its project-scoped `OPENAI_API_KEY`, and `OPENAI_MODEL` in Bash.
Choose a model supporting nonstreaming background generation and stateless
tool history. Each submitted turn can incur charges.

Set `LASH_DATA` to an absolute path outside the checkout for this project and
model. Give the gateway the directory containing `.responses` and `session/`.
On first use the directory must be empty. Keep it separate from temporary
builds and the other gateway modes.

```sh
(
    set +x
    set -eu
    umask 077
    : "${OPENAI_API_KEY:?}" "${OPENAI_PROJECT:?}" "${OPENAI_MODEL:?}" "${LASH_DATA:?}"
    export -n OPENAI_API_KEY
    unset HIRSEL_RECORD
    mkdir -p -- "$LASH_DATA"
    LASH_DATA=$(cd -- "$LASH_DATA" && pwd -P)
    net="$loopback;Resolve api.openai.com;Connect 0.0.0.0/0 443-443;Tls api.openai.com 443-443 System"
    hirsel -C "$lash" build harness/serve --frozen --entry local/lash_dev_serve@1/main/responses \
        --dir "$LASH_DATA" --grant Stdin --grant Stdout --grant Clock --grant Random \
        --grant Tasks --grant Telemetry --grant "Net=$net" --grant 'Env=LASH_RESPONSES' \
        --grant 'Secret:api_key=env:OPENAI_API_KEY to api.openai.com' -o "$out/responses"
    LASH_RESPONSES="$OPENAI_PROJECT/$OPENAI_MODEL" OPENAI_API_KEY="$OPENAI_API_KEY" \
        hirsel launcher run "$out/responses"
)
```

The gateway checks the project and model against `.responses` before opening
`session/` or connecting. The provider sends the project header on each operation.
To resume, use the same directory, project and model. Keep stdin open while serving.

**Data retention matters.** The provider receives the prompt, tool definitions
and visible history with `background: true` and `store: true`. Use this only
where provider-side storage under the project's retention policy is permitted.
Lash does not issue a remote delete. Remote cancellation stops generation
when possible and does not erase stored data. Removing local data loses the
ability to reconcile outstanding calls. Use the ordinary gateway for workloads
that cannot opt in to remote storage.

An app enables this protocol with `lash.ticketed(route, lash.background(...))`. The [notes binding](../notes/jobs.hirsel)
shows all three callbacks. Use a new binding when the account, model, route
or protocol changes. Protect the create POST from retries in every intermediary.
A local effect key alone gives no guarantee of remote deduplication.

| Durable fact | Allowed work after restart |
|---|---|
| An attempt may have sent a create, but no receipt or job ID was committed | Keep the charge unresolved. Do not send another create. |
| A job ID and its binding were committed | Retrieve that job. Pending responses schedule another bounded lookup. |
| The run closed before the job | Attempt bounded cancellation and reconcile authoritative usage only. Never publish late output or run its tools. |
| The result settled | Use the recorded answer and usage. |

The protocol covers ordinary model effects only. A complete answer needs
valid usage, readable output and valid function arguments. A failed, cancelled
or incomplete job cannot produce a successful answer. An unobservable charge
stays unresolved. The protocol cannot recover the interval between a remote
acceptance and the commit of its ID.

## The gateway

`lash.gateway` runs each session as a keyed session of an in-process platform
host (`platform.local`, RUNNER-SPEC §14.9), which keeps the catalog in its own store
and commits a session's rows with its group, so the two never disagree. A place
unloads only by its own idle stop (§14.4), which never cuts active work: an idle
session holds no memory. An app gives it the factory that builds a session's
place (`platform.local.seeded_factory`, whose `make` sees the gateway's seed, the
services every session's grants are made from), its migration, its store
options and the idle time.

`GatewayConfig.max_sessions` limits retained keys, including cold sessions and
forks. The gateway serializes creates across its doors. Only the platform
catalog owns the keys. Its running Place limit and Store byte limit are
independent of the retained key count. Each shard reserves whole Fronts for
its share of the catalog, capped by how many minimum-size Places fit its
share of `place_bytes`. Larger Places
can exhaust that share sooner. To size the host, pass the result of
`lash.gateway.settings(options, max_sessions, idle_ms, place_bytes, units)`
to `platform.local.host_bytes` with the same store opening. Budget the caller,
the gateway's one 64 KiB admission task and the HTTP service separately.
Reaching the catalog limit preserves all sessions
and still allows a repeated key to return the same id. The gateway returns
`CatalogFull` for a new key at that limit, `QuotaFull` for a platform quota,
and `Full` for local resource exhaustion (`platform.local.LocalCapacity`).

- `create(door, key, Fresh(model, narrow) | Adopt(source, prefix))` seeds a new
  session's store, then adds its group and its catalog row; a repeated key
  returns the same id, and an id is never reused. `Adopt` takes a fork's
  exported prefix.
- A fork copies the selected prefix, including its frames and cut markers,
  into a fresh store. It restores the tool and instruction state at the cut.
  If the new frame has no baseline yet, the first turn supplies one. `fork_cache_diff` reads
  the named pre-submit snapshot. For equal prefixes and local snapshots,
  neither operation's cost grows with the number of prior session forks.
- `route(door, id)` wakes the session, starting its place if it is unloaded,
  and returns a lease whose status holds its address. The lease does not hold
  the place; a client's session does. Wire calls go to the place itself. A
  binding is needed for a caller that reconnects, and its request positions
  continue across connections.
- `delete` unlists the session and removes its group, and answers once its
  place has drained and its store is deleted.
  `listing` and `stop` do what they say.
- **Wake.** The host keeps the wake row (§14.1). Only a clean stop writes
  Clean; a trigger due later wakes the session then. Any other end leaves
  Dirty and starts it again, and a restarted gateway's host starts every Dirty
  or due session.
- **Status.** A session's `Status` view reads "calling tools" while a member
  of its round can still move by itself, and "waiting" when every open call
  waits on an approval or a resume, so a client holding the session can let
  go and the place can stop.
- `unload(door, id)` closes a session's place now, as an operator would. The
  host answers when the stop ends and keeps serving meanwhile. A
  cut run (`Forced`, `Unstarted`) is woken again at once. A place that cannot
  start stays Dirty until the next route or gateway start; there is no backoff.
- **Agents.** The gateway keeps no agent names and serves no agent tools by
  itself. An app that offers them supplies the
  [host](#agents-that-reach-each-other); its seed can hold a door to the
  gateway (`doorway()` makes the inbox before the gateway).

An effect that runs out of bytes raises, its run stays unsettled, and the place
idles out. The effect entry and the attempt mint's `mint_bytes` must hold
whatever the effect opens; a wire client needs two 1 MiB tasks.

## The HTTP front

`lash.gateway_http.serve(door, front, listener)` serves a gateway over HTTP/1.1,
one request per connection, and holds each browser's event stream itself, so a
session's place can unload while its page stays open.

- Every route requires `Authorization: Bearer <base64 credential>`. A missing or
  malformed credential returns 401. `GET /sessions` lists the caller's visible
  sessions. `DELETE /sessions/:id` requires membership in that session.
  `POST /sessions` takes a creation key, seeds the new session with the caller as
  its first reader, and returns the id.
- `POST /sessions/:id/messages` (a JSON `Submit`, answers 202) and
  `POST /sessions/:id/decisions` (a JSON `Decision`, answers the `Ruling`)
  route to the place, waking it, and call its entry. The browser is the
  Caller: it sends `Authorization: Bearer <base64 credential>` and
  `Idempotency-Key: "<stream>.<p>"`, the stream it minted (32 hex) and its
  next request position on it by WIRE's client rules, so a retried request at
  one position runs once. An entry's refusal is 422,
  a stranger 403, a position bound to other bytes 409.
- `GET /sessions/:id/events` is a server-sent event stream of the session's
  transcript rows (`Shown { at, line }`). A `batch` event with the store
  version follows each image's rows; apply the rows before it together, and
  treat the first batch on a stream as the complete image. The front follows the place only
  while it is busy, then lets go; it learns of a later change from the
  gateway's start counts (`marks`), and reads the new rows with `peek`, which
  never starts a place. Opening the stream wakes the session once. A comment
  every `beat_ms` keeps the connection open. The stream starts at the last
  `?tail=N` lines (default and maximum `Front.tail_lines`) and keeps that lower
  bound while it lasts, so later rows only append.
- `GET /sessions/:id/history?before=B&lines=N` (bearer credential, `N` at most
  256) answers one JSON `Page { from, rows }`: the rows at positions
  `from <= at < B`. The page stops at the newest fork cut in the requested
  range. Passing `from` as the next `before` walks the fork's pinned prefix
  and any earlier cuts until `from` is 1. Appends never move a page's upper limit.
- `GET /sessions/:id/entries/:at` returns the complete tool result entry as JSON.
  Use the tool row's `Shown.at` from events or history. Inline results include
  the original bytes and presentation. External results include the app's blob
  reference. This read uses the session ACL. Events and history read their
  bounded previews from the same entry when the persisted view omits them.
- `GET /sessions/:id/waits` lists the active run caller's open approvals. Use the
  returned `run`, `round`, `ordinal` and `key` in a `Decision`. `expires` is the
  wall-clock deadline in milliseconds.
- `POST /sessions/:id/forks` takes `{key, cut}` and returns the new session ID.
  It shares entries before the cut. Forks require read access at the snapshot.
- Both creation routes return 201 with the original ID for a repeated key,
  even at the retained limit. At that limit a new key returns 409 with
  `{"error":"catalog_full"}` and no `Retry-After`. An idle unload frees
  resident capacity but keeps the key. Local capacity and platform quota
  refusals return 503 with `Retry-After: 1`.
- A development front enables `GET /sessions/:id/releases` to list filed
  proposals and `POST /sessions/:id/releases` to settle one. The POST takes
  `{id, decision}` with `"Publish"` or `{Reject: reason}`, and uses the same
  `Idempotency-Key` rules as a message. Both routes require the session's reader.

When Runner closes an effect before Lash settles it, the status names the interruption. The existing effect deadline resolves the run or records its tool outcome as in doubt.

A session ACL denial returns 403 before the front sends any event stream or
history headers. Denied requests leave a cold place asleep.
- The demo front uses `lash.gateway.local_caller` for its loopback bearer credentials. Places register
  `lash.window` and `lash.history_cuts` with `runner.query_as`.
  Each query reads the Caller's conversation ACL row, including when preview is
  disabled. A denied page is empty and a denied stream ends. An authorized
  stream still needs the Caller to own the run to see its preview. Trusted
  application code updates membership with `lash.set_reader` and nudges the
  gateway after the commit so quiet streams check again.
- While a session is busy, its following stream holds one of the place's wire
  sessions. The gateway's host sets every session's place to four (RUNNER-SPEC
  §14.9), so a page, a status read, a message or a decision never waits for the run.
  A front call whose connect is refused retries until `within_ms`, which covers a
  finished session the place has not yet reaped.
- `ts-client/` is a TypeScript browser client for this front, with an example page
  and a test against a running gateway.
- `std.http` cannot hold a gateway door in a handler or stream producer
  (HTTP-10, HTTP-11), so the front runs its own accept loop. WebSocket is not
  served.

## Laws

| law | claim | oracle |
| --- | --- | --- |
| C1 `test_once_tool_crash` | A place stopped while a Once tool is in flight reopens without resending the tool. The tool result is InDoubt at once, the model answer is not bought again, and the run ends Answered. | The scripted services' own call counts, which outlive the place, plus the transcript and spend derived by hand from the script. |
| M1 `test_{tool,approval,paid_call}_crash_matrix` | Inject EIO at each filesystem operation of two runs and reopen the crash image. The second run includes a gate and approval, a reaction and prompt patch, and an Inside tool that parks and resumes. The runner exits after poison. Each Once effect dispatches at most once. | Service counts, approval and tool rows, and the transcript and spend derived from each script. |
| D1 `test_deadline_races` | Model and tool replies race their deadlines. Run cancellation races approval, parked resume and model settlement. The first commit keeps its receipt. A resume at the parked deadline expires the call. Settled effects leave no wake or pending trigger. | Service counts, durable receipts, spend and the Store version after reopening past the deadlines. |
| G1 `test_gates_fold_by_maximum` | Over every sequence of 0 to 3 gates, the verdict is the greatest gate verdict under Pass < Hold < Deny. | The maximum of each sequence's ranks, computed from the sequence itself. |
| G2 `test_approval_bound_to_arguments` | A held call is approved only by its run's caller and only under the key of the tool, revision and repaired arguments. Keys for the unrepaired arguments or another revision conflict, and a stranger is refused; the call is sealed only after the matching approval. A repeat approval returns Approved, and a later refusal conflicts. | Keys built by hand from the hand-repaired arguments, and the outcome each decision must have. |
| I1 `test_inside_rolls_back_on_error` | An Inside tool's writes commit with its result, and a tool that returns an error leaves none of its writes while its failure commits. | The row each tool writes, by hand. |
| P1 `test_section_updates_preserve_prefix` | Changes, removal, reorder, failed render and tool narrowing leave the first instructions intact. | Exact initial text and appended notices. |
| R1 `test_reactions_commit_with_entry` | A reaction's row commits with the entry. A failing reaction leaves the entry, none of its own writes, and a Note naming it. | The rows each reaction writes, by hand. |
| H1 `test_late_decisions_lapse` | A decision at or after a hold's expiry is Lapsed and the call is denied "approval expired", with or without the expiry timer having run. A timer that runs early changes nothing. | Hand-derived outcomes for hold times of 0 and 24 hours. |
| K1 `test_parked_call_resumes_once` | An Inside tool that returns Later runs once and stays parked through further wakes. The first resume settles it with the given result and the round goes on; a second resume is ignored. | The tool's own run count and the bytes passed to resume. |
| J1 `test_round_bytes_bounded` | Preparing a model call writes the same bytes after 10 entries as after 1,000, within 64 bytes. Settling a 65,537-byte Outside result keeps the Store's logical bytes smaller than the result. Recovery after an acknowledged PUT and before settle produces InDoubt without redispatch. A settled reference reads back byte-for-byte and a body with the wrong digest is refused. | The snapshot diff, the Store's logical byte account, scripted dispatch counts and the simulated S3 object at the fixture's independently computed SHA-256 key. |
| F1 `test_fork_shares_prefix` | A fork cut after a finished tool round holds exactly the parent's entries before the cut and their visible lines, with no run. Its first request after a new submit is those messages plus the new one, under a fresh baseline. A cut inside a tool round (one of two calls answered) conflicts. | The parent log and the lines each entry shows, written by hand. |
| B1 `test_front_fork_history` (gateway_laws) | Through the front: a message wakes the session and the open stream shows its rows up to "waiting"; the place then stops under the open stream and is not started again in a quiet second; the browser's approval wakes it and the same stream shows the run's end; halting the front ends the stream. A fork of the finished run owns its five-entry prefix even after the source is deleted. | The rows derived by hand from the script, and the gateway's start and stop counts. |
| W1 `test_wake_resumes_transcript` (gateway_laws) | A session whose place stopped by itself while a call waits for approval is woken by the route that carries the approval. The log read while it was unloaded is the first three entries of the finished log, and the run finishes as the script says. | The five-entry log derived by hand from the script. |
| S1 `test_agent_created_once_across_a_crash` (gateway_laws) | An agent whose place is cut after the host created its helper, but before it recorded that, creates one helper and hears one reply, even when the first hand-over of that reply loses its answer. | The two sessions and their messages, derived by hand. |
| S1 `test_documented_streams_read` | The Anthropic docs' tool-use stream and an OpenAI tool-call stream read to their documented answer (text, calls, joined arguments, stop reason, usage), fed whole or in pieces of 1, 2, 7 or 61 bytes. | The Anthropic streaming docs' example, copied verbatim, and a stream built from OpenAI's documented chunk schema; the expected answers are read off the fixtures by hand. |
| S2 `test_answer_needs_terminator` | A stream cut before `message_stop` or `[DONE]`, cut inside a tool argument, or ending in an error event gives no answer. | Each provider's documented success terminator. |
| W1 `test_request_bodies_follow_wire_format` | Bodies follow each provider's documented message shape: Anthropic groups one turn's tool results into one user message with `is_error`, and OpenAI sends arguments as a string and asks for usage. | The message shapes in each provider's API reference. |
| T1 `test_doubt_only_after_send` | Simulated TLS distinguishes rejection before send, an incomplete response, and a provider error. Complete streams yield their documented answers. | The scripted responses and the documented answers. |
| `test_harness_fixes` | Checks cache usage and both Anthropic cache modes, typed model faults and the retry trigger, and the UTF-8 excerpt sent to the provider. | Wire fixtures, the recorded trigger due time and a hand-derived excerpt. |

M1 runs over `std.sim.fs` with a 64 KiB port room. A first life that neither ends nor goes idle within a second of its fault is stopped, and the cut follows; 92 of the 217 cases need that stop (REPORT F10). M1 takes about 150 seconds.

## Session Places and local usage

A Place that holds a `Places` grant can give every session its own Place.
`ensure_session` takes that grant, a session identity (an authenticated tenant
and a session name), the initial model, tool narrowing, profile and reader,
the room, an optional template and a `places.Intent`. The key is two TEN-1
components for the tenant and session. Each component starts with its shortest
unsigned LEB128 byte count. `list_sessions` narrows the grant to one tenant.
Pass each page's last key as `after` until the result is empty. Decode a
listed key with `session_identity(tenant, key)` using the authenticated tenant.
The decoder rejects another tenant or extra components. `find_session` returns
the one listed row that an identity names, and `session_key` is its key.

`remove_session` takes the PlaceKey returned by ensure or list. If a
replacement has taken that key, the old request leaves the replacement intact.
Save each intent before its first call and send the same one on every retry.
A late retry of a finished creation returns the Place it made, or `Gone` once
that Place is removed. A new intent may use the name again.

The session's Place reads its launcher-issued seed with `place_session` and
passes the result to `start_session` in its initialization transaction.
Repeating startup keeps the existing session and reader policy.

To fork, first call `inspect_session(sessions, generation, parent, None)`.
Save its PlaceKey, the version, the destination and one intent per step. Call
`resolve_session_cut(sessions, parent, expected_source, version, intent)` and
persist the returned CutId. Then call
`fork_session(sessions, id, seed, parent, expected_source, cut, intent)`.
Lash checks the returned cut before exposing the new session's reach. On
`InDoubt`, repeat only the uncertain operation with the same arguments.
Looking up the source again may select a later birth or fail after it is
removed. `lash_hub` reports unresolved forks as HTTP 504 with code
`fork_in_doubt`. Retry the same chat request.

Register `local_usage_query` with the session's Runner to expose a snapshot of
the session's counters. It checks the bound caller's reader grant and both
identity fields. The counters include provider-reported tokens, tool calls
within the round allowance, started turns and the elapsed milliseconds of
finished turns. A metered tool can commit its own deterministic step count
with `record_tool_steps` in the same transaction that finishes the effect.
The session stores one step receipt per effect. A tenant can total its
authorized sessions by querying their Places.

## Composing tools

A Place that installs composing tools declares their child tables with
`declare_children` and registers its granted driver in its Runner and
`allow_child_driver` wiring. Its Inside tool records the application input
and calls `park_children` using the invocation supplied by Lash before
returning `Later`. Every driver operation opens an opaque scope with the
driver's fenced Runner attempt and the original Inside binding.

`submit_children` reserves each batch against the shared round allowance.
Retried intent IDs must have the same names and arguments. Only direct
model calls enter the transcript. A parent's driver receives child outcomes
in settlement order through `receive_child` and completes through
`finish_children`. Sibling dispatch uses the bound caller, input schema,
repair, gates and approval or effect receipt. A caller reviewing a held
child can obtain its parent and repaired arguments through `child_approval`.

Install `cell_tool()` on an agent with child tables to expose a bounded
integer cell to its model. The `calls` array starts up to eight scoped
children. Each element contains a tool name and its JSON arguments as text.
The `code` array contains up to 64 postfix instructions. For example,
`[{"Load":1},{"Load":0},"Sub"]` subtracts the first child's reply from
the second. `Const` pushes a signed integer, and `Add`, `Sub` and `Mul`
use checked signed arithmetic. Invalid code, noninteger replies and
overflow fail the parent call. The notes agent installs this tool.
