"""Drive a whole ``harbor run`` from an E2B sandbox instead of this machine.

Harbor's driver process has to stay alive for the full job: it starts each
trial's sandbox, enforces the agent timeout, runs the verifier and downloads
the results. A laptop that sleeps or a cloud VM that gets reclaimed kills it
mid-job and leaves the trial sandboxes orphaned. This script starts the
driver in its own long-lived E2B "runner" sandbox (same template as the
trials), so the job survives the machine that launched it.

    python scripts/e2b_runner.py start -- scripts/run_codex_gpt_6_2_astra_subscription.sh -p tasks/<task>
    python scripts/e2b_runner.py status [<sandbox-id>]
    python scripts/e2b_runner.py fetch  [<sandbox-id>] --dest ../gamecraft-bench-jobs
    python scripts/e2b_runner.py extend [<sandbox-id>]   # another 24 h

``start`` uploads the git-tracked files of this checkout, installs Harbor in
the runner, and copies in the plan logins (see scripts/e2b_auth.py) and the
judge / E2B keys from the current environment. Nothing is written to the
repo. Needs E2B_API_KEY, and the template already built (any normal run
builds it).
"""

from __future__ import annotations

import argparse
import io
import os
import shlex
import subprocess
import sys
import tarfile
import time
from pathlib import Path

from e2b import Sandbox, SandboxQuery, SandboxState

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from gamecraft_bench.e2b_env import _template_hash  # noqa: E402

METADATA = {"purpose": "gamecraft-runner"}
REMOTE_REPO = "/root/gamecraft-bench"
REMOTE_AUTH = "/root/.gamecraft-auth"
REMOTE_JOBS = "/root/jobs"
LOG = "/root/runner.log"
DAY = 24 * 3600
HARBOR = "harbor[e2b]==0.20.0"  # 0.28 breaks LocalClaudeCode

# Forwarded from the local environment into the runner's .env.
_FORWARD = (
    "E2B_API_KEY",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "GAMECRAFT_BENCH_JUDGE",
    "GAMECRAFT_BENCH_JUDGE_MODEL",
    "CLAUDE_SUBSCRIPTION_MODEL",
    "CODEX_SUBSCRIPTION_MODEL",
)


def _sh(sb: Sandbox, cmd: str, timeout: int = 900) -> str:
    r = sb.commands.run(f"{cmd} ; true", user="root", timeout=timeout)
    return r.stdout + r.stderr


def _repo_tar() -> bytes:
    files = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=REPO_ROOT, check=True, capture_output=True,
    ).stdout.split(b"\0")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for f in filter(None, files):
            path = REPO_ROOT / f.decode()
            if path.is_file():
                tar.add(path, arcname=f.decode())
    return buf.getvalue()


def _local_file(env_var: str, default: Path) -> Path:
    value = os.environ.get(env_var)
    return Path(value).expanduser() if value else default


def _resolve(sandbox_id: str | None) -> Sandbox:
    if sandbox_id:
        return Sandbox.connect(sandbox_id)
    query = SandboxQuery(metadata=METADATA, state=[SandboxState.RUNNING])
    items = Sandbox.list(query=query).next_items()
    if not items:
        sys.exit("No running gamecraft-runner sandbox; pass its id.")
    if len(items) > 1:
        ids = ", ".join(i.sandbox_id for i in items)
        sys.exit(f"Several runner sandboxes are running ({ids}); pass one id.")
    return Sandbox.connect(items[0].sandbox_id)


