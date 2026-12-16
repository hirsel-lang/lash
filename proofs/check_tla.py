"""Model-check proofs/Plan.tla with TLC and prove the check is not vacuous.

usage: python3 -B proofs/check_tla.py TLA2TOOLS_JAR

Three kinds of run, each in a fresh scratch directory (TMPDIR), one worker,
fixed fingerprint, Java heap at most 1 GiB:

1. The configured check: every Inv*/Prop*/Live* definition in Plan.tla must
   be listed in Plan.cfg, deadlock checking on, and TLC must report a
   complete search with no error and the temporal properties checked.
2. Witnesses: TLC must reach every Witness* state and take every Step*
   step; an unreachable one fails.
3. Mutants: each plants one known protocol bug in a copy of Plan.tla and
   TLC must report exactly the named property violated, so no property is
   vacuous.  Every planted edit must apply exactly once.
"""

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
SPEC = HERE / "Plan.tla"
CFG = HERE / "Plan.cfg"

JAVA = ["java", "-Xms64m", "-Xmx1g", "-XX:+UseParallelGC", "-XX:ParallelGCThreads=2", "-XX:-UsePerfData",
        "-XX:TieredStopAtLevel=1"]
TLC = ["-workers", "1", "-fp", "0", "-noGenerateSpecTE", "-cleanup"]
RUN_SECONDS = 120

# TLC exit statuses (tlc2.output.EC.ExitStatus); TLC reports a violated
# action property with the liveness status.
SUCCESS, DEADLOCK, SAFETY, LIVENESS = 0, 11, 12, 13

# (label, [(old, new)], violated property, needs fairness)
MUTANTS = [
    ("reopen resends the POST instead of doubting the attempt",
     [('''    /\\ worker' = "Idle"
    /\\ CASE durable = "Attempted" ->
              /\\ durable' = "Doubted" /\\ reopened' = TRUE /\\ PostUnknown
              /\\ UNCHANGED <<callsDerived, phase, hold>>''',
       '''    /\\ worker' = IF durable = "Attempted" THEN "Authorized" ELSE "Idle"
    /\\ CASE durable = "Attempted" ->
              /\\ UNCHANGED <<durable, reopened, charge, callsDerived, phase, hold>>''')],
     "InvSingleSend", False),
    ("worker posts without checking the attempt fence",
     [('''    /\\ worker = "Authorized"
    /\\ durable = "Attempted"
    /\\ posts' = posts + 1''',
       '''    /\\ worker = "Authorized"
    /\\ posts' = posts + 1''')],
     "PropFencedSend", False),
    ("a stale reply posts a second charge",
     [('''    /\\ outcome' = "None"
    /\\ UNCHANGED <<reserveCfg, durable, attempts, posts, sawCall, charge,
                   published, callsDerived, paused, cancelSeen,''',
       '''    /\\ outcome' = "None"
    /\\ PostUnknown
    /\\ UNCHANGED <<reserveCfg, durable, attempts, posts, sawCall,
                   published, callsDerived, paused, cancelSeen,''')],
     "InvOneCharge", False),
    ("a late completion overwrites the posted charge with its usage",
     [('''    /\\ outcome' = "None"
    /\\ UNCHANGED <<reserveCfg, durable, attempts, posts, sawCall, charge,
                   published, callsDerived, paused, cancelSeen,''',
       '''    /\\ outcome' = "None"
    /\\ reserved' = 0 /\\ known' = CompleteTokens /\\ unresolved' = 0
    /\\ unknownSpend' = FALSE /\\ chargeKind' = "Measured"
    /\\ UNCHANGED <<reserveCfg, durable, attempts, posts, sawCall, chargePostings,
                   published, callsDerived, paused, cancelSeen,''')],
     "PropChargeImmutable", False),
    ("calls are derived from a doubted attempt",
     [('''DeriveCalls ==
    /\\ durable = "Committed"''',
       '''DeriveCalls ==
    /\\ durable \\in {"Committed", "Doubted"}''')],
     "InvPublication", False),
    ("derivation ignores a cancel that reached the committed answer",
     [('''    /\\ durable = "Committed"
    /\\ ~cancelAfterCommit
    /\\ worker = "Idle"''',
       '''    /\\ durable = "Committed"
    /\\ worker = "Idle"''')],
     "PropDeriveAfterCommit", False),
    ("cancel after commit retracts the published answer",
     [('''    /\\ cancelAfterCommit' = TRUE
    /\\ UNCHANGED <<reserveCfg, durable, worker, outcome, attempts, posts,
                   sawCall, charge, published, callsDerived,''',
       '''    /\\ cancelAfterCommit' = TRUE
    /\\ published' = FALSE
    /\\ UNCHANGED <<reserveCfg, durable, worker, outcome, attempts, posts,
                   sawCall, charge, callsDerived,''')],
     "PropMonotone", False),
    ("a gated call is derived without a hold",
     [('DerivedPhase(c) == IF c \\in Gated THEN "Held" ELSE "Pending"',
       'DerivedPhase(c) == "Pending"')],
     "InvToolSafety", False),
    ("reopen re-runs a dispatched call",
     [('''IF phase[c] = "Dispatched" THEN "Doubted"''',
       '''IF phase[c] = "Dispatched" THEN "Pending"''')],
     "InvToolSafety", False),
    ("a later decision overrides the first",
     [('DecisionOpen(c) == phase[c] = "Held" /\\ hold[c] = "Open"',
       'DecisionOpen(c) == hold[c] \\in {"Open", "Approved", "Declined"}')],
     "PropDecisionFinal", False),
    ("a decision after expiry is recorded",
     [('''    /\\ IF overdue[c]
         THEN Lapse(c)''',
       '''    /\\ IF FALSE
         THEN Lapse(c)''')],
     "PropNoLateApproval", False),
    ("a stale reply never retires the worker",
     [('''StaleReply ==
    /\\ staleReplies' = staleReplies + 1
    /\\ worker' = "Idle"
    /\\ outcome' = "None"''',
       '''StaleReply ==
    /\\ staleReplies' = staleReplies
    /\\ worker' = worker
    /\\ outcome' = outcome''')],
     "LiveSettles", True),
]


