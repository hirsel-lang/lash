#!/usr/bin/env python3
"""Run OpenWebUI laws against a local Fleet deploying Lash with --model scripted."""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import hmac
import http.client
import json
import os
import subprocess
import time
from urllib.parse import quote, urlsplit
from uuid import uuid4


TIMEOUT = 15
REMEMBER = "Remember Thursday"
SAVED = "Saved Thursday"
RECALL = "Recall"
READY = "Reply with READY and nothing else."


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def user(text):
    return {"role": "user", "content": text}


def assistant(text):
    return {"role": "assistant", "content": text}


def builtin_tools():
    return [{
        "type": "function",
        "function": {
            "name": "search_web",
            "description": "Search the web",
            "parameters": {"type": "object"},
        },
    }]


def base64url(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=")


def sign_user(subject, secret):
    claims = json.dumps({
        "iss": "open-webui", "sub": subject, "exp": int(time.time()) + 300,
    }).encode()
    body = base64url(b'{"alg":"HS256","typ":"JWT"}') + b"." + base64url(claims)
    signature = hmac.digest(secret.encode(), body, hashlib.sha256)
    return (body + b"." + base64url(signature)).decode("ascii")


@dataclass
class Completion:
    place: str
    deltas: list = field(default_factory=list)
    reasoning: list = field(default_factory=list)
    finishes: list = field(default_factory=list)
    usages: list = field(default_factory=list)
    done: bool = False
    completed_at: float = 0.0
    completed_wall_ms: int = 0
    events: list = field(default_factory=list)

    @property
    def content(self):
        return "".join(self.deltas)

    def accept(self, data):
        if data == "[DONE]":
            self.done = True
            self.completed_at = time.monotonic()
            self.completed_wall_ms = time.time_ns() // 1_000_000
            self.events.append("done")
            return
        chunk = json.loads(data)
        require("error" not in chunk, "completion reported an SSE error")
        for choice in chunk["choices"]:
            delta = choice["delta"]
            if delta.get("content"):
                self.deltas.append(delta["content"])
                self.events.append("content")
            if delta.get("reasoning_content"):
                self.reasoning.append(delta["reasoning_content"])
                self.events.append("reasoning")
            if choice.get("finish_reason"):
                self.finishes.append(choice["finish_reason"])
                self.events.append("finish")
        if chunk.get("usage") is not None:
            self.usages.append(chunk["usage"])
            self.events.append("usage")

    def check_stopped(self):
        require(self.done and self.finishes == ["stop"], "missing stop or [DONE]")


def sse_data(response):
    lines = []
    deadline = time.monotonic() + TIMEOUT
    while raw := response.readline():
        require(time.monotonic() <= deadline, "SSE deadline elapsed")
        line = raw.decode("utf-8").rstrip("\r\n")
        if not line:
            if lines:
                yield "\n".join(lines)
                lines.clear()
        elif line.startswith("data:"):
            lines.append(line[5:].removeprefix(" "))


class Fleet:
    def __init__(self, args, env=None, restart=None):
        self.args = args
        self.env = os.environ if env is None else env
        self.restart_host = restart
        self.url = urlsplit(args.url)
        require(
            self.url.scheme == "http"
            and self.url.hostname in {"127.0.0.1", "::1", "localhost"}
            and self.url.port is not None
            and self.url.path in {"", "/"}
            and self.url.username is None
            and not self.url.query
            and not self.url.fragment,
            "expected a local Fleet HTTP address with an explicit port",
        )
        self.bearer = self.env["LASH_GATEWAY_TOKEN"]
        self.jwt_secret = self.env["LASH_OPENWEBUI_JWT_SECRET"]
        self.run_id = uuid4().hex

    def principal(self, label):
        return sign_user(f"fleet-law-{self.run_id}-{label}", self.jwt_secret)

    def redact(self, text):
        return text.replace(self.bearer, "[redacted]").replace(self.jwt_secret, "[redacted]")

    def headers(self, jwt):
        headers = {"Authorization": f"Bearer {self.bearer}"}
        if jwt is not None:
            headers["X-OpenWebUI-User-Jwt"] = jwt
        return headers

    @contextmanager
    def http(self, method, path, headers=None, body=None, chunked=False):
        conn = http.client.HTTPConnection(self.url.hostname, self.url.port, timeout=TIMEOUT)
        try:
            conn.request(method, path, body=body, headers=headers or {}, encode_chunked=chunked)
            with conn.getresponse() as response:
                yield response
        finally:
            conn.close()

    def get(self, path, jwt, status=200):
        with self.http("GET", path, self.headers(jwt)) as response:
            require(response.status == status, f"GET {path} returned {response.status}, wanted {status}")
            return json.load(response) if status == 200 else None

    @contextmanager
    def stream(self, jwt, chat, messages, *, tools=False, chunked=False, model="scripted", message=None, task=None):
        payload = {"model": model, "stream": True, "messages": messages}
        if tools:
            payload.update({
                "tools": builtin_tools(),
                "tool_choice": "auto",
                "stream_options": {"include_usage": True},
                "metadata": {"chat_id": chat},
            })
        body = json.dumps(payload).encode()
        if chunked:
            middle = len(body) // 2
            body = iter((body[:middle], body[middle:]))
        headers = self.headers(jwt)
        headers.update({
            "Content-Type": "application/json",
            "X-OpenWebUI-Chat-Id": chat,
            "X-OpenWebUI-Message-Id": message or uuid4().hex,
        })
        if task is not None:
            headers["X-OpenWebUI-Task"] = task
        with self.http("POST", "/v1/chat/completions", headers, body, chunked) as response:
            require(response.status == 200, f"streaming chat returned HTTP {response.status}, wanted 200")
            require(
                response.headers.get_content_type() == "text/event-stream",
                "streaming chat did not return text/event-stream",
            )
            place = response.headers.get("X-Lash-Session")
            require(place, "completion has no session Place key in X-Lash-Session")
            seen = Completion(place)
            yield seen, sse_data(response)

    def complete(self, jwt, chat, messages, **options):
        with self.stream(jwt, chat, messages, **options) as (seen, data):
            consume(seen, data)
            return seen

    def operator_output(self, *args):
        command = [self.args.hirsel, *args, "--context", self.args.context, "--json"]
        result = subprocess.run(command, env=self.env, capture_output=True, timeout=TIMEOUT, check=False)
        require(result.returncode == 0, f"operator command {' '.join(args)} exited {result.returncode}")
        return result.stdout

    def operator(self, *args):
        return json.loads(self.operator_output(*args))["result"]

    def lifecycle(self, place):
        records = [json.loads(line) for line in self.operator_output("logs", "--group", place).splitlines()]
        return [r["payload"] for r in records if r["kind"] == "event" and r["subject"]["group"] == place]

    def current_assignments(self, place):
        return [row for row in self.operator("host", "show")["assignments"] if row["group"] == place and row["current"]]

    def assignment(self, place):
        matches = self.current_assignments(place)
        require(len(matches) == 1, f"expected one current Fleet assignment for Place {place}")
        require(place != self.args.hub, "completion named the Hub instead of a session")
        return matches[0]

    def session_path(self, place, action):
        return f"/sessions/{quote(place, safe='')}/{action}"

    def history(self, jwt, place):
        page = self.get(self.session_path(place, "history?before=64&lines=64"), jwt)
        rows = []
        for row in page["rows"]:
            line = row["line"]
            if "Line" in line:
                rows.append((row["at"], tuple(line["Line"])))
            elif "SettledAssistantEvent" in line:
                rows.append((row["at"], ("assistant", line["SettledAssistantEvent"][0])))
            elif "AssistantEvent" in line:
                rows.append((row["at"], ("assistant", line["AssistantEvent"][0])))
            elif "ToolEvent" in line:
                rows.append((row["at"], ("tool", line["ToolEvent"][1] or line["ToolEvent"][0])))
        return rows

    def restart(self):
        before = self.operator("status", "--group", self.args.hub, "--ready")
        if self.restart_host is not None:
            self.restart_host()
        else:
            action = subprocess.run([self.args.restart_command], env=self.env, capture_output=True, timeout=60, check=False)
            require(action.returncode == 0, f"scratch Fleet restart exited {action.returncode}")
        after = self.operator("status", "--group", self.args.hub, "--ready")
        require(before["store_id"] and before["store_id"] == after["store_id"], "restart changed the Hub Store")
        require(before["generation"] != after["generation"], "Hub serving generation did not change")


def consume(seen, data):
    for event in data:
        seen.accept(event)
        if seen.done:
            break
    seen.check_stopped()


def turns(history):
    return [(role, text) for _, (role, text) in history if role in {"user", "assistant"}]


def tool_completion(fleet, jwt, chat, *, model="scripted"):
    seen = fleet.complete(jwt, chat, [user(REMEMBER)], tools=True, model=model)
    require(seen.content == SAVED, f"note-add answer was {seen.content!r}")
    require(len(seen.deltas) >= 2, "assistant content was not incremental")
    reasoning = "".join(seen.reasoning)
    require("note_add" in reasoning and "added note 0" in reasoning, "missing actual note_add tool progress")
    require(seen.events.index("reasoning") < seen.events.index("content"), "tool progress arrived after the answer")
    require(len(seen.usages) == 1 and seen.usages[0]["total_tokens"] == 30, "missing exact turn usage")
    require(seen.events[-3:] == ["finish", "usage", "done"], "incorrect SSE final event order")
    return seen


def law_openwebui_default_tools_accepted(fleet):
    before = set(fleet.get("/sessions", None))
    seen = tool_completion(fleet, None, f"default-tools-{fleet.run_id}", model="lash/scripted")
    fleet.assignment(seen.place)
    require(seen.place not in before and set(fleet.get("/sessions", None)) == before | {seen.place},
            "bearer caller did not gain exactly one session Place")


def law_openai_finish_reason_and_provider_usage(fleet):
    jwt = fleet.principal("provider-usage")
    cases = (
        ("OpenAI length", (10, 5, 15, 0), "length"),
        ("Anthropic length", (10, 5, 15, 0), "length"),
        ("OpenAI cache", (129, 11, 140, 128), "stop"),
        ("Anthropic cache", (387, 3, 390, 120), "stop"),
        ("Mixed cache", (516, 14, 530, 248), "stop"),
    )
    owned = set()
    for prompt, expected, finish in cases:
        for streaming in (False, True):
            headers = fleet.headers(jwt)
            headers.update({"Content-Type": "application/json", "X-OpenWebUI-Chat-Id": uuid4().hex})
            body = json.dumps({"model": "scripted", "messages": [user(prompt)], "stream": streaming,
                               "stream_options": {"include_usage": True}}).encode()
            with fleet.http("POST", "/v1/chat/completions", headers, body) as response:
                require(response.status == 200, f"{prompt} returned HTTP {response.status}")
                place = response.headers.get("X-Lash-Session")
                require(place and place not in owned, f"{prompt} reused a different chat's Place")
                owned.add(place)
                if streaming:
                    seen = Completion(place)
                    for data in sse_data(response):
                        seen.accept(data)
                        if seen.done:
                            break
                    require(seen.done and seen.finishes == [finish], f"{prompt} stream finish: {seen.finishes}")
                    require(len(seen.usages) == 1, f"{prompt} omitted its usage chunk")
                    content, usage = seen.content, seen.usages[0]
                    if finish == "length":
                        require("note_add" not in "".join(seen.reasoning), "a truncated tool call was announced")
                else:
                    doc = json.load(response)
                    choice, = doc["choices"]
                    require(choice["finish_reason"] == finish, f"{prompt} JSON finish: {choice['finish_reason']}")
                    content, usage = choice["message"]["content"], doc["usage"]
            got = (usage["prompt_tokens"], usage["completion_tokens"], usage["total_tokens"],
                   usage["prompt_tokens_details"]["cached_tokens"])
            require(got == expected, f"{prompt} usage {got}, expected {expected}")
            if finish == "length":
                require(content == "Partial answer", "missing partial completion")
                history = [line for _, line in fleet.history(jwt, place)]
                require([line for line in history if line[0] in {"tool", "assistant"}]
                        == [("assistant", "Partial answer")], "a truncated tool call reached the transcript")
            require(set(fleet.get("/sessions", jwt)) == owned, "provider chat changed session ownership")


def law_multiturn_durable_session_and_restart(fleet):
    jwt = fleet.principal("restart")
    first = tool_completion(fleet, jwt, "restart")
    assignment = fleet.assignment(first.place)
    serving_session = fleet.operator("status", "--group", first.place)
    history = fleet.history(jwt, first.place)
    fleet.restart()
    second = fleet.complete(jwt, "restart", [user(REMEMBER), assistant(SAVED), user(RECALL)])
    require(second.place == first.place, "restart or continuation changed the session Place")
    require(second.content == "Thursday", "saved note disappeared on restart")
    require(fleet.assignment(second.place)["place"] == assignment["place"], "restart changed the assigned Fleet Place")
    reopened_session = fleet.operator("status", "--group", second.place)
    require(serving_session["store_id"] and reopened_session["store_id"] == serving_session["store_id"], "restart changed the session Store")
    require(fleet.get("/sessions", jwt) == [first.place], "continuation registered another session Place")
    reopened = fleet.history(jwt, second.place)
    require(reopened[:len(history)] == history, "restart changed the prior transcript")
    require(turns(reopened[len(history):]) == [("user", RECALL), ("assistant", "Thursday")],
            "continuation failed to append precisely the new user turn and its answer")


def law_edit_and_regenerate_forks_cleanly(fleet):
    jwt = fleet.principal("fork")
    first = tool_completion(fleet, jwt, "fork")
    prefix = fleet.history(jwt, first.place)
    second = fleet.complete(jwt, "fork", [user(REMEMBER), assistant(SAVED), user(RECALL)])
    require(second.place == first.place and second.content == "Thursday", "normal follow-up changed the branch")
    original = fleet.history(jwt, first.place)
    edited = fleet.complete(jwt, "fork", [user(REMEMBER), assistant(SAVED), user(READY)])
    require(edited.content == "READY", "edited branch answered with stale context")
    edit_history = fleet.history(jwt, edited.place)
    regenerated = fleet.complete(jwt, "fork", [user(REMEMBER)])
    require(regenerated.content == SAVED, "regenerated branch did not answer the original first turn")
    places = {first.place, edited.place, regenerated.place}
    require(len(places) == 3 and set(fleet.get("/sessions", jwt)) == places, "forks did not create separate Places")
    for place in places:
        fleet.assignment(place)
    require(edit_history[:len(prefix)] == prefix, "edit fork failed to copy the immutable common history")
    require(turns(edit_history[len(prefix):]) == [("user", READY), ("assistant", "READY")], "edited transcript crossed branches")
    require(fleet.history(jwt, first.place) == original, "fork rewrote the original history")
    tree = fleet.get(fleet.session_path(first.place, "tree"), jwt)
    edges = {(edge["parent"], edge["cut"], edge["child"]) for edge in tree}
    # History positions include the leading status slot. A cut is an entry position.
    edit_cut = next((at - 1 for at, row in original if row == ("user", RECALL)), None)
    regenerate_cut = next((at - 1 for at, row in edit_history if row == ("user", REMEMBER)), None)
    require(edit_cut is not None and regenerate_cut is not None, "fork history lacks the divergent user entries")
    require(edges == {(first.place, edit_cut, edited.place), (edited.place, regenerate_cut, regenerated.place)},
            "Fleet fork parent or pre-divergence cut is wrong")


def law_concurrent_tabs_no_global_lock(fleet):
    jwt = fleet.principal("concurrent")
    with fleet.stream(jwt, "slow", [user("Slow tool")]) as (slow, data):
        for event in data:
            slow.accept(event)
            if any(line.startswith("Calling clock ") for line in slow.reasoning):
                break
        require(not slow.deltas and not slow.done, "slow tool had already finished at the overlap barrier")
        require(any(line.startswith("Calling clock ") for line in slow.reasoning), "missing slow tool start barrier")
        require(fleet.get("/sessions", jwt) == [slow.place], "slow Place was not registered before the fast request")
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(consume, slow, data)
            fast = fleet.complete(jwt, "fast", [user("Fast tab")])
            pending.result(timeout=TIMEOUT)
    require(fast.completed_at < slow.completed_at, "fast chat was blocked behind the slow tool")
    clock_reply = "clock: wall clock ms "
    clock_results = [int(line.removeprefix(clock_reply).strip()) for line in slow.reasoning
                     if line.startswith(clock_reply)]
    require(len(clock_results) == 1, "missing unique slow tool result timestamp")
    require(fast.completed_wall_ms < clock_results[0], "fast chat finished after the slow tool returned")
    require(slow.place != fast.place, "concurrent chats routed to the same Place")
    require(slow.deltas[:1] == ["Slo"] and fast.deltas[:1] == ["Fas"], "first delta crossed chat streams")
    require(slow.content == "Slow tool finished" and fast.content == "Fast tab answered", "answer crossed chat streams")
    require(set(fleet.get("/sessions", jwt)) == {slow.place, fast.place}, "unexpected concurrent session ownership")
    require(fleet.assignment(slow.place)["place"] != fleet.assignment(fast.place)["place"], "chats share a Fleet Place ID")
    require(turns(fleet.history(jwt, slow.place)) == [
        ("user", "Slow tool"), ("assistant", ""), ("assistant", "Slow tool finished"),
    ], "slow Place history contains another chat")
    require(turns(fleet.history(jwt, fast.place)) == [
        ("user", "Fast tab"), ("assistant", "Fast tab answered"),
    ], "fast Place history contains another chat")


def law_same_chat_id_is_scoped_to_caller(fleet):
    alice = fleet.principal("alice")
    bob = fleet.principal("bob")
    chat_id = "same-chat-id"
    red = fleet.complete(alice, chat_id, [user("my color is red")])
    blue = fleet.complete(bob, chat_id, [user("my color is blue")])
    require(red.content == "noted" and blue.content == "noted", "scripted first turns did not complete")
    require(red.place != blue.place, "identical chat ID shared a Place across signed-in callers")
    fleet.assignment(red.place)
    fleet.assignment(blue.place)
    for jwt, own, other, color in [(alice, red.place, blue.place, "red"), (bob, blue.place, red.place, "blue")]:
        require(fleet.get("/sessions", jwt) == [own], "session listing exposed a different user")
        fleet.get(fleet.session_path(other, "history?before=64&lines=64"), jwt, status=404)
        follow = [user(f"my color is {color}"), assistant("noted"), user("which?")]
        seen = fleet.complete(jwt, chat_id, follow)
        require(seen.place == own and seen.content == color, "caller continuity crossed a Place boundary")
        require(turns(fleet.history(jwt, own)) == [(m["role"], m["content"]) for m in follow] + [("assistant", color)],
                "durable history crossed caller boundaries")


def law_midstream_disconnect_cancels_lash_run(fleet):
    jwt = fleet.principal("cancel")
    with fleet.stream(jwt, "cancel", [user("Cancel this stream")]) as (seen, data):
        for event in data:
            seen.accept(event)
            if seen.deltas:
                break
        require(seen.deltas == ["partial"] and not seen.done, "stream did not expose the blocked model's early draft")
        serving = fleet.operator("status", "--group", seen.place)
        require(serving["health"] == "Serving" and serving["generation"] and serving["store_id"],
                "missing the session's serving generation and Store before disconnect")
        disconnected_at = time.monotonic()
    deadline = disconnected_at + TIMEOUT
    while time.monotonic() < deadline:
        status = fleet.get(fleet.session_path(seen.place, "status"), jwt)
        if status["status"] == "cancelled":
            break
        require(status["status"] != "answered", "the session's in-flight run answered after disconnect")
        time.sleep(0.1)
    else:
        raise AssertionError("session did not commit a cancelled run after the socket closed")
    fleet.assignment(seen.place)
    require(turns(fleet.history(jwt, seen.place)) == [("user", "Cancel this stream")],
            "cancelled upstream produced an assistant receipt")

    # Operator status does not wake the Place. The fixture model waits 60 seconds
    # after its first delta, so a clean unload within 20 seconds requires cancellation.
    generation = serving["generation"]
    while time.monotonic() < disconnected_at + 20:
        serving_session = fleet.operator("status", "--group", seen.place)
        last_exit = serving_session["last_exit"]
        if last_exit is not None and last_exit["generation"] == generation:
            require(last_exit["status"] == {"code": 0}, "cancelled session exited without a clean stop")
        require(serving_session["generation"] == generation and serving_session["store_id"] == serving["store_id"],
                "the cancelled session restarted or changed Stores before becoming Cold")
        if serving_session["health"] == "Cold":
            # Fleet parks the same generation only after code 0 and Runner's
            # stop report. Cold status drops the volatile last_exit.
            require(any(e["kind"] == "Stopped" and e["generation"] == generation
                        for e in fleet.lifecycle(seen.place)), "missing the cancelled generation's Stopped event")
            return
        time.sleep(0.1)
    raise AssertionError("session did not unload while the scripted model would still be waiting")


def law_large_request_and_hold_approval(fleet):
    jwt = fleet.principal("approve")
    first = tool_completion(fleet, jwt, "approve")
    prompt = "Delete Thursday" + " " * (300 * 1024)
    held = fleet.complete(jwt, "approve", [user(REMEMBER), assistant(SAVED), user(prompt)], chunked=True)
    require(held.place == first.place, "large edit did not route to the existing Place")
    require("/approve" in held.content and "note_delete" in "".join(held.reasoning), "missing actionable tool approval hold")
    require(fleet.get(fleet.session_path(first.place, "status"), jwt)["status"] == "waiting",
            "the session did not record the approval hold")
    approved = fleet.complete(jwt, "approve", [user("/approve")])
    require(approved.place == first.place and approved.content == "Deleted Thursday", "approval did not settle the held run")
    history = turns(fleet.history(jwt, first.place))
    require(("user", prompt) in history, "the session did not persist the complete 300 KiB prompt")
    fleet.assignment(first.place)


def law_matched_profile_trials(fleet):
    from profile_trials import scripted_pair
    scripted_pair(fleet)


def law_resent_message_replays_its_turn(fleet):
    jwt = fleet.principal("replay")
    message = uuid4().hex
    first = fleet.complete(jwt, "replay", [user(READY)], message=message)
    require(first.content == "READY", f"first answer was {first.content!r}")
    history = fleet.history(jwt, first.place)
    require(turns(history) == [("user", READY), ("assistant", "READY")], "first turn was not recorded once")
    # OpenWebUI resends a message under its ID after a lost response; the Hub replays that turn.
    again = fleet.complete(jwt, "replay", [user(READY)], message=message)
    require(again.place == first.place and again.content == "READY", "resent message did not replay its turn")
    require(fleet.history(jwt, first.place) == history, "resent message appended another turn")
    require(fleet.get("/sessions", jwt) == [first.place], "resent message opened another session Place")
    fleet.assignment(first.place)


def law_auxiliary_task_retires_its_place(fleet):
    jwt = fleet.principal("task")
    seen = fleet.complete(jwt, "task", [user(READY)], task="title_generation")
    require(seen.content == "READY", f"auxiliary task answered {seen.content!r}")
    deadline = time.monotonic() + TIMEOUT
    while time.monotonic() < deadline:
        if seen.place not in fleet.get("/sessions", jwt) and not fleet.current_assignments(seen.place):
            break
        time.sleep(0.1)
    else:
        raise AssertionError("auxiliary task Place was not removed after its answer")
    fleet.get(fleet.session_path(seen.place, "history?before=64&lines=64"), jwt, status=404)
    chat = fleet.complete(jwt, "task", [user(READY)])
    require(chat.place != seen.place and fleet.get("/sessions", jwt) == [chat.place],
            "an auxiliary task shared the chat's session Place")


TRIAL_ARMS = ["notes.direct@1", "notes.batch@1"]


def trial_fixture():
    return [f"Invoice {n} for Acme totals {n * 7} dollars" if n % 5 == 0 else f"Meeting note {n}: agenda item {n}"
            for n in range(40)]


def post_trial(fleet, jwt, body):
    headers = {**fleet.headers(jwt), "Content-Type": "application/json"}
    with fleet.http("POST", "/v1/trials", headers, json.dumps(body).encode()) as response:
        return response.status, json.load(response) if response.status == 202 else None


def law_trial_compares_profiles_from_one_cut(fleet):
    """Both profiles answer the same prompt from one fixture commit, each bound as asked."""
    jwt = fleet.principal("trial")
    notes = trial_fixture()
    trial = f"trial-{fleet.run_id[:12]}"
    request = {"trial": trial, "fixture": {"name": "acme", "notes": notes},
               "prompt": "Trial find invoice 35", "arms": TRIAL_ARMS, "keep": False}
    with fleet.http("POST", "/v1/trials", {"Content-Type": "application/json"}, json.dumps(request).encode()) as r:
        require(r.status == 401, f"an unauthenticated trial returned {r.status}")
    status, _ = post_trial(fleet, jwt, {**request, "arms": ["notes.direct@1", "notes.unknown@1"]})
    require(status == 422, f"an unknown profile returned {status}")
    status, accepted = post_trial(fleet, jwt, request)
    require(status == 202 and accepted["trial"] == trial, f"trial submission returned {status}")

    deadline = time.monotonic() + 300
    while True:
        record = fleet.get(f"/v1/trials/{trial}", jwt)
        if record["state"] in {"done", "failed"}:
            break
        require(time.monotonic() < deadline, f"trial stuck in {record['state']}")
        time.sleep(0.5)
    require(record["state"] == "done" and record["failure"] == "", f"trial failed: {record['failure']}")
    fixture = record["fixture"]
    require(fixture["notes"] == 40 and fixture["version"] > 0 and len(fixture["digest"]) == 64,
            "the record lacks the fixture's commit")
    require(len(record["cut"]) > 0, "the record lacks the resolved cut")
    expected = "35. Invoice 35 for Acme totals 245 dollars"
    direct, batch = record["arms"]
    for arm, profile in ((direct, TRIAL_ARMS[0]), (batch, TRIAL_ARMS[1])):
        require(arm["profile"] == profile and arm["bound"] == profile, f"arm not bound to {profile}")
        require(arm["cut"] == record["cut"], f"{profile} forked from another cut")
        require([n["text"] for n in arm["notes"]] == notes and [n["id"] for n in arm["notes"]] == list(range(40)),
                f"{profile} does not hold exactly the fixture")
        require(arm["status"] == "answered" and arm["answer"] == expected,
                f"{profile} ended {arm['status']!r} with {arm['answer']!r}")
        require(arm["reads"] == 1 and arm["tool_calls"] == 1 and arm["held"] == [],
                f"{profile} spent {arm['reads']} reads over {arm['tool_calls']} calls")
        require(arm["submitted_ms"] > 0 and arm["finished_ms"] >= arm["submitted_ms"], f"{profile} lacks timing")
    require(direct["digest"] != batch["digest"] and direct["code"] == batch["code"],
            "the arms share a contract or ran different releases")
    require(direct["inherited"] == "" and batch["inherited"] == TRIAL_ARMS[0],
            "the batch arm does not record the default binding it replaced")
    require(len({record["root"], direct["place"], batch["place"]}) == 3, "the arms share a Place")

    status, again = post_trial(fleet, jwt, request)
    require(status == 202 and again["state"] == "done", "a retried trial was not answered from its record")
    require(fleet.get(f"/v1/trials/{trial}", jwt) == record, "a retried trial changed its record")
    status, _ = post_trial(fleet, jwt, {**request, "prompt": "Trial find invoice 30"})
    require(status == 409, f"a different request under a kept trial id returned {status}")
    fleet.get(f"/v1/trials/{trial}", fleet.principal("other"), status=404)


LAWS = {law.__name__: law for law in (
    law_openwebui_default_tools_accepted,
    law_multiturn_durable_session_and_restart,
    law_edit_and_regenerate_forks_cleanly,
    law_concurrent_tabs_no_global_lock,
    law_same_chat_id_is_scoped_to_caller,
    law_midstream_disconnect_cancels_lash_run,
    law_large_request_and_hold_approval,
    law_openai_finish_reason_and_provider_usage,
    law_matched_profile_trials,
    law_resent_message_replays_its_turn,
    law_auxiliary_task_retires_its_place,
    law_trial_compares_profiles_from_one_cut,
)}


def run_laws(fleet, selected):
    failures = 0
    for name in selected:
        try:
            LAWS[name](fleet)
            print(f"PASS {name}", flush=True)
        except (
            AssertionError, KeyError, TypeError, ValueError, OSError, http.client.HTTPException, subprocess.TimeoutExpired,
        ) as error:
            print(f"FAIL {name}: {fleet.redact(str(error))}", flush=True)
            failures += 1
    return int(failures != 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="local Fleet ingress, such as http://127.0.0.1:18463")
    parser.add_argument("--context", required=True, help="operator context pinned to the test Fleet")
    parser.add_argument("--hub", default="lash-hub", help="name of the deployed Hub workload")
    parser.add_argument("--hirsel", default="hirsel", help="Hirsel executable for read-only operator commands")
    parser.add_argument("--restart-command", help="executable that restarts and waits for the same scratch Fleet")
    parser.add_argument("--law", action="append", choices=tuple(LAWS), help="run a selected law (repeatable)")
    args = parser.parse_args()
    for name in ("LASH_GATEWAY_TOKEN", "LASH_OPENWEBUI_JWT_SECRET"):
        if not os.environ.get(name):
            parser.error(f"set {name} to the scripted Fleet's fixture value")
    selected = args.law or LAWS
    if not args.restart_command and "law_multiturn_durable_session_and_restart" in selected:
        parser.error("--restart-command is required for law_multiturn_durable_session_and_restart")
    return run_laws(Fleet(args), selected)


if __name__ == "__main__":
    raise SystemExit(main())
