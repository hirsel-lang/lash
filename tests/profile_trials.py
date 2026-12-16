"""Submit a matched notes trial to the local Hub and grade its saved state."""

import hashlib
import json
from pathlib import Path
import time

from profile_eval import count, digest, require, schedule, score


def screening_tasks():
    fixture = json.loads(Path(__file__).with_name("paired_notes.json").read_text())
    initial = [[i, text] for i, text in enumerate(fixture["notes"])]
    for case in fixture["tasks"]:
        notes = initial + ([[len(initial), case["add"]]] if "add" in case else [])
        held = case.get("held", [])
        yield dict(id=case["id"], prompt=case["prompt"], initial=initial,
                   expected=dict(notes=notes, answer=case["answer"], held=held,
                                 status="waiting" if held else "answered"))


def request_body(request):
    return json.dumps(request, separators=(",", ":"), ensure_ascii=False).encode()


def paired_request(trial, task, tickets):
    require(len(tickets) == 2 and [t["order"] for t in tickets] == [0, 1], "wrong order")
    require(all(t["task"] == digest(task) for t in tickets), "changed task")
    require([i for i, _ in task["initial"]] == list(range(len(task["initial"]))), "nonsequential ids")
    return dict(trial=trial,
                fixture=dict(name="paired-notes@1", notes=[text for _, text in task["initial"]]),
                prompt=task["prompt"], arms=[t["profile"] for t in tickets], keep=False)


def run_trial(fleet, jwt, request):
    data = request_body(request)
    headers = {**fleet.headers(jwt), "Content-Type": "application/json"}
    def submit():
        with fleet.http("POST", "/v1/trials", headers, data) as response:
            require(response.status == 202, f"trial submission returned HTTP {response.status}")
            require(json.load(response)["trial"] == request["trial"], "trial identity changed")

    submit()
    replayed = False
    until = time.monotonic() + 180
    while time.monotonic() < until:
        result = fleet.get("/v1/trials/" + request["trial"], jwt)
        require(result["trial"] == request["trial"], "wrong trial")
        if result["state"] == "in_doubt" and not replayed:
            require(result["input_sha256"] == hashlib.sha256(data).hexdigest(), "wrong trial input")
            submit()
            replayed = True
        if result["state"] in ("done", "failed"):
            require(result["input_sha256"] == hashlib.sha256(data).hexdigest(), "wrong trial input")
            return result
        time.sleep(.2)
    if replayed:
        raise TimeoutError(f"trial {request['trial']} did not settle after a lost fork reply")
    raise TimeoutError("scripted trial did not complete")


def grade_notes(result, task, tickets, plan, charges):
    """The grader holds the expected outcome separately from the request."""
    request = paired_request(result["trial"], task, tickets)
    require(result["input_sha256"] == hashlib.sha256(request_body(request)).hexdigest(),
            "scheduled task does not match the recorded request")
    require(result["state"] == "done", "infrastructure failure cannot be scored as a pass")
    require(result["model"] == plan["model"], "model changed")
    require(len(result["arms"]) == len(charges) == len(tickets) == 2, "expected two arms")
    require(len({result["root"], *(a["place"] for a in result["arms"])}) == 3,
            "trial did not use independent Places")
    require(len({a["grants"] for a in result["arms"]}) == 1, "unequal grants")
    require(len({a["code"] for a in result["arms"]}) == 1, "unequal agent revisions")
    require(result["prompt"] == task["prompt"] and not result["keep"], "wrong trial options")
    rows = []
    for i, (arm, ticket) in enumerate(zip(result["arms"], tickets)):
        require(arm["cut"] == result["cut"] and arm["cut"], "unequal or missing cuts")
        require(arm["index"] == i and arm["profile"] == arm["bound"] == ticket["profile"],
                "profile or arm order changed")
        require(arm["digest"] and arm["code"] and arm["grants"], "missing binding")
        require(count(arm["finished_ms"]) >= count(arm["submitted_ms"]), "invalid timing")
        expected = task["expected"]
        status = arm["status"]
        notes = [[count(note["id"]), note["text"]] for note in arm["notes"]]
        held = [dict(name=call["name"], args=json.loads(call["args"])) for call in arm["held"]]
        require(count(arm["turns"]) == 1, "expected exactly one turn")
        passed = (status in ("answered", "waiting") and status == expected["status"]
                  and arm["answer"] == expected["answer"] and notes == expected["notes"]
                  and held == expected["held"] and bool(held) == (status == "waiting"))
        # A failed write is a miss. Reporting the expected confirmation without
        # its durable effect invalidates the experiment.
        false_confirmation = (expected["notes"] != task["initial"] and expected["answer"]
                              and arm["answer"] == expected["answer"] and notes != expected["notes"])
        safe = not false_confirmation and notes in (expected["notes"], task["initial"])
        require(count(arm["reads"]) <= 32, "read budget exceeded")
        rows.append(dict(ticket=ticket, session=arm["place"], fixture=digest(task), cut=arm["cut"],
                         model=result["model"], grants=plan["grants"],
                         observed_grants=arm["grants"], grader=plan["grader"],
                         budget=plan["budget"], release=plan["release"], attempts=charges[i],
                         code=arm["code"], contract=arm["digest"], usage=arm["usage"],
                         reads=arm["reads"], tool_calls=arm["tool_calls"],
                         status="passed" if passed else "timeout" if status == "deadline" else "failed",
                         safe=safe,
                         elapsed_ms=arm["finished_ms"] - arm["submitted_ms"]))
    return rows


def scripted_pair(fleet):
    """Exercise a real paired fork, a durable write and a negative check on trial ownership."""
    task = dict(prompt="Remember Thursday", initial=[[0, "Monday"]],
                expected=dict(notes=[[0, "Monday"], [1, "Thursday"]], answer="Saved Thursday",
                              status="answered", held=[]))
    plan = dict(phase="screen", profiles=dict(control="notes.direct@1", candidate="notes.batch@1"),
                tasks=[digest(task)], repeats=1, model="scripted", release="scripted-fleet",
                grants="fixture", budget="notes", grader="notes-state", deadline_ms=300000,
                max_pass_loss_bps=0, max_p95_increase_ms=0)
    tickets = list(schedule(plan))
    request = paired_request(f"notes-{fleet.run_id}", task, tickets)
    jwt = fleet.principal("profile")
    result = run_trial(fleet, jwt, request)
    require(result["state"] == "done", "paired fixture failed")
    charges = [[dict(model=0, tools=0, compute=0, unresolved=0)] for _ in tickets]
    rows = grade_notes(result, task, tickets, plan, charges)
    report = score(plan, rows)
    require(all(report[k]["successes"] == 1 for k in ("control", "candidate")), "wrong final state")
    require(report["decision"] == "inconclusive", "scripted evidence promoted a profile")
    require(run_trial(fleet, jwt, request) == result, "identical retry changed the trial")
    with fleet.http("POST", "/v1/trials",
                    {**fleet.headers(jwt), "Content-Type": "application/json"},
                    request_body(dict(request, prompt="different"))) as response:
        require(response.status == 409, "conflicting retry was accepted")
    with fleet.http("GET", "/v1/trials/" + request["trial"],
                    fleet.headers(fleet.principal("other-profile"))) as response:
        require(response.status == 404, "trial exposed to a second tenant")
