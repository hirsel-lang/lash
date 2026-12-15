// Drives client.ts against a running scripted gateway (the `gateway` program beside
// this file) through a same-origin server that also serves example.html, as a page
// would use it. The oracle is a fresh reader: a raw stream's first image plus raw
// history pages, parsed here without client.ts.
//
//   node test.ts <built gateway>          run the checks
//   node test.ts <built gateway> serve    serve the example page and keep running
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { readFileSync } from "node:fs";
import http from "node:http";
import { setTimeout as sleep } from "node:timers/promises";
import { stripTypeScriptTypes } from "node:module";
import { Client, type ReleaseDecision, type State } from "./client.ts";
import { gradeNotes, noteText, type NoteRow } from "./demo-grade.ts";

async function followLifecycle() {
  const originalFetch = globalThis.fetch;
  const requests: { signal: AbortSignal; send: (status: string) => void; end: () => void }[] = [];
  globalThis.fetch = async (_url, init) => {
    const { signal } = init!;
    let open = true;
    return new Response(new ReadableStream({
      start(controller) {
        // Hold any queued network data even after abort, so the retired reader
        // can deliver a late chunk after the new image has arrived.
        requests.push({
          signal: signal!,
          send: (status) => controller.enqueue(new TextEncoder().encode(
            `data: ${JSON.stringify({ at: 0, line: { Status: status } })}\n\nevent: batch\ndata: {}\n\n`,
          )),
          end: () => { if (open) controller.close(); },
        });
      },
      cancel() { open = false; },
    }));
  };
  const images: string[] = [];
  const client = new Client({
    base: "http://gateway", session: 0, credential: "test",
    onChange: (state) => { if (state.live) images.push(state.status); },
  });
  const flush = () => new Promise<void>((ok) => setImmediate(ok));
  try {
    client.start();
    client.start();
    assert.equal(requests.length, 1, "two starts must share one stream");
    await flush();
    client.stop();
    client.start();
    assert.equal(requests[0].signal.aborted, true);
    assert.equal(requests.length, 2);
    requests[1].send("new");
    await flush();
    requests[0].send("retired");
    await flush();
    assert.deepEqual(images, ["new"]);
    assert.equal(client.state().status, "new");
    assert.equal(requests.length, 2);
  } finally {
    client.stop();
    for (const request of requests) request.end();
    await flush();
    globalThis.fetch = originalFetch;
  }
}

async function followRefusals() {
  const originalFetch = globalThis.fetch;
  try {
    for (const [status, message] of [
      [401, /authenticate/i],
      [403, /access to this session/i],
      [404, /existing session/i],
    ] as const) {
      let gets = 0;
      globalThis.fetch = async () => {
        gets += 1;
        return new Response(null, { status });
      };
      const client = new Client({
        base: "http://gateway", session: 0, credential: "test", onChange() {},
      });
      try {
        client.start();
        await sleep(175);
        assert.equal(gets, 1, `HTTP ${status} must end the subscription`);
        assert.equal(client.state().eventError?.status, status);
        assert.match(client.state().eventError!.message, message);
        assert.deepEqual(client.state().rows, []);
      } finally {
        client.stop();
      }
    }

    for (const fail of [
      () => new Response(null, { status: 503 }),
      () => { throw new TypeError("Socket closed before HTTP status"); },
    ]) {
      let gets = 0;
      let recover!: (state: State) => void;
      const recovered = new Promise<State>((ok) => { recover = ok; });
      globalThis.fetch = async (_url, init) => {
        gets += 1;
        if (gets === 1) return fail();
        return new Response(new ReadableStream({
          start(controller) {
            init!.signal!.addEventListener("abort", () => controller.close(), { once: true });
            controller.enqueue(new TextEncoder().encode(
              'data: {"at":0,"line":{"Status":"idle"}}\n\nevent: batch\ndata: {}\n\n',
            ));
          },
        }));
      };
      const client = new Client({
        base: "http://gateway", session: 0, credential: "test",
        onChange(state) { if (state.live) recover(state); },
      });
      const timeout = new AbortController();
      try {
        client.start();
        const state = await Promise.race([
          recovered,
          sleep(1500, undefined, { signal: timeout.signal }).then(() => {
            throw new Error("No first batch after the transient failure");
          }),
        ]);
        assert.equal(gets, 2);
        assert.equal(state.status, "idle");
        assert.equal(state.eventError, undefined);
      } finally {
        timeout.abort();
        client.stop();
      }
    }
  } finally {
    globalThis.fetch = originalFetch;
  }
}