def definitions(text, prefix):
    return re.findall(rf"^({prefix}\w*)\s*==", text, re.M)


def cfg_section(cfg, keyword):
    m = re.search(rf"^{keyword}\s*\n((?:[ \t]+\S.*\n)+)", cfg, re.M)
    return m.group(1).split() if m else []


def tlc(jar, work, module, cfg_text, extra=()):
    """Run TLC on work/module.tla with cfg_text; return (exit status, output)."""
    cfg = work / f"{module}.cfg"
    cfg.write_text(cfg_text)
    meta = Path(tempfile.mkdtemp(prefix="meta-", dir=work))
    cmd = [*JAVA, f"-Djava.io.tmpdir={work}", "-cp", str(jar), "tlc2.TLC", *TLC,
           "-metadir", str(meta), *extra, "-config", cfg.name, f"{module}.tla"]
    try:
        p = subprocess.run(cmd, cwd=work, capture_output=True, text=True,
                           timeout=RUN_SECONDS)
    except subprocess.TimeoutExpired:
        raise SystemExit(f"TLC timed out on {module} after {RUN_SECONDS}s")
    shutil.rmtree(meta, ignore_errors=True)
    return p.returncode, p.stdout + p.stderr


def stats(out):
    m = re.search(r"(\d+) states generated, (\d+) distinct states found, "
                  r"(\d+) states left on queue", out)
    return tuple(map(int, m.groups())) if m else None


def fail(what, out):
    sys.stderr.write(out[-3000:])
    errors = [l for l in out.splitlines() if re.search(r"Error|violated|Warning", l)]
    sys.stderr.write("\n".join(["", "TLC reported:", *errors[:20], ""]))
    raise SystemExit(f"FAIL: {what}")


def reject_noise(what, out):
    for line in out.splitlines():
        if re.search(r"\bWarning\b|\bException\b|Unknown operator|unused", line):
            fail(f"{what}: unexpected TLC output: {line.strip()}", out)


