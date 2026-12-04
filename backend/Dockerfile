# Arabic ECC Backend - reproducible multi-stage image
# Build from the backend directory: docker build -t arabic-ecc-backend:0.1.0 .
# The digest below was resolved from Docker Hub for the python:3.11-slim-bookworm
# tag (registry-1.docker.io/v2/library/python/manifests/3.11-slim-bookworm,
# Docker-Content-Digest response header); do not change without re-verifying.
FROM python:3.11-slim-bookworm@sha256:ef56ae98435cc40d8a27020b0b32a9941515acd5840f0fba34858bb34dd362d1 AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1

# Build-only toolchain: compilers/headers never reach the runtime stage.
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir "uv==0.13.1"

WORKDIR /app

# Dependency layer: resolved exclusively from the committed lockfile.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project --python /usr/local/bin/python

# Application layer.
COPY alembic/ ./alembic/
COPY alembic.ini ./
COPY app/ ./app/
# Server-rendered templates + self-hosted vendored assets are required at runtime.
COPY templates/ ./templates/
COPY static/ ./static/
RUN uv sync --frozen --no-dev --python /usr/local/bin/python

# Runtime: same digest-pinned base, no compilers and no apt metadata.
FROM python:3.11-slim-bookworm@sha256:ef56ae98435cc40d8a27020b0b32a9941515acd5840f0fba34858bb34dd362d1 AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONFAULTHANDLER=1 \
    PATH="/app/.venv/bin:$PATH" \
    UVICORN_WORKERS=${WORKERS:-2} \
    UVICORN_THREADS=${THREADS:-4}

RUN useradd -m -u 1000 appuser
WORKDIR /app
COPY --from=builder --chown=appuser:appuser /app/.venv /app/.venv
COPY --from=builder --chown=appuser:appuser /app/alembic /app/alembic
COPY --from=builder --chown=appuser:appuser /app/alembic.ini /app/alembic.ini
COPY --from=builder --chown=appuser:appuser /app/app /app/app
COPY --from=builder --chown=appuser:appuser /app/templates /app/templates
COPY --from=builder --chown=appuser:appuser /app/static /app/static

USER appuser

EXPOSE 8000

# Image-level HEALTHCHECK is a LIVENESS signal: an orchestrator may restart a
# container that fails it. Restarting cannot repair a DB/Redis/provider outage,
# so probing readiness here would cause restart storms. Readiness is exposed
# separately for load balancers to remove an instance from rotation.
# Use the venv interpreter explicitly: HEALTHCHECK does not inherit PATH.
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD /app/.venv/bin/python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/live')" || exit 1

# F4: worker/thread counts come from the ENV above, never a hard-coded value.
# Shell form is required so ${UVICORN_WORKERS}/${UVICORN_THREADS} expand at start.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers \"${UVICORN_WORKERS:-2}\" --threads \"${UVICORN_THREADS:-4}\""]
