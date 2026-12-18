-- Enable pgvector for NEXUS (ADR-012). Run once per database, as a privileged role:
-- the local superuser, or Supabase's "postgres" role (SQL editor or psql). Safe to re-run.
--
-- NEXUS stores chunk vectors in nexus.chunk_embeddings and expects the extension in the
-- "extensions" schema, which is where Supabase installs extensions. The migration role is not
-- a superuser and pgvector is not a trusted extension, so Alembic cannot do this itself.

\set ON_ERROR_STOP on

CREATE SCHEMA IF NOT EXISTS extensions;
CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA extensions;
-- The NEXUS roles use the type, its operators and functions; they create nothing here.
GRANT USAGE ON SCHEMA extensions TO nexus_migrator, nexus_app, nexus_worker;

SELECT n.nspname AS schema, e.extversion AS version
  FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace
 WHERE e.extname = 'vector';
