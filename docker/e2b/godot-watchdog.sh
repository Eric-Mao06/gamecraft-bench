#!/bin/bash
# Kill agent-launched Godot processes that have run longer than
# STUCK_GODOT_KILL_SEC (default 300s). Same policy as the watchdog in
# gamecraft_bench/local_env.py: the verifier's own Godot calls are bounded
# well below that, so anything older is an agent invocation that hung
# (typically `--quit-after` placed after the `--` separator).
KILL_SEC="${STUCK_GODOT_KILL_SEC:-300}"
POLL_SEC="${WATCHDOG_POLL_SEC:-30}"
while sleep "$POLL_SEC"; do
    ps -eo pid=,etimes=,comm= | while read -r pid etimes comm; do
        case "$comm" in
            *godot*)
                if [ "$etimes" -ge "$KILL_SEC" ]; then
                    kill -TERM "$pid" 2>/dev/null || true
                fi
                ;;
        esac
    done
done
