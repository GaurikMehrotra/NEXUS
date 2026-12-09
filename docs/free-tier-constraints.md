# Free-Tier Deployment Constraints

Status: **Phase 0 — planning document.** Figures below are what we understand of each provider's free offering at the time of writing. **They change often and are not guaranteed.** Every figure is re-checked against the provider's current pricing page in Phase 12, and this document will then carry the verification date per row. NEXUS does not promise permanent free hosting.

Target: **$0 per month** for the public portfolio deployment, no paid API required for the basic demo path, no credit card where avoidable.

| Provider / role | Limit or behaviour (to verify) | Impact on NEXUS | Mitigation / design response |
|---|---|---|---|
| **Render Free** — backend | ~512 MB RAM, fractional CPU; service sleeps after ~15 min idle and takes up to about a minute to wake; monthly free instance-hour allowance; ephemeral filesystem; no free background workers or cron | Cold starts; slow local embedding on a fractional CPU; no persistent local files; no separate worker | In-process worker on the Postgres queue with leases (ADR-005); small embedding model; file and page limits; nothing stored on local disk; frontend shows "backend waking up" state; GitHub Actions scheduled ping as best-effort; embedding adapter can switch to a hosted embedding API if measured CPU cost is too high |
| **Vercel Hobby** — frontend | Non-commercial use only; function duration and bandwidth limits | Fine for portfolio; not for a commercial launch | Frontend is mostly static/client-rendered; long work happens in the backend |
| **Supabase Free** — Postgres, Auth, Storage | ~500 MB database; ~1 GB file storage; per-file upload limit (~50 MB); limited egress; projects **pause after about a week of inactivity**; limited number of free projects; built-in auth email sending is heavily rate-limited | Chunk text + BM25 postings + traces consume DB space; real sign-up email verification may hit email limits; paused project breaks the demo | Measure storage per 100 pages in Phase 4 and set corpus caps; trace retention policy; configure a free custom SMTP provider or pre-provisioned demo accounts for the public demo; documented "re-activate and re-seed" runbook |
| **Qdrant Cloud Free** — vectors | Single small cluster (~1 GB RAM, a few GB disk); suspended after inactivity and may be removed after prolonged inactivity | Vector capacity cap; demo outage after inactivity | 384-dimension vectors keep memory low; Qdrant is rebuildable from Postgres + storage via a reindex job; re-seed script |
| **Gemini API free tier** — generation | Per-minute and per-day request limits per model; free-tier data may be used to improve Google products; not available in all regions | Quota exhaustion; confidentiality | Per-org daily generation budget; automatic evidence-only fallback when quota or key is unavailable; demo data fictional; warning in admin UI |
| **Cohere trial** — reranking | Low monthly call cap; trial keys restricted to non-production use | Cannot be relied on in a public demo | Default reranker on the free deployment is **none**; Cohere is optional and labelled; local reranker for development and evaluation |
| **Langfuse Hobby** — tracing | Monthly event/unit cap; short data retention; few seats | Traces may be dropped when the cap is hit | Optional; NEXUS keeps its own traces and usage in Postgres, so dashboards never depend on Langfuse |
| **GitHub Actions** | Free for public repositories on standard runners; private repositories have a monthly minute allowance; scheduled workflows may be delayed and are disabled after 60 days without repository activity | Scheduled wake-ups are unreliable | Documented as best-effort; nothing correctness-critical depends on them |
| **Hugging Face** (model download) | Free downloads; rate limits for anonymous access | Model fetch at build/start time | Models are downloaded at image build time (or cached) after license review, not at request time |

## Corpus budget for the public demo (initial targets, verified in Phase 4/12)

| Item | Target |
|---|---|
| Documents | ≤ 50 |
| Total pages | ≤ 1,000 |
| Max file size | 10 MB (configurable; below the storage provider's limit) |
| Max pages per PDF | 300 |
| Chunks | ≤ 10,000 |
| Retrieval trace retention | 30 days |

## Local alternative

Everything runs locally with Docker (`postgres`, `qdrant`, a local S3-compatible server) plus the backend and frontend, with fake or local providers. No account or API key is needed to run the full product and its test suite locally.
