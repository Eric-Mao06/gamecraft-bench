# Shared E2B sandbox template for every GameCraft-Bench task.
#
# Built once by gamecraft_bench.e2b_env:GameCraftE2BEnvironment (build
# context = repo root) and reused by all 140 tasks. It reproduces what the
# README's "Install" section sets up on a bare Ubuntu host, plus the agent
# CLIs, so neither the agent nor the verifier depends on the machine that
# launches `harbor run`.
#
# Contents:
#   - Godot 4.6.2 + Xvfb / xdotool / ffmpeg (verifier replay, screenshot.sh)
#   - Python 3.12 + the verifier's judge SDKs, gamecraft_bench on PYTHONPATH
#   - Kenney + OpenGameArt (CC0) asset libraries at /workspace/assets/...
#   - tools/ at /workspace/tools (and /tools)
#   - Claude Code and Codex CLIs on PATH
FROM ubuntu:24.04

USER root
ENV DEBIAN_FRONTEND=noninteractive
ENV GODOT_SILENCE_ROOT_WARNING=1
ENV GAMECRAFT_BENCH_GODOT_BIN=/usr/local/bin/godot
ENV PYTHONPATH=/opt/gamecraft-bench
ENV PATH=/root/.local/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin

RUN apt-get update && apt-get install -y --no-install-recommends \
        xvfb xdotool ffmpeg x11-utils x11-xserver-utils \
        libxcursor1 libxinerama1 libxrandr2 libxi6 libgl1 libegl1 \
        libfontconfig1 libasound2t64 libpulse0 mesa-utils \
        unzip p7zip-full ca-certificates curl git ripgrep procps jq \
        python3 python3-pip python3-venv \
    && rm -rf /var/lib/apt/lists/*

# Godot 4.6.2 (pinned, same build as the README).
RUN mkdir -p /opt/godot && cd /opt/godot \
    && curl -fsSL -o godot.zip https://github.com/godotengine/godot/releases/download/4.6.2-stable/Godot_v4.6.2-stable_linux.x86_64.zip \
    && unzip -oq godot.zip && rm godot.zip \
    && mv Godot_v4.6.2-stable_linux.x86_64 godot && chmod +x godot \
    && ln -sf /opt/godot/godot /usr/local/bin/godot \
    && godot --version

# Verifier / judge Python deps (the verifier does not import harbor).
RUN pip3 install --no-cache-dir --break-system-packages \
        "pytest>=8.0" "pytest-json-ctrf>=0.5.0" \
        "anthropic>=0.40.0" "openai>=1.55.0" "google-genai>=0.3.0"

# Node + agent CLIs. Claude Code uses the native installer (lands in
# /root/.local/bin, which LocalClaudeCode already puts on PATH).
RUN curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/* \
    && npm install -g @openai/codex \
    && codex --version
RUN curl -fsSL https://claude.ai/install.sh | bash \
    && ln -sf /root/.local/bin/claude /usr/local/bin/claude \
    && claude --version

# Benchmark code, tools and asset catalogs.
COPY pyproject.toml README.md /opt/gamecraft-bench/
COPY gamecraft_bench /opt/gamecraft-bench/gamecraft_bench
COPY scripts /opt/gamecraft-bench/scripts
COPY tools /opt/gamecraft-bench/tools
COPY docker/e2b/godot-watchdog.sh /usr/local/bin/gamecraft-godot-watchdog

RUN chmod +x /usr/local/bin/gamecraft-godot-watchdog /opt/gamecraft-bench/tools/*.sh \
    && mkdir -p /workspace/assets \
    && ln -sfn /opt/gamecraft-bench/tools /workspace/tools \
    && ln -sfn /opt/gamecraft-bench/tools /tools

# Shared asset pools, baked in so every sandbox starts with them.
# kenney.nl now serves pack zips only through short-lived signed links and
# refuses scripted requests, so fetch_assets.py falls back to each pack's
# mirror_urls in scripts/catalog.json (Wayback Machine snapshots of the same
# zips, or Kenney's own OpenGameArt uploads). The Wayback Machine drops some
# connections under load, so a second pass retries only what failed. Two
# packs (tower-defense, yellow-paint-pack) have no mirror; a missing pack
# must not fail the whole template.
RUN cd /opt/gamecraft-bench \
    && (python3 scripts/fetch_assets.py --dest /workspace/assets/library \
        || python3 scripts/fetch_assets.py --dest /workspace/assets/library \
        || echo "WARNING: some Kenney packs failed to download") \
    && echo "Kenney packs present: $(find /workspace/assets/library -mindepth 2 -maxdepth 2 -type d | wc -l)" \
    && python3 scripts/fetch_oga_assets.py --license CC0 --dest /workspace/assets/library-oga

WORKDIR /workspace
