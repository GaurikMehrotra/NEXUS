# Deployment guide (Vercel + Render + Supabase + Qdrant Cloud)

Target: $0/month. Everything below is written but **has not been executed**: it needs your accounts. Do the steps in this order; each step lists what to verify before moving on. Use only fictional data on the free tiers (Gemini free-tier prompts may be used by Google; see `docs/free-tier-constraints.md`).

## 0. Prerequisites

- Accounts: GitHub (repo), Supabase, Qdrant Cloud, Render, Vercel. No card is required for the free plans listed in the verified table in `free-tier-constraints.md`; check each sign-up page.
- Local: `psql`, Python 3.12 with the backend venv (`cd backend && uv sync`), this repository checked out at the merged `main`.
- Generate three long random passwords (for the roles) and a drain token: `openssl rand -base64 32` each. Keep them in a password manager, never in the repo.

## 1. Supabase (database, auth, file storage)

1. Create a project (note the project ref and the database password).
2. Database roles (once). From the project's **Connect → Direct connection** string, as the `postgres` user:
   ```bash
   psql "<direct connection string>" -v migrator_password='<A>' -v api_password='<B>' -v jobs_password='<C>' \
     -f infrastructure/postgres/provision-roles.sql
   ```
3. Migrations, as `nexus_migrator` (direct connection, port 5432, asyncpg driver):
   ```bash
   cd backend && NEXUS_MIGRATION_DATABASE_URL='postgresql+asyncpg://nexus_migrator:<A>@db.<ref>.supabase.co:5432/postgres' uv run alembic upgrade head
   ```
   Verify: `alembic current` prints `0009 (head)`. If the project is IPv6-only for direct connections, use the session pooler connection string with the user `nexus_migrator.<ref>`.
4. Auth: enable email sign-in. For a public demo set up a custom SMTP provider or pre-create demo users (built-in email is heavily rate limited). Note the JWKS URL `https://<ref>.supabase.co/auth/v1/.well-known/jwks.json` and issuer `https://<ref>.supabase.co/auth/v1`.
5. Storage: create a private bucket (e.g. `nexus-documents`) and create S3 access keys (Storage → S3 Connection). Note the endpoint (`https://<ref>.storage.supabase.co/storage/v1/s3`), region, access key id and secret.

## 2. Qdrant Cloud

Create the free cluster, copy its HTTPS URL and create an API key. The free Render blueprint keeps embeddings off (`NEXUS_EMBEDDING_PROVIDER=none`), so vectors are only written once you enable a provider (step 7); until then the cluster is idle and may be suspended after a week (it is rebuilt from Postgres by reindexing; see runbooks).

## 3. Render (API)

1. New → Blueprint → select this repository (`render.yaml`). Do not enable auto-deploy until the first deploy is verified.
2. Enter the `sync: false` variables in the dashboard:

| Variable | Value |
|---|---|
| `NEXUS_AUTH_ISSUER`, `NEXUS_AUTH_JWKS_URL` | from step 1.4 |
| `NEXUS_DATABASE_URL` | `postgresql+asyncpg://nexus_api:<B>@<pooler or direct host>:5432/postgres` |
| `NEXUS_WORKER_DATABASE_URL` | same with `nexus_jobs:<C>` |
| `NEXUS_QDRANT_URL`, `NEXUS_QDRANT_API_KEY` | step 2 |
| `NEXUS_S3_ENDPOINT_URL`, `NEXUS_S3_REGION`, `NEXUS_S3_BUCKET`, `NEXUS_S3_ACCESS_KEY_ID`, `NEXUS_S3_SECRET_ACCESS_KEY` | step 1.5 |
| `NEXUS_FRONTEND_URL`, `NEXUS_CORS_ORIGINS` | your Vercel URL, `https://…` (no wildcards, no trailing slash) |
| `NEXUS_DRAIN_TOKEN` | the random token |

   The API refuses to start in production with weak or development-default secrets, `http://` URLs, wildcard CORS, debug or docs enabled; its log says which setting to fix.
3. Verify: `python scripts/smoke.py https://<service>.onrender.com --wait` (waits for the cold start). Expect PASS for readiness, meta and "anonymous requests are refused".

Free-tier behaviour to expect: the service sleeps after 15 minutes idle and takes about a minute to wake; the in-process worker only runs while it is awake. Call `POST /internal/jobs/drain` with header `X-Drain-Token` from a free scheduler (e.g. a GitHub Actions cron or cron-job.org) if you need queued jobs processed while it is asleep, or simply open the app and wait.

## 4. Vercel (frontend)

Import the repository, set **Root Directory** to `frontend`, and add:

| Variable | Value |
|---|---|
| `NEXT_PUBLIC_API_BASE_URL` | the Render URL |
| `NEXT_PUBLIC_AUTH_MODE` | `supabase` |
| `NEXT_PUBLIC_SUPABASE_URL` | `https://<ref>.supabase.co` |
| `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` | the project's publishable (anon) key (public by design) |

Deploy, then put the final Vercel URL into Render's `NEXUS_FRONTEND_URL` / `NEXUS_CORS_ORIGINS` and redeploy the API. Add the Vercel URL to Supabase Auth's allowed redirect URLs. Vercel Hobby is non-commercial use only.

## 5. Seed the demo organization

Sign in once through the web app to create your user, copy your access token (browser dev tools → the `Authorization` header of any API call), then:

```bash
SEED_TOKEN='<token>' python scripts/seed_demo.py https://<service>.onrender.com
SMOKE_TOKEN='<token>' SMOKE_ORG_ID='<org id printed by the seed>' python scripts/smoke.py https://<service>.onrender.com
```

Expected: ten documents listed `ok`, then (after the worker runs) the smoke test's search check passes. `executive-compensation` is restricted: a second demo user who is only a member must not find it.

## 6. Verify the nine demo scenarios

Walk through `docs/demo-scenarios.md` on the public URL. Scenarios that need a generation model (1 generated, 4 conflicts, 7 live) show the evidence-only variant until you configure `NEXUS_GENERATOR_*` (a Gemini key goes only into Render's secret store).

## 7. Optional: enable models (needs your approval and credentials)

- Generation: set `NEXUS_GENERATOR_PROVIDER=gemini`, `NEXUS_GENERATOR_MODEL=<model id>`, `NEXUS_GENERATOR_API_KEY` in Render. Watch `/dashboard` for tokens and cost.
- Embeddings (ADR-011). The image already contains the pinned, verified BGE Small model (built in the Dockerfile; nothing is downloaded at start).
  - Set `NEXUS_EMBEDDING_PROVIDER=local` only on an instance measured to have room. On Render Free it is **not** shown to fit: the API with the model measured 371–455 MiB against 512 MB, on a faster CPU (`docs/free-tier-constraints.md`).
  - Gemini instead: `NEXUS_EMBEDDING_PROVIDER=gemini`, `NEXUS_EMBEDDING_MODEL=gemini-embedding-001`, `NEXUS_EMBEDDING_DIMENSIONS=768`, `NEXUS_GEMINI_EMBEDDING_API_KEY` (secret), and `NEXUS_GEMINI_EMBEDDING_PAID_TIER=true`. Use it only with a paid-tier key: the unpaid tier must never receive real documents.
  - Then run the re-embed runbook (`docs/runbooks.md`) for each organization.
