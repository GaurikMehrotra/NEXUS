# Runbooks and troubleshooting

## The demo is down or slow

| Symptom | Cause | Fix |
|---|---|---|
| First request takes ~1 minute | Render free service was asleep | wait; `scripts/smoke.py <url> --wait` |
| `/health/ready` 503, database down | Supabase project paused (7 days inactive) | Supabase dashboard → Restore project; then smoke test |
| Readiness shows vector store down (database up) | pgvector is not installed in the database, or migration 0010 has not run | as `postgres`, run `infrastructure/postgres/enable-pgvector.sql`; then `alembic upgrade head` (deployment guide steps 1.3–1.4) |
| Searches say `index_incomplete` right after an upgrade | migration 0010 moved vectors to PostgreSQL; vectors held in Qdrant are not copied | run the reindex below once per organization |
| Uploads stuck "queued" | API asleep so the in-process worker is not running, or worker credentials wrong | open the app, wait; check Admin → jobs; or call the drain endpoint with `X-Drain-Token` |
| API will not start | production configuration check | read the log line naming the unsafe setting |
| Browser shows CORS errors | `NEXUS_CORS_ORIGINS` does not exactly match the Vercel origin | fix, redeploy API |
| 429 responses | rate limit or daily budget | `Retry-After` header, or raise `NEXUS_RATE_LIMIT_*` / `NEXUS_BUDGET_*` |

## Re-embed (model switch, upgrade to pgvector) and reindex

Embeddings live in PostgreSQL, in `nexus.chunk_embeddings` (pgvector, [ADR-012](adr/012-pgvector-in-postgres.md)). Every row carries its model identity key (`provider:model@revision:dims:vN`, e.g. `local:BAAI/bge-small-en-v1.5@…:384:v1`), and a search reads only rows with the configured model's key (ADR-011). Keyword search never depends on vectors, so search keeps working throughout.

**After upgrading to migration 0010.** Deployments that stored vectors in Qdrant: the migration does not copy them, and it clears the per-version embedding records so that no version claims vectors it does not have. Run steps 2–4 below once per organization. Qdrant and its `NEXUS_QDRANT_*` variables are no longer used; leftover variables are ignored.

**Switch embedding model**

1. Set the new provider (`NEXUS_EMBEDDING_PROVIDER`, and for Gemini the key and `NEXUS_GEMINI_EMBEDDING_PAID_TIER=true`; never the unpaid tier for real documents). Restart.
2. For each organization, as an administrator: `POST /api/v1/orgs/{org}/embeddings/reindex` with `{"limit": 500}`. Repeat until `remaining` is 0; versions with a pending job are not queued twice.
3. Watch `GET /api/v1/orgs/{org}/embeddings/status`: `embedded_versions` rises to `searchable_versions`. `failed_jobs` lists in Admin → jobs (retry from there). Until `ready` is true, dense and hybrid searches run keyword retrieval and report `degraded: index_incomplete`; nothing is served from the old model's vectors.
4. Validate: `ready: true`; a few searches show `strategy: "hybrid"` with no `degraded`; optionally run the golden evaluation.
5. Only then remove the old model's vectors, by hand: they are never deleted automatically, and `other_indexes` in the status shows what is still recorded. Rolling back before this step is a configuration change: set the old provider again and restart. To remove them, run this as `nexus_migrator` once per organization. Row-level security limits it to that organization, and `<old key>` is the key shown in `other_indexes`:
   ```sql
   BEGIN;
   SELECT set_config('app.org_id', '<org uuid>', true);
   DELETE FROM nexus.chunk_embeddings WHERE embedding_key = '<old key>';
   DELETE FROM nexus.version_embeddings WHERE embedding_key = '<old key>';
   COMMIT;
   ```

**Rebuild chunks as well** (e.g. after changing chunking settings): Admin → Documents → open a document → Reprocess (per version), which re-extracts, re-chunks and re-embeds with the configured model. A bulk "reprocess all" is not built (known gap).

## Rotate a secret

1. Generate the new value. 2. Change it at the provider (role password via `ALTER ROLE … PASSWORD`, S3 key rotation, drain token). 3. Update Render's variable and redeploy. 4. Run the smoke test. Never put the value in git or in chat.

## Roll back

- API/frontend: Render and Vercel keep previous deploys; redeploy the previous one.
- Database: migrations are forward-tested; `alembic downgrade <rev>` exists for each, but downgrades drop data of newer tables (e.g. conversations at 0007). Prefer restoring a Supabase backup when data matters (free projects have no point-in-time recovery: export with `pg_dump` before risky migrations).

## Reset the demo

Delete the demo organization's documents in the UI (or a new organization) and run `scripts/seed_demo.py` again; it is idempotent by document title.

## Security incident checklist

Rotate every secret above, review Audit log → filter `auth.` and `audit.exported`, check Access review for unexpected elevations, and read `docs/security/security-review.md` for open items.
