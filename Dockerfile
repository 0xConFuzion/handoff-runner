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
        python3 python3-venv ca-certificates bubblewrap \
        libgomp1 libbrotli1 \
    && rm -rf /var/lib/apt/lists/*

RUN userdel -r ubuntu 2>/dev/null || true \
    && useradd -m -u 1000 runner

WORKDIR /app

# Runtime dependencies only: pytest and playwright stay out of the image.
COPY requirements.txt .
RUN python3 -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir "Flask>=3.0,<4.0" "flask-compress>=1.15.0" \
    && rm -rf /opt/venv/lib/python*/site-packages/pip* /opt/venv/bin/pip*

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