function calibrateNotes() {
  const before: NoteRow[] = [[1, "A prior note"], [4, "A second prior note"]];
  const correct: NoteRow[] = [...before, [5, noteText]];
  assert.deepEqual(gradeNotes(before, correct, "SAVED"), { saved: true, repliedSaved: true });
  assert.deepEqual(gradeNotes(before, [...before, [5, "Wrong text"]], "SAVED"), { saved: false, repliedSaved: true });
  // An unrelated successful tool can produce SAVED while leaving the table untouched.
  assert.deepEqual(gradeNotes(before, before, "SAVED"), { saved: false, repliedSaved: true });
  assert.deepEqual(gradeNotes(before, correct, "Done"), { saved: true, repliedSaved: false });
  assert.equal(gradeNotes(before, [[1, "Changed"], [4, before[1][1]], [5, noteText]], "SAVED").saved, false);
  assert.equal(gradeNotes(before, correct.slice(1), "SAVED").saved, false);
  assert.equal(gradeNotes(before, [...correct, [6, noteText]], "SAVED").saved, false);
}

async function postCommitReceipts() {
  const originalFetch = globalThis.fetch;
  try {
    const seen: { url: string; key: string | null; body: string }[] = [];
    const queue: ((url: string, init: RequestInit) => Response | Promise<Response>)[] = [];
    globalThis.fetch = async (input, init) => {
      const url = String(input);
      const headers = new Headers(init?.headers);
      seen.push({ url, key: headers.get("idempotency-key"), body: String(init?.body ?? "") });
      const next = queue.shift();
      if (!next) throw new Error(`unexpected fetch to ${url}`);
      return next(url, init!);
    };

    const client = new Client({
      base: "http://gateway", session: 0, credential: "test", stream: "0123456789abcdef0123456789abcdef",
      onChange() {},
    });
    const decision = { run: 0, round: 0, ordinal: 0, key: "k", allow: true };

    // 1. A first attempt refused before admission leaves position unadvanced and free, so each
    //    refusal here is followed by a corrected request at the same position.
    for (const [status, body] of [
      [400, ""],
      [401, ""],
      [403, ""],
      [404, ""],
      [413, ""],
      [431, ""],
      [500, "<html>upstream gateway error</html>"],
    ] as const) {
      queue.push(() => new Response(body, { status }));
      const r = status === 403 ? await client.decide(decision) : await client.send(`draft ${status}`, `k${status}`);
      assert.equal(r.status, status);
      assert.equal(r.committed, false);
      assert.equal(r.unresolved, false);
      assert.equal(client.position, 0, `uncommitted HTTP ${status} must not advance position`);
      if (status === 500) assert.equal(r.body, "<html>upstream gateway error</html>");
    }
    assert.ok(seen.every((attempt) => attempt.key === `"${client.stream}.0"`));

    // 2. Committed Failed (500 + Idempotent-Outcome: committed) DOES advance position.
    queue.push(() => new Response('{"fault":"raised"}', {
      status: 500, headers: { "Idempotent-Outcome": "committed" },
    }));
    const committedFail = await client.send("fault", "kf");
    assert.equal(committedFail.status, 500);
    assert.equal(committedFail.committed, true);
    assert.equal(client.position, 1);

    // 3. Committed 403 (Returned(Error(NotAllowed))) DOES advance position (for decisions too).
    queue.push(() => new Response("", { status: 403, headers: { "Idempotent-Outcome": "committed" } }));
    const committed403 = await client.decide(decision);
    assert.equal(committed403.status, 403);
    assert.equal(committed403.committed, true);
    assert.equal(client.position, 2);

    // 4. Ambiguous retry (network drop + uncommitted 502 + uncommitted 503) stays bound to
    //    identical key + payload and replay advances position ONCE.
    const retryStart = seen.length;
    queue.push(() => { throw new TypeError("socket severed"); });
    queue.push(() => new Response('{"outcome":"in_doubt"}', { status: 502 }));
    queue.push(() => new Response("", { status: 503 }));
    queue.push(() => new Response('{"Placed":1}', {
      status: 202, headers: { "Idempotent-Outcome": "committed" },
    }));
    const replayed = await client.send("ambiguous", "ka");
    assert.equal(replayed.status, 202);
    assert.equal(replayed.committed, true);
    assert.equal(client.position, 3, "replay must advance position exactly once");
    const attempts = seen.slice(retryStart);
    assert.equal(attempts.length, 4);
    for (const attempt of attempts) {
      assert.equal(attempt.key, `"${client.stream}.2"`);
      assert.equal(attempt.url, "http://gateway/sessions/0/messages");
      assert.equal(attempt.body, JSON.stringify({ client_key: "ka", text: "ambiguous" }));
    }

    // 5. Ambiguous 408 keeps position bound to identical key+payload: a different payload is
    //    refused, while retrying the identical request succeeds and advances position once.
    queue.push(() => new Response("", { status: 408 }));
    const timed = await client.send("stay-bound", "kb");
    assert.equal(timed.status, 408);
    assert.equal(timed.committed, false);
    assert.equal(client.position, 3);
    await assert.rejects(
      () => client.send("different-payload", "kb2"),
      /bound to an unresolved request/,
    );
    queue.push(() => new Response('{"Placed":2}', {
      status: 202, headers: { "Idempotent-Outcome": "committed" },
    }));
    const resolved = await client.send("stay-bound", "kb");
    assert.equal(resolved.status, 202);
    assert.equal(resolved.committed, true);
    assert.equal(client.position, 4);
    assert.equal(seen.at(-1)!.key, `"${client.stream}.3"`);
    assert.equal(seen.at(-1)!.body, JSON.stringify({ client_key: "kb", text: "stay-bound" }));

    // 6. Committed 503 is authoritative (does not retry) and advances position.
    queue.push(() => new Response('{"err":"app503"}', {
      status: 503, headers: { "Idempotent-Outcome": "committed" },
    }));
    const c503 = await client.decide(decision);
    assert.equal(c503.status, 503);
    assert.equal(c503.committed, true);
    assert.equal(client.position, 5);
  } finally {
    globalThis.fetch = originalFetch;
  }
}

