"""Structure-aware chunking with provenance.

Input: an :class:`ExtractedDocument`. Output: chunks whose ``text`` is *exactly*
``normalized_text[char_start:char_end]`` (the text blocks joined by a blank line), so a
citation offset always points at the stored text.

Rules
-----
* A heading starts a new section; a chunk never spans two sections.
* Within a section, sentences are packed up to ``target_tokens`` words (never beyond
  ``max_tokens``); an oversized paragraph is split at sentence, then word boundaries.
* Adjacent chunks of one section overlap by up to ``overlap_tokens`` (whole units only).
* A table is its own chunk (``table``); a table above ``max_tokens`` is split by rows
  (``table_rows``). Tables are never merged with prose.
* Parent-child: the first chunk of a section is its head; the section's other chunks name
  it as ``parent_index``.
* Sizing uses a fast word count; the stored ``token_count`` is the BM25 analyzer's count.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from uuid import UUID, uuid5

from app.ingestion.analyzer import term_frequencies
from app.ingestion.model import BLOCK_SEPARATOR, ExtractedDocument

CHUNK_CONFIG_VERSION = "chunks_v1"
_WORD = re.compile(r"\S+")
_SENTENCE_END = re.compile(r"(?<=[.!?])[\"')\]]*\s+")
_NAMESPACE = UUID("6ba7b811-9dad-11d1-80b4-00c04fd430c8")


@dataclass(frozen=True)
class ChunkingConfig:
    target_tokens: int = 220
    max_tokens: int = 400
    overlap_tokens: int = 30

    def snapshot(self) -> dict[str, int | str]:
        return {
            "version": CHUNK_CONFIG_VERSION,
            "target_tokens": self.target_tokens,
            "max_tokens": self.max_tokens,
            "overlap_tokens": self.overlap_tokens,
        }


@dataclass(frozen=True)
class ChunkDraft:
    ordinal: int
    kind: str  # section | passage | table | table_rows
    text: str
    section_path: tuple[str, ...]
    page_start: int | None
    page_end: int | None
    char_start: int
    char_end: int
    token_count: int
    content_hash: bytes
    parent_index: int | None


@dataclass
class _Unit:
    start: int
    end: int
    words: int
    page: int | None
    heading: bool = False


def chunk_id(version_id: UUID, ordinal: int) -> UUID:
    """Deterministic, so re-running ingestion rewrites the same rows."""
    return uuid5(_NAMESPACE, f"{version_id}:{CHUNK_CONFIG_VERSION}:{ordinal}")


def _words(text: str) -> int:
    return len(_WORD.findall(text))


def _split_units(text: str, base: int, page: int | None, config: ChunkingConfig) -> list[_Unit]:
    """Sentence units of one paragraph; oversize sentences split into word groups."""
    pieces: list[tuple[int, int]] = []
    last = 0
    for match in _SENTENCE_END.finditer(text):
        pieces.append((last, match.end()))
        last = match.end()
    pieces.append((last, len(text)))
    units: list[_Unit] = []
    for s, e in pieces:
        segment = text[s:e]
        stripped_end = e - (len(segment) - len(segment.rstrip()))
        if stripped_end <= s:
            continue
        words = list(_WORD.finditer(text, s, stripped_end))
        if len(words) <= config.target_tokens:
            units.append(_Unit(base + s, base + stripped_end, len(words), page))
            continue
        for i in range(0, len(words), config.target_tokens):
            group = words[i : i + config.target_tokens]
            units.append(_Unit(base + group[0].start(), base + group[-1].end(), len(group), page))
    return units


def chunk_document(
    document: ExtractedDocument, config: ChunkingConfig | None = None
) -> tuple[str, list[ChunkDraft]]:
    """Returns ``(normalized_text, chunks)``."""
    config = config or ChunkingConfig()
    normalized = document.normalized_text()
    chunks: list[ChunkDraft] = []

    path: list[tuple[int, str]] = []  # (level, heading text)
    section_head: int | None = None
    section_started = False
    units: list[_Unit] = []

    def current_path() -> tuple[str, ...]:
        return tuple(t for _, t in path)

    def emit(kind: str, start: int, end: int, page_start: int | None, page_end: int | None) -> None:
        nonlocal section_head
        text = normalized[start:end]
        _, tokens = term_frequencies(text)
        index = len(chunks)
        parent = section_head if section_head is not None and kind != "table" else None
        chunks.append(
            ChunkDraft(
                ordinal=index,
                kind=kind,
                text=text,
                section_path=current_path(),
                page_start=page_start,
                page_end=page_end,
                char_start=start,
                char_end=end,
                token_count=tokens,
                content_hash=hashlib.sha256(text.encode()).digest(),
                parent_index=parent,
            )
        )
        if section_head is None and kind != "table":
            section_head = index

    def flush_units() -> None:
        """Pack the pending prose units of the current section into chunks."""
        nonlocal units, section_started
        i = 0
        first = True
        while i < len(units):
            j = i
            words = 0
            while j < len(units) and (j == i or words + units[j].words <= config.target_tokens):
                words += units[j].words
                j += 1
            group = units[i:j]
            pages = [u.page for u in group if u.page is not None]
            heading_first = group[0].heading and first and section_head is None
            emit(
                "section" if heading_first else "passage",
                group[0].start,
                group[-1].end,
                min(pages) if pages else None,
                max(pages) if pages else None,
            )
            first = False
            if j >= len(units):
                break
            # Overlap: step back over whole trailing units that fit in the overlap budget.
            back = j
            budget = config.overlap_tokens
            while back - 1 > i and units[back - 1].words <= budget:
                budget -= units[back - 1].words
                back -= 1
            i = back if back > i else j
        units = []

    offset = 0
    for block_index, block in enumerate(document.blocks):
        if block_index:
            offset += len(BLOCK_SEPARATOR)
        start, end = offset, offset + len(block.text)
        offset = end
        if not block.text.strip():
            continue
        if block.kind == "heading":
            flush_units()
            while path and path[-1][0] >= block.level:
                path.pop()
            path.append((block.level, block.text.strip()))
            section_head = None
            units.append(_Unit(start, end, _words(block.text), block.page, heading=True))
        elif block.kind == "table":
            flush_units()
            words = _words(block.text)
            if words <= config.max_tokens:
                emit("table", start, end, block.page, block.page)
            else:
                _split_table(block.text, start, block.page, config, emit)
        else:
            units.extend(_split_units(block.text, start, block.page, config))
    flush_units()
    return normalized, chunks


def _split_table(text, base, page, config, emit) -> None:  # type: ignore[no-untyped-def]
    """Split an oversized table at row boundaries (rows are newline separated)."""
    pos = 0
    rows = text.split("\n")
    group_start = 0
    group_words = 0
    for row in rows:
        row_words = _words(row)
        end_of_row = pos + len(row)
        if group_words and group_words + row_words > config.target_tokens:
            emit("table_rows", base + group_start, base + pos - 1, page, page)
            group_start = pos
            group_words = 0
        group_words += row_words
        pos = end_of_row + 1
    if group_words:
        emit("table_rows", base + group_start, base + len(text), page, page)
