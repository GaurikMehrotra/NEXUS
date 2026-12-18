#!/bin/sh
# Local/CI database initialisation. Runs once, on an empty data directory.
set -eu

# Mirror Supabase's Data API roles so tests can prove they get no access to "nexus".
psql -v ON_ERROR_STOP=1 -U postgres -d postgres -c "
DO \$\$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon NOLOGIN; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN CREATE ROLE authenticated NOLOGIN; END IF;
END \$\$;"

psql -v ON_ERROR_STOP=1 -U postgres -d postgres \
  -v migrator_password="$NEXUS_MIGRATOR_PASSWORD" \
  -v api_password="$NEXUS_API_PASSWORD" \
  -v jobs_password="$NEXUS_JOBS_PASSWORD" \
  -f /nexus/provision-roles.sql

for db in nexus nexus_test; do
  psql -v ON_ERROR_STOP=1 -U postgres -d postgres -c "CREATE DATABASE $db OWNER nexus_migrator;"
  psql -v ON_ERROR_STOP=1 -U postgres -d postgres -c "REVOKE ALL ON DATABASE $db FROM PUBLIC;"
  psql -v ON_ERROR_STOP=1 -U postgres -d postgres \
    -c "GRANT CONNECT, TEMPORARY ON DATABASE $db TO nexus_migrator, nexus_app, nexus_worker;"
  # NEXUS does not use the public schema; nobody but its owner may create objects in it.
  psql -v ON_ERROR_STOP=1 -U postgres -d "$db" -c "REVOKE ALL ON SCHEMA public FROM PUBLIC;"
  # Chunk vectors live in PostgreSQL (pgvector, ADR-012), as on Supabase.
  psql -v ON_ERROR_STOP=1 -U postgres -d "$db" -f /nexus/enable-pgvector.sql
done
