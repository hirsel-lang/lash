# Lash

A durable LLM agent harness written in [Hirsel](https://hirsel.ai), and an example app built on it.

- [hirsel.ai/lash](harness/README.md): durable agent sessions, tools, approvals and model calls,
  with a development gateway (`harness/serve`) and a TypeScript client (`harness/ts-client`).
- [notes](notes/README.md): an offline notes agent with tools and an approval step.

The repository is one Hirsel workspace (`hirsel.hcfg`) whose members are `harness`,
`harness/serve`, `harness/ts-client/gateway` and `notes`. Run the commands below from the
repository root.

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

The same commands take `notes`, `harness/serve` and `harness/ts-client/gateway`.
