#!/bin/bash
# Run Harbor with Claude Code + Claude Opus 5.5, billed to a Claude Pro/Max
# subscription instead of an API key.
#
# Usage:
#   ./scripts/run_claude_code_opus_5_5_subscription.sh -p tasks/strategy-ant-colony
#   ./scripts/run_claude_code_opus_5_5_subscription.sh --ak reasoning_effort=xhigh -p tasks/<task>
#
# One-time setup on the machine that runs the benchmark:
#   claude setup-token            # log in with the subscription account
#   echo 'CLAUDE_CODE_OAUTH_TOKEN=<token>' >> .env
# or, with no local claude, log in inside an E2B sandbox and pull the token:
#   python scripts/e2b_auth.py login && python scripts/e2b_auth.py pull
#   echo "CLAUDE_CODE_OAUTH_TOKEN_FILE=$HOME/.gamecraft-auth/claude-oauth-token" >> .env
#
# Runs each trial in an E2B sandbox by default (needs E2B_API_KEY and
# `uv pip install 'harbor[e2b]'`); set GAMECRAFT_BENCH_ENV=local to use
# LocalSubprocessEnvironment on a Linux host instead.
#
# Defaults to --ak reasoning_effort=max (Claude Code's --effort max).
# Override the model with CLAUDE_SUBSCRIPTION_MODEL.
#
# API-key / proxy variables in .env (ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN,
# ANTHROPIC_BASE_URL) are left alone for the judge but are blanked inside the
# agent by LocalClaudeCodeSubscription, so the run always uses the plan.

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

# CLAUDE_CODE_OAUTH_TOKEN_FILE: read the token from a file instead (for
# example the one scripts/e2b_auth.py pull writes).
if [ -z "${CLAUDE_CODE_OAUTH_TOKEN:-}" ] && [ -n "${CLAUDE_CODE_OAUTH_TOKEN_FILE:-}" ]; then
    CLAUDE_CODE_OAUTH_TOKEN="$(tr -d '[:space:]' < "$CLAUDE_CODE_OAUTH_TOKEN_FILE")"
fi
if [ -z "${CLAUDE_CODE_OAUTH_TOKEN:-}" ]; then
    echo "error: CLAUDE_CODE_OAUTH_TOKEN not set. Run 'claude setup-token' (or scripts/e2b_auth.py) and put the token in .env" >&2
    exit 1
fi
export CLAUDE_CODE_OAUTH_TOKEN

: "${CLAUDE_SUBSCRIPTION_MODEL:=claude-opus-5-5}"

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
    --agent-import-path gamecraft_bench.local_agents:LocalClaudeCodeSubscription \
    --jobs-dir "$GAMECRAFT_BENCH_JOBS_ROOT" \
    --model "$CLAUDE_SUBSCRIPTION_MODEL" \
    --ae "CLAUDE_CODE_OAUTH_TOKEN=$CLAUDE_CODE_OAUTH_TOKEN" \
    "${effort_flags[@]}" \
    ${delete_flag} \
    "$@"
