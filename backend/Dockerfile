# syntax=docker/dockerfile:1
# API, operator CLI and daily worker share this image: `docker run IMAGE <shadowpf command>`.
FROM python:3.13-slim AS build
# Behind a TLS-inspecting corporate proxy, pass its CA as a build secret (it is not kept in the image):
#   docker build --secret id=extra_ca,src=/path/to/corp-ca.pem backend
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -s /run/secrets/extra_ca ]; then export PIP_CERT=/run/secrets/extra_ca SSL_CERT_FILE=/run/secrets/extra_ca; fi; \
    pip install --no-cache-dir "uv>=0.11,<0.12" && uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -s /run/secrets/extra_ca ]; then export SSL_CERT_FILE=/run/secrets/extra_ca; fi; \
    uv sync --locked --no-dev --no-editable

FROM python:3.13-slim
# The app runs from its own virtualenv, so the base image's pip (and the libraries it vendors) is not needed.
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall -y -q pip && rm -rf /usr/local/lib/python3.13/ensurepip \
    && useradd --system --uid 10001 --home-dir /app shadowpf
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY alembic.ini ./
COPY migrations ./migrations
COPY --chmod=0755 docker/worker.sh /usr/local/bin/shadowpf-worker
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 TZ=Asia/Kolkata \
    SHADOWPF_ENVIRONMENT=production SHADOWPF_DATA_DIR=/data
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz').status==200 else 1)"
ENTRYPOINT ["shadowpf"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8000", "--forwarded-allow-ips", "*"]
