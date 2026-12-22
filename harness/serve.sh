#!/usr/bin/env bash
set +x
set -euo pipefail

here=$(cd -- "$(dirname -- "$0")" && pwd)
mode=${1:---live}
case "$mode" in
    --scripted|--live|--gateway|--responses) if (( $# )); then shift; fi ;;
    *) printf '%s\n' 'Use serve.sh --live [message], --scripted, --gateway or --responses.' >&2; exit 2 ;;
esac
if [[ $# -gt 1 || ( $# -gt 0 && "$mode" != --live ) ]]; then
    printf '%s\n' 'Only --live accepts a message.' >&2
    exit 2
fi

net='Listen 127.0.0.0/8 0-65535;Connect 127.0.0.0/8 0-65535'
if [[ "$mode" == --scripted ]]; then
    # The demo removes this directory on exit. Build persistent maps with hirsel debug bundle.
    entry=(--entry local/lash_dev_serve@1/main/scripted --no-debug-bundle)
elif [[ "$mode" == --responses ]]; then
    : "${OPENAI_API_KEY:?Set OPENAI_API_KEY for the Responses project}"
    : "${OPENAI_PROJECT:?Set OPENAI_PROJECT to a project id}"
    : "${OPENAI_MODEL:?Choose a model supporting background Responses}"
    : "${LASH_DATA:?Choose a dedicated persistent directory for this project and model}"
    if [[ ! $OPENAI_PROJECT =~ ^proj_[a-zA-Z0-9_-]+$ || ! $OPENAI_MODEL =~ ^[a-zA-Z0-9._:-]+$ ]]; then
        echo "Expected a project id and model name." >&2
        exit 2
    fi
    export -n OPENAI_API_KEY
    export LASH_RESPONSES="$OPENAI_PROJECT/$OPENAI_MODEL"
    net+=';Resolve api.openai.com;Connect 0.0.0.0/0 443-443;Tls api.openai.com 443-443 System'
    entry=(--entry local/lash_dev_serve@1/main/responses --grant 'Env=LASH_RESPONSES' --grant 'Secret:api_key=env:OPENAI_API_KEY to api.openai.com')
else
    requested_model=${OPENROUTER_MODEL:-}
    env_file=${OPENROUTER_ENV_FILE:-$HOME/.config/hirsel/openrouter-dev.env}
    if [[ -r "$env_file" ]]; then
        # shellcheck source=/dev/null
        source "$env_file"
    fi
    if [[ -z ${OPENROUTER_API_KEY:-} ]]; then
        printf '%s\n' 'Set OPENROUTER_API_KEY in ~/.config/hirsel/openrouter-dev.env, or run serve.sh --scripted.' >&2
        exit 1
    fi
    export -n OPENROUTER_API_KEY
    export OPENROUTER_MODEL=${requested_model:-${OPENROUTER_MODEL:-deepseek/deepseek-v4.1-flash-1017}}
    net+=';Resolve openrouter.ai;Connect 0.0.0.0/0 443-443;Tls openrouter.ai 443-443 System'
    entry=(--entry local/lash_dev_serve@1/main/main --grant 'Env=OPENROUTER_MODEL' --grant 'Secret:api_key=env:OPENROUTER_API_KEY to openrouter.ai')
fi

unset HIRSEL_RECORD
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
data="$work/data"
if [[ "$mode" == --responses ]]; then
    umask 077
    mkdir -p -- "$LASH_DATA"
    LASH_DATA=$(cd -- "$LASH_DATA" && pwd)
    data="$LASH_DATA/session"
    # Never reopen the same transcript under another provider project or model.
    binding="$LASH_DATA/.responses"
    if [[ ! -e "$binding" ]]; then
        if [[ -n $(ls -A -- "$LASH_DATA") ]]; then
            echo "Use an empty directory or an existing Responses directory." >&2
            exit 1
        fi
        (set -o noclobber; printf '%s' "$LASH_RESPONSES" > "$binding")
    fi
    if [[ $(cat -- "$binding") != "$LASH_RESPONSES" ]]; then
        echo "This directory belongs to another Responses project or model." >&2
        exit 1
    fi
    mkdir -p -- "$data"
else
    mkdir "$data"
fi
# hirsel takes a package path only from inside its workspace.
cd -- "$here/.."
"${HIRSEL:-hirsel}" build harness/serve --frozen --compile-timeout 30m --dir "$data" \
    --grant Stdin --grant Stdout --grant Clock --grant Random --grant Tasks --grant Telemetry --grant "Net=$net" \
    "${entry[@]}" -o "$work/gateway"

case "$mode" in
    --scripted) node "$here/ts-client/demo.ts" "$work/gateway" --scripted ;;
    --live) OPENROUTER_API_KEY="$OPENROUTER_API_KEY" node "$here/ts-client/demo.ts" "$work/gateway" --live "$@" ;;
    --responses) OPENAI_API_KEY="$OPENAI_API_KEY" "${HIRSEL:-hirsel}" launcher run "$work/gateway" ;;
    --gateway) OPENROUTER_API_KEY="$OPENROUTER_API_KEY" "${HIRSEL:-hirsel}" launcher run "$work/gateway" ;;
esac
