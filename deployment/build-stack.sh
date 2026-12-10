#!/usr/bin/env bash
set -euo pipefail

output=${1:?usage: build-stack.sh OUTPUT_DIRECTORY cranelift|llvm}
backend=${2:?select cranelift or llvm}
case "$backend" in cranelift|llvm) ;; *) exit 2 ;; esac
root=$(cd -- "$(dirname -- "$0")/.." && pwd)
mkdir -p -- "$output/code"
output=$(cd -- "$output" && pwd)
cd "$root"
build_recipe() {
    local package=$1
    shift
    "${HIRSEL:-hirsel}" build "$package" --frozen --entry "local/${package}@1/main/main" \
        --backend "$backend" --emit recipe --code-store "$output/code" --dir . \
        --grant Clock --grant Random --grant Tasks "$@"
}
session=$(build_recipe lash_session --grant Telemetry --grant Stdout \
    --grant 'Net=Resolve openrouter.ai;Connect 0.0.0.0/0 443-443 public;Tls openrouter.ai 443-443 System;Listen 127.0.0.0/8 0-65535' \
    --grant 'Secret:api_key=sealed:lash_api_key tls_send(openrouter.ai)')
hub=$(build_recipe lash_hub --grant Stderr --grant 'Net=Connect 127.0.0.0/8 1-65535' \
    --grant 'Secret:gateway_token=sealed:lash_gateway_token mac' \
    --grant 'Secret:jwt_secret=sealed:lash_jwt verify')
[[ "$session" =~ ^[0-9a-f]{64}$ && "$hub" =~ ^[0-9a-f]{64}$ ]]
sed -e "s/HUB_RECIPE/$hub/" -e "s/SESSION_RECIPE/$session/" \
    deployment/stack.hcfg.in > "$output/stack.hcfg"
