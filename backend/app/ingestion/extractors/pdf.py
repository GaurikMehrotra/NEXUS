"""PDF extraction (ADR-001): pypdfium2 for text and fonts, pdfplumber for ruled tables.

Headings are detected from font size (a line clearly larger than the body size); lines are
grouped into paragraphs by vertical gaps. pdfplumber runs only on pages that contain vector
graphics (ruling lines), because it is much slower than pdfium.

Encrypted files are refused (``pdf_encrypted``). Scanned PDFs have no text layer: they end
as ``no_text`` (OCR is not part of this phase).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pdfplumber
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw

from app.ingestion.extractors.common import clean_text, finalize
from app.ingestion.model import Block, ExtractedDocument, ExtractionError

HEADING_RATIO = 1.2
MAX_HEADING_WORDS = 16
PARAGRAPH_GAP = 1.6  # a vertical gap above this many line heights starts a new paragraph
TABLE_MIN_PATHS = 4


@dataclass
class _Line:
    top: float  # distance from the top of the page
    left: float
    size: float
    height: float
    text: str


def _is_encrypted(path: Path) -> bool:
    needle = b"/Encrypt"
    tail = b""
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            if needle in tail + chunk:
                return True
            tail = chunk[-len(needle) :]
    return False


def _page_lines(
    page: pdfium.PdfPage,
    textpage: pdfium.PdfTextPage,
    skip: list[tuple[float, float, float, float]],
) -> list[_Line]:
    page_height = page.get_height()
    fragments: list[_Line] = []
    for obj in page.get_objects(filter=[pdfium_raw.FPDF_PAGEOBJ_TEXT]):
        left, bottom, right, top = obj.get_bounds()
        centre_x, centre_top = (left + right) / 2, page_height - (top + bottom) / 2
        if any(x0 <= centre_x <= x1 and t0 <= centre_top <= t1 for x0, t0, x1, t1 in skip):
            continue
        text = textpage.get_text_bounded(left, bottom, right, top)
        # The glyph box height tracks the rendered size whatever transforms the PDF applies.
        height = top - bottom
        if text.strip():
            fragments.append(_Line(page_height - top, left, float(round(height)), height, text))
    # merge fragments sitting on one baseline into lines
    fragments.sort(key=lambda f: (round(f.top / 2), f.left))
    lines: list[_Line] = []
    for fragment in fragments:
        if lines and abs(lines[-1].top - fragment.top) < max(2.0, fragment.height * 0.4):
            last = lines[-1]
            last.text = f"{last.text} {fragment.text}"
            last.size = max(last.size, fragment.size)
        else:
            lines.append(fragment)
    return lines


def _tables(path: Path, page_index: int) -> list[tuple[tuple[float, float, float, float], str]]:
    found: list[tuple[tuple[float, float, float, float], str]] = []
    with pdfplumber.open(path) as plumber:
        page = plumber.pages[page_index]
        for table in page.find_tables():
            rows = [
                " | ".join(clean_text(cell or "") for cell in row)
                for row in table.extract()
                if any(cell and cell.strip() for cell in row)
            ]
            if rows:
                x0, top, x1, bottom = table.bbox
                found.append(((x0, top, x1, bottom), "\n".join(rows)))
    return found


def extract_pdf(path: Path, *, max_chars: int, max_pages: int) -> ExtractedDocument:
    if _is_encrypted(path):
        raise ExtractionError("pdf_encrypted", "encrypted PDFs are not supported")
    try:
        pdf = pdfium.PdfDocument(path)
    except Exception as exc:
        raise ExtractionError("pdf_unreadable", "the PDF could not be opened") from exc
    try:
        page_count = len(pdf)
        if page_count > max_pages:
            raise ExtractionError("too_many_pages", f"more than {max_pages} pages")
        pages: list[tuple[int, list[_Line], list[tuple[float, str]]]] = []
        sizes: Counter[float] = Counter()
        table_count = 0
        for index in range(page_count):
            page = pdf[index]
            try:
                textpage = page.get_textpage()
                tables: list[tuple[tuple[float, float, float, float], str]] = []
                graphics = (
                    sum(1 for _ in page.get_objects(filter=[pdfium_raw.FPDF_PAGEOBJ_PATH]))
                    >= TABLE_MIN_PATHS
                )
                if graphics:
                    try:
                        tables = _tables(path, index)
                    except Exception:  # noqa: BLE001
                        tables = []  # table detection is best effort; text is still extracted
                lines = _page_lines(page, textpage, [t[0] for t in tables])
                for line in lines:
                    sizes[line.size] += len(line.text)
                pages.append((index + 1, lines, [(box[1], text) for box, text in tables]))
                table_count += len(tables)
            finally:
                page.close()
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError("pdf_unreadable", "the PDF could not be read") from exc
    finally:
        pdf.close()

    body = sizes.most_common(1)[0][0] if sizes else 0.0
    heading_sizes = sorted({s for s in sizes if body and s >= body * HEADING_RATIO}, reverse=True)
    blocks: list[Block] = []
    for number, lines, page_tables in pages:
        entries: list[tuple[float, str, object]] = [(ln.top, "line", ln) for ln in lines]
        entries += [(float(top), "table", text) for top, text in page_tables]
        entries.sort(key=lambda e: e[0])
        paragraph: list[_Line] = []

        def flush(number: int = number, paragraph: list[_Line] = paragraph) -> None:
            text = clean_text(" ".join(ln.text for ln in paragraph))
            paragraph.clear()
            if text:
                blocks.append(Block("paragraph", text, page=number))

        for _, kind, payload in entries:
            if kind == "table":
                flush()
                blocks.append(Block("table", str(payload), page=number))
                continue
            line = cast(_Line, payload)
            is_heading = (
                body > 0
                and line.size in heading_sizes
                and len(line.text.split()) <= MAX_HEADING_WORDS
            )
            if is_heading:
                flush()
                blocks.append(
                    Block(
                        "heading",
                        clean_text(line.text),
                        level=min(3, 1 + heading_sizes.index(line.size)),
                        page=number,
                    )
                )
                continue
            if paragraph and line.top - paragraph[-1].top > paragraph[-1].height * PARAGRAPH_GAP:
                flush()
            paragraph.append(line)
        flush()
    return finalize(
        blocks,
        page_count=page_count,
        max_chars=max_chars,
        extra={"format": "pdf", "pages": page_count, "tables_detected": table_count},
    )
