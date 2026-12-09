# ADR-005: Durable PostgreSQL job queue with a replaceable interface

- Status: **Accepted** (Phase 0)
- Phase: 4

## Context

Ingestion, purging, reindexing and evaluation are long-running. The free deployment (Render Free) has no always-on worker and its web service sleeps when idle. In-memory or fire-and-forget tasks would lose work on every sleep or restart.

## Decision

- A `jobs` table in PostgreSQL is the queue. Jobs are inserted **in the same transaction** as the state change that requires them.
- Workers claim with `SELECT … FOR UPDATE SKIP LOCKED`, set `lease_owner` and `lease_expires_at`, and renew the lease by heartbeat. Expired leases are reclaimable.
- Retries: exponential backoff with jitter, `max_attempts` (default 5), then `dead` with a safe error code. Dead jobs can be retried by admins.
- Handlers are idempotent (deterministic IDs, replace-per-version writes) so at-least-once delivery is safe.
- Interface `JobQueue` (`enqueue`, `claim`, `heartbeat`, `complete`, `fail`) and `JobHandler` registry; the PostgreSQL implementation is one adapter. Redis/Celery or Dramatiq can replace it without changing handlers.
- Deployment modes: (a) in-process worker loop started with the web app (local and Render Free); (b) separate `worker` process (any paid host). (c) `POST /internal/jobs/drain`, called by a GitHub Actions schedule as a **best-effort** wake-up; documented as unreliable timing.

## Consequences

- No new infrastructure; transactional enqueue avoids lost or orphaned jobs.
- On the free tier, processing pauses while the service sleeps and resumes on the next request or scheduled wake-up. The UI shows `queued` honestly and explains the delay.
- Polling adds light database load; interval configurable, with `LISTEN/NOTIFY` as an optimization if needed.
