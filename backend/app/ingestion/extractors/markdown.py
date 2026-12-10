"""Markdown (CommonMark + tables). Raw HTML in the source is dropped, never rendered."""

from __future__ import annotations

from pathlib import Path

from markdown_it import MarkdownIt
from markdown_it.token import Token

from app.ingestion.extractors.common import clean_text, finalize
from app.ingestion.model import Block, ExtractedDocument, ExtractionError


def _inline(token: Token | None) -> str:
    if token is None or token.children is None:
        return token.content if token else ""
    parts: list[str] = []
    for child in token.children:
        if child.type in {"text", "code_inline"}:
            parts.append(child.content)
        elif child.type in {"softbreak", "hardbreak"}:
            parts.append(" ")
        elif child.type == "image":
            parts.append(child.content)
    return "".join(parts)


def extract_markdown(path: Path, *, max_chars: int) -> ExtractedDocument:
    try:
        source = path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ExtractionError("invalid_encoding", "the file is not valid UTF-8") from exc
    tokens = MarkdownIt("commonmark").enable("table").parse(source)
    blocks: list[Block] = []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token.type == "heading_open":
            text = clean_text(_inline(tokens[i + 1]))
            blocks.append(Block("heading", text, level=int(token.tag[1:])))
            i += 3
        elif token.type == "paragraph_open":
            blocks.append(Block("paragraph", clean_text(_inline(tokens[i + 1]))))
            i += 3
        elif token.type in {"fence", "code_block"}:
            blocks.append(Block("paragraph", clean_text(token.content, keep_newlines=False)))
            i += 1
        elif token.type == "table_open":
            rows: list[str] = []
            cells: list[str] = []
            i += 1
            while tokens[i].type != "table_close":
                if tokens[i].type == "inline":
                    cells.append(clean_text(_inline(tokens[i])))
                elif tokens[i].type == "tr_close":
                    rows.append(" | ".join(cells))
                    cells = []
                i += 1
            blocks.append(Block("table", "\n".join(rows)))
            i += 1
        else:
            # list items, blockquotes etc. contain paragraphs handled above; html is dropped
            i += 1
    return finalize(blocks, page_count=None, max_chars=max_chars, extra={"format": "markdown"})
