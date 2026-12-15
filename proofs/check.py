"""Extract the actual notes budget rule and check its Lean contract from scratch."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def check(source, work):
    revision = (ROOT / "hirsel.rev").read_text().strip()
    if subprocess.check_output(["git", "-C", source, "rev-parse", "HEAD"], text=True).strip() != revision:
        raise SystemExit("Hirsel sources must match hirsel.rev")
    subprocess.run(["git", "-C", source, "diff", "--quiet", "HEAD", "--", "tools/lean",
                    "core/core", "tools/lib/hcfg.py"], check=True)
    sys.path.insert(0, str(source))
    from tools.lib import hcfg

    compiler = os.environ.get("HIRSEL", "hirsel")
    notes = hcfg.package(ROOT / "notes", compiler)
    rule = "read_budget.hirsel"
    module = notes["sources"][rule]
    core = dict(name="core", version="1")
    app = dict(name=notes["name"], version=notes["version"].split(".")[0])
    inputs = work / "inputs.json"
    inputs.write_text(json.dumps(dict(core=core, packages=[
        dict(package=core, dependencies=[], sources=hcfg.library_sources(source / "core/core", True)),
        dict(package=app, dependencies=[core], sources=[
            dict(file=str(ROOT / "notes" / rule), modules=module.split("."), signatures=False)
        ]),
    ])))
    name = f"{app['name']}@{app['version']}/{module}"
    subprocess.run([compiler, "lean", "extract", name, "--inputs", inputs, "--store", work / "store",
                    "-o", work / "Budget.lean", "--", "next_read_count"], check=True)

    for file in ("lean-toolchain", "Hirsel.lean", "Store.lean"):
        shutil.copyfile(source / "tools/lean" / file, work / file)
    shutil.copyfile(ROOT / "proofs/BudgetProofs.lean", work / "BudgetProofs.lean")
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("LEAN_", "LAKE_")) and k != "ELAN_TOOLCHAIN"}
    env["LEAN_PATH"] = str(work)
    for unit in ("Hirsel", "Store", "Budget", "BudgetProofs"):
        subprocess.run(["lean", "-DwarningAsError=true", "-o", unit + ".olean", unit + ".lean"],
                       cwd=work, env=env, check=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as scratch:
        check(Path(sys.argv[1]).resolve(), Path(scratch))
