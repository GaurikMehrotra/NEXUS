# Runbooks and troubleshooting

## The demo is down or slow

| Symptom | Cause | Fix |
|---|---|---|
| First request takes ~1 minute | Render free service was asleep | wait; `scripts/smoke.py <url> --wait` |
| `/health/ready` 503, database down | Supabase project paused (7 days inactive) | Supabase dashboard → Restore project; then smoke test |
| Readiness shows vector store down | Qdrant free cluster suspended (1 week) or deleted (4 weeks) | Console → Reactivate. If deleted: create a cluster, update `NEXUS_QDRANT_URL`/`KEY`, then reindex (below) |
| Uploads stuck "queued" | API asleep so the in-process worker is not running, or worker credentials wrong | open the app, wait; check Admin → jobs; or call the drain endpoint with `X-Drain-Token` |
| API will not start | production configuration check | read the log line naming the unsafe setting |
| Browser shows CORS errors | `NEXUS_CORS_ORIGINS` does not exactly match the Vercel origin | fix, redeploy API |
| 429 responses | rate limit or daily budget | `Retry-After` header, or raise `NEXUS_RATE_LIMIT_*` / `NEXUS_BUDGET_*` |

## Reindex everything (after Qdrant loss, or after approving an embedding model)

Admin → Documents → open a document → Reprocess (per version). For a whole organization, enqueue `reindex_version` jobs for each current version; a bulk "reindex all" admin action is not built (known gap). Keyword search never depends on Qdrant, so search keeps working meanwhile.

## Rotate a secret

1. Generate the new value. 2. Change it at the provider (role password via `ALTER ROLE … PASSWORD`, Qdrant/S3 key rotation, drain token). 3. Update Render's variable and redeploy. 4. Run the smoke test. Never put the value in git or in chat.

## Roll back

- API/frontend: Render and Vercel keep previous deploys; redeploy the previous one.
- Database: migrations are forward-tested; `alembic downgrade <rev>` exists for each, but downgrades drop data of newer tables (e.g. conversations at 0007). Prefer restoring a Supabase backup when data matters (free projects have no point-in-time recovery: export with `pg_dump` before risky migrations).

## Reset the demo

Delete the demo organization's documents in the UI (or a new organization) and run `scripts/seed_demo.py` again; it is idempotent by document title.

## Security incident checklist

Rotate every secret above, review Audit log → filter `auth.` and `audit.exported`, check Access review for unexpected elevations, and read `docs/security/security-review.md` for open items.
