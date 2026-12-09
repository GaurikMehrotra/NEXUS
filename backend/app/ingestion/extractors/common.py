"""Shared clean-up for extractor output."""

from __future__ import annotations

import re
import unicodedata

from app.ingestion.model import Block, ExtractedDocument, ExtractionError

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f​-‏‪-‮⁦-⁩﻿]")
_SPACES = re.compile(r"[ \t\f\v\u00a0]+")
_BLANK_LINES = re.compile(r"\n{3,}")


def clean_text(text: str, *, keep_newlines: bool = False) -> str:
    """Remove control and bidi characters; collapse whitespace (newlines kept for tables)."""
    text = unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))
    text = _CONTROL.sub("", text)
    if keep_newlines:
        lines = [_SPACES.sub(" ", line).strip() for line in text.split("\n")]
        return _BLANK_LINES.sub("\n\n", "\n".join(line for line in lines if line)).strip()
    return _SPACES.sub(" ", text.replace("\n", " ")).strip()


def finalize(
    blocks: list[Block],
    *,
    page_count: int | None,
    max_chars: int,
    extra: dict[str, int | str | bool],
) -> ExtractedDocument:
    """Drop empty blocks, enforce the size cap, and record counts."""
    kept = [b for b in blocks if b.text.strip()]
    total = sum(len(b.text) for b in kept) + 2 * max(0, len(kept) - 1)
    if total > max_chars:
        raise ExtractionError(
            "document_too_large", "the extracted text exceeds the configured limit"
        )
    if not kept:
        raise ExtractionError("no_text", "no extractable text was found")
    meta: dict[str, int | str | bool] = {
        "blocks": len(kept),
        "headings": sum(b.kind == "heading" for b in kept),
        "tables": sum(b.kind == "table" for b in kept),
        "chars": total,
        **extra,
    }
    return ExtractedDocument(kept, page_count=page_count, meta=meta)