// Once an attempt may have committed, no later unmarked answer frees its position: a refusal
// describes one attempt. Every doubtful lead-in, then a pre-admission refusal of the retry.
async function postUncertainty() {
  const originalFetch = globalThis.fetch;
  try {
    const cut = () => new Response(new ReadableStream({
      start(c) { c.enqueue(new TextEncoder().encode('{"Pla')); c.error(new TypeError("cut")); },
    }), { status: 202 });
    const leads: [string, () => Response, boolean][] = [
      ["network error", () => { throw new TypeError("socket severed"); }, false],
      ["truncated body", cut, false],
      ["502", () => new Response('{"outcome":"in_doubt"}', { status: 502 }), false],
      ["503", () => new Response("", { status: 503 }), false],
      ["408", () => new Response("", { status: 408 }), true],
      ["504", () => new Response("<html>gateway timeout</html>", { status: 504 }), true],
      ["409 abandoned", () => new Response("", { status: 409 }), true],
      ["unmarked 202", () => new Response('{"Placed":0}', { status: 202 }), true],
      ["proxy 200", () => new Response("<html>ok</html>", { status: 200 }), true],
    ];
    for (const [lead, first, answered] of leads) {
      for (const refusal of [401, 404, 500]) {
        const what = `${lead} then ${refusal}`;
        const seen: { key: string | null; body: string }[] = [];
        const queue: (() => Response)[] = [first, () => new Response("", { status: refusal })];
        globalThis.fetch = async (_input, init) => {
          seen.push({ key: new Headers(init?.headers).get("idempotency-key"), body: String(init?.body ?? "") });
          const next = queue.shift();
          if (!next) throw new Error(`${what}: unexpected fetch`);
          return next();
        };
        const client = new Client({
          base: "http://gateway", session: 0, credential: "test", stream: "0123456789abcdef0123456789abcdef",
          onChange() {},
        });
        if (answered) {
          const r = await client.send("intent", "k");
          assert.equal(r.unresolved, true, what);
        }
        const refused = await client.send("intent", "k");
        assert.equal(refused.status, refusal, what);
        assert.equal(refused.committed, false, what);
        assert.equal(refused.unresolved, true, `${what}: the refusal must not free the position`);
        assert.equal(client.position, 0, what);
        await assert.rejects(() => client.send("other", "k2"), /bound to an unresolved request/, what);
        await assert.rejects(() => client.decide({ run: 0, round: 0, ordinal: 0, key: "k", allow: true }),
          /bound to an unresolved request/, what);
        queue.push(() => new Response("", { status: 401 }));
        assert.equal((await client.send("intent", "k")).unresolved, true, `${what}: a caller retry stays bound`);
        queue.push(() => new Response('{"Placed":0}', { status: 202, headers: { "Idempotent-Outcome": "committed" } }));
        const replay = await client.send("intent", "k");
        assert.equal(replay.committed, true, what);
        assert.equal(replay.unresolved, false, what);
        assert.equal(client.position, 1, what);
        for (const attempt of seen) {
          assert.equal(attempt.key, `"${client.stream}.0"`, what);
          assert.equal(attempt.body, JSON.stringify({ client_key: "k", text: "intent" }), what);
        }
        queue.push(() => new Response('{"Placed":1}', { status: 202, headers: { "Idempotent-Outcome": "committed" } }));
        assert.equal((await client.send("next", "k3")).committed, true, what);
        assert.equal(seen.at(-1)!.key, `"${client.stream}.1"`, what);
      }
    }
  } finally {
    globalThis.fetch = originalFetch;
  }
}

async function offlineChecks() {
  await followLifecycle();
  console.log("ok follow lifecycle");
  await followRefusals();
  console.log("ok terminal event refusals and transient recovery");
  await postCommitReceipts();
  console.log("ok post commit receipts and ambiguous retry binding");
  await postUncertainty();
  console.log("ok post uncertainty survives later refusals");
  calibrateNotes();
  console.log("ok notes grade calibration");
}

if (process.argv[2] === "--follow-only") {
  await followLifecycle();
  console.log("ok follow lifecycle");
  process.exit(0);
}
if (process.argv[2] === "--offline") {
  await offlineChecks();
  process.exit(0);
}

