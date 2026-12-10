#!/usr/bin/env python3
"""Assign a newly registered Lash Hub to its local Fleet founder."""

import argparse
import json
import os
from pathlib import Path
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


def place_hub(hirsel, context, operation, place):
    opened = get(hirsel, context, "op", "get", operation)
    target = opened["target"]
    if opened["operation"]["id"] != operation or target["group"] != "lash-hub":
        raise RuntimeError("the pinned operation does not name this Lash Hub")
    if opened["outcome"].get("effect") != "awaiting_store" or target["kind"] != "local":
        raise RuntimeError("the pinned local Lash Hub has not reached Store acceptance")

    host = get(hirsel, context, "host", "show")
    authority = target["authority"]
    if any(host["target"].get(key) != target[key] for key in ("authority", "kind", "state")):
        raise RuntimeError("Fleet inventory and deploy operation pin different hosts")
    if host["result"]["node"] != "1" or not host["result"]["journal_ready"]:
        raise RuntimeError("the pinned host is not a ready single-box Fleet founder")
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", help="pinned Lash Hub deploy operation at awaiting_store")
    parser.add_argument("--context", required=True, help="authenticated local operator context")
    parser.add_argument("--place", required=True, type=int, help="unassigned Fleet Place number")
    parser.add_argument("--hirsel", default=os.environ.get("HIRSEL", "hirsel"))
    args = parser.parse_args()
    if not 0 < args.place < 2**64:
        parser.error("--place must be a positive u64")
    try:
        receipt = place_hub(args.hirsel, args.context, args.operation, args.place)
    except (RuntimeError, OSError, ValueError, KeyError, struct.error, subprocess.SubprocessError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(receipt))


if __name__ == "__main__":
    main()
