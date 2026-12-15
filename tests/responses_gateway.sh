#!/usr/bin/env bash
# Exercise the real launcher without supplying a network-capable provider.
set -euo pipefail
cd "$(dirname "$0")/.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export HIRSEL="$work/cli" OPENAI_API_KEY=fixture OPENAI_MODEL=model OPENAI_PROJECT=proj_demo LASH_DATA="$work/data"
cat > "$HIRSEL" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
case $1 in
    build)
        [[ -z ${OPENAI_API_KEY:-} ]]
        [[ "$*" == *"local/lash_dev_serve@1/main/responses"* ]]
        [[ "$*" == *"env:OPENAI_API_KEY to api.openai.com"* && "$*" != *"openrouter"* ]]
        ;;
    launcher)
        [[ $OPENAI_API_KEY == fixture && $LASH_RESPONSES == proj_demo/model ]]
        printf '%s\n' "$LASH_RESPONSES" >> "$LASH_DATA/starts"
        ;;
    *) exit 42 ;;
esac
STUB
chmod +x "$HIRSEL"
harness/serve.sh --responses
harness/serve.sh --responses
[[ $(wc -l < "$LASH_DATA/starts") == 2 ]]
for change in OPENAI_PROJECT=proj_other OPENAI_MODEL=unknown OPENAI_PROJECT=invalid; do
    if env "$change" harness/serve.sh --responses 2>"$work/error"; then
        exit 1
    fi
    grep -Eq 'another Responses project or model|Expected a project id' "$work/error"
done
[[ $(wc -l < "$LASH_DATA/starts") == 2 ]]
