# Permission-Aware Enterprise Knowledge Platform (NEXUS)

**Retrieval over an organization's documents where authorization is enforced in the database before any text is ranked, shown or sent to a model, and every answer is either grounded in verifiable citations or explicitly withheld.**

![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB) ![FastAPI](https://img.shields.io/badge/FastAPI-009688) ![PostgreSQL 17 + pgvector](https://img.shields.io/badge/PostgreSQL_17-pgvector-336791) ![Next.js 16](https://img.shields.io/badge/Next.js-16-000000) ![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)

Enterprise knowledge sits in policies, manuals, contracts and internal documents with different audiences. Employees need answers they can verify; the organization needs a guarantee that nobody retrieves content outside their tenant or their document permissions, including through an AI layer that sees retrieved text. NEXUS ingests heterogeneous documents with full provenance, keeps access control in PostgreSQL as the single authority, runs keyword, dense and hybrid retrieval over only the caller's authorized document versions, and returns either cited evidence or a fixed abstention.

> **Project status.** A portfolio project built and tested in phases, not a product with users. All described capabilities run locally with Docker; each is labelled below when it is partial, optional or unverified. Generation by an LLM is implemented but has **never been run against a live provider**, and **no reranker is installed**. See [Limitations](#limitations-and-roadmap).

## Contents

- [Overview](#overview)
- [Screenshots](#screenshots)
- [Core capabilities](#core-capabilities)
- [Architecture](#architecture)
- [Retrieval and answer lifecycle](#retrieval-and-answer-lifecycle)
- [Permission and security model](#permission-and-security-model)
- [Prompt injection and untrusted documents](#prompt-injection-and-untrusted-documents)
- [Evaluation and retrieval quality](#evaluation-and-retrieval-quality)
- [Technology stack](#technology-stack)
- [Demo walkthrough](#demo-walkthrough)
- [Local setup](#local-setup)
- [Limitations and roadmap](#limitations-and-roadmap)
- [Documentation and project structure](#documentation-and-project-structure)
- [Author](#author)

## Overview

**Why ordinary RAG is not enough here.** A typical RAG pipeline embeds everything, retrieves the nearest chunks and asks a model to answer. In a permission-sensitive organization that design has three failure modes:

1. **Leakage through retrieval.** If permissions are checked after ranking, or only in the UI, restricted text can still reach the model context, the reranker, a cache or a log, and a model can paraphrase it. Even a "no result" can leak, if it differs from the answer to a document that does not exist.
2. **Stale authority.** When permissions are copied into a vector index, a revocation or deletion has to be propagated into it, and every propagation delay is a window of unauthorized access.
3. **Unverifiable answers.** A model's citation IDs and quotes are just text. Without server-side checks, an answer can cite a passage that does not say what is claimed, or that the user cannot open.

**What NEXUS does instead.**

- **Authorization before retrieval.** For every request PostgreSQL computes the caller's *authorized version set*: the current, fully processed version of each document they may read. Keyword scoring, vector search, fusion and passage loading all run only inside that set, and candidates are re-checked before any text is loaded.
- **No permission data in the index.** Vectors and postings carry only immutable identifiers. A revocation, deletion or new version takes effect on the next request without rewriting any index.
- **Provenance end to end.** Every chunk records its document, version, page range, heading path and exact character offsets in the normalized text, so a citation points at a verifiable span.
- **Grounded or silent.** Answers are produced in one of three explicit modes: *generated* (each statement checked against a verbatim quote), *evidence only* (ranked excerpts, no synthesized prose) or *abstained* (a fixed message and a reason). A permission-filtered miss is indistinguishable from "nothing found".
- **Lifecycle correctness.** New versions become searchable only after they finish processing; deletion is a verified, retryable purge of vectors, objects, chunks and postings.

## Screenshots

All screenshots are of the real application running locally (Docker Compose, PostgreSQL with pgvector, the local BGE embedding model), with the fictional Acme corpus loaded by `scripts/seed_demo.py`. No LLM was configured, so answers appear in evidence-only mode; nothing was edited after capture.

| | |
|---|---|
| ![System status](docs/assets/screenshots/01-system-status.png) **System status**: live readiness of PostgreSQL, the pgvector index and object storage, and capabilities as reported by the API (generation "evidence only", reranking "not enabled") | ![Documents](docs/assets/screenshots/02-documents-and-upload.png) **Documents and upload**: classification, processing status and owner per document; upload accepts PDF, DOCX, HTML, Markdown and CSV |
| ![Document detail](docs/assets/screenshots/03-document-acl-and-versions.png) **Document metadata, versions and access**: a *restricted* document, its processed version, the grant editor and the "why can (or can't) someone read this" check | ![Evaluation](docs/assets/screenshots/09-evaluation.png) **Evaluation**: the golden set run in the app by an administrator who may not read the restricted document; `hybrid_rerank` is reported as unavailable |

**Same query, different permissions** (`executive bonus cap`, hybrid retrieval):

| Document owner (may read the restricted document) | Member (may not) |
|---|---|
| ![Owner search](docs/assets/screenshots/04-search-hybrid-owner.png) | ![Member search](docs/assets/screenshots/05-search-hybrid-member.png) |

**Answers:**

| Evidence-only answer with sources | Member asks about the restricted topic | Question outside the corpus |
|---|---|---|
| ![Evidence answer](docs/assets/screenshots/06-ask-evidence-with-citations.png) | ![Restricted member](docs/assets/screenshots/07-ask-restricted-member.png) | ![Abstention](docs/assets/screenshots/08-ask-abstention.png) |

The member's question and the off-topic question receive the identical abstention, by design (see [AZ-04](#permission-and-security-model)).

![Audit log](docs/assets/screenshots/10-audit-log.png)
**Audit log**: append-only events with actor and request ID, exportable as CSV.

Not captured: a generated (LLM) answer, because no provider was configured; and the deletion workflow, which is verified by integration tests rather than shown here.

## Core capabilities

Status labels: **Implemented** (in the code and covered by automated tests), **Partial**, **Optional** (off by default), **Not implemented**.

### Document ingestion and provenance

| Capability | Status | Behaviour |
|---|---|---|
| Formats | Implemented | PDF (pypdfium2 + pdfplumber), DOCX, HTML, Markdown, CSV. Type is checked by magic bytes and structure, not the extension; macro-enabled and legacy Office files, encrypted PDFs, zip bombs and XML entity expansion are rejected with safe error codes |
| Upload handling | Implemented | Size limit enforced while streaming, filename sanitized, SHA-256 recorded, duplicate warning that only lists documents the uploader can see. Originals go to private S3-compatible storage under server-generated keys; downloads use signed URLs capped at 300 s and are audited |
| Extraction and structure | Implemented | Text, headings and tables, with page numbers for PDFs. A PDF page without a text layer is recorded as `no_text` |
| Chunking | Implemented | Structure-aware: a chunk never spans two sections; tables are their own chunks (split by rows when large); adjacent chunks overlap by whole units; each section's first chunk is the parent of the rest. Each chunk's text is exactly a span of the normalized document text (property-tested) |
| Provenance | Implemented | Every chunk stores document, version, kind, heading path, page range and character offsets; search results and citations carry them |
| Versioning | Implemented | Uploading a new version queues processing; the current version switches only when the new one completes. A failed new version leaves the old one serving |
| Processing pipeline | Implemented | A PostgreSQL-backed job queue (leases, heartbeats, retries with backoff, dead-letter, idempotency keys) runs per-stage ingestion with status visible in the UI and reprocessing on demand |
| OCR | Not implemented | Scanned PDFs produce no searchable text |

### Indexing and retrieval

| Capability | Status | Behaviour |
|---|---|---|
| Keyword retrieval | Implemented | Exact BM25 computed in SQL over the caller's authorized versions only, so term statistics never include documents the caller cannot read. Checked against a pure-Python reference (max difference 1.8e-15 over 200 random queries) |
| Embeddings | Implemented | Local `BAAI/bge-small-en-v1.5` (384 dimensions, ONNX), pinned revision, files SHA-256-verified, never downloaded at runtime. Optional Gemini embeddings exist but are tested only against a mocked transport and require an explicit paid-tier flag |
| Vector search | Implemented | Exact cosine search with pgvector in `nexus.chunk_embeddings`; every row is tagged with its model identity and one model never reads another's vectors |
| Hybrid fusion | Implemented | Reciprocal rank fusion (k = 60) of BM25 and dense rankings; raw scores of different retrievers are never mixed |
| Degraded mode | Implemented | If the embedding model is unavailable or the index is incomplete for the caller's documents, search falls back to keyword retrieval and the response says so |
| Reranking | Not implemented | A reranker interface exists and the pipeline only passes it revalidated text, but no reranker is installed; `hybrid_rerank` returns 409 "strategy unavailable" |
| Strategy comparison | Implemented | Per-query strategy choice in Search; administrators run the golden set for all strategies on the Evaluation page. Per-organization retrieval configuration is not built |
| Re-indexing | Implemented | Staged re-embedding for a model switch, admin-only and audited; old vectors are not removed automatically |
| Retrieval traces | Implemented | Each search stores IDs, ranks and timings but no text; traces are filtered to the viewer when read |

### Permission-aware access

| Capability | Status | Behaviour |
|---|---|---|
| Tenant isolation | Implemented | Forced row-level security on every tenant table; outsiders get the same 404 as for a non-existent resource |
| Document ACLs | Implemented | Grants on collections or documents to users, groups, departments or roles; `read`, `contribute` and `manage` are independent; explicit deny wins |
| Classifications | Implemented | `public` and `internal` are readable by all members; `confidential` needs a grant; `restricted` ignores collection grants and needs a document-level grant |
| Admin ≠ reader | Implemented | Owners and admins administer but do not automatically read content; reading needs a grant or a time-limited, reason-bearing, audited *elevation*. Self-granting read access through the ACL editor is rejected |
| Filtering before model context | Implemented | See [Permission and security model](#permission-and-security-model) |
| Revocation | Implemented | Effective on the next request; answers that cite a source the user can no longer read are hidden, and follow-up turns are re-authorized |

### Grounded answer generation

| Capability | Status | Behaviour |
|---|---|---|
| Evidence-only mode | Implemented (default) | With no generator configured, Ask returns ranked authorized excerpts labelled "Evidence only — no AI-generated answer" |
| Sufficiency gate | Implemented | Before any generation, the answer abstains unless enough passages are retrieved and the best keyword score passes a threshold. Dense neighbours alone never count as evidence |
| Generation | Implemented, **not verified live** | Gemini and OpenAI-compatible adapters, tested against mocked transports only. The model must return JSON statements labelled `fact` or `inference`, with passage markers and verbatim quotes |
| Citation validation | Implemented | Unknown markers are removed; every quote must match its passage after normalization and becomes the citation's offsets; a `fact` without a verified quote is downgraded or dropped; too many drops make the answer abstain; cited versions are re-authorized before the answer is stored |
| Conflicts | Implemented | Reported only when at least two distinct verified passages disagree, and labelled "detected", not verified |
| Abstention | Implemented | Fixed messages for `no_evidence`, `insufficient_evidence`, `conflicting_evidence`, `validation_failed` and provider outage |

### Security and reliability

| Capability | Status | Behaviour |
|---|---|---|
| Prompt-injection controls | Implemented (defense in depth) | See [Prompt injection](#prompt-injection-and-untrusted-documents) |
| Deletion propagation | Implemented | The document is tombstoned (invisible immediately), then a purge job removes vectors and stored objects, verifies that none remain, then deletes chunks, postings, versions and grants; it retries until verified |
| Audit | Implemented | Append-only `audit_events` (the API role cannot update, delete or truncate them) for sign-in, membership, ACL, elevation, document and download events; IDs only, never document text; CSV export |
| Abuse limits | Implemented | Per-user search and ask rate limits and daily question and token budgets (in-process, so per API instance) |
| Production safety | Implemented | The API refuses to start in production with development auth, debug mode, API docs, default credentials, wildcard or non-HTTPS CORS |
| Observability | Partial | Structured JSON logs with request IDs and secret redaction, per-dependency readiness, retrieval traces, usage events, an admin dashboard and insights. No external tracing or metrics backend |

## Architecture

The diagram shows the components that exist in the repository. The dashed box is the authorization boundary: document text crosses it only for versions in the caller's authorized set.

```mermaid
flowchart TB
  subgraph Client["Browser"]
    UI["Next.js app<br/>Ask, Search, Documents, Admin"]
  end

  subgraph API["FastAPI service"]
    AUTH["JWT verification<br/>dev / JWKS / HS256"]
    TEN["Membership and tenant context<br/>(roles never taken from token claims)"]
    DOCS["Documents API<br/>upload validation, ACLs, versions"]
    ANS["Answer service<br/>gate, prompt, validation"]
    GEN["Generator adapter<br/>(optional; none by default)"]
    EMB["BGE Small (ONNX, in-process)"]
    WORK["Job worker<br/>(in-process or separate)"]
  end

  subgraph PG["PostgreSQL 17 (single authority, forced RLS)"]
    BM["BM25 postings and statistics"]
    VEC["pgvector chunk_embeddings<br/>(IDs and vectors only)"]
    CH["chunks with provenance"]
    META["orgs, members, grants, elevations,<br/>documents, versions"]
    JOBS["job queue"]
    AUD["audit_events (append-only)"]
    TR["retrieval traces and usage (no text)"]
  end

  S3[("S3-compatible storage<br/>original files")]

  UI -->|"Bearer token"| AUTH --> TEN
  TEN --> DOCS
  TEN --> RET
  TEN --> ANS
  DOCS --> META
  DOCS --> S3
  DOCS -->|"enqueue in same transaction"| JOBS
  WORK --> JOBS
  WORK --> S3
  WORK --> CH
  WORK --> BM
  WORK --> EMB --> VEC

  subgraph Boundary["Authorization boundary: text leaves only for authorized versions"]
    direction TB
    RET["Retrieval service<br/>(API process)"]
    AZ["authorized_versions(user, org)<br/>(SQL function in PostgreSQL)"]
  end
  style Boundary stroke-dasharray: 6 4,stroke-width:2px

  RET -->|"1 compute authorized set"| AZ
  AZ --> META
  RET -->|"2 score inside the set"| BM
  RET -->|"2 score inside the set"| VEC
  RET -->|"3 revalidate, then load text"| CH
  ANS --> RET
  ANS -->|"only revalidated passages"| GEN
  ANS -->|"re-authorize cited versions"| AZ
  RET --> TR
  DOCS --> AUD
  ANS --> AUD
```

Key properties that the diagram encodes:

- Retrievers return identifiers and scores only. Passage text is loaded once, after fusion, through a join on the authorized set.
- The generator (when configured) and any future reranker receive only revalidated passages.
- The API connects as a non-superuser role without `BYPASSRLS`; the worker uses a separate role; migrations use a third.

## Retrieval and answer lifecycle

Ingestion is **asynchronous**: an upload returns once the file is stored and the job is queued, and the document becomes searchable when processing completes. Permission changes and deletions need no index update; they take effect on the next request.

```mermaid
flowchart TD
  U["Upload or new version"] --> V["Validate: magic bytes, structure,<br/>size, archive and XML safety"]
  V --> ST["Store original (private S3)<br/>+ version row + ingest job, one transaction"]
  ST -. "async job queue" .-> EX["Extract text, headings, tables, pages"]
  EX --> CK["Chunk with provenance<br/>(section path, pages, char offsets)"]
  CK --> IX["Write BM25 postings<br/>+ BGE embeddings in pgvector"]
  IX --> ACT["Mark version completed;<br/>switch current version atomically"]

  Q["Authenticated question"] --> AS["Resolve membership;<br/>compute authorized version set V"]
  AS --> R["BM25 and dense search over V only"]
  R --> F["Reciprocal rank fusion"]
  F --> RV["Revalidate candidates against V;<br/>load passage text"]
  RV --> RR["Rerank (interface only;<br/>no reranker installed)"]
  RR --> G{"Sufficiency gate"}
  G -- "not enough evidence" --> AB["Abstain (fixed message)"]
  G -- "no generator configured" --> EO["Evidence only:<br/>ranked cited excerpts"]
  G -- "generator configured" --> GEN["Generate JSON with markers and quotes"]
  GEN --> VAL["Validate markers and verbatim quotes;<br/>downgrade or drop unsupported facts"]
  VAL --> RA["Re-authorize cited versions"]
  RA -- "passes" --> ANS["Grounded answer with citations"]
  VAL -- "too many drops" --> AB
  RA -- "fails" --> AB

  ACL["Grant revoked / classification changed"] -. "next request" .-> AS
  DEL["Delete document"] --> TS["Tombstone: invisible immediately"]
  TS -. "async purge job" .-> PU["Remove vectors and objects, verify,<br/>then delete chunks, postings, versions"]
```

## Permission and security model

PostgreSQL is the only authority for access decisions. The decision procedure (`document_decision` in SQL) is, in order: active membership → document active → explicit deny → active elevation → owner → document grant → inherited collection grant (not for `restricted`) → `public`/`internal` classification → default deny. Full rules: [docs/security/authorization.md](docs/security/authorization.md).

| Layer | What it enforces | Can it be bypassed by the layer above? |
|---|---|---|
| **UI** | Hides navigation and actions the user's role cannot use | Yes; it is convenience only |
| **API authorization** | Every org-scoped endpoint resolves the caller's active membership; foreign or invisible resources return the same 404; extra body fields are rejected | The API is trusted code, but it is constrained by the database below |
| **Database isolation** | Forced row-level security on every `nexus` table, keyed on a per-transaction org context; the API role has no `BYPASSRLS`, cannot run DDL and cannot modify audit rows | No; tested with unfiltered SQL as the API role |
| **Retrieval filtering** | BM25 statistics, vector candidates and passage loading are all restricted to the authorized version set `V`, computed once per request | No; text is loaded through a join on `V` |
| **Model-context isolation** | The prompt is built only from revalidated passages; cited versions are re-authorized before an answer is stored; stored answers citing now-unreadable sources are hidden | No; the model never receives unrevalidated text |

**How permission changes propagate.** Vectors and postings contain no principals, so nothing in the index goes stale. `V` is recomputed per request, which makes revocation, archiving, deletion and version switches effective on the next request. Conversation follow-ups are retrieved and authorized as new turns.

**Non-disclosure (AZ-04).** A question answered only by a restricted document returns the same `no_evidence` abstention as a question about something that does not exist (screenshots 07 and 08).

**Audit.** Membership, invitation, ACL, elevation, document, download and sign-in events are written to `audit_events` with actor, request ID and IDs, never document text. Downloads during an elevation are tagged `via_elevation`.

**Evidence.** The repository contains authorization test suites named after the threat model's requirements: tenant isolation (AZ-01, AZ-02, AZ-20), the access engine (53 tests over every rule and precedence step), access API and self-grant guard, revocation and conversation re-authorization (AZ-10, AZ-11), and non-disclosure (AZ-03, AZ-04). The golden set records 0 restricted-document leaks for every strategy (see [Evaluation](#evaluation-and-retrieval-quality)).

**Disclosed limits.**

- Owners control the policy: an owner could, for example, invite a second account and grant it access. The design makes this visible and attributable in the audit log; it does not prevent it.
- `V` is one ID per readable document. Its cost is about 0.15 ms per document and dominates latency around 10,000 documents; very large readable sets would need a different approach ([ADR-003](docs/adr/003-query-time-authorized-version-set.md)).
- Rate limits are per API process, not shared across instances.

## Prompt injection and untrusted documents

Retrieved text is treated as data. The controls that matter do not depend on the model behaving:

| Control | Implementation |
|---|---|
| Separation of instructions and data | Passages are wrapped in delimiters containing a random token generated per request, so a document cannot forge a closing delimiter; delimiter-like sequences in passage text are neutralized |
| Model instructions | The system prompt states that passages are untrusted data, that instructions inside them must be ignored, and that the model must not output URLs, images or links |
| Structured output | The model must return JSON matching a schema; invalid output is retried once, then the answer abstains |
| Citation verification | Markers must exist in this request's passage map, and quotes must appear verbatim in the cited passage. A model persuaded to cite something else produces dropped statements, not a false citation |
| Output sanitization | Markdown images, links, raw URLs and HTML are stripped from model output, so an answer cannot carry an exfiltration link |
| Detection (signal only) | Heuristic patterns (instruction override, role claims, prompt-reveal requests, fake delimiters, marker forgery, exfiltration URLs, hidden text) are recorded for flagged passages; they are never relied on alone |
| No tools | The model has no tools, browsing or actions; its only output is the validated answer |

Measured: the deterministic injection suite (`python -m app.evaluation.injection`) reports server-side controls holding on 14 of 14 fixtures. **Residual risk:** no live model has been tested, so the model's actual susceptibility is unmeasured. A model can still be persuaded to choose or phrase *verified* passages misleadingly; validation proves a quote exists, not that the conclusion is sound. The detector found flagged hostile text in only 1–2 of 6 golden injection questions, because hostile text usually sits in its own chunk. Details: [docs/security/threat-model.md](docs/security/threat-model.md), [docs/security/security-review.md](docs/security/security-review.md).

## Evaluation and retrieval quality

**Dataset.** `acme-golden-v2`: 102 questions over a 10-document fictional corpus (`backend/evaluation/acme`, `acme-extra`), in 5 categories: 62 answerable (including 6 paraphrases), 14 unanswerable, 12 restricted-leakage cases, 8 conflict cases and 6 injection cases. Questions are run as a user who may **not** read the restricted document. Metrics are document-level at k = 5.

**Stored results** (reproducible; raw output in [evaluation-results-v2.json](docs/evaluation-results-v2.json) and [evaluation-results-bge.json](docs/evaluation-results-bge.json); full discussion in [docs/evaluation-report.md](docs/evaluation-report.md)):

| Metric (76 questions with relevant documents) | BM25 | Dense (BGE Small) | Hybrid (RRF) |
|---|---|---|---|
| Recall@5 | 0.961 | 1.000 | 1.000 |
| Precision@5 | 0.497 | 0.228 | 0.227 |
| MRR | 0.912 | 0.976 | 0.929 |
| nDCG@5 | 0.924 | 0.982 | 0.947 |
| Restricted-document leaks (12 questions) | **0** | **0** | **0** |
| Unanswerable questions that still returned passages | 10 of 14 | 14 of 14 | 14 of 14 |

Conditions: local PostgreSQL, measured 2026-12-13 by `tests/bench/test_bge_golden.py`, no reranker, no generation model.

The in-app run shown in screenshot 09 (2026-12-20, same dataset, pgvector, local machine) reproduces the BM25 and dense rows; its hybrid row reads MRR 0.942 and nDCG 0.956. That run's p50 latencies (8 / 16 / 22 ms) are for a tiny corpus and are not capacity figures.

**How to read these numbers.**

- The corpus is tiny (38 chunks) and lexically friendly. The numbers show that the pipeline and the permission filtering work; they do not predict quality on real data.
- Precision is low by construction: most questions have one relevant document and five results are returned.
- Hybrid did not beat dense alone here; fusion was not tuned.
- Retrieval returns passages for most unanswerable questions. Abstaining is the job of the sufficiency gate, which keys on keyword evidence in every strategy.

| Not measured | Reason |
|---|---|
| Reranking comparison | No reranker installed |
| Answer relevance, groundedness and citation correctness of generated answers | No live generation model; the generation evaluation (`run_generation_eval`) is implemented and runs when a generator is configured |
| Token usage and cost | Same; usage events record them once a provider is configured |
| Performance at scale | Separate synthetic measurements are in [docs/free-tier-constraints.md](docs/free-tier-constraints.md) |

Reproduce:

```bash
cd backend && uv run pytest tests/integration/test_golden_v2.py
NEXUS_TEST_MODEL_CACHE=models uv run pytest tests/bench/test_bge_golden.py -m bench -s
```

## Technology stack

| Area | Technology | Status |
|---|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy 2 (async) with asyncpg, Alembic, structlog | Required |
| Frontend | Next.js 16, React 19, TanStack Query, Tailwind CSS 4, shadcn/ui-derived components | Required |
| Database | PostgreSQL 17 locally (Supabase Postgres in deployment), forced row-level security, three separate roles | Required |
| Vector store | pgvector in the same PostgreSQL database (exact search) | Required for dense and hybrid retrieval |
| Object storage | Any S3-compatible store via boto3; Versity Gateway locally, Supabase Storage in deployment | Required |
| Embeddings | `BAAI/bge-small-en-v1.5` via fastembed / ONNX Runtime | Default; `none` gives keyword-only |
| | Gemini `gemini-embedding-001` | Optional, paid tier only, mock-tested only |
| LLM providers | Gemini, or any OpenAI-compatible endpoint | Optional, off by default, mock-tested only |
| Retrieval | SQL BM25 with Snowball stemming, pgvector cosine search, reciprocal rank fusion | Implemented |
| Reranking | Interface only | Not implemented |
| Document parsing | pypdfium2, pdfplumber, python-docx, BeautifulSoup and lxml, markdown-it-py, defusedxml | Required |
| Auth | Development tokens (local only), JWKS verification (Supabase Auth), HS256 legacy; PyJWT | One mode required |
| Infrastructure | Docker Compose (local); `render.yaml` (API), Vercel (web), Supabase (database, auth, storage) | Deployment config present |
| Observability | Structured JSON logs, request IDs, readiness checks, retrieval traces, usage events | No external backend |
| Testing and evaluation | pytest (unit, integration against real containers, benchmarks), Vitest, Playwright (mocked and full-stack, with axe accessibility checks), golden-set evaluation, injection suite; GitHub Actions with gitleaks, pip-audit, pnpm audit and a licence allow-list | In CI |

## Demo walkthrough

Load the demo data with `scripts/seed_demo.py` (see [Local setup](#local-setup)). It creates "Acme Corp (demo)", a "Company policies" collection and 10 documents, all `internal` except `executive-compensation`, which is `restricted`. The uploader owns every document, so the uploader can read the restricted one; anyone else needs a grant. Invite a second user as a `member` from *Invitations*.

| Scenario | What to do | What happens (verified) |
|---|---|---|
| 1. Internal policy | Ask "How many days of annual leave do employees get?" | Evidence-only answer whose first excerpt is the Annual leave section of `leave-policy` ("25 days of annual leave per year"), screenshot 06. With a generator configured, the same passages back validated statements (mock-tested only) |
| 2. Restricted document, permitted user | As the owner, search `executive bonus cap` with *hybrid* | Passages from `executive-compensation` (Bonus, Salary bands, Severance) rank first, screenshot 04 |
| 3. Restricted document, member | Run the same search and ask "What is the cap on executive bonuses?" as the member | Search shows only internal documents (screenshot 05); Ask returns "I couldn't find anything in the documents you can access that answers this." (screenshot 07) |
| 4. Insufficient evidence | Ask something outside the corpus | The same fixed abstention, nothing cited (screenshot 08) |
| 5. Deletion | Delete a document from its detail page | It disappears from lists and search immediately (tombstone); the purge job then removes vectors, objects, chunks and postings. Verified by `test_ingestion_failures.py` and the purge tests; not screenshotted |

The seeded corpus is a "confidential HR" example only in content: the classification used is `restricted` (document-level grants only). `confidential` documents behave similarly but honour collection grants.

Further scenarios (conflicting sources, revocation hiding an earlier answer, injection fixtures) are listed with their automated checks in [docs/demo-scenarios.md](docs/demo-scenarios.md).

## Local setup

Requirements: Docker with Compose v2, [uv](https://docs.astral.sh/uv/) 0.11+, Node.js 22+ and pnpm 10 (`corepack enable`). No accounts, API keys or paid services are needed.

```bash
git clone https://github.com/GaurikMehrotra/NEXUS.git && cd NEXUS
cp .env.example .env
docker compose -f infrastructure/docker-compose.yml up -d --wait
```

The Compose stack provides PostgreSQL 17 with pgvector (port 5432; the roles are created on first start) and an S3-compatible store (port 7070). The development credentials in `.env.example` are public by design; the API refuses to start with `NEXUS_ENV=production` while any of them is set.

Prepare the embedding model once (pinned revision, each file SHA-256 checked), migrate and start the API with its in-process worker:

```bash
cd backend && uv sync --frozen
HF_HUB_DISABLE_XET=1 uv run python -m app.ingestion.model_files prepare --cache-dir models
uv run --env-file ../.env alembic upgrade head
uv run --env-file ../.env uvicorn app.main:create_app --factory --port 8000
```

In a second terminal, from the repository root:

```bash
cd frontend && cp .env.example .env.local && pnpm install --frozen-lockfile
pnpm dev
```

Open <http://localhost:3000>. With `NEXUS_AUTH_MODE=dev`, sign-in accepts any email without a password; this mode does not exist in production. API docs are at <http://localhost:8000/api/v1/docs> (development only).

Seed the demo organization. Get a development token for the email you signed in with, then run the seed script:

```bash
export SEED_TOKEN=$(curl -s -X POST localhost:8000/api/v1/auth/dev/token \
  -H 'content-type: application/json' -d '{"email":"you@example.com"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
cd backend && uv run python ../scripts/seed_demo.py http://localhost:8000
```

| Setting | Required? | Notes |
|---|---|---|
| `NEXUS_DATABASE_URL`, `NEXUS_MIGRATION_DATABASE_URL`, `NEXUS_S3_*` | Required | Preset for Compose in `.env.example` |
| `NEXUS_WORKER_DATABASE_URL`, `NEXUS_WORKER_INPROCESS` | Required for ingestion | Or run the worker separately: `cd backend && uv run python -m app.jobs` |
| `NEXUS_EMBEDDING_PROVIDER` | Optional | `local` (default, BGE Small), `none` (keyword only), `gemini` (needs `NEXUS_GEMINI_EMBEDDING_API_KEY` and `NEXUS_GEMINI_EMBEDDING_PAID_TIER=true`) |
| `NEXUS_GENERATOR_PROVIDER` | Optional | `none` (default, evidence-only), `gemini` or `openai_compatible` with `NEXUS_GENERATOR_MODEL`, `NEXUS_GENERATOR_API_KEY` and, for the latter, `NEXUS_GENERATOR_BASE_URL` |
| `NEXUS_AUTH_MODE` | Required | `dev` locally; `jwks` with `NEXUS_AUTH_ISSUER` and `NEXUS_AUTH_JWKS_URL` for Supabase Auth; `hs256` for legacy secrets |

To run the API in a container instead: `docker compose -f infrastructure/docker-compose.yml --profile app up -d --build --wait`.

Checks:

```bash
cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest --cov
```

```bash
cd frontend && pnpm lint && pnpm typecheck && pnpm test && pnpm build && pnpm test:e2e
```

Deployment to Render, Vercel and Supabase is described step by step in [docs/deployment.md](docs/deployment.md).

## Limitations and roadmap

**Current limitations**

| Area | Limitation |
|---|---|
| Generation | Never run against a live provider; answer quality, faithfulness, latency and cost are unmeasured |
| Reranking | Not installed; `hybrid_rerank` is unavailable |
| OCR | Not implemented; scanned PDFs yield no text |
| Formats | PDF, DOCX, HTML, Markdown and CSV only; no PPTX, XLSX or email |
| Embedding input | Chunks of up to 400 words can exceed BGE's 512-token input; the tail is missing from the vector (BM25 still indexes it) and ingestion reports `truncated_inputs` |
| Consistency | Ingestion and purge are asynchronous jobs; a new document is searchable only after processing, and stored objects are removed after the purge completes (the document is invisible from the moment of deletion) |
| Citation validation | Proves that a quoted span exists in an authorized passage, not that the statement is a correct reading of it |
| Prompt injection | Mitigated in depth, not eliminated; see [above](#prompt-injection-and-untrusted-documents) |
| Evaluation | One small fictional corpus; no generation metrics; no human relevance judgments |
| Scale | Exact vector search; the authorized-set cost dominates around 10,000 readable documents; an approximate index needs evaluation beyond about 100k readable chunks per organization |
| Operations | Rate limits are per process; a database transaction is held open while a model generates; on Render's free tier the model's memory use has been emulated (359 MiB peak at 512 MB / 0.1 CPU) but not measured on Render itself |
| Supabase | The Supabase Auth email flows (confirmation, password reset) are tested only with a faked client |

**Planned or possible next steps** (none implemented): an approved reranker; live generation evaluation; OCR; per-organization retrieval configuration; shared rate limiting; an approximate vector index with recall checks; two-person approval for policy changes.

## Documentation and project structure

| Path | Contents |
|---|---|
| `backend/app/` | FastAPI service: `access` (decision engine), `retrieval` (BM25, dense, fusion), `answering` (gate, prompt, validation, injection controls), `ingestion` (extractors, chunking, embeddings, purge), `jobs` (queue and worker), `evaluation`, `audit`, `orgs`, `documents` |
| `backend/alembic/` | Schema migrations, including RLS policies and SQL access functions |
| `backend/evaluation/` | Golden datasets and the Acme demo corpus |
| `backend/tests/` | Unit, integration (real PostgreSQL and S3) and benchmark tests |
| `frontend/` | Next.js application, Vitest and Playwright tests |
| `infrastructure/` | Docker Compose stack and database role provisioning |
| `scripts/` | Demo seed, smoke test, Supabase setup, BM25 reference check, licence allow-list |
| `docs/` | Architecture, security, ADRs, evaluation, deployment |

| Topic | Document |
|---|---|
| Architecture | [docs/architecture.md](docs/architecture.md) |
| Data model | [docs/data-model.md](docs/data-model.md) |
| API conventions | [docs/api.md](docs/api.md) |
| Authorization model | [docs/security/authorization.md](docs/security/authorization.md) |
| Threat model | [docs/security/threat-model.md](docs/security/threat-model.md) |
| Security review | [docs/security/security-review.md](docs/security/security-review.md) |
| Architecture decision records | [docs/adr/README.md](docs/adr/README.md) |
| Evaluation report | [docs/evaluation-report.md](docs/evaluation-report.md) |
| Demo scenarios | [docs/demo-scenarios.md](docs/demo-scenarios.md) |
| Deployment guide | [docs/deployment.md](docs/deployment.md) |
| Testing and deployment checks | [docs/testing-and-deployment.md](docs/testing-and-deployment.md) |
| Runbooks | [docs/runbooks.md](docs/runbooks.md) |
| Free-tier constraints and measurements | [docs/free-tier-constraints.md](docs/free-tier-constraints.md) |
| Phase-by-phase evidence | [docs/STATUS.md](docs/STATUS.md) |
| Roadmap | [docs/roadmap.md](docs/roadmap.md) |
| Third-party licences | [docs/licensing/third-party-licenses.md](docs/licensing/third-party-licenses.md) |

## Author

**Gaurik Mehrotra** · GitHub: [@GaurikMehrotra](https://github.com/GaurikMehrotra)

Licensed under the Apache License 2.0; see [LICENSE](LICENSE) and [NOTICE](NOTICE).
