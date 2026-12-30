# Lash

A durable LLM agent harness written in [Hirsel](https://hirsel.ai), and an example app built on it.

- [hirsel.ai/lash](harness/README.md): durable agent sessions, tools, approvals and model calls,
  with a development gateway (`harness/serve`) and a TypeScript client (`harness/ts-client`).
- [notes](notes/README.md): an offline notes agent with tools and an approval step.

Apps that handle OpenAI sign-in can [use the user’s ChatGPT plan](harness/README.md#using-a-chatgpt-plan-after-sign-in) through the library. This changes the stored schema and requires a fresh Store.

The OpenWebUI gateway runs as a Fleet Place. `lash_hub` authenticates HTTP requests,
streams OpenAI completions, and stores each caller’s chat-to-Place bindings.
Each `lash_session` Place owns its notes, transcript, and pending approvals.

Run the commands below from the workspace root.

## The Hirsel toolchain

Use the full Hirsel kit built from [hirsel.rev](hirsel.rev) for the CLI, Host,
controller and both recipes. Put its directory on PATH. The workspace requires
the 0.6.0 package format and Runner protocol `hirsel.17`. The published bootstrap
seed used by [CI](.github/actions/setup-hirsel/action.yml) predates the App API
used here.

Fetch the locked dependencies once per cache from the workspace root.
Keep `HIRSEL_CACHE_DIR` set for frozen checks, audits, and builds.

```sh
export HIRSEL_CACHE_DIR="$(mktemp -d)"
hirsel fetch . --locked
```

To share Lash with an offline consumer, run
`hirsel pack harness --frozen -o lash.hpkg`. The archive includes the required
library frames, so the consumer can use an empty cache.

## Install the released library

Download the package and checksum from [Lash 2.0.0](https://github.com/hirsel-lang/lash/releases/tag/v2.0.0).
In a new app using the pinned compiler, run the following from the directory
containing both downloads and the app manifest. Review the authority list
before granting it.

```sh
sha256sum --check SHA256SUMS
hirsel add ./lash-2.0.0.hpkg --offline \
  --root sha256:26f544d0b87c0ea7aca24ba71eb8d7530a1f4e6e041edbf01b4d352b1978a354 \
  --allow Dir,Net,Clock,Random,Tasks,Secret,Cred,Places,Seed,Telemetry
hirsel check . --frozen
```

For a v1 app, update workspace bindings and test selectors to `hirsel.ai/lash@2`,
regenerate the lock, and use a new Store. Keep the v1
Store with its original binary. There is no in-place history migration.

## Check and test

```sh
hirsel check --workspace . --frozen
hirsel test harness/serve --all --frozen --rerun --grant Fs
hirsel test notes --all --frozen --rerun --grant Clock --grant Random --grant Tasks --grant Fs
hirsel test lash_hub --all --frozen --rerun --grant Clock
hirsel test harness --all --frozen --rerun --grant Clock --grant Random --grant Telemetry \
  --grant Tasks --grant Fs --grant Env \
  --grant 'Net=Listen 127.0.0.0/8 0-65535;Connect 127.0.0.0/8 0-65535'
```

See [Verifying Lash](tests/VERIFY.md) for recovery traces, simulated transport,
coverage, failure replay, the TLA+ crash model and Lean proofs of the read budget and usage arithmetic.

For reproducible paired trials, see [Comparing notes profiles](tests/PROFILES.md).
The [Responses gateway](harness/README.md#recovering-an-accepted-model-request)
can resume accepted background jobs under an explicitly bound OpenAI project.

The same commands take `notes`, `harness/serve`, `harness/ts-client/gateway`,
`lash_hub`, and `lash_session`. The Fleet suite starts its own disposable bucket,
controller and Host and uses the scripted notes model. Run it on an isolated
Linux machine or inside a network namespace with only loopback.

```sh
python3 -B tests/run_fleet_openwebui.py --law law_openwebui_default_tools_accepted
```

Omit `--law` to run the full suite. On Hirsel `d9f330d513ee` both recipes
resolve, but installation stops at `unsupported SeedRead in a dedicated shell`.
The session reads its identity from the launch seed and uses a sealed provider
key, which requires a dedicated process. Its 1 GiB limit applies per session.

[app.hirsel](app.hirsel) declares the Hub and up to 256 process-isolated
session Places that may fork. Build both recipes into one code store.

```sh
hub=$(hirsel build lash_hub --frozen --emit recipe --code-store OUT/code)
session=$(hirsel build lash_session --frozen --emit recipe --code-store OUT/code)
```

Each package declares its grants and build root limit in `hirsel.hdata`.
`app.create` gives the Hub its `sessions` handle. `app.manage` lets it list,
inspect, fork and remove sessions and open private Wire links to them.
Each session checks the Hub’s credential on that link. Deploy checks each package’s grants
against its recipe. The sealed secret names are
`lash_gateway_token` and `lash_jwt` for the Hub and `lash_api_key` for the
sessions.

For manual deployment, follow Hirsel’s [loopback founder instructions](https://github.com/hirsel-lang/hirsel/blob/d9f330d513ee90c3343a4956a41daa98dce1abff/docs/spec/cli.md#run-a-loopback-founder).
Add `--set host.idle_ms=10000` to `hirsel host run` so idle sessions sleep
after ten seconds. Log in to the local Host and supply each secret on stdin.
The following example uses three files and reserves capacity for one Hub,
256 sessions and one fork with 256 MiB each for capture and reseal.

```sh
hirsel login /job/state --local
hirsel secret set lash_gateway_token --context local <gateway-token
hirsel secret set lash_jwt --context local <jwt-secret
hirsel secret set lash_api_key --context local <api-key
hirsel host quota lash-hub --context local --groups 257 --live 257 --forks 1 \
  --fork-capture-bytes 268435456 --fork-reseal-bytes 268435456
```

Review the two recipes before setting the trust flag. In Bash, keep their
digests and the listener fixed between planning and submission.

```bash
deployment=(deploy app.hirsel --code-store OUT/code
  --recipe "lash-hub=$hub" --recipe "sessions=$session"
  --set deploy.trusted.lash-hub=true
  --set deploy.tenant.lash-hub=lash-hub
  --set deploy.listen.lash-hub=127.0.0.1:18083
)
hirsel "${deployment[@]}" --plan --offline --json
request=$(openssl rand -hex 16)
deployment+=(--context local --request-id "$request")
hirsel "${deployment[@]}" --plan
```

The offline plan should have empty `result.unchecked` and `result.unresolved`.
Check both digests in `result.app.release.recipes` and the session rights,
room and memory in `result.app.release.configuration`. On a fresh founder,
submit the Hub to node 1, Place 1. If the reply is lost, repeat the deploy
command with the same request ID.

```bash
hirsel "${deployment[@]}" --node 1 --place 1 --wait
```

OpenWebUI connects to the Hub’s loopback listener at `/v1`.
