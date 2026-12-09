# NEXUS Project Status

Last updated: 2026-12-09

| Phase | Name | Status | Branch / PR |
|---|---|---|---|
| 0 | Discovery and architecture | **In review** | `phase-0/architecture` |
| 1 | Infrastructure and foundations | Not started | — |
| 2 | Authentication and multi-tenancy | Not started | — |
| 3 | Document management and access control | Not started | — |
| 4 | Ingestion pipeline | Not started | — |
| 5 | Retrieval engine | Not started | — |
| 6 | Grounded answering | Not started | — |
| 7 | Security hardening | Not started | — |
| 8 | Enterprise administration | Not started | — |
| 9 | Advanced features | Not started | — |
| 10 | UI polish and product experience | Not started | — |
| 11 | Evaluation and optimization | Not started | — |
| 12 | Deployment and launch | Not started | — |

**No application code exists yet.** Nothing is deployed.

## Phase 0 evidence

Checks run on 2026-12-09 in the development container.

| Criterion | Evidence |
|---|---|
| Documents exist and are cross-linked | 10 Phase 0 documents + 10 ADRs under `docs/`; relative-link and anchor check: **57 links, 0 broken** |
| Owner decisions recorded | ADR-001 (PDF libraries), ADR-004 (admin/content separation, elevation), ADR-009 (evidence-only mode); Apache-2.0 `LICENSE` (canonical text, SHA-256 `cfc7749b…d30`) and `NOTICE`; licensing policy; roadmap working rules |
| BM25 SQL checked against a reference | `scripts/verify_bm25_sql.py` on PostgreSQL 16: 200 randomized queries, max score difference **1.8e-15**, identical rankings; T-08 isolation check passed. The check found **two defects in the first draft** (duplicate query terms double-counted; nondeterministic tie order), both fixed in ADR-002 |
| Script quality | `ruff check`, `ruff format --check`, `mypy --strict`: clean |
| Markdown lint | `markdownlint-cli2` (line length and inline HTML rules disabled): **0 errors**. Initially found broken tables caused by unescaped pipes; fixed |
| Mermaid diagrams | All **6** diagrams render with `@mermaid-js/mermaid-cli` 11. One sequence diagram initially failed to parse (semicolon in a message); fixed |
| Owner review | **Pending** |

Not run in Phase 0 (no code or CI yet): secret scanning, dependency audit, license allow-list check. They start in Phase 1.

## Open items carried forward

- Choose the local S3-compatible server for Docker (Phase 1); prefer a permissive license.
- Verify licenses of service images (Qdrant, Postgres, S3 server) against the exact images pinned in Phase 1.
- Select and review the embedding model (Phase 4) and local reranker (Phase 5) before any download; network access to Hugging Face to be requested then.
- Real Supabase, Qdrant Cloud, Gemini, Cohere and Langfuse integrations cannot be exercised from the current development environment (network policy); they are verified in Phase 12 or when access is granted.
- Copyright holder in `NOTICE` is "The NEXUS Authors"; the owner may replace it with a personal name.
