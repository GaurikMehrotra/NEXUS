# Demo scenarios

Numbering follows the phase table in `docs/00-technical-assessment.md` (scenarios unlocked per phase). The original scenario wording was not in the repository, so these descriptions are the project's working definition; adjust them if yours differ.

| # | Scenario | Phase | Automated check |
|---|---|---|---|
| 1 | Ask a question; get an answer whose every claim cites a source; open the source at its page and section | 6 | `e2e/scenarios.spec.ts` (mocked model); `e2e/demo.fullstack.spec.ts` covers the no-model evidence-only path |
| 2 | Ask something the documents do not cover; get the fixed abstention, nothing cited | 6 | `e2e/scenarios.spec.ts`; `e2e/demo.fullstack.spec.ts`; `test_answering.py` |
| 3 | A member cannot find or ask about a restricted document; the response is identical to "no such document" | 7 | `test_answering.py::…az04`, AZ-03/04/05 |
| 4 | Sources disagree; the answer reports a conflict labelled "detected" | 6 | `e2e/scenarios.spec.ts`; `test_insights.py` |
| 5 | A follow-up in the same conversation is re-authorized as a new turn | 6 | `e2e/scenarios.spec.ts`; AZ-10 |
| 6 | Access is revoked; the old answer is hidden and its source no longer opens | 7 | `e2e/scenarios.spec.ts`; AZ-10/11 |
| 7 | A document that tries to hijack the assistant cannot exfiltrate or cite outside its sources | 7 | `test_injection.py`, `test_abuse_controls.py`, `e2e/demo.fullstack.spec.ts` |
| 8 | Compare retrieval strategies on the same query (BM25 now; dense/hybrid report "unavailable" until a model is approved) | 5 | `e2e/demo.fullstack.spec.ts` (search), `test_retrieval.py` |
| 9 | Evaluation dashboard with measured retrieval metrics | 5/11 | `test_evaluation.py`; full dataset in Phase 11 |

Scenarios 3, 6 and 7 are strongest as API-level tests because they need two users or a compromised model; the browser specs cover what a person would see.