def check(jar, work):
    text = SPEC.read_text()
    cfg = CFG.read_text()
    shutil.copyfile(SPEC, work / "Plan.tla")

    invariants = definitions(text, "Inv")
    properties = definitions(text, "Prop") + definitions(text, "Live")
    witnesses = definitions(text, "Witness")
    steps = definitions(text, "Step")
    if sorted(cfg_section(cfg, "INVARIANTS")) != sorted(invariants):
        raise SystemExit(f"Plan.cfg INVARIANTS must list exactly {invariants}")
    if sorted(cfg_section(cfg, "PROPERTIES")) != sorted(properties):
        raise SystemExit(f"Plan.cfg PROPERTIES must list exactly {properties}")
    if not re.search(r"^SPECIFICATION\s+Spec\s*$", cfg, re.M):
        raise SystemExit("Plan.cfg must check SPECIFICATION Spec")
    if not re.search(r"^CHECK_DEADLOCK\s+TRUE\s*$", cfg, re.M):
        raise SystemExit("Plan.cfg must keep deadlock checking on")
    if not witnesses or not steps:
        raise SystemExit("Plan.tla must define Witness* and Step* reachability checks")
    targeted = {m[2] for m in MUTANTS}
    if set(invariants + properties) - {"InvType"} - targeted:
        raise SystemExit("every property needs a mutant: "
                         f"{sorted(set(invariants + properties) - {'InvType'} - targeted)}")
    constants = re.search(r"^CONSTANTS\s*\n(?:[ \t]+\S.*\n)+", cfg, re.M).group(0)

    # 1. The configured check.
    t = time.monotonic()
    code, out = tlc(jar, work, "Plan", cfg)
    s = stats(out)
    if code != SUCCESS or "Model checking completed. No error has been found." not in out:
        fail(f"Plan.cfg check exited {code}", out)
    if s is None or s[1] == 0 or s[2] != 0:
        fail("Plan.cfg search was empty or incomplete", out)
    if "Checking temporal properties for the complete state space" not in out:
        fail("temporal properties were not checked on the complete state space", out)
    reject_noise("Plan.cfg", out)
    depth = re.search(r"depth of the complete state graph search is (\d+)", out)
    print(f"ok  Plan.cfg: {s[1]} distinct states, {s[0]} generated, depth "
          f"{depth.group(1) if depth else '?'}, {len(invariants)} invariants, "
          f"{len(properties)} properties ({time.monotonic() - t:.1f}s)")

    # 2. Every witness is reached and every step is taken.
    for name in witnesses + steps:
        mod = f"Reach{name}"
        neg = f"Not{name}"
        body = f"~{name}" if name in witnesses else f"[][~{name}]_vars"
        (work / f"{mod}.tla").write_text(
            f"---- MODULE {mod} ----\nEXTENDS Plan\n{neg} == {body}\n====\n")
        kind = "INVARIANT" if name in witnesses else "PROPERTY"
        code, out = tlc(jar, work, mod, f"{constants}\nINIT Init\nNEXT Next\n{kind} {neg}\n",
                        ["-deadlock"])
        expect = (SAFETY, "Invariant") if name in witnesses else (LIVENESS, "Action property")
        if code != expect[0] or f"Error: {expect[1]} {neg} is violated." not in out:
            fail(f"{name} is unreachable (TLC exited {code})", out)
        trace = len(re.findall(r"^State \d+:", out, re.M))
        print(f"ok  reach {name} in {trace} states")

    # 3. Each planted bug is caught by exactly the named property.
    for label, edits, prop, live in MUTANTS:
        mutant = text
        for old, new in edits:
            if mutant.count(old) != 1:
                raise SystemExit(f"mutant '{label}' edit does not apply exactly once")
            mutant = mutant.replace(old, new)
        mdir = Path(tempfile.mkdtemp(prefix="mutant-", dir=work))
        (mdir / "Plan.tla").write_text(mutant)
        if prop.startswith("Inv"):
            mcfg = f"{constants}\nINIT Init\nNEXT Next\nINVARIANT {prop}\n"
        elif live:
            mcfg = f"{constants}\nSPECIFICATION Spec\nPROPERTY {prop}\n"
        else:
            mcfg = f"{constants}\nINIT Init\nNEXT Next\nPROPERTY {prop}\n"
        code, out = tlc(jar, mdir, "Plan", mcfg, ["-deadlock"])
        if live:
            caught = code == LIVENESS and f"Error: Temporal property {prop} was violated." in out
        elif prop.startswith("Inv"):
            caught = code == SAFETY and f"Error: Invariant {prop} is violated." in out
        else:
            caught = code == LIVENESS and f"Error: Action property {prop} is violated." in out
        if not caught:
            fail(f"mutant '{label}' was not caught by {prop} (TLC exited {code})", out)
        print(f"ok  {prop} catches: {label}")
        shutil.rmtree(mdir, ignore_errors=True)

    print(f"TLA+ plan check passed: {len(witnesses)} witnesses, {len(steps)} steps, "
          f"{len(MUTANTS)} mutants")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    jar = Path(sys.argv[1]).resolve()
    if not jar.is_file():
        raise SystemExit(f"no TLA+ tools jar at {jar}")
    with tempfile.TemporaryDirectory(prefix="lash-tla-") as scratch:
        check(jar, Path(scratch))
