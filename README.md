# Lash

A durable LLM agent harness written in [Hirsel](https://hirsel.ai), and an example app built on it.

- [hirsel.ai/lash](harness/README.md): durable agent sessions, tools, approvals and model calls,
  with a development gateway (`harness/serve`) and a TypeScript client (`harness/ts-client`).
- [notes](notes/README.md): an offline notes agent with tools and an approval step.

The OpenWebUI gateway runs as a Fleet Place. `lash_hub` authenticates HTTP requests,
streams OpenAI completions, and stores each caller’s chat-to-Place bindings.
Each `lash_session` child owns its notes, transcript, and pending approvals.

Run the commands below from the workspace root.

## The Hirsel toolchain

Use the Hirsel main commit in [hirsel.rev](hirsel.rev). The workspace requires
the 0.6.0 package format (encoding 7) and Runner protocol `hirsel.17`. The
[CI setup](.github/actions/setup-hirsel/action.yml) builds the Linux toolchain
from that commit. To use your own build, put the output directory from
`buck2 build --show-simple-output //:hirsel-toolchain-linux-dist` on PATH.

From this workspace, import the [vendored libraries](vendor/README.md) once
into a new cache directory. Keep XDG_CACHE_HOME set for subsequent commands.
No registry access is required for the frozen checks.

```sh
export XDG_CACHE_HOME="$(mktemp -d)"
hirsel vendor import . --archive vendor/lash.hpkg-set --package-store "$XDG_CACHE_HOME/hirsel/packages"
hirsel fetch . --frozen
```

## Check and test

```sh
hirsel check --workspace . --frozen
hirsel test harness --frozen --rerun
```

The same commands take `notes`, `harness/serve`, `harness/ts-client/gateway`,
`lash_hub`, and `lash_session`. To exercise both Places on a local Fleet with the
scripted notes model, run the suite for each backend.

```sh
python3 tests/run_fleet_openwebui.py --backend cranelift
python3 tests/run_fleet_openwebui.py --backend llvm
```

`deployment/build-stack.sh OUT BACKEND` writes `OUT/stack.hcfg` and its immutable
recipes under `OUT/code`. The Stack binds the Hub to a process-isolated class of
up to 256 sessions and permits forks. Its sealed secret names are
`lash_gateway_token` and `lash_jwt` for the Hub and `lash_api_key` for the
session template. Set the Hub’s listen address when planning the deployment.

For a single-box Fleet, generate a launcher helper from the selected Hirsel
installation. It starts the installed `local_bucket` with a 16 MiB request handler
to admit the Stack’s recipes. Set `HIRSEL_LOCAL_BUCKET_BIN` in the Fleet launcher’s
environment to the absolute path of the generated executable.

```sh
deployment/configure-local-bucket.sh OUT/local-bucket
hirsel store custody-init --state FLEET_STATE --deployment dep/lash-openwebui --tenant lash-hub
```

Initialize custody after creating the host seal and before starting the launcher.
Pass `--set host.idle_ms=10000` to the Lash Fleet launcher. The host setting
takes precedence over the session package’s idle setting.
Allow the `lash-hub` tenant to fork by allocating capture and reseal bytes, a
per-job capture and reseal quota, and at least one fork worker. The scripted
Fleet allocates 256 MiB for each physical allowance. Forks charge the recipe’s
code objects and restore workspace as well as Store data.

```sh
hirsel deploy OUT/stack.hcfg --code-store OUT/code --plan \
  --set deploy.listen.lash-hub=127.0.0.1:18083
```

Approve the creation and admission plans through the pinned operator context.
Submit the admission approval in the command’s default nonblocking mode. When
`hirsel op get` reports `awaiting_store`, place the Hub on the founder.
Use a free Fleet Place number, such as 1 on a fresh Fleet.

```sh
python3 deployment/place-hub.py --context local --place 1 DEPLOY_OPERATION
hirsel op get DEPLOY_OPERATION --context local --wait
python3 deployment/place-hub.py --context local --retain-days 1 DEPLOY_OPERATION
```

Decide the class’s signed history retention after the Hub installs and before
the first chat creates a source for forks. On a fresh class its incarnation is
1. OpenWebUI connects to the Hub’s loopback listener at `/v1`.
