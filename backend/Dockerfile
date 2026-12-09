# syntax=docker/dockerfile:1
# NEXUS API image. Non-root, dependencies pinned by uv.lock, no build tools at runtime.
#
# Behind a TLS-intercepting proxy, pass its CA bundle as a BuildKit secret; it is
# used only during dependency installation and never stored in an image layer:
#   docker build --secret id=ca_bundle,src=/path/to/ca.crt -t nexus-api .
#
# The repository root is passed as the named build context "repo" so the image can
# carry the NEXUS LICENSE and NOTICE (docker compose does this for you):
#   docker build --build-context repo=. -t nexus-api backend
FROM python:3.12-slim AS build
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=secret,id=ca_bundle,required=false \
    if [ -f /run/secrets/ca_bundle ]; then export SSL_CERT_FILE=/run/secrets/ca_bundle \
      PIP_CERT=/run/secrets/ca_bundle; fi && \
    pip install --no-cache-dir "uv==0.11.*" && \
    uv sync --frozen --no-dev --no-install-project
COPY app ./app
COPY alembic ./alembic
COPY alembic.ini ./
RUN --mount=type=secret,id=ca_bundle,required=false \
    if [ -f /run/secrets/ca_bundle ]; then export SSL_CERT_FILE=/run/secrets/ca_bundle; fi && \
    uv sync --frozen --no-dev --no-editable
# License texts of everything shipped in the image (docs/licensing, section 6).
COPY docker/collect_licenses.py /tmp/collect_licenses.py
RUN /app/.venv/bin/python /tmp/collect_licenses.py /licenses/python
COPY --from=repo LICENSE NOTICE /licenses/nexus/

FROM python:3.12-slim
RUN groupadd --system nexus && useradd --system --gid nexus --no-create-home nexus
WORKDIR /app
COPY --from=build --chown=root:root /app /app
COPY --from=build --chown=root:root /licenses /licenses
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER nexus
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/live', timeout=2).status == 200 else 1)"
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-server-header"]
