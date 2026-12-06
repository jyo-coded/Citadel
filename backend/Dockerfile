# Citadel API and worker image.
FROM python:3.13-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
# git >= 2.44 (Debian trixie) is required for GIT_NO_LAZY_FETCH; tini reaps the git subprocesses.
RUN apt-get update \
 && apt-get install -y --no-install-recommends git tini curl \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 10001 citadel
WORKDIR /app
COPY pyproject.toml ./
COPY app ./app
RUN pip install .
COPY alembic.ini ./
COPY alembic ./alembic
COPY scripts ./scripts
RUN mkdir -p /data && chown citadel:citadel /data
USER citadel
ENV CITADEL_DATA_DIR=/data
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=*"]
