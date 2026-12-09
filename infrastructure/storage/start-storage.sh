#!/bin/sh
# Starts versitygw with a POSIX backend. Each top-level directory is a bucket;
# object metadata goes to a sidecar directory so no filesystem xattr support is needed.
set -eu
mkdir -p "/data/buckets/${NEXUS_S3_BUCKET}" /data/meta
exec versitygw --port :7070 posix --sidecar /data/meta /data/buckets
