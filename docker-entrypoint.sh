#!/bin/sh
set -eu
mkdir -p /data
chown dataflow:dataflow /data
exec gosu dataflow "$@"
