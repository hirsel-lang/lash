"""Extract the actual notes budget and charge rules and check their Lean contracts from scratch."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def extract(hdata, compiler, source, work, pkg_dir, rule, stem, function):
    pkg = hdata.package(ROOT / pkg_dir, compiler)
    resolved_module = pkg["sources"][rule]
    core = dict(name="core", version="1")
    app = dict(name=pkg["name"], version=pkg["version"].split(".")[0])
    inputs = work / f"{stem.lower()}-inputs.json"
    inputs.write_text(json.dumps(dict(core=core, packages=[
        dict(package=core, dependencies=[], sources=hdata.library_sources(source / "core/core", True)),
        dict(package=app, dependencies=[core], sources=[
            dict(file=str(ROOT / pkg_dir / rule), modules=resolved_module.split("."), signatures=False)
        ]),
    ])))
    name = f"{app['name']}@{app['version']}/{resolved_module}"
    subprocess.run([compiler, "lean", "extract", name, "--inputs", inputs,
                    "--store", work / f"{stem.lower()}-store",
                    "-o", work / f"{stem}.lean", "--", function], check=True)


def check(source, work):
    revision = (ROOT / "hirsel.rev").read_text().strip()
    if subprocess.check_output(["git", "-C", source, "rev-parse", "HEAD"], text=True).strip() != revision:
        raise SystemExit("Hirsel sources must match hirsel.rev")
    subprocess.run(["git", "-C", source, "diff", "--quiet", "HEAD", "--", "tools/lean",
                    "core/core", "tools/lib/hdata.py"], check=True)
    sys.path.insert(0, str(source))
    from tools.lib import hdata

    compiler = os.environ.get("HIRSEL", "hirsel")
    extract(hdata, compiler, source, work, "notes", "read_budget.hirsel", "Budget", "next_read_count")
    extract(hdata, compiler, source, work, "harness", "charge.hirsel", "Charge", "add_charge")

    for file in ("lean-toolchain", "Hirsel.lean", "Store.lean"):
        shutil.copyfile(source / "tools/lean" / file, work / file)
    for proof in ("BudgetProofs.lean", "ChargeProofs.lean"):
        shutil.copyfile(ROOT / "proofs" / proof, work / proof)
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("LEAN_", "LAKE_")) and k != "ELAN_TOOLCHAIN"}
    env["LEAN_PATH"] = str(work)
    for unit in ("Hirsel", "Store", "Budget", "BudgetProofs", "Charge", "ChargeProofs"):
        subprocess.run(["lean", "-DwarningAsError=true", "-o", unit + ".olean", unit + ".lean"],
                       cwd=work, env=env, check=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as scratch:
        check(Path(sys.argv[1]).resolve(), Path(scratch))
