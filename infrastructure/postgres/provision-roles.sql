-- NEXUS database roles (ADR-007).
--
-- Run once per PostgreSQL cluster by a role with CREATEROLE (the local
-- superuser, or Supabase's "postgres" role). Safe to re-run.
-- Passwords are psql variables and are never stored in the repository:
--   psql -v migrator_password=... -v api_password=... -v jobs_password=... -f provision-roles.sql
--
--   nexus_migrator  LOGIN; owns the schema and runs Alembic. Never used by the running app.
--   nexus_app       NOLOGIN group: privileges for the API. No BYPASSRLS, owns nothing.
--   nexus_worker    NOLOGIN group: privileges for background jobs.
--   nexus_api       LOGIN member of nexus_app (the API's connection user).
--   nexus_jobs      LOGIN member of nexus_worker (the worker's connection user).

\set ON_ERROR_STOP on

SELECT format('CREATE ROLE %I', r)
FROM unnest(ARRAY['nexus_app', 'nexus_worker']) AS r
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) \gexec

SELECT format('CREATE ROLE %I LOGIN', r)
FROM unnest(ARRAY['nexus_migrator', 'nexus_api', 'nexus_jobs']) AS r
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) \gexec

ALTER ROLE nexus_app NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
ALTER ROLE nexus_worker NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
ALTER ROLE nexus_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS
  PASSWORD :'migrator_password';
ALTER ROLE nexus_api LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS
  PASSWORD :'api_password';
ALTER ROLE nexus_jobs LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS
  PASSWORD :'jobs_password';

GRANT nexus_app TO nexus_api;
GRANT nexus_worker TO nexus_jobs;

-- Database privileges. Locally the init script creates a database owned by
-- nexus_migrator; on Supabase the database ("postgres") belongs to "postgres",
-- so the migrator needs CREATE to create the nexus and nexus_meta schemas.
SELECT format('GRANT CONNECT, TEMPORARY, CREATE ON DATABASE %I TO nexus_migrator', current_database()) \gexec
SELECT format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO nexus_app, nexus_worker', current_database()) \gexec
