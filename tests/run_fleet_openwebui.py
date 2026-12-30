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
ADMISSION_SECONDS = 600
FORK_JOB_BYTES = 256 << 20
HUB_PLACE = 1


def addresses():
    with ExitStack() as stack:
        sockets = [stack.enter_context(socket.socket()) for _ in range(3)]
        for sock in sockets:
            sock.bind(("127.0.0.1", 0))
        return [f"127.0.0.1:{sock.getsockname()[1]}" for sock in sockets]


class LocalFleet:
    def __init__(self, work, args, runtime=None):
        self.work = work
        # hirsel writes only inside the workspace, and this store is content addressed.
        self.code = ".hirsel/fleet-code"
        self.hirsel = args.hirsel
        self.package_store = args.package_store
        self.control, self.http, self.edge = addresses()
        runtime = work if runtime is None else runtime
        self.state = runtime / "host"
        self.process = None
        self.controller = None
        self.bucket = None
        self.state.mkdir(mode=0o700)
        self.env = dict(os.environ, HIRSEL=args.hirsel, XDG_CONFIG_HOME=str(runtime / "config"),
                        XDG_STATE_HOME=str(runtime / "data"), XDG_RUNTIME_DIR=str(runtime / "run"))
        for directory in ("config", "data", "run"):
            (runtime / directory).mkdir(mode=0o700)
        self.credentials = {
            "LASH_GATEWAY_TOKEN": secrets.token_hex(32),
            "LASH_OPENWEBUI_JWT_SECRET": secrets.token_hex(32),
        }
        for key in (*self.credentials, "OPENROUTER_API_KEY"):
            self.env.pop(key, None)

    def command(self, *args, data=None, timeout=30, receipt=None):
        run = subprocess.run([self.hirsel, *map(str, args)], env=self.env, cwd=ROOT,
                             input=data, capture_output=True, timeout=timeout, check=False)
        if receipt is not None:
            receipt.write_text(self.redact(run.stdout.decode(errors="replace")))
        if run.returncode != 0:
            detail = self.redact((run.stdout + run.stderr).decode(errors="replace"))
            if receipt is not None and run.stdout:
                try:
                    detail = self.redact(json.loads(run.stdout)["error"]["message"])
                except (KeyError, TypeError, ValueError):
                    pass
            raise RuntimeError(f"hirsel {' '.join(map(str, args[:2]))} exited {run.returncode}\n{detail}")
        return run.stdout

    def receipt(self, name, *args):
        raw = self.command(*args, "--json", timeout=ADMISSION_SECONDS + 60,
                           receipt=self.work / f"{name}.json")
        return json.loads(raw)

    def redact(self, text):
        for secret in self.credentials.values():
            text = text.replace(secret, "[redacted]")
        return text

    def build(self):
        print("Building scripted Fleet recipes", flush=True)
        store = ["--package-store", self.package_store] if self.package_store else []
        recipes = {}
        for member, package in (("sessions", "lash_session"), ("lash-hub", "lash_hub")):
            recipe = self.command("build", package, "--frozen", "--compile-timeout", "30m", *store,
                                  "--emit", "recipe", "--code-store", self.code,
                                  timeout=ADMISSION_SECONDS).decode().strip()
            require(len(recipe) == 64 and all(c in "0123456789abcdef" for c in recipe),
                    f"{package} build printed {recipe!r} instead of a recipe")
            recipes[member] = recipe
        return recipes

    def deployment(self, recipes):
        store = ["--package-store", self.package_store] if self.package_store else []
        return [
            "deploy", ROOT / "app.hirsel", *store, "--code-store", self.code,
            "--recipe", f"lash-hub={recipes['lash-hub']}",
            "--recipe", f"sessions={recipes['sessions']}",
            "--set", "deploy.trusted.lash-hub=true",
            "--set", "deploy.tenant.lash-hub=lash-hub",
            "--set", f"deploy.listen.lash-hub={self.http}",
            "--set", 'deploy.arguments.lash-hub=["--model","scripted"]',
        ]

    def check_plan(self, recipes):
        deployment = self.deployment(recipes)
        plan = self.receipt("offline-plan", *deployment, "--plan", "--offline")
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
        app = result["app"]
        release = app["release"]
        require(result["recipe_resolved"] and not result["recipe_unresolved"]
                and release["recipes"] == recipes and release["created"] == ["sessions"],
                "offline App plan did not resolve the session recipe")
        require('Places(parameter: "sessions", class: "sessions")' in app["effective_grants"]["lash-hub"],
                "offline App plan lost the Hub's sessions handle")
        declarations = {(row["member"]["key"], kind): detail
                        for item in release["configuration"] for row in [item["Owned"]]
                        for kind, detail in row["detail"].items()}
        session = {"key": "sessions", "package": "lash_session"}
        birth = declarations["lash-hub", "Create"]
        manage = declarations["lash-hub", "Manage"]
        require(birth["configuration"] == manage["configuration"] == session and birth["limit"] == 256
                and set(manage["rights"]) == {"List", "Link", "Fork", "Remove"},
                "offline App plan changed session capacity or the Hub's rights")
        require(declarations["sessions", "Rooms"]["allowed"] == ["Process"] and not release["sites"],
                "sessions must be process-isolated and reached only by private link")
        require(create["memory_bytes"] == str(2 << 30)
                and declarations["sessions", "Memory"]["bytes"] == 1 << 30,
                "offline App plan changed the Hub or session memory")
        return deployment

    def launch(self, *args):
        with (self.work / "launcher.log").open("ab") as log:
            return subprocess.Popen([self.hirsel, *map(str, args)], cwd=ROOT, env=self.env,
                                    stdin=subprocess.DEVNULL, stdout=log, stderr=log)

    def founder(self):
        (self.state / "bucket").mkdir(mode=0o700)
        recipient = self.command("secret", "recovery-public", data=secrets.token_bytes(32))
        path = self.state / "recovery.recipient"
        path.write_bytes(recipient)
        path.chmod(0o600)
        self.bucket = self.launch("fleet", "bucket", "--state", self.state)
        self.command("host", "ready", "--state", self.state, "--bucket-only", timeout=60)
        self.controller = self.launch("fleet", "control", "--state", self.state,
                                      "--listen", self.control, "--founder")
        self.command("host", "ready", "--state", self.state, "--fleet-only", timeout=60)

    def start(self):
        self.process = self.launch(
            "host", "run", "--state", self.state, "--ports", self.edge.rsplit(":", 1)[1],
            "--external-controller", "--set", "host.bucket.cred=sealed:fleet_bucket",
            "--set", "host.edge.tls=proxy", "--set", "host.idle_ms=10000",
            "--set", f"host.operator.admission_ms={ADMISSION_SECONDS * 1000}",
        )
        self.command("host", "ready", "--state", self.state, timeout=60)
        self.command("login", self.state, "--local")

    def stop_process(self, proc, expected):
        if proc is None or proc.poll() is not None:
            return
        for stop_signal, timeout in [(signal.SIGTERM, 30), (signal.SIGKILL, 5)]:
            comm = subprocess.run(["ps", "-o", "comm=", "-p", str(proc.pid)],
                                  capture_output=True, text=True, check=False).stdout.strip()
            if proc.poll() is not None:
                return
            require(comm in {"hirsel", expected}, f"owned {expected} PID {proc.pid} now belongs to {comm!r}")
            proc.send_signal(stop_signal)
            try:
                proc.wait(timeout=timeout)
                return
            except subprocess.TimeoutExpired:
                continue
        raise RuntimeError(f"could not reap the owned {expected}")

    def stop(self):
        with ExitStack() as cleanup:
            cleanup.callback(self.stop_process, self.bucket, "local_bucket")
            cleanup.callback(self.stop_process, self.controller, "fleet_control")
            cleanup.callback(self.stop_process, self.process, "host-run")

    def deploy(self, deployment):
        print("Deploying the scripted Hub and process-isolated sessions", flush=True)
        for name, value in (
            ("lash_api_key", "local-scripted-fixture-no-provider"),
            ("lash_gateway_token", self.credentials["LASH_GATEWAY_TOKEN"]),
            ("lash_jwt", self.credentials["LASH_OPENWEBUI_JWT_SECRET"]),
        ):
            self.command("secret", "set", name, "--context", "local", data=value.encode())
        self.receipt(
            "quota", "host", "quota", "lash-hub", "--context", "local", "--groups", 257, "--live", 257,
            "--forks", 1, "--fork-capture-bytes", FORK_JOB_BYTES, "--fork-reseal-bytes", FORK_JOB_BYTES,
        )
        request = [*deployment, "--context", "local", "--request-id", secrets.token_hex(16)]
        reviewed = self.receipt("app-plan", *request, "--plan")
        planned, = reviewed["result"]["members"]
        require(reviewed["outcome"]["kind"] == "Planned" and reviewed["outcome"]["effect"] == "none"
                and planned["member"] == "lash-hub" and planned["state"] == "planned",
                "expected a read-only plan for the scripted Hub")
        request.extend(["--node", 1, "--place", HUB_PLACE, f"--wait={ADMISSION_SECONDS + 30}s"])
        installed = self.receipt("installation", *request)["result"]
        member, = installed["members"]
        require(member["member"] == "lash-hub" and member["state"] == "installed"
                and installed["revision"] == reviewed["result"]["revision"]
                and member["operation"] and member["request"] == planned["request"],
                "scripted Hub did not install the reviewed release")
        replay = self.receipt("installation-resend", *request)["result"]
        require(replay["revision"] == installed["revision"] and replay["members"] == installed["members"],
                "repeating the deployment changed its revision or operation")
        host = self.receipt("placement", "host", "show", "--context", "local")["result"]
        seat, = [item for item in host["assignments"] if item["group"] == "lash-hub" and item["current"]]
        require(int(seat["place"]) == HUB_PLACE and int(host["node"]) == 1,
                f"the Hub occupies the wrong Fleet seat {seat}")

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
        self.founder()
        self.start()
        self.deploy(deployment)

        def restart():
            self.stop_process(self.process, "host-run")
            self.start()
            self.ready(fleet)

        fleet_args = argparse.Namespace(url=f"http://{self.http}", context="local", hub="lash-hub", hirsel=self.hirsel)
        fleet = Fleet(fleet_args, env={**self.env, **self.credentials}, restart=restart)
        self.ready(fleet)
        return run_laws(fleet, args.law or LAWS)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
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
            print(f"FAIL scripted Fleet setup: {error}", flush=True)
            log = work / "launcher.log"
            if log.exists():
                print(local.redact(log.read_text(errors="replace"))[-6000:], flush=True)
            return 1
        finally:
            local.stop()


if __name__ == "__main__":
    raise SystemExit(main())
