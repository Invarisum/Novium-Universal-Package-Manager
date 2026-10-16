# Novium Universal Package Manager — development & CI image.
#
# Declarative environment for building the manager and running the full test
# suite + hardening gate reproducibly, regardless of the host OS.
FROM python:3.13-slim

LABEL org.opencontainers.image.title="Novium Universal Package Manager"
LABEL org.opencontainers.image.description="NUPM — unified package, dependency and asset manager for the Novium stack"
LABEL org.opencontainers.image.version="1.0.0"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Native toolchains so the Pillar-4 source-build fallback works in-container.
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential cmake ninja-build git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/nupm
COPY pyproject.toml README.md ./
COPY nupm ./nupm
COPY novium-upm.py nupm.py ./
RUN pip install -e .

# Default working area is mounted by docker-compose.
WORKDIR /workspace
ENTRYPOINT ["python", "-m", "nupm.cli"]
CMD ["--help"]