const here = new URL(".", import.meta.url);
const gateway = spawn(process.argv[2], [], { stdio: ["pipe", "pipe", "inherit"] });
let controlReply: { ok: (id: number) => void; fail: (error: Error) => void } | null = null;
let downs = 0;
const upstream = await new Promise<number>((ok, fail) => {
  gateway.on("exit", (code) => {
    const error = new Error(`gateway exited ${code}`);
    fail(error);
    controlReply?.fail(error);
  });
  let out = "";
  gateway.stdout.on("data", (b: Buffer) => {
    out += b;
    for (let i; (i = out.indexOf("\n")) >= 0; out = out.slice(i + 1)) {
      const line = out.slice(0, i);
      const [word, n] = line.split(" ");
      if (word === "port") ok(Number(n));
      if (word === "down") downs = Number(n);
      if (word === "control" || word === "control-error") {
        const reply = controlReply;
        controlReply = null;
        if (word === "control") reply?.ok(Number(n));
        else reply?.fail(new Error(line));
      }
    }
  });
});

// ---- the same-origin server, with faults the checks switch on ----
let dropAnswer: "headers" | "body" | null = null;
let injectUncommitted500 = false;
let refuseAfterDrop = false;
let severBody: (() => void) | null = null;
type Post = { path: string; key?: string; credential?: string; body: string };
const posts: Post[] = [];
let dropped = 0;
let busyHistory = false;
let history503s = 0;
let streamsOpened = 0;
let unicodePreview = false;
let droppedPreview = false;
const previewOffsets: number[] = [];
const lf = Buffer.from("\n\n");

function relayPreview(answer: http.IncomingMessage, res: http.ServerResponse) {
  let pending = Buffer.alloc(0);
  answer.on("data", (chunk: Buffer) => {
    pending = Buffer.concat([pending, chunk]);
    for (let cut; (cut = pending.indexOf(lf)) >= 0; ) {
      const event = pending.subarray(0, cut + lf.length);
      pending = pending.subarray(cut + lf.length);
      if (event.toString("utf8").startsWith("event: preview-delta\n")) {
        const payload = JSON.parse(event.toString("utf8").split("\n")[1].slice(6));
        previewOffsets.push(payload.at);
        if (payload.at === 8 && !droppedPreview) {
          droppedPreview = true;
          continue;
        }
      }
      const cjk = event.indexOf(Buffer.from("界"));
      const emoji = event.indexOf(Buffer.from("🙂"));
      const split = cjk >= 0 ? cjk : emoji;
      if (split < 0) {
        res.write(event);
      } else {
        res.write(event.subarray(0, split + 1));
        res.write(event.subarray(split + 1));
      }
    }
  });
  answer.on("end", () => res.end(pending));
}
const streams = new Set<http.ServerResponse>();
const files: Record<string, [string, string]> = {
  "/": ["text/html", readFileSync(new URL("example.html", here), "utf8")],
  "/client.js": ["text/javascript", stripTypeScriptTypes(readFileSync(new URL("client.ts", here), "utf8"))],
};
const server = http.createServer((req, res) => {
  const file = files[req.url ?? ""];
  if (file) { res.writeHead(200, { "Content-Type": file[0] }); res.end(file[1]); return; }
  if (busyHistory && req.url?.includes("/history")) {
    busyHistory = false;
    history503s += 1;
    res.writeHead(503).end();
    return;
  }
  if (injectUncommitted500 && req.method === "POST" && req.url?.endsWith("/messages")) {
    injectUncommitted500 = false;
    req.resume();
    res.writeHead(500, { "Content-Type": "text/plain" }).end("wake failed");
    return;
  }
  const drop = req.method === "POST" && dropAnswer;
  if (drop) dropAnswer = null;
  if (req.method === "POST") {
    const chunks: Buffer[] = [];
    req.on("data", (chunk: Buffer) => chunks.push(chunk));
    req.on("end", () => posts.push({
      path: req.url!, key: req.headers["idempotency-key"] as string | undefined,
      credential: req.headers.authorization, body: Buffer.concat(chunks).toString("utf8"),
    }));
  }
  if (req.url?.includes("/events")) { streamsOpened += 1; streams.add(res); res.on("close", () => streams.delete(res)); }
  const up = http.request({ port: upstream, host: "127.0.0.1", path: req.url, method: req.method, headers: req.headers }, (answer) => {
    if (drop) {
      dropped += 1;
      if (drop === "headers") {
        answer.resume();
        answer.on("end", () => {
          if (refuseAfterDrop) { refuseAfterDrop = false; injectUncommitted500 = true; }
          res.destroy();
        });
      } else {
        const { "transfer-encoding": _, ...headers } = answer.headers;
        res.writeHead(answer.statusCode ?? 502, headers);
        severBody = () => res.destroy();
        answer.once("data", (chunk: Buffer) => res.write(chunk.subarray(0, 3)));
        answer.resume();
      }
      return;
    }
    res.writeHead(answer.statusCode ?? 502, answer.headers);
    if (unicodePreview && req.url?.startsWith("/sessions/0/events")) relayPreview(answer, res);
    else answer.pipe(res);
  });
  up.on("error", () => res.destroy());
  res.on("close", () => up.destroy());
  req.pipe(up);
});
await new Promise<void>((ok) => server.listen(0, "127.0.0.1", ok));
const base = `http://127.0.0.1:${(server.address() as { port: number }).port}`;
if (process.argv[3] === "serve") {
  console.log(`open ${base}/`);
  await new Promise(() => {});
}

