"""Format extractors. Each returns the common :class:`ExtractedDocument` or raises
:class:`ExtractionError` with a safe code."""

from __future__ import annotations

from pathlib import Path

from app.db.models import DocFormat
from app.ingestion.extractors.csv_ import extract_csv
from app.ingestion.extractors.docx import extract_docx
from app.ingestion.extractors.html import extract_html
from app.ingestion.extractors.markdown import extract_markdown
from app.ingestion.extractors.pdf import extract_pdf
from app.ingestion.model import ExtractedDocument


def extract(
    path: Path, doc_format: DocFormat, *, max_chars: int, max_pdf_pages: int
) -> ExtractedDocument:
    if doc_format is DocFormat.PDF:
        return extract_pdf(path, max_chars=max_chars, max_pages=max_pdf_pages)
    if doc_format is DocFormat.DOCX:
        return extract_docx(path, max_chars=max_chars)
    if doc_format is DocFormat.HTML:
        return extract_html(path, max_chars=max_chars)
    if doc_format is DocFormat.MARKDOWN:
        return extract_markdown(path, max_chars=max_chars)
    return extract_csv(path, max_chars=max_chars)
