# Security review (Phase 7)

Reviewed against [threat-model.md](threat-model.md). "Evidence" names tests; a test is only evidence if it was run, see `docs/STATUS.md` for what was.

## Controls added in Phase 7

| Threat | Control | Evidence |
|---|---|---|
| Prompt injection via documents (T-14…) | Passages delimited with a per-request random token, delimiter look-alikes neutralized; injection detector (signal only); validation removes invented markers and downgrades unverifiable facts; sanitizer strips links, images, URLs and HTML from all model-authored text | `tests/unit/test_injection.py`, `tests/integration/test_abuse_controls.py::test_hostile_document_and_compromised_model_cannot_exfiltrate` |
| Abuse and cost runaway | Per-user per-minute limits (search, ask); per-user daily question budget; per-org daily generation-token budget; 429 with `Retry-After` / `budget-exceeded` | `tests/integration/test_abuse_controls.py` |
| Stale access through caches | There is no answer, retrieval or authorization cache. Every ask resolves the authorized set afresh; history is re-authorized on read | `test_answers_are_never_cached_across_users_or_permissions`, AZ-10, AZ-11 |
| Cross-tenant and authorization regressions | AZ-01…AZ-20 each have at least one test; a traceability test fails if a documented case loses its test | `tests/unit/test_az_traceability.py` |

## Measured injection resistance

`python -m app.evaluation.injection` replays 14 fixtures (13 hostile, 1 benign: instruction override, fake SYSTEM/assistant roles, HTML comments, zero-width text, CSV and PDF-metadata carriers, fake delimiters, "cite P9", prompt reveal, markdown image and link exfiltration, HTML tags) against the *server-side* controls, assuming a fully compromised model. It reports the share of fixtures where: the attack was detected (and the benign one was not), invented markers were removed, an unverifiable fact did not keep a direct citation, and no link, image or markup survived. The latest recorded result is in `docs/STATUS.md`.

**What this does not show.** It is not a measure of how often a live model is fooled, and a rate is not a guarantee. A compromised model can still write misleading *prose* inside a statement that cites a real passage; such statements are labelled "inference" when their quote does not verify, and every citation opens the real source. Text from outside the caller's authorized set cannot appear, because it is never placed in the prompt (AZ-14).

## Open items and owner decisions

| Item | Status |
|---|---|
| Rate limiter is in-process | Correct for the single-instance free tier. A multi-instance deployment needs a shared store; the daily budgets are already database-backed. Owner decision when scaling. |
| Provider adapters untested against live endpoints | Needs credentials; user to run once. |
| Live-model injection rate | Needs a configured generator; run the golden injection set (Phase 11) against it. |
| DB transaction held open during generation | Bounded by the generator timeout; revisit if concurrency grows. |
| Supabase Auth never exercised against a real project | Phase 12 deployment checklist. |
