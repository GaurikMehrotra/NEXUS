"""HTML via BeautifulSoup + lxml. Scripts, styles, hidden elements and navigation are dropped."""

from __future__ import annotations

from pathlib import Path

from bs4 import BeautifulSoup, Tag
from bs4.element import NavigableString

from app.ingestion.extractors.common import clean_text, finalize
from app.ingestion.model import Block, ExtractedDocument, ExtractionError

_DROP = {
    "script",
    "style",
    "noscript",
    "template",
    "iframe",
    "object",
    "embed",
    "svg",
    "canvas",
    "nav",
    "aside",
    "head",
    "form",
    "button",
    "select",
    "input",
    "textarea",
}
_HEADINGS = {f"h{i}": i for i in range(1, 7)}
_TEXT_BLOCKS = {"p", "li", "dt", "dd", "pre", "blockquote", "figcaption", "caption", "summary"}
_CONTAINERS = {
    "div",
    "section",
    "article",
    "main",
    "body",
    "ul",
    "ol",
    "dl",
    "header",
    "footer",
    "figure",
    "details",
    "html",
    "fieldset",
    "address",
    "center",
    "span",
    "a",
}
MAX_DEPTH = 200


def _hidden(tag: Tag) -> bool:
    style = str(tag.get("style") or "").replace(" ", "").lower()
    return (
        tag.has_attr("hidden")
        or tag.get("aria-hidden") == "true"
        or "display:none" in style
        or "visibility:hidden" in style
    )


def _table(tag: Tag) -> str:
    rows: list[str] = []
    for tr in tag.find_all("tr"):
        cells = [clean_text(c.get_text(" ")) for c in tr.find_all(["th", "td"])]
        if any(cells):
            rows.append(" | ".join(cells))
    return "\n".join(rows)


def extract_html(path: Path, *, max_chars: int) -> ExtractedDocument:
    try:
        source = path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ExtractionError("invalid_encoding", "the file is not valid UTF-8") from exc
    soup = BeautifulSoup(source, "lxml")
    blocks: list[Block] = []
    title = clean_text(soup.title.get_text(" ")) if soup.title else ""
    pending: list[str] = []

    def flush() -> None:
        text = clean_text(" ".join(pending))
        pending.clear()
        if text:
            blocks.append(Block("paragraph", text))

    def walk(node: Tag, depth: int) -> None:
        if depth > MAX_DEPTH:
            raise ExtractionError("html_too_deep", "the document is nested too deeply")
        for child in node.children:
            if isinstance(child, NavigableString):
                if type(child).__name__ in {"Comment", "Doctype", "ProcessingInstruction", "CData"}:
                    continue
                pending.append(str(child))
                continue
            if not isinstance(child, Tag) or child.name in _DROP or _hidden(child):
                continue
            if child.name in _HEADINGS:
                flush()
                blocks.append(
                    Block("heading", clean_text(child.get_text(" ")), level=_HEADINGS[child.name])
                )
            elif child.name == "table":
                flush()
                blocks.append(Block("table", _table(child)))
            elif child.name in _TEXT_BLOCKS:
                flush()
                blocks.append(Block("paragraph", clean_text(child.get_text(" "))))
            elif child.name in _CONTAINERS:
                walk(child, depth + 1)
            else:
                pending.append(child.get_text(" "))
        if node.name in {"body", "html", "div", "section", "article", "main"}:
            flush()

    root = soup.body or soup
    try:
        walk(root, 0)
    except RecursionError as exc:
        raise ExtractionError("html_too_deep", "the document is nested too deeply") from exc
    flush()
    first_h1 = next((b.text for b in blocks if b.kind == "heading" and b.level == 1), None)
    if title and title != first_h1:
        blocks.insert(0, Block("heading", title, level=1))
    return finalize(blocks, page_count=None, max_chars=max_chars, extra={"format": "html"})
