# ADR-001: PDF extraction with pypdfium2 and pdfplumber

- Status: **Accepted** (Phase 0, owner decision 2026-12-09)
- Phase: 4

## Context

PyMuPDF offers the best single-library PDF extraction, but it is licensed **AGPL-3.0** (commercial license available from Artifex). NEXUS is Apache-2.0 and must keep a commercially viable path; an AGPL dependency in a network service would require distributing the whole service's source under AGPL terms.

## Decision

- **pypdfium2** (Apache-2.0 or BSD-3-Clause; bundles PDFium, BSD-3-Clause / Apache-2.0) for page iteration, text with character positions, and page count.
- **pdfplumber** (MIT; built on pdfminer.six, MIT) for table detection and extraction.
- Both sit behind a `PdfExtractor` interface producing the same normalized structure (`pages → blocks → text + bbox`, `tables`), so another engine (PyMuPDF under a commercial license, or an OCR engine) can be added without touching chunking.
- PyMuPDF is **not** a dependency. CI's license check fails the build if any AGPL/GPL/SSPL package enters the runtime dependency tree (see [licensing](../licensing/third-party-licenses.md)).

## Consequences

- Two libraries parse each PDF (pypdfium2 for text, pdfplumber only on pages where table detection is enabled), which costs time; measured in Phase 4.
- pdfminer-based table extraction is slower and weaker on complex layouts than PyMuPDF; table quality is part of the evaluation fixtures.
- Heading detection uses font-size and weight heuristics from character data; accuracy measured on fixtures.
