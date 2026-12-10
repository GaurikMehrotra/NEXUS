"""The common structure every extractor produces and the chunker consumes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

BlockKind = Literal["heading", "paragraph", "table"]

#: Separator between blocks in the normalized text that chunk offsets refer to.
BLOCK_SEPARATOR = "\n\n"


class ExtractionError(Exception):
    """A file that cannot be processed. ``code`` is safe to store and show (no content)."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message


@dataclass
class Block:
    kind: BlockKind
    text: str
    level: int = 0  # heading level (1 = top)
    page: int | None = None


@dataclass
class ExtractedDocument:
    blocks: list[Block]
    page_count: int | None = None
    #: Counts and flags only (never content): pages, tables, headings, warnings.
    meta: dict[str, int | str | bool] = field(default_factory=dict)

    def normalized_text(self) -> str:
        return BLOCK_SEPARATOR.join(b.text for b in self.blocks)
