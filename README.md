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

The workspace requires Hirsel 0.5.0. CI uses the signed
`v0.5.1-canary.20261210185156.g693f5e1` toolchain with package encoding 6 and
Runner wire protocol `hirsel.13`. The toolchain provides `std`, `store`, `runner`
and `platform`. The harness uses S3 from pkg.hirsel.ai and pins JSON Schema, MCP
and Search by Git revision and content root.

To use another installation, such as a toolchain you built from the Hirsel repository with
`buck2 build //:hirsel-toolchain`, put its directory first on `PATH`; `hirsel` finds its
packages next to itself. `harness/serve.sh` also accepts the executable in `HIRSEL`:

```sh
export PATH=/path/to/hirsel-toolchain:$PATH
hirsel env          # shows the installed root and package cache in use
```

## Check and test

```sh
hirsel lock .                      # refresh hirsel.lock after changing a manifest
hirsel check harness
hirsel test harness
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
session template. OpenWebUI connects to the Hub’s loopback listener at `/v1`.
