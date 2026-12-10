#!/usr/bin/env bash
set -euo pipefail

output=${1:?usage: configure-local-bucket.sh OUTPUT_EXECUTABLE}
installation=$("${HIRSEL:-hirsel}" env --json | jq -er '.result.installed_root')
helper="$installation/libexec/hirsel/local_bucket"
if [[ "$helper" != /* || ! -x "$helper" ]]; then
    printf 'The selected Hirsel installation is missing its local_bucket executable.\n' >&2
    exit 1
fi

temp=$(mktemp -- "${output}.XXXXXX")
trap 'rm -f -- "$temp"' EXIT
{
    printf '#!/bin/bash\nset -euo pipefail\n'
    # The launcher clears helper environments and provides the bucket configuration on stdin.
    # Prepend the arena setting while forwarding credentials and later commands through a pipe.
    printf 'exec %q "$@" < <(printf "handler_bytes 16777216\\n"; exec /bin/cat)\n' "$helper"
} > "$temp"
chmod 0755 "$temp"
mv -fT -- "$temp" "$output"
