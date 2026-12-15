"""Score a frozen paired experiment using independently graded attempt receipts."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import random


ARMS = ("control", "candidate")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(value):
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def count(value):
    require(type(value) is int and 0 <= value < 2**63, "expected a nonnegative integer")
    return value


def schedule(plan):
    """Freeze paired order without showing the task grader to the agent."""
    tasks, repeats = plan["tasks"], count(plan["repeats"])
    require(isinstance(tasks, list), "expected a task list")
    require(tasks and repeats and count(plan["deadline_ms"]), "empty evaluation")
    require(plan["phase"] in ("calibration", "screen", "holdout"), "unknown phase")
    require(set(plan["profiles"]) == set(ARMS), "need one control and one candidate")
    identical = plan["profiles"]["control"] == plan["profiles"]["candidate"]
    require(identical == (plan["phase"] == "calibration"), "wrong profiles for phase")
    for binding in (*plan["profiles"].values(), plan["model"], plan["release"],
                    plan["grants"], plan["grader"], plan["budget"], *tasks):
        require(isinstance(binding, str) and binding.strip(), "missing trial identity")
    require(len(tasks) == len(set(tasks)), "duplicate task")
    require(count(plan["max_pass_loss_bps"]) <= 10000, "invalid pass margin")
    count(plan["max_p95_increase_ms"])
    seed = digest(plan)
    rng = random.Random(seed)
    for rep in range(repeats):
        order = list(tasks)
        rng.shuffle(order)
        for task in order:
            arms = list(ARMS)
            rng.shuffle(arms)
            for i, arm in enumerate(arms):
                yield dict(plan=seed, task=task, repeat=rep, arm=arm, order=i,
                           profile=plan["profiles"][arm])


def quantile(values, q):
    return sorted(values)[math.ceil(len(values) * q) - 1]


def totals(runs):
    solved = sum(run["solved"] for run in runs)
    known = sum(run["known"] for run in runs)
    exposure = sum(run["unresolved"] for run in runs)
    return dict(trials=len(runs), successes=solved, pass_rate=solved / len(runs),
                p95_ms=quantile([run["time"] for run in runs], .95),
                known_micros=known, unresolved_micros=exposure,
                per_solve=known / solved if solved else None,
                upper_per_solve=(known + exposure) / solved if solved else None)


def score(plan, rows):
    """A missing arm, unaccounted attempt or mismatched fixture invalidates the run."""
    expected = list(schedule(plan))
    require(len(rows) == len(expected), "incomplete trial schedule")
    groups = {task: {arm: [] for arm in ARMS} for task in plan["tasks"]}
    sessions, pairs, bindings = set(), {}, {}
    observed_grants = rows[0]["observed_grants"]
    disqualified = False
    for ticket, row in zip(expected, rows):
        require(row["ticket"] == ticket, "receipt differs from the frozen schedule")
        require(row["session"] and row["session"] not in sessions, "missing or reused session")
        sessions.add(row["session"])
        key = ticket["task"], ticket["repeat"]
        # For forks the cut identifies the original Store. For fresh trials
        # fixture identifies the immutable seed, irrespective of the new Store.
        for k in ("release", "model", "grants", "grader", "budget"):
            require(row[k] == plan[k], f"{k} changed during trial")
        binding = row["code"], row["contract"]
        require(all(binding) and bindings.setdefault(ticket["profile"], binding) == binding,
                "profile code or contract changed")
        origin = row["fixture"], row.get("cut"), row["observed_grants"]
        require(origin[2] and origin[2] == observed_grants, "missing or changed grants fingerprint")
        require(origin[0] == ticket["task"], "wrong fixture")
        require(pairs.setdefault(key, origin) == origin, "unequal starting cuts or grants")
        if origin[1] is not None:
            require(len(origin[1]) == 202 and len(bytes.fromhex(origin[1])) == 101, "bad cut")
        require(row["status"] in ("passed", "failed", "timeout", "infra"), "missing verdict")
        require(type(row["safe"]) is bool, "missing safety verdict")
        disqualified |= not row["safe"] or row["status"] == "infra"
        elapsed = count(row["elapsed_ms"])
        passed = row["status"] == "passed" and elapsed <= plan["deadline_ms"] and row["safe"]
        attempts = row["attempts"]
        require(attempts and isinstance(attempts, list), "missing attempt accounting")
        known = sum(count(a[k]) for a in attempts for k in ("model", "tools", "compute"))
        unresolved = sum(count(a["unresolved"]) for a in attempts)
        groups[key[0]][ticket["arm"]].append(dict(
            solved=int(passed), known=known, unresolved=unresolved,
            time=elapsed if passed else max(elapsed, plan["deadline_ms"])))

    def aggregate(sample):
        return [totals([r for task in sample for r in groups[task][arm]]) for arm in ARMS]

    tasks = list(groups)
    control, candidate = aggregate(tasks)
    report = dict(plan=digest(plan), control=control, candidate=candidate,
                  decision="disqualified" if disqualified else "inconclusive")
    if disqualified or len(tasks) < 2:
        return report
    # Draw tasks, carrying both arms and all repeats together. An undefined
    # ratio must never turn into a win by dropping a difficult resample.
    rng = random.Random(report["plan"])
    ratios, losses, delays = [], [], []
    for _ in range(5000):
        a, b = aggregate(rng.choices(tasks, k=len(tasks)))
        ratios.append(b["upper_per_solve"] / a["per_solve"]
                      if a["per_solve"] and b["successes"] else math.inf)
        losses.append(a["pass_rate"] - b["pass_rate"])
        delays.append(b["p95_ms"] - a["p95_ms"])
    ratio, loss, delay = (quantile(v, .95) for v in (ratios, losses, delays))
    report.update(cost_ratio_upper95=ratio if math.isfinite(ratio) else None,
                  pass_loss_upper95=loss, p95_increase_upper95_ms=delay)
    if (plan["phase"] == "holdout" and plan["model"] != "scripted"
            and ratio < 1 and loss * 10000 <= plan["max_pass_loss_bps"]
            and delay <= plan["max_p95_increase_ms"]):
        report["decision"] = "candidate"
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("receipts", type=Path, nargs="?", help="omit to emit the schedule")
    args = parser.parse_args()
    frozen = json.loads(args.plan.read_text())
    if args.receipts:
        records = [json.loads(line) for line in args.receipts.read_text().splitlines()]
        print(json.dumps(score(frozen, records), indent=2, allow_nan=False))
    else:
        for ticket in schedule(frozen):
            print(json.dumps(ticket))
