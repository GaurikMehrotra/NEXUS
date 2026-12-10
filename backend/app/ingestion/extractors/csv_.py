"""CSV: each data row becomes ``header: value | header: value`` so rows stay self-describing."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from app.ingestion.extractors.common import clean_text, finalize
from app.ingestion.model import Block, ExtractedDocument, ExtractionError

MAX_ROWS = 200_000
MAX_COLUMNS = 500


def extract_csv(path: Path, *, max_chars: int) -> ExtractedDocument:
    try:
        text = path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ExtractionError("invalid_encoding", "the file is not valid UTF-8") from exc
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel  # type: ignore[assignment,unused-ignore]
    lines: list[str] = []
    header: list[str] | None = None
    try:
        for number, row in enumerate(csv.reader(io.StringIO(text, newline=""), dialect)):
            if number >= MAX_ROWS:
                raise ExtractionError("too_many_rows", f"more than {MAX_ROWS} rows")
            if len(row) > MAX_COLUMNS:
                raise ExtractionError("too_many_columns", f"more than {MAX_COLUMNS} columns")
            cells = [clean_text(c) for c in row]
            if not any(cells):
                continue
            if header is None:
                header = cells
                lines.append(" | ".join(cells))
                continue
            lines.append(
                " | ".join(
                    f"{header[i] if i < len(header) and header[i] else f'column {i + 1}'}: {c}"
                    for i, c in enumerate(cells)
                    if c
                )
            )
    except csv.Error as exc:
        raise ExtractionError("csv_malformed", "the file is not valid CSV") from exc
    return finalize(
        [Block("table", "\n".join(lines))],
        page_count=None,
        max_chars=max_chars,
        extra={"format": "csv", "rows": len(lines)},
    )
