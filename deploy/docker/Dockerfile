# syntax=docker/dockerfile:1
# Build from the repository root:  docker build --platform linux/amd64 -f deploy/docker/Dockerfile --target standalone -t v2-workspace:standalone .
# The Cloudera AI runtime target is a later task. No secret is read at build time.

# Stage 1: the pinned public manufacturing sample (network at build time; checksum-verified by the script).
FROM --platform=linux/amd64 python:3.12-slim AS data
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY demo_data/manufacturing/ demo_data/manufacturing/
RUN python demo_data/manufacturing/scripts/prepare_data.py

# Stage 2: Python packages (wheels only, so no compiler is needed or left behind).
FROM --platform=linux/amd64 python:3.12-slim AS venv
COPY requirements-v2.lock /tmp/requirements-v2.lock
RUN python -m venv /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir --only-binary :all: -r /tmp/requirements-v2.lock

FROM --platform=linux/amd64 python:3.12-slim AS standalone
# Debian's PostgreSQL 17: pgserver's PostgreSQL 16 initdb crashes on the emulated amd64 CPU. No cluster is made at build time;
# the app runs its own initdb under /data/state (its socket goes to /tmp).
RUN mkdir -p /etc/postgresql-common && printf 'create_main_cluster = false\n' > /etc/postgresql-common/createcluster.conf \
 && apt-get update && apt-get install -y --no-install-recommends ffmpeg postgresql \
 && rm -rf /var/lib/apt/lists/* /var/lib/postgresql/* /etc/postgresql/* \
 && useradd --uid 10001 --create-home --shell /usr/sbin/nologin app \
 && mkdir -p /data/state && chown app:app /data/state
COPY --from=venv /opt/venv /opt/venv
WORKDIR /app
COPY semantic_pipeline_v2/ semantic_pipeline_v2/
COPY multimedia_rag/ multimedia_rag/
COPY demo_data/ demo_data/
COPY docs/design/v2-workspace/ docs/design/v2-workspace/
COPY cai/launch.py cai/launch.py
COPY deploy/docker/entrypoint.py deploy/docker/entrypoint.py
COPY --from=data /app/demo_data/manufacturing/data/csv/ demo_data/manufacturing/data/csv/
COPY --from=data /app/demo_data/manufacturing/data/adventureworks.sqlite demo_data/manufacturing/data/adventureworks.sqlite
ENV V2_PG_BIN=/usr/lib/postgresql/17/bin PATH=/opt/venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001
VOLUME /data/state
EXPOSE 8137
# A static asset: no model call and no session. The Host header must be one the server allows.
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
  CMD ["python", "-c", "import urllib.request as u; r=u.Request('http://127.0.0.1:8137/cloudera-favicon.ico', headers={'Host':'localhost:8137'}); u.urlopen(r, timeout=4)"]
ENTRYPOINT ["python", "deploy/docker/entrypoint.py"]
CMD ["serve"]
