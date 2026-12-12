# syntax=docker/dockerfile:1

# Bare image: the app with no GPU userspace.
FROM ubuntu:24.04 AS base

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/home/runner \
    PATH=/opt/venv/bin:$PATH

# bubblewrap gives the app its per-command filesystem boundary, inside the
# container as well as on bare metal. compose.yaml lifts the seccomp profile
# Docker's default would use to block it, and AppArmor too (or, for hardened
# deployments, applies deploy/apparmor/handoff-runner instead).
#
# libgomp1/libbrotli1 are runtime libraries the managed llama.cpp release
# binaries link against; without them the downloaded llama-server fails with
# "libgomp.so.1: cannot open shared object file".
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        python3 python3-venv ca-certificates curl bubblewrap \
        libgomp1 libbrotli1 git openssh-client \
    && rm -rf /var/lib/apt/lists/*

# Node.js 22 from the official tarball: the MCP servers require Node >= 20,
# while Ubuntu 24.04 only packages Node 18.
ARG NODE_VERSION=22.24.0
RUN ARCH="$(dpkg --print-architecture)" \
    && case "$ARCH" in \
         amd64) NODE_ARCH=x64 ;; \
         arm64) NODE_ARCH=arm64 ;; \
         *) echo "unsupported architecture: $ARCH" >&2; exit 1 ;; \
       esac \
    && curl -fsSL "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-${NODE_ARCH}.tar.gz" \
       | tar -xz -C /usr/local --strip-components=1 \
    && node --version \
    && npm --version

RUN userdel -r ubuntu 2>/dev/null || true \
    && useradd -m -u 1000 runner

# Node.js powers the MCP tool-source servers. Install them globally so a
# container never needs a runtime npx download, and install Chromium through
# the exact playwright revision @playwright/mcp depends on (its dependency is
# pinned, so the npm-latest playwright could expect a different browser
# build). --with-deps pulls in Chromium's system libraries as root; the
# browser cache lives under HOME=/home/runner and is made world-readable so it
# still works when PUID is overridden at runtime.
RUN npm install -g @playwright/mcp mcp-shrimp-task-manager @upstash/context7-mcp \
    && PW_ROOT="$(npm root -g)/@playwright/mcp" \
    && PW_CLI="$(node -p "require('path').join(require('path').dirname(require.resolve('playwright/package.json',{paths:['$PW_ROOT']})),'cli.js')")" \
    && node "$PW_CLI" install --with-deps chromium \
    && chmod -R a+rX /home/runner/.cache/ms-playwright

WORKDIR /app

# Runtime dependencies. pip stays installed: the image doubles as the agent
# workspace, so projects can install their own requirements.txt.
COPY requirements.txt .
RUN python3 -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir --upgrade pip \
    && /opt/venv/bin/pip install --no-cache-dir "Flask>=3.0,<4.0" "flask-compress>=1.15.0"

COPY . .
RUN mkdir -p data models handoffs && chown -R runner:runner /app

COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

EXPOSE 8765
# The container binds all of ITS interfaces so the published port works;
# compose.yaml publishes only 127.0.0.1, and the app's Host allowlist plus
# one-time first-run session keep it operator-only.
ENTRYPOINT ["/entrypoint.sh"]
CMD ["python", "app.py", "--host", "0.0.0.0", "--port", "8765", "--no-open"]

# Optional GPU flavor: Mesa's Vulkan drivers for /dev/dri passthrough.
# Inherits bubblewrap from the base image, so agents stay confined
# per-command exactly as in the bare image.
FROM base AS vulkan
USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        mesa-vulkan-drivers libvulkan1 \
    && rm -rf /var/lib/apt/lists/*

# Default target: bare.
FROM base AS runtime
