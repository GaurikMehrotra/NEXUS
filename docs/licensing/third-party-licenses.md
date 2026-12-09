# Third-Party Licensing

Status: **Phase 0 — planned dependencies.** NEXUS is licensed under the [Apache License 2.0](../../LICENSE).

The tables below list significant dependencies **planned** for NEXUS. Library licenses were read from the PyPI and npm registries on 2026-12-09 (latest published versions at that date). From Phase 1 onwards, CI generates the authoritative list from the lockfiles and fails on disallowed licenses; this document is then updated from that output.

## 1. Policy

| Category | Examples | Runtime dependency allowed? |
|---|---|---|
| Permissive | MIT, BSD-2/3-Clause, Apache-2.0, ISC, PSF, Zlib, PostgreSQL, Unicode | **Yes** |
| Weak copyleft | MPL-2.0, LGPL (dynamic linking only), EPL | Case by case; must be recorded here with reasoning |
| Strong / network copyleft | GPL, **AGPL**, SSPL, BUSL, Elastic License, Commons Clause | **No** in the runtime dependency tree. Allowed only as separately-run development tools that are never linked, bundled or distributed with NEXUS |
| Model weights | various (MIT, Apache-2.0, CC-BY, custom/non-commercial) | Each model reviewed before download (publisher, license, size, runtime, purpose); non-commercial licenses not allowed as defaults |
| Hosted APIs | Gemini, Cohere, Langfuse Cloud, Supabase, Qdrant Cloud | Governed by terms of service, not code licenses; restrictions listed in §5 |

CI enforcement (Phase 1): `pip-licenses` and `license-checker` (or equivalent) with an allow-list; the build fails on any license outside it.

## 2. Backend (Python)

| Package | Version checked | License | Use | Notes |
|---|---|---|---|---|
| fastapi | 0.166.0 | MIT | API framework | |
| pydantic / pydantic-settings | 2.14.4 / 2.16.4 | MIT | validation, settings | |
| sqlalchemy | 2.1.10 | MIT | ORM | |
| asyncpg | 0.32.0 | Apache-2.0 | PostgreSQL driver | Apache NOTICE obligations if redistributed |
| alembic | 1.20.1 | MIT | migrations | |
| uvicorn | 0.56.0 | BSD-3-Clause | ASGI server | |
| httpx | 0.29.0 | BSD-3-Clause | HTTP client, tests | |
| structlog | 26.1.0 | MIT OR Apache-2.0 | JSON logging | |
| **pypdfium2** | 5.15.2 | BSD-3-Clause / Apache-2.0, plus bundled PDFium dependency licenses | PDF text extraction | Wheels bundle PDFium and its third-party components (e.g. FreeType, libjpeg-turbo, OpenJPEG, lcms2, zlib) under their own permissive licenses; their notices must be reproduced in any distributed container image |
| pdfplumber / pdfminer.six | 0.11.11 / 20260107 | MIT / MIT | PDF tables | |
| python-docx | 1.2.0 | MIT | DOCX extraction | |
| beautifulsoup4 / lxml | 4.15.0 / 6.2.1 | MIT / BSD-3-Clause | HTML extraction | lxml wheels bundle libxml2/libxslt (MIT) |
| markdown-it-py | 4.3.0 | MIT | Markdown parsing | |
| defusedxml | 0.7.1 | PSF-2.0 | safe XML parsing | |
| nh3 | 0.3.8 | MIT | HTML sanitization | |
| filetype | 1.2.0 | MIT | magic-byte detection | |
| qdrant-client | 1.20.0 | Apache-2.0 | vector DB client | |
| fastembed | 0.9.1 | Apache-2.0 | local embeddings | model weights licensed separately (§4) |
| onnxruntime | 1.32.0 | MIT | model inference | |
| tokenizers | 0.23.3 | Apache-2.0 | tokenization (via fastembed) | |
| snowballstemmer | 3.2.1 | BSD-3-Clause | BM25 analyzer | |
| boto3 | 1.44.21 | Apache-2.0 | S3-compatible storage | |
| pyjwt / cryptography | 2.15.1 / 51.0.1 | MIT / Apache-2.0 OR BSD-3-Clause | JWT verification | |
| python-multipart | 0.0.34 | Apache-2.0 | uploads | |
| uuid-utils | 1.3.0 | BSD-3-Clause | UUIDv7 | |
| google-genai *(optional)* | 3.8.0 | Apache-2.0 | Gemini adapter | API terms apply (§5) |
| cohere *(optional)* | 7.3.2 | MIT | rerank adapter | API terms apply (§5) |
| langfuse *(optional)* | 5.3.0 | MIT | tracing adapter | |
| pytest, pytest-asyncio, ruff, mypy, pip-audit, pip-licenses | — | MIT / Apache-2.0 | dev only | not distributed |

