#!/usr/bin/env python3
"""Build and exercise both real Places on an isolated local Fleet with a scripted model."""

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import tempfile
import time

from fleet_openwebui import Fleet, LAWS, require, run_laws


ROOT = Path(__file__).resolve().parents[1]
ADMISSION_SECONDS = {"cranelift": 600, "llvm": 1800}
FORK_JOB_BYTES = 256 << 20
HUB_PLACE = 1


def addresses():
    with ExitStack() as stack:
        sockets = [stack.enter_context(socket.socket()) for _ in range(2)]
        for sock in sockets:
            sock.bind(("127.0.0.1", 0))
        return [f"127.0.0.1:{sock.getsockname()[1]}" for sock in sockets]


class LocalFleet:
    def __init__(self, work, args, runtime=None):
        self.work = work
        self.hirsel = args.hirsel
        self.backend = args.backend
        self.package_store = args.package_store
        self.admission_seconds = ADMISSION_SECONDS[args.backend]
        self.control, self.http = addresses()
        runtime = work if runtime is None else runtime
        self.state = runtime / "host"
        self.process = None
        self.state.mkdir(mode=0o700)
        self.env = dict(os.environ, HIRSEL=args.hirsel, XDG_CONFIG_HOME=str(runtime / "config"))
        self.credentials = {
            "LASH_GATEWAY_TOKEN": secrets.token_hex(32),
            "LASH_OPENWEBUI_JWT_SECRET": secrets.token_hex(32),
        }
        for key in (*self.credentials, "OPENROUTER_API_KEY"):
            self.env.pop(key, None)

    def command(self, *args, data=None, codes=(0,), timeout=30, receipt=None):
        run = subprocess.run([self.hirsel, *map(str, args)], env=self.env, cwd=ROOT,
                             input=data, capture_output=True, timeout=timeout, check=False)
        if receipt is not None:
            receipt.write_text(self.redact(run.stdout.decode(errors="replace")))
        if run.returncode not in codes:
            detail = self.redact((run.stdout + run.stderr).decode(errors="replace"))
            raise RuntimeError(f"hirsel {' '.join(map(str, args[:2]))} exited {run.returncode}\n{detail}")
        return run.stdout

    def receipt(self, name, *args, data=None, codes=(0,)):
        raw = self.command(*args, "--json", data=data, codes=codes, timeout=self.admission_seconds + 60,
                           receipt=self.work / f"{name}.json")
        return json.loads(raw)

    def redact(self, text):
        for secret in self.credentials.values():
            text = text.replace(secret, "[redacted]")
        return text

    def build(self):
        print(f"Building scripted Fleet recipes on {self.backend}", flush=True)
        image = self.work / "image"
        store = ["--package-store", self.package_store] if self.package_store else []
        recipes = {}
        for member, package in (("lash-session", "lash_session"), ("lash-hub", "lash_hub")):
            recipe = self.command("build", package, "--frozen", *store, "--backend", self.backend,
                                  "--emit", "recipe", "--code-store", image / "code",
                                  timeout=self.admission_seconds).decode().strip()
            require(len(recipe) == 64 and all(c in "0123456789abcdef" for c in recipe),
                    f"{package} build printed {recipe!r} instead of a recipe")
            recipes[member] = recipe
        return recipes

    def deployment(self, recipes):
        store = ["--package-store", self.package_store] if self.package_store else []
        return [
            "deploy", ROOT / "app.hirsel", *store, "--code-store", self.work / "image/code",
            "--recipe", f"lash-hub={recipes['lash-hub']}",
            "--recipe", f"lash-session={recipes['lash-session']}",
            "--set", "deploy.trusted.lash-hub=true",
            "--set", f"deploy.listen.lash-hub={self.http}",
            "--set", 'deploy.arguments.lash-hub=["--model","scripted"]',
            "--plan",
        ]

    def check_plan(self, recipes):
        deployment = self.deployment(recipes)
        plan = self.receipt("offline-plan", *deployment, "--offline")
        result = plan["result"]
        require(plan["outcome"]["kind"] == "Planned" and result["mode"] == "offline"
                and result["unchecked"] == [] and result["unresolved"] == [],
                "offline plan has unchecked roots or unresolved recipes")
        root, = result["roots"]
        require(root["group"] == "lash-hub" and root["recipe_resolved"] is True
                and root["recipe"] == recipes["lash-hub"],
                "offline App plan did not resolve the built Hub")
        create = root["create"]
        require(create["listen"] == self.http and create["args"] == ["--origin", "{origin}", "--model", "scripted"],
                "offline App plan changed the scripted Hub listener or arguments")
        child, = create["places"]
        require(child["param"] == "sessions" and child["code"] == {"pinned": recipes["lash-session"]}
                and child["room"] == "Process" and child["fork"] is True,
                "offline App plan lost the session recipe, process isolation or fork permission")
        require(create["memory_bytes"] == str(2 << 30) and child["memory_bytes"] == str(1 << 30)
                and child["children"] == "256" and child["retire"] == "keep",
                "offline App plan changed the memory, session count or retirement policy")
        return deployment

    def seal(self):
        recipient = self.command("secret", "recovery-public", data=secrets.token_bytes(32)).decode().strip()
        self.command("secret", "init", "--state", self.state, "--recovery-recipient", recipient)
        for name, value in (
            ("lash_api_key", "local-scripted-fixture-no-provider"),
            ("lash_gateway_token", self.credentials["LASH_GATEWAY_TOKEN"]),
            ("lash_jwt", self.credentials["LASH_OPENWEBUI_JWT_SECRET"]),
        ):
            self.command("secret", "set", name, "--state", self.state, data=value.encode())
        self.receipt("custody", "store", "custody-init", "--state", self.state,
                     "--deployment", "dep/lash-openwebui", "--tenant", "lash-hub")

    def start(self):
        with (self.work / "launcher.log").open("ab") as log:
            self.process = subprocess.Popen([
                self.hirsel, "dev", "launcher", "--control", str(self.state / "launcher.sock"),
                "--state", str(self.state), "--operator-listen", str(self.state / "operator.sock"),
                "--set", f"host.control_listen={self.control}",
                "--set", "host.idle_ms=10000",
                "--set", f"host.operator.admission_ms={self.admission_seconds * 1000}",
            ], cwd=ROOT, env=self.env, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        self.command("host", "ready", "--state", self.state, timeout=60)
        self.command("login", self.state, "--local")

    def stop(self):
        proc = self.process
        if proc is None or proc.poll() is not None:
            return
        for stop_signal, timeout in [(signal.SIGTERM, 15), (signal.SIGKILL, 5)]:
            comm = subprocess.run(["ps", "-o", "comm=", "-p", str(proc.pid)],
                                  capture_output=True, text=True, check=False).stdout.strip()
            if proc.poll() is not None:
                return
            require(comm == "hirsel", f"owned launcher PID {proc.pid} now belongs to {comm!r}")
            proc.send_signal(stop_signal)
            try:
                proc.wait(timeout=timeout)
                return
            except subprocess.TimeoutExpired:
                continue
        raise RuntimeError("could not reap the owned fixture launcher")

    def deploy(self, deployment):
        print("Deploying the scripted Hub and process-isolated session class", flush=True)
        self.receipt(
            "quota", "host", "quota", "set", "lash-hub", "--groups", 257, "--live", 257,
            "--fork-capture-bytes", FORK_JOB_BYTES, "--fork-reseal-bytes", FORK_JOB_BYTES,
            "--fork-job-capture-bytes", FORK_JOB_BYTES, "--fork-job-reseal-bytes", FORK_JOB_BYTES,
            "--fork-workers", 1,
        )
        wait = f"--wait={self.admission_seconds + 30}s"
        plan = self.receipt("app-plan", *deployment, wait)
        root, = plan["result"]["roots"]
        require(root["group"] == "lash-hub", "scripted App plan targets a different root")
        operation = root["operation"]
        for stage in ("creation", "admission"):
            observed = self.receipt(f"{stage}-plan", "op", "get", operation, wait, codes=(0, 75))
            facts = observed["result"]
            require(facts.get("facts", {}).get("stage") == stage,
                    f"expected the {stage} plan, got {facts.get('detail') or facts.get('phase')}")
            digest = json.dumps(facts["plan_digest"])
            decision = f"host_v1.Decision(plan_digest: {digest}, verdict: Approve, entries: [])"
            options = [wait] if stage == "creation" else []
            self.receipt(f"{stage}-approval", "op", "decide", operation,
                         "--decision", "-", *options, data=decision.encode(), codes=(0, 75))

        deadline = time.monotonic() + self.admission_seconds + 30
        while time.monotonic() < deadline:
            observed = self.receipt("store-acceptance", "op", "get", operation)
            if observed["outcome"].get("effect") == "awaiting_store":
                break
            phase = observed["result"].get("phase")
            if phase in {"failed", "installed", "retired"}:
                detail = observed["result"].get("detail") or observed["outcome"]["kind"]
                raise RuntimeError(f"Hub admission reached {phase} before Store acceptance ({detail})")
            time.sleep(1)
        else:
            raise RuntimeError("Hub admission did not reach Store acceptance")

        request = secrets.token_hex(16)
        place = ["fleet", "place", "--group", "lash-hub", "--place", HUB_PLACE, "--node", 1,
                 "--request-id", request, "--context", "local"]
        placed = self.receipt("placement", *place)["result"]
        require(placed["request_id"] == request, "placement returned another request")
        require((placed["group"], int(placed["place"]), int(placed["node"])) == ("lash-hub", HUB_PLACE, 1),
                f"operator Placement assigned {placed}")
        resent = self.receipt("placement-resend", *place)["result"]
        require(resent == placed, f"resent Placement {request} answered {resent}, committed {placed}")
        approved = self.receipt("installation", "op", "get", operation, wait, codes=(0, 75))
        require(approved["result"]["phase"] == "installed", "scripted Hub approval lacked an installed receipt")
        installed = approved["target"]
        require(approved["operation"]["id"] == operation and installed["group"] == "lash-hub",
                "installed operation does not name this Hub")
        self.decide_history(installed["incarnation"])

    def decide_history(self, incarnation):
        # This fixture creates the first sessions class in an empty Fleet.
        request = str(secrets.randbits(64))
        (self.work / "session-history-request").write_text(request)
        command = ["fleet", "class-history", "--context", "local",
                   "--group", f"lash-hub@{incarnation}", "--class", "sessions@1",
                   "--days", 1, "--request-id", request]
        decision = self.receipt("session-history", *command)
        require(decision["outcome"] == {"kind": "HorizonPolicyDecided", "effect": "committed"}
                and decision["operation"]["request_id"] == request,
                "class history decision was not committed under the submitted request")
        result = decision["result"]
        require(result["incarnation_source"] == "pinned_catalog_snapshot"
                and (result["group"], result["group_incarnation"]) == ("lash-hub", str(incarnation))
                and (result["class"], result["class_incarnation"]) == ("sessions", "1"),
                "class history decision names another Hub or sessions class")
        require(result["request_id"] == request and result["days"] == 1
                and result["revision"] == str(len(result["prefix"])) and result["prefix"]
                and result["prefix"][-1]["request"] == result["revision_request"]
                and result["prefix"][-1]["days"] == 1
                and result["no_op"] == (result["revision_request"] != request),
                "class history receipt lost the request or the signed revision")
        replay = self.receipt("session-history-replay", *command)
        require(replay["result"] == result, "class history retry returned another signed prefix")

    def ready(self, fleet):
        deadline = time.monotonic() + 30
        last_probe = "no HTTP response"
        while time.monotonic() < deadline:
            require(self.process.poll() is None, "owned fixture launcher exited before Hub readiness")
            try:
                with fleet.http("GET", "/health") as response:
                    last_probe = f"/health returned HTTP {response.status}"
                    if response.status == 200 and json.load(response).get("status") == "ok":
                        try:
                            fleet.operator("status", "--group", "lash-hub", "--ready")
                        except AssertionError as error:
                            last_probe = f"{last_probe}, {error}"
                        else:
                            return
            except (OSError, ValueError) as error:
                last_probe = str(error)
            time.sleep(0.1)
        raise RuntimeError(f"scripted Hub did not serve /health and report ready ({last_probe})")

    def run(self, args):
        deployment = self.check_plan(self.build())
        self.seal()
        self.start()
        self.deploy(deployment)

        def restart():
            self.stop()
            self.start()
            self.ready(fleet)

        fleet_args = argparse.Namespace(url=f"http://{self.http}", context="local", hub="lash-hub", hirsel=self.hirsel)
        fleet = Fleet(fleet_args, env={**self.env, **self.credentials}, restart=restart)
        self.ready(fleet)
        return run_laws(fleet, args.law or LAWS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", required=True, choices=("cranelift", "llvm"))
    parser.add_argument("--hirsel", default=os.environ.get("HIRSEL", "hirsel"))
    parser.add_argument("--package-store", type=Path, help="resolve locked dependencies from this package store")
    parser.add_argument("--work-dir", type=Path, help="retain logs and receipts in a new directory")
    parser.add_argument("--runtime-dir", type=Path, help="new host and operator state directory with trusted ancestors")
    parser.add_argument("--law", action="append", choices=tuple(LAWS), help="run a selected law (repeatable)")
    args = parser.parse_args()
    with ExitStack() as stack:
        if args.work_dir is None:
            work = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="lash-fleet-")))
        else:
            work = args.work_dir.resolve()
            work.mkdir(mode=0o700)
        if args.runtime_dir:
            runtime = args.runtime_dir.resolve()
            if runtime != work:
                runtime.mkdir(mode=0o700)
        else:
            # Operator login requires trusted ancestors, including the parent of the tempdir.
            parent = os.environ.get("XDG_RUNTIME_DIR") or Path.home()
            runtime = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="lash-", dir=parent)))
        local = LocalFleet(work, args, runtime)
        try:
            return local.run(args)
        except (RuntimeError, AssertionError, KeyError, ValueError, OSError, subprocess.SubprocessError) as error:
            print(f"FAIL scripted Fleet setup on {args.backend}: {error}", flush=True)
            log = work / "launcher.log"
            if log.exists():
                print(local.redact(log.read_text(errors="replace"))[-6000:], flush=True)
            return 1
        finally:
            local.stop()


if __name__ == "__main__":
    raise SystemExit(main())
