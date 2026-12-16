"""Run one focused check, preserving its report for diagnosis."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

JOBS = "hirsel.ai/lash@1/laws/test_"
CHECKS = {
    "budget": ("notes", "local/notes@1/main/test_read_budget_domain", "held"),
    "protocol": ("harness", JOBS + "job_protocol_closes", "closed"),
    "reopen": ("harness", JOBS + "background_job_reopen_at_ticket", "conforms"),
    "deadline": ("harness", JOBS + "background_job_deadline_turns_to_cleanup", "conforms"),
    "capacity": ("harness", JOBS + "background_job_answer_over_capacity_polls_and_never_recreates", "conforms"),
    "transport": ("harness", "hirsel.ai/lash@1/provider/test_create_is_sent_once_and_doubted_after_send", None),
}
CHECKS["replay"] = CHECKS["transport"]
CHECKS["eval-budget"] = (*CHECKS["budget"][:2], None)
CHECKS["eval-protocol"] = (*CHECKS["protocol"][:2], None)
WITNESSES = {"lost reply", "answer after repoll", "cancelled", "late charge only"}
SEEDS = 16


def verify(name, rows):
    _, definition, strength = CHECKS[name]
    engine = "eval" if name.startswith("eval-") else "cranelift"
    seeds = list(range(SEEDS)) if name == "transport" else [None]
    if [row.get("seed") for row in rows] != seeds:
        raise ValueError(f"{name}: wrong tests or seeds")
    for row in rows:
        if (row["definition"] != definition or row["engine"] != engine
                or row["source"] != "executed" or row["passed"] is not True
                or row.get("incomplete") or row.get("timed_out")):
            raise ValueError(f"{name}: missing fresh pass")
        if not strength:
            continue
        law, = row["laws"]
        if row["law_strength"] != strength or law["class"] != strength:
            raise ValueError(f"{name}: expected {strength}")
        counts = law["numbers"]
        if strength == "held" and counts != [272, 0]:
            raise ValueError("expected every read-budget pair and no discards")
        if strength == "closed":
            if len(counts) != 3 or min(counts) <= 0:
                raise ValueError("empty protocol exploration")
            for label in WITNESSES:
                if law["witnessed"].get(label, 0) <= 0:
                    raise ValueError(f"missing witness for {label}")
        if strength == "conforms" and (len(counts) != 1 or counts[0] < 2):
            raise ValueError("expected provider and accounting observations")
        print(definition, strength, counts, law["witnessed"])
    if not strength:
        print(name, definition, len(rows), "executed")


def run(name, out):
    package, definition, strength = CHECKS[name]
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    report = out / (name + ".json")
    command = ["hirsel", "test", package, "--frozen", "--rerun", "--json", "--exact", definition]
    if name.startswith("eval-"):
        command += ["--backend", "eval"]
    else:
        # These single-test Place builds spend most of their time compiling
        # Runner. Give the compiler two workers without grouping the tests.
        jobs = "2" if strength == "conforms" else "1"
        command += ["--backend", "cranelift", "--no-cache-write", "-j", jobs]
    if strength:
        command += ["--laws", "--coverage-runs", "--coverage-out", out / (name + ".coverage")]
    elif name == "transport":
        command += ["--sim", "--seeds", str(SEEDS)]
    elif name == "replay":
        command += ["--replay"]
    if name in ("budget", "protocol", "transport"):
        command += ["--debug"]
    print("Writing", report, flush=True)
    with report.open("w") as stream:
        status = subprocess.run(command, stdout=stream).returncode
    try:
        result = json.loads(report.read_text())
    except json.JSONDecodeError:
        print(f"{name}: hirsel exited {status} without a complete JSON report at {report}",
              file=sys.stderr)
        raise SystemExit(status or 1) from None
    if status:
        for diagnostic in result.get("diagnostics", []):
            print(diagnostic["message"], file=sys.stderr)
        for row in (result.get("result") or {}).get("tests", []):
            if not row.get("passed"):
                for key in ("failure", "repro", "replay", "tape_unrecorded", "tape_release"):
                    if key in row:
                        print(key, row[key], file=sys.stderr)
        raise SystemExit(status)
    verify(name, result["result"]["tests"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("check", choices=CHECKS)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    run(args.check, args.directory)
