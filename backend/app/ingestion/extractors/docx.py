"""DOCX via python-docx (lxml with entity resolution off). Body order is preserved."""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

from app.ingestion.extractors.common import clean_text, finalize
from app.ingestion.model import Block, ExtractedDocument, ExtractionError

MAX_UNCOMPRESSED = 512 * 1024 * 1024
MAX_ENTRIES = 5_000
_HEADING = re.compile(r"^heading\s*(\d)$", re.IGNORECASE)


def _check_archive(path: Path) -> None:
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ENTRIES or sum(i.file_size for i in infos) > MAX_UNCOMPRESSED:
                raise ExtractionError("archive_too_large", "the document archive is too large")
    except zipfile.BadZipFile as exc:
        raise ExtractionError("docx_unreadable", "the file is not a valid DOCX") from exc


def _paragraph(paragraph: Paragraph) -> Block | None:
    text = clean_text(paragraph.text)
    if not text:
        return None
    style = (paragraph.style.name if paragraph.style is not None else "") or ""
    match = _HEADING.match(style)
    if match:
        return Block("heading", text, level=int(match.group(1)))
    if style.lower() == "title":
        return Block("heading", text, level=1)
    if style.lower().startswith("list"):
        return Block("paragraph", f"• {text}")
    return Block("paragraph", text)


def extract_docx(path: Path, *, max_chars: int) -> ExtractedDocument:
    _check_archive(path)
    try:
        document = Document(str(path))
    except Exception as exc:
        raise ExtractionError("docx_unreadable", "the file could not be parsed as DOCX") from exc
    blocks: list[Block] = []
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            block = _paragraph(Paragraph(child, document))
            if block:
                blocks.append(block)
        elif child.tag == qn("w:tbl"):
            table = Table(child, document)
            rows = []
            for row in table.rows:
                seen: list[str] = []
                for cell in row.cells:  # merged cells repeat; keep one copy
                    text = clean_text(cell.text)
                    if text and (not seen or seen[-1] != text):
                        seen.append(text)
                if seen:
                    rows.append(" | ".join(seen))
            if rows:
                blocks.append(Block("table", "\n".join(rows)))
    return finalize(blocks, page_count=None, max_chars=max_chars, extra={"format": "docx"})
