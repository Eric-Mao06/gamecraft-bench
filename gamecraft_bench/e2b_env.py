"""E2B sandbox environment for GameCraft-Bench.

Harbor's stock ``E2BEnvironment`` builds one E2B template per task from
``tasks/<task>/environment/Dockerfile``. Those Dockerfiles are placeholders
(``FROM ubuntu:24.04``): the benchmark was built around
``LocalSubprocessEnvironment``, which borrows Godot, Xvfb, the asset
libraries and the agent CLIs from the host.

This subclass instead builds a single shared template from
``docker/e2b/Dockerfile`` (build context = repo root) that bakes all of that
in, then reuses it for every task. On top of the stock behaviour it:

- copies ``tasks/<task>/workspace/`` into ``/workspace`` like the local env,
- forwards the same judge / Godot env vars the local env injects
  (``config.env_for_subprocess``), with sandbox-side paths,
- runs the stuck-Godot watchdog inside the sandbox,
- downloads ``/workspace/game`` to ``<trial>/sandbox/workspace/game`` before
  the sandbox is killed, so the dashboard and manual inspection keep working.

Usage::

    harbor run --environment-import-path gamecraft_bench.e2b_env:GameCraftE2BEnvironment ...

Requires ``E2B_API_KEY`` and ``harbor[e2b]``.
"""

from __future__ import annotations

import hashlib
import shlex
import tarfile
import tempfile
from pathlib import Path
from typing import override

from harbor.environments.e2b import E2BEnvironment

from gamecraft_bench import config

E2B_DIR = config.REPO_ROOT / "docker" / "e2b"
DOCKERFILE = E2B_DIR / "Dockerfile"

# Files baked into the template. A change to any of them changes the
# template alias, so the next run rebuilds instead of using a stale image.
_TEMPLATE_INPUTS = (
    "docker/e2b",
    "gamecraft_bench",
    "tools",
    "scripts/fetch_assets.py",
    "scripts/fetch_oga_assets.py",
    "scripts/catalog.json",
    "scripts/catalog_oga.json",
    "pyproject.toml",
)

# Paths as they exist inside the template (see docker/e2b/Dockerfile).
_SANDBOX_ENV_OVERRIDES = {
    "GAMECRAFT_BENCH_GODOT_BIN": "/usr/local/bin/godot",
    "GAMECRAFT_BENCH_PYTEST_BIN": "pytest",
    "GODOT_SILENCE_ROOT_WARNING": "1",
    "PYTHONPATH": "/opt/gamecraft-bench",
    "PATH": "/root/.local/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
}

_GAME_ARCHIVE = "/tmp/gamecraft-game.tar.gz"


def _template_hash() -> str:
    h = hashlib.sha256()
    for rel in _TEMPLATE_INPUTS:
        root = config.REPO_ROOT / rel
        paths = [root] if root.is_file() else sorted(root.rglob("*"))
        for p in paths:
            if not p.is_file() or "__pycache__" in p.parts:
                continue
            h.update(p.relative_to(config.REPO_ROOT).as_posix().encode())
            h.update(p.read_bytes())
    return h.hexdigest()[:12]


