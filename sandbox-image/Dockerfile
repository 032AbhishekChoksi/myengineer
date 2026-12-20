FROM python:3.11-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive

# Install core dev tools, Node.js 20 LTS, ripgrep, git, build-essential, curl
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    ca-certificates \
    curl \
    git \
    gnupg \
    ripgrep \
    && mkdir -p /etc/apt/keyrings \
    && curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key \
       | gpg --dearmor -o /etc/apt/keyrings/nodesource.gpg \
    && echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_20.x nodistro main" \
       > /etc/apt/sources.list.d/nodesource.list \
    && apt-get update && apt-get install -y --no-install-recommends nodejs \
    && apt-get purge -y --auto-remove gnupg \
    && rm -rf /var/lib/apt/lists/*

# Install Python verification/lint tooling
RUN pip install --no-cache-dir pytest pytest-json-report coverage ruff mypy

# Optional Go & Rust toolchains (disabled by default to keep base image slim)
ARG INSTALL_GO=false
ARG INSTALL_RUST=false
RUN if [ "$INSTALL_GO" = "true" ]; then \
      apt-get update && apt-get install -y --no-install-recommends golang-go && rm -rf /var/lib/apt/lists/*; \
    fi
RUN if [ "$INSTALL_RUST" = "true" ]; then \
      apt-get update && apt-get install -y --no-install-recommends cargo rustc && rm -rf /var/lib/apt/lists/*; \
    fi

# Create non-root agent user (uid 1000, gid 1000) and workspace mountpoint
RUN groupadd -g 1000 agent \
    && useradd -m -u 1000 -g 1000 -s /bin/bash agent \
    && mkdir -p /workspace \
    && chown -R agent:agent /workspace /home/agent

USER agent
WORKDIR /workspace

CMD ["sleep", "infinity"]