**Excluded:** **PyMuPDF** (2.2) — *AGPL-3.0 or Artifex commercial license.* Not used; see [ADR-001](../adr/001-pdf-extraction-libraries.md).

## 3. Frontend (npm)

| Package | Version checked | License |
|---|---|---|
| next | 16.5.1 | MIT |
| react | 19.3.1 | MIT |
| tailwindcss | 4.3.5 | MIT |
| @radix-ui/* | 1.x | MIT |
| shadcn/ui components | copied source | MIT (attribution kept in component headers / NOTICE) |
| motion (Framer Motion) | 15.0.2 | MIT |
| lucide-react | 1.89.0 | ISC |
| @tanstack/react-query / react-table | 5.108.7 / 9.3.1 | MIT |
| recharts | 3.11.3 | MIT |
| zod | 4.6.7 | MIT |
| react-hook-form | 7.93.0 | MIT |
| @supabase/supabase-js / @supabase/ssr | 2.120.0 / 0.12.7 | MIT |
| vitest, @testing-library/react, openapi-typescript | — | MIT (dev) |
| @playwright/test | 1.65.2 | Apache-2.0 (dev) |

Fonts (planned): Inter or Geist — both under the SIL Open Font License 1.1, which permits bundling with commercial software. To be confirmed when chosen in Phase 1.

Version numbers above are the latest published at the check date; Phase 1 pins exact versions in lockfiles, which may differ.

## 4. Models (to be reviewed before download)

Per the owner's requirement, no model is downloaded until this table has its row completed and approved.

| Purpose | Candidate | Publisher | License | Size | Runtime | Status |
|---|---|---|---|---|---|---|
| Dense embeddings | to be selected in Phase 4 (e.g. a small English bi-encoder supported by FastEmbed) | — | must be permissive | — | CPU, ONNX | **Not reviewed** |
| Local reranker (dev) | to be selected in Phase 5 | — | must be permissive | — | CPU, ONNX | **Not reviewed** |

## 5. Services and their terms (not code dependencies)

| Service | Code license (if self-hosted) | Use in NEXUS | Restriction to note |
|---|---|---|---|
| PostgreSQL | PostgreSQL License (permissive) | database | — |
| Qdrant (server) | Apache-2.0 *(to verify against the image used in Phase 1)* | vector index | Qdrant Cloud free tier governed by Qdrant's terms |
| Local S3-compatible server (dev only) | **to be chosen in Phase 1** | local object storage | Some popular options (e.g. MinIO) are **AGPL-3.0**; acceptable only as an unmodified, separately run dev tool, never bundled. A permissively licensed option is preferred if it works |
| Supabase (Auth, Postgres, Storage) | platform components under various OSS licenses | hosted | Free tier limits and pausing; see free-tier constraints |
| Gemini API | n/a | optional generation | Free-tier prompts/outputs may be used by Google to improve products; availability varies by region; check current terms |
| Cohere API | n/a | optional reranking | **Trial keys are for non-production / non-commercial use** under Cohere's terms at time of writing; check current terms |
| Langfuse Cloud | n/a (Langfuse core is MIT; some enterprise features under a separate license) | optional tracing | Hobby plan limits |
| Vercel Hobby | n/a | frontend hosting | **Non-commercial use only**; a commercial launch requires a paid plan or other host |
| Render Free | n/a | backend hosting | free instance limits; sleeps when idle |

## 6. Obligations for NEXUS distributions

- Source distribution (this repository): include `LICENSE` and `NOTICE`. Third-party code is pulled through package managers and not vendored, except shadcn/ui component sources (MIT), whose notice is kept.
- Container images (from Phase 1): include each bundled package's license files and any Apache-2.0 `NOTICE` files, generated during the image build into `/licenses`.
- Copyright headers in source files are not required by Apache-2.0 and will not be added to every file; `NOTICE` carries the project attribution.