class GameCraftE2BEnvironment(E2BEnvironment):
    """E2B environment that runs every task on one shared benchmark template."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._template_name = f"gamecraft-bench-{_template_hash()}"

    @property
    @override
    def _environment_definition_path(self) -> Path:
        return DOCKERFILE

    @override
    def _validate_definition(self):
        if not DOCKERFILE.is_file():
            raise FileNotFoundError(f"E2B template Dockerfile not found: {DOCKERFILE}")

    @override
    async def _create_template(self):
        from e2b import AsyncTemplate, Template

        self.logger.info(
            "Building E2B template %s (first build downloads the asset "
            "libraries and takes a while)",
            self._template_name,
        )
        template = Template(
            file_context_path=str(config.REPO_ROOT),
            file_ignore_patterns=[
                ".git",
                ".venv",
                "assets",
                "media",
                "tasks",
                "**/__pycache__",
            ],
        ).from_dockerfile(dockerfile_content_or_path=str(DOCKERFILE))

        build_kwargs = {}
        if self._effective_cpus is not None:
            build_kwargs["cpu_count"] = self._effective_cpus
        if self._effective_memory_mb is not None:
            build_kwargs["memory_mb"] = self._effective_memory_mb
        await AsyncTemplate.build(
            template=template, alias=self._template_name, **build_kwargs
        )

    @override
    async def start(self, force_build: bool):
        await super().start(force_build)
        await self._populate_workspace_template()
        await super().exec(
            "nohup /usr/local/bin/gamecraft-godot-watchdog >/dev/null 2>&1 &",
            user="root",
        )

    @override
    async def exec(
        self,
        command: str,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        timeout_sec: int | None = None,
        user: str | int | None = None,
    ):
        merged = self._sandbox_env()
        if env:
            merged.update(env)
        return await super().exec(
            command, cwd=cwd, env=merged, timeout_sec=timeout_sec, user=user
        )

    @override
    async def stop(self, delete: bool):
        if self._sandbox is not None:
            try:
                await self._download_game()
            except Exception as exc:  # noqa: BLE001
                self.logger.warning("Could not download /workspace/game: %s", exc)
        await super().stop(delete)

    # Agents and the verifier run as root here (Harbor's E2B exec default),
    # and the dirs Harbor creates (e.g. Codex's /tmp/codex-secrets) are
    # root-owned, so file transfers must also act as root rather than the
    # template's default "user".

    @override
    async def upload_file(self, source_path: Path | str, target_path: str):
        if not self._sandbox:
            raise RuntimeError("Sandbox not found. Please start the environment first.")
        await self._sandbox.files.write(
            target_path, Path(source_path).read_bytes(), user="root"
        )

    @override
    async def upload_dir(self, source_dir: Path | str, target_dir: str):
        for path in sorted(Path(source_dir).rglob("*")):
            if path.is_file():
                rel = path.relative_to(source_dir).as_posix()
                await self.upload_file(path, f"{target_dir.rstrip('/')}/{rel}")

    @override
    async def download_file(self, source_path: str, target_path: Path | str):
        if not self._sandbox:
            raise RuntimeError("Sandbox not found. Please start the environment first.")
        Path(target_path).write_bytes(
            await self._sandbox.files.read(source_path, format="bytes", user="root")
        )

    # ------------------------------------------------------------------

    @staticmethod
    def _sandbox_env() -> dict[str, str]:
        env = config.env_for_subprocess()
        env.update(_SANDBOX_ENV_OVERRIDES)
        env["GAME_PROJECT_PATH"] = config.GAME_PROJECT_PATH
        return env

    async def _populate_workspace_template(self) -> None:
        task_root = self.environment_dir.parent
        for name in config.WORKSPACE_TEMPLATE_DIRS:
            src = task_root / name
            if src.is_dir():
                await self.upload_dir(src, "/workspace")
                self.logger.info("Copied workspace template '%s' into sandbox", name)

    async def _download_game(self) -> None:
        project = config.GAME_PROJECT_PATH
        result = await super().exec(
            f"test -d {shlex.quote(project)} && "
            f"tar -czf {_GAME_ARCHIVE} --exclude=.godot "
            f"-C {shlex.quote(str(Path(project).parent))} "
            f"{shlex.quote(Path(project).name)}",
            user="root",
        )
        if result.return_code != 0:
            self.logger.info("No %s to download", project)
            return

        dest = Path(self.trial_paths.trial_dir).resolve() / "sandbox" / "workspace"
        dest.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "game.tar.gz"
            await self.download_file(_GAME_ARCHIVE, archive)
            with tarfile.open(archive) as tar:
                tar.extractall(dest, filter="data")
        self.logger.info("Downloaded %s to %s", project, dest / Path(project).name)
