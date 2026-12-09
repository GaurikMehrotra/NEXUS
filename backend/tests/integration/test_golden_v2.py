"""Golden set v2: well-formed (>=100 cases, five categories) and runnable end to end."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from app.evaluation.runner import GOLDEN_DIR, load_dataset
from tests.integration.docs_harness import collection, upload
from tests.integration.harness import World
from tests.integration.ingest_harness import Pipeline

pytestmark = pytest.mark.integration


def record(path: str, results: dict[str, object]) -> None:
    Path(path).write_text(json.dumps(results, indent=1))


def corpus_stems() -> set[str]:
    return {p.stem for d in ("acme", "acme-extra") for p in (GOLDEN_DIR / d).glob("*.md")}


def test_golden_v2_is_well_formed() -> None:
    data = load_dataset("acme-golden-v2")
    questions = data["questions"]
    assert len(questions) >= 100
    assert {q["type"] for q in questions} == {
        "answerable",
        "unanswerable",
        "restricted",
        "conflict",
        "injection",
    }
    assert len({q["id"] for q in questions}) == len(questions)
    stems = corpus_stems()
    for q in questions:
        assert set(q["relevant"]) <= stems, q["id"]
        assert (q["relevant"] == []) == (q["type"] == "unanswerable"), q["id"]
    assert all(len(q["relevant"]) == 2 for q in questions if q["type"] == "conflict")


async def test_v2_run_reports_categories_and_no_leaks(world: World, keyword_only: Pipeline) -> None:
    owner = await world.actor("v2-owner")
    org_id = await owner.create_org()
    col = (await collection(owner, org_id))["id"]
    data = load_dataset("acme-golden-v2")
    restricted = set(data["restricted_documents"])
    for folder in ("acme", "acme-extra"):
        for path in sorted((GOLDEN_DIR / folder).glob("*.md")):
            r = await upload(
                owner,
                org_id,
                col,
                filename=path.name,
                data=path.read_bytes(),
                title=path.stem,
                classification="restricted" if path.stem in restricted else "internal",
            )
            assert r.status_code == 201, r.text
    await keyword_only.drain(100)
    admin = await world.actor("v2-admin")
    await admin.join(owner, org_id, "admin")
    run = await admin.post(
        f"/api/v1/orgs/{org_id}/evaluations/runs", json={"dataset": "acme-golden-v2", "k": 5}
    )
    assert run.status_code == 201, run.text
    results = run.json()["results"]
    if out := os.environ.get("EVAL_RESULTS_PATH"):  # used to record the published report
        record(out, results)
    bm25 = results["strategies"]["bm25"]
    assert bm25["restricted_leaks"] == 0
    assert set(bm25["by_type"]) == {"answerable", "conflict", "injection"}
    # Only questions whose retrieved chunks include the hostile text count as flagged.
    flagged, total = bm25["injection_passages_flagged"].split("/")
    assert total == "6" and int(flagged) >= 1
    assert results["generation"]["status"] == "unavailable"
    assert results["strategies"]["dense"]["status"] == "unavailable"
