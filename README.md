# NEXUS

**Enterprise Knowledge Intelligence Platform** — permission-aware search and grounded answers over an organization's documents, with exact citations, abstention when evidence is insufficient, and tenant isolation enforced outside the AI.

> **Status: Phase 0 (architecture) in review. There is no runnable application yet.** See [docs/STATUS.md](docs/STATUS.md).

## What NEXUS is designed to do

- Ingest PDF, DOCX, HTML, Markdown and CSV with provenance (document, version, page, section, offsets).
- Retrieve with dense vectors, **exact BM25**, and hybrid fusion with optional reranking, each measurable on a golden dataset.
- Enforce organization, collection and document permissions **before** any text reaches a reranker or model, with PostgreSQL as the only authority.
- Answer with validated citations, label facts versus inferences, flag conflicts, and abstain when evidence is missing — or show evidence only when no model is configured.
- Propagate revocation and deletion immediately; audit access decisions without logging document content.

## Documentation

| Topic | Document |
|---|---|
| Technical assessment (Phase 0 starting point) | [docs/00-technical-assessment.md](docs/00-technical-assessment.md) |
| Architecture | [docs/architecture.md](docs/architecture.md) |
| Data model and ERD | [docs/data-model.md](docs/data-model.md) |
| API conventions and endpoint plan | [docs/api.md](docs/api.md) |
| Authorization model | [docs/security/authorization.md](docs/security/authorization.md) |
| Threat model | [docs/security/threat-model.md](docs/security/threat-model.md) |
| Architecture decision records | [docs/adr/](docs/adr/README.md) |
| Roadmap and acceptance criteria | [docs/roadmap.md](docs/roadmap.md) |
| Free-tier deployment constraints | [docs/free-tier-constraints.md](docs/free-tier-constraints.md) |
| Third-party licenses | [docs/licensing/third-party-licenses.md](docs/licensing/third-party-licenses.md) |

## License

Apache License 2.0 — see [LICENSE](LICENSE) and [NOTICE](NOTICE).
