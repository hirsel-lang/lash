#!/usr/bin/env bash
set +x
set -euo pipefail

here=$(cd -- "$(dirname -- "$0")" && pwd)
# Boot with the resolver grant and close stdin without creating a session.
# The placeholder key is never sent to the provider.
port=$(OPENROUTER_ENV_FILE=/dev/null OPENROUTER_API_KEY=unused-launch-test \
    "$here/serve.sh" --gateway </dev/null)
[[ "$port" =~ ^port\ [0-9]+$ ]]
