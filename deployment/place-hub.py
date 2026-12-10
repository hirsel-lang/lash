#!/usr/bin/env python3
"""Place the Lash Hub or retain its session class history on a local Fleet."""

import argparse
import io
import json
import os
from pathlib import Path
import secrets
import socket
import struct
import subprocess
from uuid import uuid4


def get(hirsel, context, *command):
    result = subprocess.run([hirsel, *command, "--context", context, "--json"],
                            capture_output=True, timeout=15, check=False)
    if result.returncode:
        raise RuntimeError(f"hirsel {' '.join(command[:2])} exited {result.returncode}")
    return json.loads(result.stdout)


def field(data):
    return struct.pack("<I", len(data)) + data


def exchange(path, body):
    with socket.socket(socket.AF_UNIX) as peer:
        peer.settimeout(15)
        peer.connect(str(path))
        peer.sendall(field(body))
        with peer.makefile("rb") as response:
            length, = struct.unpack("<I", response.read(4))
            if length > 65536:
                raise RuntimeError("placement reply exceeds 64 KiB")
            reply = response.read(length)
            if len(reply) != length:
                raise RuntimeError("incomplete placement reply")
            return reply


def pinned_hub(hirsel, context, operation):
    opened = get(hirsel, context, "op", "get", operation)
    target = opened["target"]
    if opened["operation"]["id"] != operation or target["group"] != "lash-hub":
        raise RuntimeError("the pinned operation does not name this Lash Hub")
    if target["kind"] != "local":
        raise RuntimeError("the Lash Hub requires a pinned local operator context")

    host = get(hirsel, context, "host", "show")
    authority = target["authority"]
    if any(host["target"].get(key) != target[key] for key in ("authority", "kind", "state")):
        raise RuntimeError("Fleet inventory and deploy operation pin different hosts")
    if host["result"]["node"] != "1" or not host["result"]["journal_ready"]:
        raise RuntimeError("the pinned host is not a ready single-box Fleet founder")
    return opened, target, host


def place_hub(hirsel, context, operation, place):
    opened, target, host = pinned_hub(hirsel, context, operation)
    authority = target["authority"]
    if opened["outcome"].get("effect") != "awaiting_store":
        raise RuntimeError("the pinned local Lash Hub has not reached Store acceptance")
    for row in host["result"]["assignments"]:
        if row["group"] == "lash-hub" or row["place"] == str(place):
            raise RuntimeError("the Lash Hub or requested Place already has a Fleet assignment")

    request = uuid4().bytes
    # Operator Ask 32, pinned by Ask 11. The catalog supplies the approved room,
    # affinity and scope. The one allowed node is the local founder, with no move.
    placement = (struct.pack("<I", 32) + field(request) + field(b"lash-hub")
                 + struct.pack("<QIIQ?II", place, 1, 1, 1, False, 1, 0) + field(b""))
    pinned = struct.pack("<IQQ", 11, int(authority[:16], 16), int(authority[16:], 16)) + field(placement)
    reply = exchange(Path(target["state"]) / "operator.sock", pinned)
    prefix = struct.pack("<I", 23) + field(request)
    if not reply.startswith(prefix):
        raise RuntimeError("operator returned no verdict for the placement request")
    verdict = reply[len(prefix):]
    if verdict[:4] == struct.pack("<I", 1):
        length, = struct.unpack_from("<I", verdict, 8)
        raise RuntimeError(f"Fleet placement refused: {verdict[12:12 + length].decode()}")
    kind, node, incarnation = struct.unpack("<IQQ", verdict)
    if kind != 0 or node != 1:
        raise RuntimeError("Fleet placement did not select the local founder")
    return {"authority": authority, "operation": operation, "group": "lash-hub", "place": place,
            "node": node, "incarnation": incarnation, "placement_request": request.hex()}


def retain_history(hirsel, context, operation, class_incarnation, days):
    opened, target, host = pinned_hub(hirsel, context, operation)
    if opened["result"]["phase"] != "installed":
        raise RuntimeError("the pinned Lash Hub is awaiting installation")
    status = get(hirsel, context, "status", "--group", f"lash-hub@{target['incarnation']}")
    if not any(row["param"] == "sessions" for row in status["result"]["class_rollouts"]):
        raise RuntimeError("the pinned Lash Hub has no sessions class")

    scope = (struct.pack("<I", 1) + field(b"lash-hub") + struct.pack("<Q", int(target["incarnation"]))
             + field(b"sessions") + struct.pack("<Q", class_incarnation))
    request = secrets.randbits(64)
    # Fleet OperatorAsk 10 decides a signed HorizonPolicy for this class scope.
    command = struct.pack("<I", 10) + field(scope) + struct.pack("<IIQ", 1, days, request)
    reply = io.BytesIO(exchange(Path(target["state"]) / "fleet.sock", command))

    def number(fmt):
        return struct.unpack(fmt, reply.read(struct.calcsize(fmt)))[0]

    def take_field():
        return reply.read(number("<I"))

    tag = number("<I")
    if tag != 21:
        raise RuntimeError(f"Fleet controller refused the session history policy (reply tag {tag})")
    policies = []
    for _ in range(number("<I")):
        policy_request = number("<Q")
        fleet_key = take_field()
        returned_scope = take_field()
        revision, retained_days, committed_at = struct.unpack("<QIQ", reply.read(20))
        signature = take_field()
        if fleet_key.hex() != host["result"]["fleet_key"] or returned_scope != scope or len(signature) != 64:
            raise RuntimeError("returned policy does not bind the pinned Fleet and sessions class")
        policies.append((policy_request, revision, retained_days, committed_at))
    if not policies or policies[-1][2] != days or reply.read():
        raise RuntimeError("Fleet controller returned no matching session history policy")
    policy_request, revision, _, committed_at = policies[-1]
    return {"authority": target["authority"], "operation": operation, "group": "lash-hub", "class": "sessions",
            "class_incarnation": class_incarnation, "days": days, "revision": revision,
            "policy_request": policy_request, "committed_at_ms": committed_at}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", help="pinned Lash Hub deploy operation")
    parser.add_argument("--context", required=True, help="authenticated local operator context")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--place", type=int, help="unassigned Fleet Place number at awaiting_store")
    action.add_argument("--retain-days", type=int, help="signed history retention for the installed sessions class")
    parser.add_argument("--class-incarnation", type=int, default=1, help="sessions class incarnation (1 on first install)")
    parser.add_argument("--hirsel", default=os.environ.get("HIRSEL", "hirsel"))
    args = parser.parse_args()
    if args.place is not None and not 0 < args.place < 2**64:
        parser.error("--place must be a positive u64")
    if args.retain_days is not None and not 0 < args.retain_days < 2**32:
        parser.error("--retain-days must be a positive u32")
    if not 0 < args.class_incarnation < 2**64:
        parser.error("--class-incarnation must be a positive u64")
    try:
        if args.place is not None:
            receipt = place_hub(args.hirsel, args.context, args.operation, args.place)
        else:
            receipt = retain_history(args.hirsel, args.context, args.operation, args.class_incarnation, args.retain_days)
    except (RuntimeError, OSError, ValueError, KeyError, struct.error, subprocess.SubprocessError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(receipt))


if __name__ == "__main__":
    main()
