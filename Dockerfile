# syntax=docker/dockerfile:1

# Bare image: the app with no GPU userspace.
FROM ubuntu:24.04 AS base

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/home/runner \
    PATH=/opt/venv/bin:$PATH

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        python3 python3-venv ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN userdel -r ubuntu 2>/dev/null || true \
    && useradd -m -u 1000 runner

WORKDIR /app

# Runtime dependencies only: pytest and playwright stay out of the image.
COPY requirements.txt .
RUN python3 -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir "Flask>=3.0,<4.0" \
    && rm -rf /opt/venv/lib/python*/site-packages/pip* /opt/venv/bin/pip*

COPY . .
RUN mkdir -p data models handoffs && chown -R runner:runner /app

USER runner
EXPOSE 8765
# The container binds all of ITS interfaces so the published port works;
# compose.yaml publishes only 127.0.0.1, and the app's Host allowlist plus
# one-time first-run session keep it operator-only.
CMD ["python", "app.py", "--host", "0.0.0.0", "--port", "8765", "--no-open"]

# Optional GPU flavor: Mesa's Vulkan drivers for /dev/dri passthrough.
# The app detects the container and uses the container as the boundary,
# so bubblewrap is deliberately not installed.
FROM base AS vulkan
USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        mesa-vulkan-drivers libvulkan1 \
    && rm -rf /var/lib/apt/lists/*
USER runner

# Default target: bare.
FROM base AS runtime
