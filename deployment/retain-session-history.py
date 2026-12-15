#!/usr/bin/env python3
"""Decide the signed history retention of the installed Lash Hub's sessions class."""

import argparse
import io
import json
import os
from pathlib import Path
import socket
import struct
import subprocess

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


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
                raise RuntimeError("policy reply exceeds 64 KiB")
            reply = response.read(length)
            if len(reply) != length:
                raise RuntimeError("incomplete policy reply")
            return reply


def retain_history(hirsel, context, operation, class_incarnation, days, request):
    opened = get(hirsel, context, "op", "get", operation)
    target = opened["target"]
    if opened["operation"]["id"] != operation or target["group"] != "lash-hub":
        raise RuntimeError("the pinned operation does not name this Lash Hub")
    if target["kind"] != "local":
        raise RuntimeError("the Lash Hub requires a pinned local operator context")
    if opened["result"]["phase"] != "installed":
        raise RuntimeError("the pinned Lash Hub is awaiting installation")
    host = get(hirsel, context, "host", "show")
    if any(host["target"].get(key) != target[key] for key in ("authority", "kind", "state")):
        raise RuntimeError("Fleet inventory and deploy operation pin different hosts")
    if host["result"]["node"] != "1" or not host["result"]["journal_ready"]:
        raise RuntimeError("the pinned host is not a ready single-box Fleet founder")
    status = get(hirsel, context, "status", "--group", f"lash-hub@{target['incarnation']}")
    if not any(row["param"] == "sessions" for row in status["result"]["class_rollouts"]):
        raise RuntimeError("the pinned Lash Hub has no sessions class")

    scope = (struct.pack("<I", 1) + field(b"lash-hub") + struct.pack("<Q", int(target["incarnation"]))
             + field(b"sessions") + struct.pack("<Q", class_incarnation))
    # Fleet OperatorAsk 10 decides a signed HorizonPolicy for this class scope.
    command = struct.pack("<I", 10) + field(scope) + struct.pack("<IIQ", 1, days, request)
    reply = io.BytesIO(exchange(Path(target["state"]) / "fleet.sock", command))

    return check_policy(reply, host["result"]["fleet_key"], scope, days, target["authority"],
                        operation, class_incarnation, request)


def check_policy(reply, fleet, scope, days, authority, operation, class_incarnation, request):
    verifier = Ed25519PublicKey.from_public_bytes(bytes.fromhex(fleet))

    def number(fmt):
        return struct.unpack(fmt, reply.read(struct.calcsize(fmt)))[0]

    def take_field():
        return reply.read(number("<I"))

    tag = number("<I")
    if tag != 21:
        raise RuntimeError(f"Fleet controller refused the session history policy (reply tag {tag})")
    policies = []
    for index in range(number("<I")):
        start = reply.tell()
        policy_request = number("<Q")
        fleet_key = take_field()
        returned_scope = take_field()
        revision, retained_days, committed_at = struct.unpack("<QIQ", reply.read(20))
        body = reply.getvalue()[start:reply.tell()]
        signature = take_field()
        if fleet_key.hex() != fleet or returned_scope != scope or len(signature) != 64:
            raise RuntimeError("returned policy does not bind the pinned Fleet and sessions class")
        try:
            verifier.verify(signature, b"hirsel fleet horizon policy v1\0" + body)
        except InvalidSignature:
            raise RuntimeError("invalid Fleet history signature") from None
        if revision != index + 1:
            raise RuntimeError("incomplete Fleet history policy chain")
        policies.append((policy_request, revision, retained_days, committed_at))
    if not policies or policies[-1][2] != days or reply.read():
        raise RuntimeError("Fleet controller returned no matching session history policy")
    policy_request, revision, _, committed_at = policies[-1]
    return {"authority": authority, "operation": operation, "group": "lash-hub", "class": "sessions",
            "class_incarnation": class_incarnation, "days": days, "revision": revision,
            "request_id": str(request), "policy_request": str(policy_request),
            "receipt": "signed_policy_prefix", "committed_at_ms": committed_at}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", help="the Lash Hub's installed deploy operation")
    parser.add_argument("--context", required=True, help="authenticated local operator context")
    parser.add_argument("--days", type=int, required=True, help="days of session history to retain")
    parser.add_argument("--class-incarnation", type=int, required=True, help="pinned sessions class incarnation")
    parser.add_argument("--request-id", type=int, required=True, help="u64, reuse only for identical retries")
    parser.add_argument("--hirsel", default=os.environ.get("HIRSEL", "hirsel"))
    args = parser.parse_args()
    if not 0 < args.days < 2**32:
        parser.error("--days must be a positive u32")
    if not 0 < args.class_incarnation < 2**64:
        parser.error("--class-incarnation must be a positive u64")
    if not 0 <= args.request_id < 2**64:
        parser.error("--request-id must be a u64")
    try:
        receipt = retain_history(args.hirsel, args.context, args.operation, args.class_incarnation,
                                 args.days, args.request_id)
    except (RuntimeError, OSError, ValueError, KeyError, struct.error, subprocess.SubprocessError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(receipt))


if __name__ == "__main__":
    main()
