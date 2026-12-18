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
| Hosted APIs | Gemini, Cohere, Langfuse Cloud, Supabase | Governed by terms of service, not code licenses; restrictions listed in §5 |

CI enforcement: `scripts/check_licenses.py` runs on every pull request over the Python runtime dependencies (`pip-licenses`) and the complete npm tree including dev dependencies (`pnpm licenses list`). It allows permissive licenses, MPL-2.0 (unmodified dependencies), OFL-1.1 (fonts) and CC-BY-4.0 (data), and fails on any GPL-family (including LGPL), source-available, non-commercial or undeclared license. Exceptions require a reviewed entry in the script's `EXCEPTIONS` table and a row in this document; there are none.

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
| Pillow | (pulled in by pdfplumber) | MIT-CMU (HPND) | image decoding inside pdfplumber; not used directly | |
| python-docx | 1.2.0 | MIT | DOCX extraction | |
| beautifulsoup4 / lxml | 4.15.0 / 6.2.1 | MIT / BSD-3-Clause | HTML extraction | lxml wheels bundle libxml2/libxslt (MIT) |
| markdown-it-py | 4.3.0 | MIT | Markdown parsing | |
| defusedxml | 0.7.1 | PSF-2.0 | safe XML parsing | |
| nh3 | 0.3.8 | MIT | HTML sanitization | |
| filetype | 1.2.0 | MIT | magic-byte detection | |
| fastembed | 0.9.1 | Apache-2.0 | local embeddings | model weights licensed separately (§4) |
| onnxruntime | 1.32.0 | MIT | model inference | |
| tokenizers | 0.23.3 | Apache-2.0 | tokenization (via fastembed; truncation count) | |
| huggingface-hub / hf-xet | 1.33.0 / 1.8.2 | Apache-2.0 | model download at build time only (`model_files prepare`) | |
| py-rust-stemmers | 0.1.8 | MIT (LICENSE file in the wheel; metadata declares none) | transitive (fastembed) | licence-check exception **pending owner approval** |
| mmh3, loguru, flatbuffers, fsspec, pyyaml, tqdm | — | MIT / MIT / Apache-2.0 / BSD-3-Clause / MIT / MPL-2.0 AND MIT | transitive (fastembed, onnxruntime) | |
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
| tailwindcss | 4.3.3 | MIT |
| @radix-ui/* | 1.x | MIT |
| shadcn/ui components | copied source | MIT (attribution kept in component headers / NOTICE) |
| motion (Framer Motion) | 15.0.2 | MIT |
| lucide-react | 1.89.0 | ISC |
| @tanstack/react-query / react-table | 5.108.7 / 8.21.3 | MIT |
| recharts | 3.11.3 | MIT |
| zod | 4.6.7 | MIT |
| react-hook-form | 7.93.0 | MIT |
| @supabase/supabase-js / @supabase/ssr | 2.120.0 / 0.12.7 | MIT |
| vitest, @testing-library/react, openapi-typescript | — | MIT (dev) |
| @playwright/test | 1.63.0 (pinned to the preinstalled browser build) | Apache-2.0 (dev) |
| next-themes, openapi-fetch, clsx, tailwind-merge | 0.4.6, 0.17.0, 2.1.1, 3.7.3 | MIT |
| class-variance-authority | 0.7.1 | Apache-2.0 |
| geist (font) | 1.9.2 | SIL Open Font License 1.1 |

Font: **Geist** (`geist` package), SIL Open Font License 1.1, which permits bundling with commercial software; the font may not be sold on its own.

Phase 1 review of the full resolved npm tree (`pnpm licenses list`):

- **Excluded: `sharp`** (optional dependency of Next.js, used only for `next/image` optimization). Its prebuilt `@img/sharp-libvips-*` binaries are **LGPL-3.0-or-later**. NEXUS does not use image optimization (`images.unoptimized` in `next.config.ts`), so `sharp` is listed in `ignoredOptionalDependencies` (`frontend/pnpm-workspace.yaml`) and is not installed. Re-enabling it needs a recorded decision here.
- **MPL-2.0, build or dev time only, unmodified:** `lightningcss` (CSS compilation inside the Next.js build) and `axe-core` (pulled in by the accessibility lint rules). Neither is shipped as modified source; MPL-2.0 obligations apply only to modified MPL files.
- **CC-BY-4.0:** `caniuse-lite` (browser support data used at build time). Attribution is satisfied by the package's own notice.
- Everything else is MIT, ISC, BSD, Apache-2.0, 0BSD, BlueOak-1.0.0, CC0-1.0 or Python-2.0.

Version numbers above are the latest published at the check date; Phase 1 pins exact versions in lockfiles, which may differ.

## 4. Models (reviewed before download)

Per the owner's requirement, no model is downloaded until this table has its row completed and approved.

| Purpose | Candidate | Publisher | License | Size | Runtime | Status |
|---|---|---|---|---|---|---|
| Dense embeddings (default) | `BAAI/bge-small-en-v1.5`, quantized ONNX export `Qdrant/bge-small-en-v1.5-onnx-Q` @ `aa8f8b060edb00e03bfdd08813a2949946c8ba55` (SHA-256 per file in `backend/app/ingestion/model_files.py`) | BAAI (export: Qdrant) | MIT | 67.2 MB, 384 dims, 512-token input | CPU, ONNX (FastEmbed) | **Approved by the owner**; shipped in the API image ([ADR-011](../adr/011-embedding-models-and-index-identity.md)) |
| Dense embeddings (optional) | `gemini-embedding-001`, 768 dims | Google | API terms (paid tier only for real documents) | hosted | Gemini API | **Approved by the owner, optional**; never called live in development |
| Reranker | — | — | — | — | — | **Not approved**; nothing installed |

## 5. Services and their terms (not code dependencies)

| Service | Code license (if self-hosted) | Use in NEXUS | Restriction to note |
|---|---|---|---|
| PostgreSQL | PostgreSQL License (permissive); local image `pgvector/pgvector:0.8.1-pg17` pinned by digest (PostgreSQL 17.8 on Debian 12; Debian packages under their own licenses, not redistributed by NEXUS) | database | — |
| pgvector (PostgreSQL extension) | PostgreSQL License: `LICENSE` in the image (`/usr/share/doc/pgvector`) and at upstream tag `v0.8.1` (checked 2026-12-17); the image carries no license label | vector index in PostgreSQL ([ADR-012](../adr/012-pgvector-in-postgres.md)) | On Supabase it is a platform extension enabled by the project owner |
| Local S3-compatible server (dev only): **Versity Gateway** | Apache-2.0: image `versity/versitygw:v1.12.0` label `org.opencontainers.image.licenses=Apache-2.0`, and `LICENSE` at upstream tag `v1.12.0` (checked 2026-12-09) | local object storage in Docker Compose | Chosen over MinIO (AGPL-3.0). Run unmodified as a separate container; not bundled |
| Supabase (Auth, Postgres, Storage) | platform components under various OSS licenses | hosted | Free tier limits and pausing; see free-tier constraints |
| Gemini API | n/a | optional generation | Free-tier prompts/outputs may be used by Google to improve products; availability varies by region; check current terms |
| Cohere API | n/a | optional reranking | **Trial keys are for non-production / non-commercial use** under Cohere's terms at time of writing; check current terms |
| Langfuse Cloud | n/a (Langfuse core is MIT; some enterprise features under a separate license) | optional tracing | Hobby plan limits |
| Vercel Hobby | n/a | frontend hosting | **Non-commercial use only**; a commercial launch requires a paid plan or other host |
| Render Free | n/a | backend hosting | free instance limits; sleeps when idle |

## 6. Obligations for NEXUS distributions

- Source distribution (this repository): include `LICENSE` and `NOTICE`. Third-party code is pulled through package managers and not vendored, except shadcn/ui component sources (MIT), whose notice is kept.
- Container images: the API image carries `/licenses/nexus/` (`LICENSE`, `NOTICE`) and `/licenses/python/<package>-<version>/` with every installed distribution's license and `NOTICE` files, plus `INDEX.tsv` (name, version, declared license). Generated at build time by `backend/docker/collect_licenses.py`; CI checks they are present. The base image (`python:3.12-slim`, Debian) keeps its own license files under `/usr/share/doc`.
- Copyright headers in source files are not required by Apache-2.0 and will not be added to every file; `NOTICE` carries the project attribution.
