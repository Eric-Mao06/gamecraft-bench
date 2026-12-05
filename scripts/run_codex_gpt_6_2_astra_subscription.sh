#!/bin/bash
# Run Harbor with Codex CLI + GPT-6.2 Astra, billed to a ChatGPT plan
# (Plus/Pro/Edu/Enterprise) instead of an API key.
#
# Usage:
#   ./scripts/run_codex_gpt_6_2_astra_subscription.sh -p tasks/strategy-ant-colony
#   ./scripts/run_codex_gpt_6_2_astra_subscription.sh --ak reasoning_effort=xhigh -p tasks/<task>
#
# One-time setup on the machine that runs the benchmark:
#   codex login --device-auth     # sign in with the ChatGPT account
#                                 # (writes ~/.codex/auth.json)
# Or copy an existing ~/.codex/auth.json there and point CODEX_AUTH_JSON_PATH at it.
# Or log in inside an E2B sandbox and pull the file:
#   python scripts/e2b_auth.py login && python scripts/e2b_auth.py pull
#   echo "CODEX_AUTH_JSON_PATH=$HOME/.gamecraft-auth/codex-auth.json" >> .env
#
# Runs each trial in an E2B sandbox by default (needs E2B_API_KEY and
# `uv pip install 'harbor[e2b]'`); set GAMECRAFT_BENCH_ENV=local to use
# LocalSubprocessEnvironment on a Linux host instead.
#
# Defaults to --ak reasoning_effort=max (-c model_reasoning_effort=max).
# Override the model slug with CODEX_SUBSCRIPTION_MODEL.
#
# OPENAI_API_KEY in .env stays available to the judge, but
# LocalCodexSubscription blanks it inside the agent so the plan login is used.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_ROOT"

if [ -f ".venv/bin/activate" ]; then
    # shellcheck disable=SC1091
    source ".venv/bin/activate"
fi

if [ -f ".env" ]; then
    set -a
    # shellcheck disable=SC1091
    source ".env"
    set +a
fi

export PYTHONPATH="$REPO_ROOT:${PYTHONPATH:-}"

auth_json="${CODEX_AUTH_JSON_PATH:-$HOME/.codex/auth.json}"
if [ ! -f "$auth_json" ]; then
    echo "error: $auth_json not found. Run 'codex login --device-auth' with your ChatGPT account first" >&2
    exit 1
fi
if grep -q '"OPENAI_API_KEY": *"sk-' "$auth_json" && ! grep -q '"tokens"' "$auth_json"; then
    echo "error: $auth_json holds an API key, not a ChatGPT login. Run 'codex logout && codex login --device-auth'" >&2
    exit 1
fi

: "${CODEX_SUBSCRIPTION_MODEL:=gpt-6.2-astra}"

# Default to --no-delete unless the caller passed an explicit choice.
delete_flag="--no-delete"
for arg in "$@"; do
    case "$arg" in
        --delete|--no-delete) delete_flag=""; break ;;
    esac
done

: "${GAMECRAFT_BENCH_JOBS_ROOT:=$REPO_ROOT/../gamecraft-bench-jobs}"
mkdir -p "$GAMECRAFT_BENCH_JOBS_ROOT"

effort_flags=(--ak reasoning_effort=max)
for arg in "$@"; do
    case "$arg" in
        reasoning_effort=?*|--ak=reasoning_effort=?*) effort_flags=() ;;
    esac
done

auth_flags=(--ae CODEX_FORCE_AUTH_JSON=1)
if [ -n "${CODEX_AUTH_JSON_PATH:-}" ]; then
    auth_flags=(--ae "CODEX_AUTH_JSON_PATH=$CODEX_AUTH_JSON_PATH")
fi

# Where trials run: "e2b" (default; one E2B sandbox per trial, needs
# E2B_API_KEY) or "local" (LocalSubprocessEnvironment on this Linux host).
case "${GAMECRAFT_BENCH_ENV:-e2b}" in
    e2b)
        if [ -z "${E2B_API_KEY:-}" ]; then
            echo "error: E2B_API_KEY not set (put it in .env, or use GAMECRAFT_BENCH_ENV=local)" >&2
            exit 1
        fi
        env_import=gamecraft_bench.e2b_env:GameCraftE2BEnvironment ;;
    local) env_import=gamecraft_bench.local_env:LocalSubprocessEnvironment ;;
    *) echo "error: GAMECRAFT_BENCH_ENV must be e2b or local" >&2; exit 1 ;;
esac

exec harbor run \
    --environment-import-path "$env_import" \
    --agent-import-path gamecraft_bench.local_agents:LocalCodexSubscription \
    --jobs-dir "$GAMECRAFT_BENCH_JOBS_ROOT" \
    --model "$CODEX_SUBSCRIPTION_MODEL" \
    "${auth_flags[@]}" \
    "${effort_flags[@]}" \
    ${delete_flag} \
    "$@"
