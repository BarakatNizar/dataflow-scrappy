#!/bin/sh
set -eu

mkdir -p /data
chown dataflow:dataflow /data

# The API applies Alembic migrations during startup. Celery workers start only
# after the API readiness check and therefore never race schema migrations.
exec gosu dataflow "$@"
