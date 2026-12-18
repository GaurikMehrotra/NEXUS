# syntax=docker/dockerfile:1
# NEXUS API image. Non-root, dependencies pinned by uv.lock, no build tools at runtime.
#
# Behind a TLS-intercepting proxy, pass its CA bundle as a BuildKit secret; it is
# used only during dependency installation and never stored in an image layer:
#   docker build --secret id=ca_bundle,src=/path/to/ca.crt -f backend/Dockerfile -t nexus-api .
#
# The build context is the repository root, so the image can carry the NEXUS LICENSE
# and NOTICE; /.dockerignore admits only the files listed there. Run from the root:
#   docker build -f backend/Dockerfile -t nexus-api .
# (Render, docker compose and CI all build this way: no named build contexts, which
# Render does not support.)
FROM python:3.12-slim AS build
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock backend/README.md ./
RUN --mount=type=secret,id=ca_bundle,required=false \
    if [ -f /run/secrets/ca_bundle ]; then export SSL_CERT_FILE=/run/secrets/ca_bundle \
      PIP_CERT=/run/secrets/ca_bundle; fi && \
    pip install --no-cache-dir "uv==0.11.*" && \
    uv sync --frozen --no-dev --no-install-project
COPY backend/app ./app
COPY backend/alembic ./alembic
COPY backend/alembic.ini ./
RUN --mount=type=secret,id=ca_bundle,required=false \
    if [ -f /run/secrets/ca_bundle ]; then export SSL_CERT_FILE=/run/secrets/ca_bundle; fi && \
    uv sync --frozen --no-dev --no-editable
# The pinned, checksum-verified embedding model (ADR-011), fetched once at build time so
# the API never downloads weights at startup. Plain HTTPS (no Xet). Build with
# --build-arg NEXUS_PREPARE_EMBEDDING_MODEL=false for a keyword-only image; such an image
# must run with NEXUS_EMBEDDING_PROVIDER=none (a local provider then refuses to start).
ARG NEXUS_PREPARE_EMBEDDING_MODEL=true
RUN --mount=type=secret,id=ca_bundle,required=false \
    if [ -f /run/secrets/ca_bundle ]; then export SSL_CERT_FILE=/run/secrets/ca_bundle \
      REQUESTS_CA_BUNDLE=/run/secrets/ca_bundle; fi && \
    mkdir -p /app/models && \
    if [ "$NEXUS_PREPARE_EMBEDDING_MODEL" = "true" ]; then \
      HF_HUB_DISABLE_XET=1 HF_HUB_DISABLE_TELEMETRY=1 \
        /app/.venv/bin/python -m app.ingestion.model_files prepare --cache-dir /app/models && \
      rm -rf /app/models/*/.cache; \
    fi
# License texts of everything shipped in the image (docs/licensing, section 6).
COPY backend/docker/collect_licenses.py /tmp/collect_licenses.py
RUN /app/.venv/bin/python /tmp/collect_licenses.py /licenses/python
COPY LICENSE NOTICE /licenses/nexus/

FROM python:3.12-slim
RUN groupadd --system nexus && useradd --system --gid nexus --no-create-home nexus
WORKDIR /app
COPY --from=build --chown=root:root /app /app
COPY --from=build --chown=root:root /licenses /licenses
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    NEXUS_EMBEDDING_CACHE_DIR=/app/models HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
USER nexus
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/live', timeout=2).status == 200 else 1)"
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-server-header"]
