# Lash

A durable LLM agent harness written in [Hirsel](https://hirsel.ai), and an example app built on it.

- [hirsel.ai/lash](harness/README.md): durable agent sessions, tools, approvals and model calls,
  with a development gateway (`harness/serve`) and a TypeScript client (`harness/ts-client`).
- [notes](notes/README.md): an offline notes agent with tools and an approval step.

Apps that handle OpenAI sign-in can [use the user’s ChatGPT plan](harness/README.md#using-a-chatgpt-plan-after-sign-in) through the library. This changes the stored schema and requires a fresh Store.

The OpenWebUI gateway runs as a Fleet Place. `lash_hub` authenticates HTTP requests,
streams OpenAI completions, and stores each caller’s chat-to-Place bindings.
Each `lash_session` child owns its notes, transcript, and pending approvals.

Run the commands below from the workspace root.

## The Hirsel toolchain

Use the Hirsel main commit in [hirsel.rev](hirsel.rev). The workspace requires
the 0.6.0 package format and Runner protocol `hirsel.17`. The
[CI setup](.github/actions/setup-hirsel/action.yml) installs the organization's
checksum-pinned Direct toolchain. To use your own kit, put its directory on PATH.

Import the [vendored libraries](vendor/README.md) once per cache from the
workspace root. Lash resolves its pinned dependencies from this package store.
Keep `HIRSEL_CACHE_DIR` set for checks, audits and installs from Git.

```sh
export HIRSEL_CACHE_DIR="$(mktemp -d)"
workspace=${PWD#/}
(cd / && hirsel vendor import "$workspace" --archive "$workspace/vendor/lash.hpkg-set" --package-store "${HIRSEL_CACHE_DIR#/}/packages")
hirsel fetch . --frozen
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
regenerate the lock and vendored frames, and use a new Store. Keep the v1
Store with its original binary. There is no in-place history migration.

## Check and test

```sh
hirsel check --workspace . --frozen
hirsel test notes --all --frozen --rerun --grant Clock --grant Random --grant Tasks --grant Fs
hirsel test lash_hub --all --frozen --rerun --grant Clock
hirsel test harness --all --frozen --rerun --grant Clock --grant Random --grant Telemetry \
  --grant Tasks --grant Fs --grant Env \
  --grant 'Net=Listen 127.0.0.0/8 0-65535;Connect 127.0.0.0/8 0-65535'
```

`hirsel test` refuses a run that includes a law taking `places.Places`. Until it
supplies that handle, select the other harness laws with `--exact`, as
[the laws workflow](.github/workflows/laws.yml) does.

See [Verifying Lash](tests/VERIFY.md) for recovery traces, simulated transport,
coverage, failure replay, the TLA+ crash model and Lean proofs of the read budget and usage arithmetic.

For reproducible paired trials, see [Comparing notes profiles](tests/PROFILES.md).
The [Responses gateway](harness/README.md#recovering-an-accepted-model-request)
can resume accepted background jobs under an explicitly bound OpenAI project.

The same commands take `notes`, `harness/serve`, `harness/ts-client/gateway`,
`lash_hub`, and `lash_session`. To exercise both Places on a local Fleet with the
scripted notes model, run the suite for each backend.

```sh
python3 tests/run_fleet_openwebui.py --backend cranelift
python3 tests/run_fleet_openwebui.py --backend llvm
```

[app.hirsel](app.hirsel) declares the Hub and up to 256 process-isolated
session Places that may fork. Build both recipes into one code store.

```sh
hub=$(hirsel build lash_hub --frozen --backend direct --emit recipe --code-store OUT/code)
session=$(hirsel build lash_session --frozen --backend direct --emit recipe --code-store OUT/code)
```

Each package declares its grants and build root limit in `hirsel.hdata`.
The App’s class declaration gives the Hub its `sessions` handle. Declaring
the same handle as a delegated `Places` grant makes deployment fail.
Deploy checks the Hub’s grants against its recipe and uses the session
grants as the class ceiling. The sealed secret names are
`lash_gateway_token` and `lash_jwt` for the Hub and `lash_api_key` for the
session template.

Initialize custody after creating the host seal and before starting the launcher.

```sh
hirsel store custody-init --state FLEET_STATE --deployment dep/lash-openwebui --tenant lash-hub
```

Pass `--set host.idle_ms=10000` to the Lash Fleet launcher. The host setting
takes precedence over the session package’s idle setting.
Allow the `lash-hub` tenant to fork by allocating capture and reseal bytes, a
per-job capture and reseal quota, and at least one fork worker. The scripted
Fleet allocates 256 MiB for each physical allowance. Forks charge the recipe’s
code objects and restore workspace as well as Store data. Set the Hub’s listen
address when planning the deployment.

```sh
hirsel deploy app.hirsel --code-store OUT/code --plan \
  --recipe "lash-hub=$hub" --recipe "lash-session=$session" \
  --set deploy.trusted.lash-hub=true \
  --set deploy.listen.lash-hub=127.0.0.1:18083
```

For a local check before submitting, add `--offline --json`. Verify that
`result.unchecked` and `result.unresolved` are empty. The nested
`result.app.unresolved` can still list bound recipes as unverified until
the host checks them. Set the Hub’s trust flag only for recipes you have
reviewed.

Approve the creation and admission plans through the pinned operator context.
Submit the admission approval in the command’s default nonblocking mode. When
`hirsel op get` reports `awaiting_store`, place the Hub on a free Fleet Place,
such as 1 on a fresh Fleet. If the placement answer is lost, resend the command
it prints, which carries the same `--request-id`.

```sh
hirsel fleet place --group lash-hub --place 1 --context local
hirsel op get DEPLOY_OPERATION --context local --wait
python3 -c 'import secrets; print(secrets.randbits(64))' > OUT/history-request
hirsel fleet class-history --context local --group lash-hub@1 --class sessions@1 \
  --days 1 --request-id "$(cat OUT/history-request)" --json
```

Set session history retention after the Hub installs and before the first
chat. The example uses the first Hub and sessions class on a fresh Fleet.
On later deployments pin the actual incarnations of both. Hirsel checks them
against one Catalog snapshot and verifies the signed policy prefix.
Save a new request ID for each decision. If the reply is lost, retry the same
command with the saved ID. A replay returns the original prefix. It cannot
establish the current policy or installation. An equal-days decision can
return an earlier `revision_request` alongside the submitted `request_id`.

OpenWebUI connects to the Hub’s loopback listener at `/v1`.
