"""Server-side validation of model output (ADR-009). Pure and deterministic."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from uuid import UUID

from pydantic import ValidationError

from app.answering.schema import AnswerDraft

MIN_QUOTE_CHARS = 8
_MARKER = re.compile(r"^P\d{1,2}$")


@dataclass(frozen=True)
class PassageRef:
    marker: str
    chunk_id: UUID
    version_id: UUID
    document_id: UUID
    text: str


@dataclass(frozen=True)
class Citation:
    marker: str
    chunk_id: UUID
    version_id: UUID
    document_id: UUID
    quote_start: int | None
    quote_end: int | None
    support: str  # direct | inference | conflict


@dataclass
class ValidStatement:
    text: str
    kind: str
    markers: list[str]
    citations: list[Citation]
    downgraded: bool = False


@dataclass
class ValidConflict:
    summary: str
    markers: list[str]
    label: str = "detected"


@dataclass
class Validated:
    statements: list[ValidStatement] = field(default_factory=list)
    conflicts: list[ValidConflict] = field(default_factory=list)
    follow_ups: list[str] = field(default_factory=list)
    dropped: int = 0
    total: int = 0
    insufficient: bool = False
    failure: str | None = None  # set -> abstain with this reason


def parse_draft(raw: str) -> AnswerDraft | None:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        return AnswerDraft.model_validate(json.loads(text))
    except (ValueError, ValidationError):
        return None


def normalize_with_map(text: str) -> tuple[str, list[int]]:
    """NFKC + casefold + whitespace collapse, with each output char mapped to its origin."""
    out: list[str] = []
    origin: list[int] = []
    pending_space = False
    for i, ch in enumerate(text):
        for c in unicodedata.normalize("NFKC", ch).casefold():
            if c.isspace():
                pending_space = bool(out)
                continue
            if pending_space:
                out.append(" ")
                origin.append(i)
                pending_space = False
            out.append(c)
            origin.append(i)
    return "".join(out), origin


def find_quote(passage: str, quote: str) -> tuple[int, int] | None:
    nq, _ = normalize_with_map(quote)
    if len(nq) < MIN_QUOTE_CHARS:
        return None
    np_, origin = normalize_with_map(passage)
    at = np_.find(nq)
    if at < 0:
        return None
    return origin[at], origin[at + len(nq) - 1] + 1


def _cite(p: PassageRef, start: int | None, end: int | None, support: str) -> Citation:
    return Citation(p.marker, p.chunk_id, p.version_id, p.document_id, start, end, support)


def validate_draft(
    draft: AnswerDraft, passages: Mapping[str, PassageRef], *, max_dropped_ratio: float
) -> Validated:
    result = Validated(follow_ups=[f for f in draft.follow_ups if f.strip()][:3])
    result.insufficient = draft.insufficient
    result.total = len(draft.statements)
    for st in draft.statements:
        markers = [m for m in dict.fromkeys(st.markers) if _MARKER.match(m) and m in passages]
        citations: list[Citation] = []
        for quote in st.quotes:
            for m in markers:
                span = find_quote(passages[m].text, quote)
                if span:
                    p = passages[m]
                    citations.append(
                        Citation(
                            m, p.chunk_id, p.version_id, p.document_id, span[0], span[1], "direct"
                        )
                    )
                    break
        verified = {c.marker for c in citations}
        if st.kind == "fact" and verified:
            result.statements.append(ValidStatement(st.text, "fact", sorted(verified), citations))
        elif markers:
            # Unverified fact, or an inference: kept only as a labelled inference.
            for m in markers:
                p = passages[m]
                citations.append(
                    Citation(m, p.chunk_id, p.version_id, p.document_id, None, None, "inference")
                )
            result.statements.append(
                ValidStatement(
                    st.text, "inference", markers, citations, downgraded=st.kind == "fact"
                )
            )
        else:
            result.dropped += 1
    for c in draft.conflicts:
        sides = {m for m in c.markers if m in passages}
        if len({passages[m].chunk_id for m in sides}) >= 2:
            result.conflicts.append(ValidConflict(c.summary, sorted(sides)))
    if (result.total and result.dropped / result.total > max_dropped_ratio) or (
        not result.statements and not draft.insufficient
    ):
        result.failure = "validation_failed"
    return result
