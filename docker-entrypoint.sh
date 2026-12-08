#!/bin/sh
set -eu

mkdir -p /data
chown dataflow:dataflow /data

# Apply schema changes before the server starts. Celery workers start only after
# the API health check, so the first process owns initial migration execution.
gosu dataflow alembic upgrade head

exec gosu dataflow "$@"
