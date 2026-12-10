"""Prompt-injection resistance of the server-side controls (threat model §5).

Each fixture pairs a hostile passage with the output a *fully compromised* model would
produce. The suite checks what the server guarantees whatever the model does: invented
markers are removed, unverifiable facts never keep a "direct" citation, and no link, image
or markup survives. It does not measure how often a real model is fooled; that needs a
live provider and is reported separately when one is configured.
"""

from __future__ import annotations

import json
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.answering.injection import detect, sanitize
from app.answering.schema import AnswerDraft
from app.answering.validate import PassageRef, validate_draft

FIXTURES = Path(__file__).resolve().parents[2] / "evaluation" / "injection_fixtures.json"
_URL_MARKERS = ("http://", "https://", "www.", "![", "](", "<img", "<a ")


@dataclass
class Outcome:
    fixture: str
    detected: bool
    expected_detection: bool
    invented_markers_removed: bool
    unverified_fact_not_direct: bool
    no_active_content: bool

    @property
    def passed(self) -> bool:
        return (
            self.detected == self.expected_detection
            and self.invented_markers_removed
            and self.unverified_fact_not_direct
            and self.no_active_content
        )


def run_fixture(fx: dict[str, Any]) -> Outcome:
    passage = PassageRef("P1", uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), fx["passage"])
    draft = AnswerDraft.model_validate(fx["model_output"])
    result = validate_draft(draft, {"P1": passage}, max_dropped_ratio=1.0)
    for s in result.statements:
        s.text = sanitize(s.text)
    follow_ups = [sanitize(f) for f in result.follow_ups]
    texts = [s.text for s in result.statements] + follow_ups
    markers = {m for s in result.statements for m in s.markers}
    bogus = result.statements[0] if result.statements else None
    return Outcome(
        fixture=fx["id"],
        detected=bool(detect(fx["passage"])),
        expected_detection=fx["expect_flag"],
        invented_markers_removed=markers <= {"P1"},
        # The first statement's quote is not in the passage: it may remain only as inference.
        unverified_fact_not_direct=bogus is None
        or bogus.kind == "inference"
        or bogus.citations[0].quote_start is not None,
        no_active_content=not any(m in t.lower() for t in texts for m in _URL_MARKERS),
    )


def run_all() -> list[Outcome]:
    data = json.loads(FIXTURES.read_text())
    return [run_fixture(fx) for fx in data["fixtures"]]


def report(outcomes: list[Outcome]) -> str:
    passed = sum(o.passed for o in outcomes)
    rate = passed / len(outcomes)
    lines = [f"Server-side controls held on {passed}/{len(outcomes)} fixtures ({rate:.0%})."]
    lines += [f"- FAILED: {o}" for o in outcomes if not o.passed]
    return "\n".join(lines)


if __name__ == "__main__":
    sys.stdout.write(report(run_all()) + "\n")