def start(args: argparse.Namespace) -> int:
    cmd = [c for c in args.command if c != "--"]
    if not cmd:
        sys.exit("Give the wrapper to run after --, e.g. -- scripts/run_...sh -p tasks/<task>")

    auth = Path.home() / ".gamecraft-auth"
    claude_token = _local_file("CLAUDE_CODE_OAUTH_TOKEN_FILE", auth / "claude-oauth-token")
    codex_auth = _local_file("CODEX_AUTH_JSON_PATH", auth / "codex-auth.json")

    alias = f"gamecraft-bench-{_template_hash()}"
    sb = Sandbox.create(template=alias, timeout=DAY, metadata=METADATA)
    print(f"runner sandbox {sb.sandbox_id} (template {alias})", file=sys.stderr)

    sb.files.write("/root/repo.tgz", _repo_tar(), user="root")
    print(_sh(sb, f"mkdir -p {REMOTE_REPO} && tar -xzf /root/repo.tgz -C {REMOTE_REPO} "
                  f"&& rm /root/repo.tgz"), end="")

    env_lines = [f"{k}={shlex.quote(os.environ[k])}" for k in _FORWARD if os.environ.get(k)]
    _sh(sb, f"mkdir -p {REMOTE_AUTH} && chmod 700 {REMOTE_AUTH}")
    if os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
        env_lines.append(f"CLAUDE_CODE_OAUTH_TOKEN={shlex.quote(os.environ['CLAUDE_CODE_OAUTH_TOKEN'])}")
    elif claude_token.is_file():
        sb.files.write(f"{REMOTE_AUTH}/claude-oauth-token", claude_token.read_bytes(), user="root")
        env_lines.append(f"CLAUDE_CODE_OAUTH_TOKEN_FILE={REMOTE_AUTH}/claude-oauth-token")
    if codex_auth.is_file():
        sb.files.write(f"{REMOTE_AUTH}/codex-auth.json", codex_auth.read_bytes(), user="root")
        env_lines.append(f"CODEX_AUTH_JSON_PATH={REMOTE_AUTH}/codex-auth.json")
    sb.files.write(f"{REMOTE_REPO}/.env", "\n".join(env_lines) + "\n", user="root")
    _sh(sb, f"chmod 600 {REMOTE_AUTH}/* {REMOTE_REPO}/.env")

    print("installing harbor in the runner...", file=sys.stderr)
    out = _sh(sb, f"cd {REMOTE_REPO} && python3 -m venv .venv && "
                  f".venv/bin/pip install -q -e . '{HARBOR}' 2>&1 | tail -3 && "
                  ".venv/bin/harbor --version")
    print(out, end="", file=sys.stderr)

    run = " ".join(shlex.quote(c) for c in cmd)
    sb.commands.run(
        f"cd {REMOTE_REPO} && GAMECRAFT_BENCH_JOBS_ROOT={REMOTE_JOBS} "
        f"nohup {run} > {LOG} 2>&1 &",
        user="root", background=True,
    )
    time.sleep(5)
    print(_sh(sb, f"tail -n 5 {LOG}"), end="")
    print(sb.sandbox_id)
    return 0


def status(args: argparse.Namespace) -> int:
    sb = _resolve(args.sandbox_id)
    print(_sh(sb, f"pgrep -f '[h]arbor run' >/dev/null && echo RUNNING || echo FINISHED; "
                  f"tail -n {args.lines} {LOG}; "
                  f"ls {REMOTE_JOBS} 2>/dev/null; "
                  f"cat {REMOTE_JOBS}/*/result.json 2>/dev/null | head -c 4000"))
    info = sb.get_info()
    print(f"sandbox {sb.sandbox_id} ends at {info.end_at}")
    return 0


def fetch(args: argparse.Namespace) -> int:
    sb = _resolve(args.sandbox_id)
    _sh(sb, f"tar -czf /root/jobs.tgz -C {REMOTE_JOBS} .", timeout=1800)
    data = sb.files.read("/root/jobs.tgz", format="bytes", user="root")
    dest: Path = args.dest.expanduser()
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(dest, filter="data")
    print(dest)
    return 0


def extend(args: argparse.Namespace) -> int:
    sb = _resolve(args.sandbox_id)
    sb.set_timeout(DAY)
    print(f"sandbox {sb.sandbox_id} now ends at {sb.get_info().end_at}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="action", required=True)
    p = sub.add_parser("start")
    p.add_argument("command", nargs=argparse.REMAINDER)
    p.set_defaults(func=start)
    p = sub.add_parser("status")
    p.add_argument("sandbox_id", nargs="?")
    p.add_argument("--lines", type=int, default=20)
    p.set_defaults(func=status)
    p = sub.add_parser("fetch")
    p.add_argument("sandbox_id", nargs="?")
    p.add_argument("--dest", type=Path, default=REPO_ROOT.parent / "gamecraft-bench-jobs")
    p.set_defaults(func=fetch)
    p = sub.add_parser("extend")
    p.add_argument("sandbox_id", nargs="?")
    p.set_defaults(func=extend)
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
