FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends gosu curl \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system dataflow \
    && useradd --system --gid dataflow --home-dir /app dataflow

COPY pyproject.toml README.md alembic.ini ./
COPY migrations ./migrations
COPY src ./src

RUN python -m pip install --upgrade pip \
    && python -m pip install .

COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint
RUN chmod 755 /usr/local/bin/docker-entrypoint \
    && mkdir -p /data \
    && chown dataflow:dataflow /data

ENV DATAFLOW_DATABASE_PATH=/data/dataflow.sqlite3
EXPOSE 8000

ENTRYPOINT ["/usr/local/bin/docker-entrypoint"]
CMD ["uvicorn", "dataflow.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips", "*"]