// ---- the oracle: a fresh reader, parsed by hand ----
const credential = () => randomBytes(16).toString("base64");
async function transcript(session = 0): Promise<Map<number, string>> {
  const auth = { Authorization: `Bearer ${me}` };
  const abort = new AbortController();
  const r = await fetch(`${base}/sessions/${session}/events`, { headers: auth, signal: abort.signal });
  assert.equal(r.status, 200, `session ${session} event stream`);
  const reader = r.body!.pipeThrough(new TextDecoderStream()).getReader();
  let text = "";
  while (!text.includes("event: batch\n")) {
    const { value, done } = await reader.read();
    if (done) throw new Error(`session ${session} stream ended before its first batch`);
    text += value ?? "";
  }
  abort.abort();
  const rows = new Map<number, string>();
  for (const m of text.slice(0, text.indexOf("event: batch\n")).matchAll(/(?:^|\n)data: ([^\n]*)/g)) {
    const row = JSON.parse(m[1]);
    rows.set(row.at, JSON.stringify(row.line));
  }
  let before = Math.min(...[...rows.keys()].filter((at) => at > 0));
  while (before > 1) {
    const page = await (await fetch(`${base}/sessions/${session}/history?before=${before}&lines=3`, { headers: auth })).json();
    for (const row of page.rows) rows.set(row.at, JSON.stringify(row.line));
    before = page.from;
  }
  return rows;
}
const flat = (m: Map<number, string>) => JSON.stringify([...m].sort((a, b) => a[0] - b[0]));
const held = (s: State) => {
  const m = new Map(s.rows.map((r) => [r.at, JSON.stringify(r.line)] as [number, string]));
  m.set(0, JSON.stringify({ Status: s.status }));
  return m;
};

// ---- the checks ----
let state: State | null = null;
const drafts: { text: string; offset: number }[] = [];
const me = credential();
const client = new Client({
  base, session: 0, credential: me, tail: 4, page: 3, staleMs: 4000,
  onChange(s) { state = s; if (s.draft) drafts.push({ text: s.draft.text, offset: s.draft.offset }); },
});
const until = async (what: string, ok: () => boolean, ms = 15000) => {
  for (const end = Date.now() + ms; !ok(); await new Promise((r) => setTimeout(r, 20)))
    if (Date.now() > end) throw new Error(`timed out waiting for ${what}: ${JSON.stringify(state)}`);
};
const check = (what: string, ok: boolean) => { if (!ok) throw new Error(`${what}: ${JSON.stringify(state)}`); console.log(`ok ${what}`); };
const assistant = (s: State | null) => s?.rows.filter((r) => "Line" in r.line && r.line.Line[0] === "assistant").at(-1);
const users = (rows: Map<number, string>) => [...rows.values()].filter((l) => l.includes('"user"')).length;
let forkClient: Client | null = null;
const close = () => {
  client.stop(); forkClient?.stop();
  server.close();
  for (const s of streams) s.destroy();
  gateway.stdin.end();
};
const command = (action: string): Promise<number> => new Promise((ok, fail) => {
  controlReply = { ok, fail };
  gateway.stdin.write(JSON.stringify({ action, credential: me }) + "\n");
});

