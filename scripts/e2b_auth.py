"""Log Claude Code and Codex in to your own plans inside an E2B sandbox.

For running the *_subscription.sh wrappers from a machine where you can't
(or don't want to) run ``claude setup-token`` / ``codex login`` yourself,
such as a cloud VM. The logins happen in a small E2B sandbox; you approve
them in a browser (a phone works). The sandbox is then paused, so the
credentials outlive the machine that started the login, and ``pull`` copies
them out again whenever a new machine needs them.

    python scripts/e2b_auth.py login        # prints two links, asks for the Claude code
    python scripts/e2b_auth.py pull         # -> ~/.gamecraft-auth/{claude-oauth-token,codex-auth.json}

Then, in .env:

    CLAUDE_CODE_OAUTH_TOKEN_FILE=~/.gamecraft-auth/claude-oauth-token
    CODEX_AUTH_JSON_PATH=~/.gamecraft-auth/codex-auth.json

The sandbox is found by its metadata (purpose=gamecraft-auth). Needs
E2B_API_KEY. The Claude token is valid for a year; the Codex login refreshes
itself, but each trial gets its own copy of auth.json, so re-run ``pull``
(or ``login``) if Codex starts reporting an expired session.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

from e2b import Sandbox, SandboxQuery, SandboxState

METADATA = {"purpose": "gamecraft-auth"}
CLAUDE_TOKEN = "/root/claude-oauth-token"
CODEX_AUTH = "/root/.codex/auth.json"
DEFAULT_DEST = Path.home() / ".gamecraft-auth"

_SETUP = (
    "apt-get update -qq && apt-get install -y -qq tmux >/dev/null && "
    "npm install -g @openai/codex >/dev/null 2>&1 && "
    "curl -fsSL https://claude.ai/install.sh | bash >/dev/null 2>&1 && "
    "ln -sf /root/.local/bin/claude /usr/local/bin/claude"
)
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _run(sb: Sandbox, cmd: str, timeout: int = 600) -> str:
    return sb.commands.run(f"{cmd} ; true", user="root", timeout=timeout).stdout


def _find() -> Sandbox | None:
    query = SandboxQuery(
        metadata=METADATA, state=[SandboxState.RUNNING, SandboxState.PAUSED]
    )
    items = Sandbox.list(query=query).next_items()
    return Sandbox.connect(items[0].sandbox_id) if items else None


def login(_: argparse.Namespace) -> int:
    sb = _find() or Sandbox.create(template="base", timeout=3600, metadata=METADATA)
    print(f"sandbox {sb.sandbox_id}", file=sys.stderr)
    _run(sb, _SETUP)

    # Codex: device-code login, no paste-back needed.
    _run(sb, "tmux kill-server 2>/dev/null; rm -f /root/codex-login.log; "
         "tmux new-session -d -s codex -x 300 -y 50 "
         "'codex login --device-auth 2>&1 | tee /root/codex-login.log; sleep 3600'")
    # Claude: a wide pane so the URL is not wrapped; never resize it, the
    # TUI exits on resize and the pending login is lost.
    _run(sb, "tmux new-session -d -s claude -x 400 -y 60 "
         "'claude setup-token; sleep 3600'")
    time.sleep(12)

    codex_out = _ANSI.sub("", _run(sb, "cat /root/codex-login.log"))
    claude_out = _run(sb, "tmux capture-pane -p -J -t claude -S -200")
    device_url = re.search(r"https://auth\.openai\.com/\S+", codex_out)
    device_code = re.search(r"\b[A-Z0-9]{4}-[A-Z0-9]{4,6}\b", codex_out)
    claude_url = re.search(r"https://claude\.ai/oauth/\S+", claude_out)
    if not (device_url and device_code and claude_url):
        print(codex_out, claude_out, sep="\n", file=sys.stderr)
        return 1

    print(f"1. Codex: open {device_url.group(0)} and enter {device_code.group(0)}")
    print(f"2. Claude: open {claude_url.group(0)}, approve, and paste the code below.")
    code = input("Claude code: ").strip()
    _run(sb, f"tmux send-keys -t claude -l {_shell_quote(code)}; sleep 1; "
         "tmux send-keys -t claude Enter")

    for _ in range(60):
        pane = _run(sb, "tmux capture-pane -p -J -t claude -S -200")
        token = re.findall(r"sk-ant-oat[\w-]+", pane)
        if token:
            sb.files.write(CLAUDE_TOKEN, token[-1] + "\n", user="root")
            _run(sb, f"chmod 600 {CLAUDE_TOKEN}")
            break
        time.sleep(2)
    else:
        print("Claude login did not finish; run login again.", file=sys.stderr)
        return 1

    print("Waiting for the Codex login...", file=sys.stderr)
    for _ in range(450):
        if "Successfully logged in" in _run(sb, "cat /root/codex-login.log"):
            break
        time.sleep(2)
    else:
        print("Codex login did not finish; run login again.", file=sys.stderr)
        return 1

    _run(sb, "tmux kill-server")
    sb.pause()
    print(f"Logged in. Sandbox {sb.sandbox_id} is paused; run `pull` next.")
    return 0


def pull(args: argparse.Namespace) -> int:
    sb = _find()
    if sb is None:
        print("No gamecraft-auth sandbox found; run `login` first.", file=sys.stderr)
        return 1
    dest: Path = args.dest.expanduser()
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    for src, name in ((CLAUDE_TOKEN, "claude-oauth-token"), (CODEX_AUTH, "codex-auth.json")):
        out = dest / name
        out.write_bytes(sb.files.read(src, format="bytes", user="root"))
        out.chmod(0o600)
        print(out)
    sb.pause()
    return 0


def _shell_quote(s: str) -> str:
    return "'" + s.replace("'", "'\"'\"'") + "'"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login").set_defaults(func=login)
    p = sub.add_parser("pull")
    p.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    p.set_defaults(func=pull)
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
