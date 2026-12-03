# synthetics-telemetry: one container, one /data volume, HTTP on 8080 behind a TLS-terminating proxy.
# serve refuses to start unless TELEMETRY_PUBLIC_URL (or --public-url) is https://, or --insecure-dev is given.
# Base pinned by digest (S4): the python:3.12-slim OCI index as of 2026-12-03 (Docker Hub). Refresh: docs/deploy.md.
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --require-hashes --only-binary=:all: -r /app/requirements.txt
COPY telemetry /app/telemetry

RUN useradd --system --uid 10001 --home-dir /nonexistent --shell /usr/sbin/nologin telemetry \
    && mkdir /data && chown telemetry /data && chmod 700 /data
USER 10001
VOLUME ["/data"]
EXPOSE 8080

ENTRYPOINT ["python", "-m", "telemetry", "--data", "/data"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8080"]