try {
  await offlineChecks();
  check("session created", (await (await fetch(`${base}/sessions`, { method: "POST", body: "k0", headers: { Authorization: `Bearer ${me}` } })).json()) === 0);
  client.start();
  await until("the first image", () => state?.live === true);

  // A first attempt refused before admission leaves position 0 free for a corrected request.
  injectUncommitted500 = true;
  const failedWake = await client.send("A draft the gateway refused.", "k0");
  check("uncommitted 500 does not advance position",
    failedWake.status === 500 && failedWake.committed === false && failedWake.unresolved === false &&
      failedWake.body === "wake failed" && client.position === 0);

  // A committed send whose answer is lost, retried into a pre-admission 500, stays bound: a
  // different request is refused locally, and the identical one gets the committed receipt.
  dropAnswer = "headers";
  refuseAfterDrop = true;
  const lost = await client.send("The team meeting moved to Thursday.", "k1");
  check("a refusal after a lost commit keeps the position bound",
    dropped === 1 && lost.status === 500 && lost.committed === false && lost.unresolved === true && client.position === 0);
  await assert.rejects(() => client.send("A different message.", "k-other"), /bound to an unresolved request/);
  const sent = await client.send("The team meeting moved to Thursday.", "k1");
  check("a lost answer is resent and answered", sent.status === 202 && sent.committed === true && client.position === 1);
  check("the lost send and its replay used position 0",
    posts.filter((p) => p.path.endsWith("/messages") && p.key === `"${client.stream}.0"` && p.body.includes("Thursday")).length === 2 &&
      !posts.some((p) => p.body.includes("A different message.")));
  await until("the approval hold", () => state?.status === "waiting");

  const waits = await client.pendingWaits();
  check(
    "note_delete is the pending approval with name and args",
    waits.length === 1 && waits[0].run === 0 && waits[0].round === 1 && waits[0].ordinal === 1 &&
      waits[0].name === "note_delete" && waits[0].args === '{"id":0}',
  );
  const { run, round, ordinal, key } = waits[0];
  const decision = { run, round, ordinal, key, allow: true };
  const approvalStart = posts.length;
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (...args) => {
    const response = await originalFetch(...args);
    if (severBody && response.url.endsWith("/decisions")) {
      const reader = response.clone().body!.getReader();
      const { value } = await reader.read();
      const cut = severBody;
      severBody = null;
      cut();
      void reader.cancel().catch(() => undefined);
      assert.equal(response.status, 200);
      assert.equal(new TextDecoder().decode(value), '"Ap');
    }
    return response;
  };
  dropAnswer = "body";
  try {
    const ruled = await client.decide(decision);
    check("a lost approval body returns the committed receipt",
      dropped === 2 && ruled.status === 200 && ruled.committed === true && ruled.body === "Approved" && client.position === 2);
  } finally {
    globalThis.fetch = originalFetch;
  }
  await until("the first answer", () => state?.status === "answered");
  const forkAt = assistant(state)!.at;
  const pinned = await transcript();

  // The place unloads under the open stream, and the stream lives on.
  const opened = streamsOpened;
  const before = downs;
  await until("the place to unload", () => downs > before);
  await new Promise((r) => setTimeout(r, 500));
  check("the stream outlives the unload", streamsOpened === opened && state?.live === true);

  // A later answer is drafted; the committed row replaces the draft.
  drafts.length = 0;
  check("a second send", (await client.send("Thanks.", "k2")).status === 202);
  await until("the second answer", () => state?.status === "answered" && state.draft === null && assistant(state)?.at !== undefined && drafts.length > 2);
  const approvalPosts = posts.slice(approvalStart);
  const [original, replay, successor] = approvalPosts;
  check("approval replay kept its credential, bytes, stream, and position",
    approvalPosts.length === 3 && original.path === "/sessions/0/decisions" &&
    replay.path === original.path && original.credential === `Bearer ${me}` &&
    original.credential === replay.credential && original.body === JSON.stringify(decision) &&
    original.body === replay.body && original.key === `"${client.stream}.1"` && original.key === replay.key &&
    successor.path === "/sessions/0/messages" && successor.key === `"${client.stream}.2"`);
  const secondRows = [...(await transcript())].sort(([a], [b]) => a - b)
    .map(([, row]) => JSON.parse(row))
    .filter((row) =>
      ("ToolEvent" in row && row.ToolEvent[0] === "c4") ||
      ("Line" in row && row.Line[0] === "user" && row.Line[1] === "Thanks."));
  assert.equal(secondRows.length, 2);
  assert.deepEqual(secondRows[0], { ToolEvent: ["c4", "note_delete", "deleted note 0", false] });
  assert.deepEqual(secondRows[1], { Line: ["user", "Thanks."] });
  const assistantCalls = [...(await transcript())].map(([, row]) => JSON.parse(row))
    .filter((row) => "SettledAssistantEvent" in row);
  check("live transcript exposes assistant tool names and bounded args",
    assistantCalls.some((row) => row.SettledAssistantEvent[1].some((c: { name: string; args: string }) =>
      c.name === "note_delete" && c.args === '{"id":0}')));
  const second = assistant(state)!;
  const answerText = "Line" in second.line ? second.line.Line[1] : "";
  check("every draft is a slice of the answer",
    drafts.filter((d) => d.text !== "running tool").every((d) => answerText.slice(d.offset, d.offset + d.text.length) === d.text) &&
    drafts.some((d) => d.text.length > 0 && d.text !== "running tool"));

  // Cut the stream mid-answer: the client reconnects, and the new image replaces the old.
  drafts.length = 0;
  check("a third send", (await client.send("And the notes?", "k3")).status === 202);
  await until("a draft to start", () => drafts.some((d) => d.text !== "running tool" && d.text.length > 0));
  const cutAt = streamsOpened;
  for (const s of streams) s.destroy();
  await until("the reconnect", () => streamsOpened > cutAt && state?.live === true);
  await until("the third answer", () => state?.status === "answered" && state.draft === null && (assistant(state)?.at ?? 0) > second.at);

  // Page back to the start through a temporary refusal from the server.
  busyHistory = true;
  while (await client.loadOlder());
  check("history retries a 503", history503s === 1);
  const whole = await transcript();
  check("the client holds what a fresh reader sees", flat(held(state!)) === flat(whole));
  check("each message ran once", users(whole) === 3);

  // A Reset drops earlier pages: after a reconnect only the tail is held, until paged again.
  const resetAt = streamsOpened;
  for (const s of streams) s.destroy();
  await until("the reset", () => streamsOpened > resetAt && state?.live === true);
  check("a reset keeps only the new image", (state?.rows.length ?? 0) <= 4 && state!.older);
  while (await client.loadOlder());
  check("paging after a reset rebuilds the transcript", flat(held(state!)) === flat(await transcript()));
  // Branch twice at the first answer, then fork a child from red's own answer.
  const red = await client.fork(forkAt, "red");
  const blue = await client.fork(forkAt, "blue");
  assert.equal(await client.fork(forkAt, "red"), red);

  type Line = ["user" | "assistant", string];
  const branchLines = (rows: Map<number, string>) => [...rows].sort(([a], [b]) => a - b)
    .filter(([at]) => at > forkAt).map(([, row]) => JSON.parse(row).Line);
  const prefix = (rows: Map<number, string>) => new Map([...rows].filter(([at]) => at > 0 && at <= forkAt));
  const checkBranch = async (id: number, suffix: Line[]) => {
    const rows = await transcript(id);
    assert.equal(flat(prefix(rows)), flat(prefix(pinned)));
    assert.deepEqual(branchLines(rows), suffix);
  };
  const branchTurn = async (id: number, text: string, key: string, answer: string, fork = false) => {
    let image: State | null = null;
    forkClient = new Client({ base, session: id, credential: me, tail: 1, page: 2, onChange(s) { image = s; } });
    forkClient.start();
    try {
      await until("the selected branch image", () => image?.live === true);
      const before = assistant(image)?.at ?? forkAt;
      assert.equal((await forkClient.send(text, key)).status, 202);
      await until("the selected branch answer", () =>
        image?.status === "answered" && (assistant(image)?.at ?? 0) > before);
      assert.deepEqual(assistant(image)?.line, { Line: ["assistant", answer] });
      while (await forkClient.loadOlder());
      assert.equal(flat(held(image!)), flat(await transcript(id)));
      if (fork) {
        const cut = assistant(image)!.at;
        return { cut, id: await forkClient.fork(cut, "leaf") };
      }
    } finally {
      forkClient.stop();
    }
  };

  const redSuffix: Line[] = [["user", "my color is red"], ["assistant", "noted"]];
  const blueSuffix: Line[] = [["user", "my color is blue"], ["assistant", "noted"]];
  const { id: leaf, cut: cut2 } = (await branchTurn(red, "my color is red", "red-fact", "noted", true))!;
  await branchTurn(blue, "my color is blue", "blue-fact", "noted");
  await checkBranch(red, redSuffix);
  await checkBranch(blue, blueSuffix);
  await branchTurn(blue, "which?", "blue-resume", "blue");
  blueSuffix.push(["user", "which?"], ["assistant", "blue"]);
  await checkBranch(red, redSuffix);
  await checkBranch(blue, blueSuffix);
  await branchTurn(red, "which?", "red-resume", "red");
  await checkBranch(leaf, redSuffix);
  redSuffix.push(["user", "which?"], ["assistant", "red"]);
  await checkBranch(red, redSuffix);
  await checkBranch(blue, blueSuffix);
  await branchTurn(leaf, "which?", "leaf-resume", "red");
  await checkBranch(leaf, redSuffix);
  await checkBranch(red, redSuffix);
  await checkBranch(blue, blueSuffix);
  console.log("ok saved branch IDs select independent transcripts and prompts");

  const fresh = new Client({ base, session: 0, credential: me, onChange() {} });
  const edges = await fresh.tree();
  assert.deepEqual(edges.sort((a, b) => a.child - b.child), [
    { parent: 0, cut: forkAt, child: red }, { parent: 0, cut: forkAt, child: blue },
    { parent: red, cut: cut2, child: leaf },
  ]);
  const guest = credential();
  const privateRoot = await fetch(`${base}/sessions`, {
    method: "POST", body: "private", headers: { Authorization: `Bearer ${guest}` },
  });
  assert.equal(privateRoot.status, 201);
  const privateId = await privateRoot.json();

  // The private root fills the scripted gateway's fifth catalog slot.
  const post = (path: string, body: string, who = me) => fetch(`${base}/sessions${path}`, {
    method: "POST", body, headers: { Authorization: `Bearer ${who}` },
  });
  const newFork = JSON.stringify({ key: "extra-fork", cut: forkAt });
  for (const response of [await post("", "extra"), await post("/0/forks", newFork)]) {
    assert.equal(response.status, 409);
    assert.equal(response.headers.get("content-type"), "application/json");
    assert.equal(response.headers.get("retry-after"), null);
    assert.deepEqual(await response.json(), { error: "catalog_full" });
  }
  const denied = await post("/0/forks", newFork, guest);
  assert.equal(denied.status, 403);
  assert.equal(await denied.text(), "");
  const createReplay = await post("", "k0");
  assert.equal(createReplay.status, 201);
  assert.equal(await createReplay.json(), 0);
  assert.equal(await fresh.fork(forkAt, "red"), red);
  console.log("ok catalog limit preserves replay and fork access checks");

  assert.deepEqual((await fresh.tree()).sort((a, b) => a.child - b.child), edges);
  assert.equal((await fetch(`${base}/sessions/${privateId}/tree`, {
    headers: { Authorization: `Bearer ${me}` },
  })).status, 403);
  const parents = new Set(edges.map(edge => edge.parent));
  const selected = edges.find(edge => edge.parent !== 0 && !parents.has(edge.child))!.child;
  const beforeRoot = flat(await transcript());
  await branchTurn(selected, "continue", "leaf-continue", "red");
  await checkBranch(selected, [...redSuffix, ["user", "continue"], ["assistant", "red"]]);
  await checkBranch(red, redSuffix);
  await checkBranch(blue, blueSuffix);
  assert.equal(flat(await transcript()), beforeRoot);
  console.log("ok fresh client discovers and continues the private fork tree");

  // Observe each draft before allowing the scripted model to publish the next.
  unicodePreview = true;
  const beforeUnicode = streamsOpened;
  for (const stream of streams) stream.destroy();
  await until("Unicode stream", () => streamsOpened > beforeUnicode && state?.live === true);
  const unicodeStart = assistant(state)!.at;
  const unicodeText = "A界🙂x tail";
  assert.equal((await client.send("unicode preview", "unicode")).status, 202);
  await until("the Unicode model's thinking image", () => state?.status === "thinking");
  await command("preview-next");
  await until("split CJK preview", () => state?.draft?.text === "A界");
  assert.equal(state!.draft!.offset, 0);
  await command("preview-next");
  await until("split emoji delta", () => state?.draft?.text === "A界🙂");
  assert.equal(new TextEncoder().encode(state!.draft!.text).length, 8);
  await command("preview-next");
  await until("dropped Unicode delta", () => droppedPreview);
  const beforeGap = streamsOpened;
  await command("preview-next");
  await until("image after the gap", () =>
    streamsOpened > beforeGap && state?.live === true && state.draft?.text === unicodeText);
  assert.deepEqual(previewOffsets, [4, 8, 9]);
  await command("preview-next");
  await until("committed Unicode answer", () =>
    state?.status === "answered" && state.draft === null && (assistant(state)?.at ?? 0) > unicodeStart);
  assert.deepEqual(assistant(state)?.line, { Line: ["assistant", unicodeText] });
  unicodePreview = false;
  while (await client.loadOlder());
  assert.equal(flat(held(state!)), flat(await transcript()));
  console.log("ok split UTF-8 previews recover from a missing delta and commit literal U+2028");

  async function settleRelease(decision: ReleaseDecision, expected: string) {
    const previous = assistant(state)!.at;
    check("sent a release request", (await client.send("File an example release.", `release-${previous}`)).status === 202);
    await until("a parked release", () => state?.status === "waiting");
    const proposals = await client.releases();
    check("lists the filed proposal", proposals.length === 1 && proposals[0].proposal.summary === "Update the example source");
    const settled = await client.settle(proposals[0].id, decision);
    check("settles the proposal", settled.status === 200 && settled.body === "Recorded");
    await until("the release result", () => state?.status === "answered" && (assistant(state)?.at ?? 0) > previous);
    const line = assistant(state)!.line;
    check(`tool result: ${expected}`, "Line" in line && line.Line[1] === expected);
    check("settled proposal is absent from the list", (await client.releases()).length === 0);
  }
  await settleRelease("Publish", "approved, not deployed");
  await settleRelease({ Reject: "try another source change" }, "try another source change");

  // A failing tool call surfaces ToolEvent with error: true and tool name on the live stream.
  const beforeFail = assistant(state)!.at;
  check("sent a failing tool request", (await client.send("fail tool", "fail-tool")).status === 202);
  await until("failing tool answer", () =>
    state?.status === "answered" && (assistant(state)?.at ?? 0) > beforeFail);
  check("failed tool surfaces ToolEvent with error=true",
    state!.rows.some((r) => "ToolEvent" in r.line &&
      r.line.ToolEvent[0] === "fail-c1" &&
      r.line.ToolEvent[1] === "note_add" &&
      r.line.ToolEvent[3] === true));

  // Remove the run owner's read access while their draft is visible.
  drafts.length = 0;
  check("a final send", (await client.send("This draft will lose its reader.", "k4")).status === 202);
  await until("a draft before revocation", () => drafts.some((d) => d.text.length > 0));
  await command("revoke");
  await until("revocation clears the client", () => state?.eventError?.status === 403);
  assert.equal(state!.live, false);
  assert.deepEqual(state!.rows, []);
  assert.equal(state!.draft, null);
  assert.equal(state!.status, "");
  const refused = await fetch(`${base}/sessions/0/history?before=3&lines=2`, { headers: { Authorization: `Bearer ${me}` } });
  check("revoked history and client stay empty", refused.status === 403 && !(await client.loadOlder()));
  console.log("PASS");
  close();
} catch (e) {
  console.error(`FAIL ${(e as Error).message}`);
  close();
  process.exitCode = 1;
}
