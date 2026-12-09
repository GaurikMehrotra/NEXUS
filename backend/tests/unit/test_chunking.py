import random
import re
from uuid import uuid4

from app.ingestion.chunking import ChunkingConfig, chunk_document, chunk_id
from app.ingestion.model import Block, ExtractedDocument

CONFIG = ChunkingConfig(target_tokens=40, max_tokens=80, overlap_tokens=10)


def _doc(*blocks: Block) -> ExtractedDocument:
    return ExtractedDocument(list(blocks))


def _sentences(n: int, tag: str = "s") -> str:
    return " ".join(f"{tag}{i} alpha beta gamma delta." for i in range(n))


def test_offsets_point_at_the_exact_text() -> None:
    doc = _doc(
        Block("heading", "Leave", 1, page=1),
        Block("paragraph", _sentences(30), page=1),
        Block("heading", "Parental", 2, page=2),
        Block("paragraph", "Sixteen weeks of leave.", page=2),
        Block("table", "a | b\n1 | 2", page=2),
    )
    normalized, chunks = chunk_document(doc, CONFIG)
    assert normalized == doc.normalized_text()
    for c in chunks:
        assert normalized[c.char_start : c.char_end] == c.text
        assert c.token_count > 0 and len(c.content_hash) == 32


def test_spans_reproduce_the_normalized_text_exactly() -> None:
    """Property: stitching chunks (dropping their overlaps) rebuilds the text; gaps are blank."""
    rng = random.Random(7)
    for _ in range(40):
        blocks: list[Block] = []
        for i in range(rng.randint(1, 12)):
            kind = rng.choice(["heading", "paragraph", "paragraph", "table"])
            if kind == "heading":
                blocks.append(Block("heading", f"Heading {i}", rng.randint(1, 3), page=i + 1))
            elif kind == "table":
                rows = "\n".join(
                    f"r{r} | v{r} " + "x " * rng.randint(0, 6) for r in range(rng.randint(1, 60))
                )
                blocks.append(Block("table", rows.strip(), page=i + 1))
            else:
                blocks.append(
                    Block("paragraph", _sentences(rng.randint(1, 60), f"p{i}"), page=i + 1)
                )
        normalized, chunks = chunk_document(_doc(*blocks), CONFIG)
        rebuilt, pos = "", 0
        for c in sorted(chunks, key=lambda c: c.char_start):
            assert normalized[c.char_start : c.char_end] == c.text
            gap = normalized[pos : max(pos, c.char_start)]
            assert gap.strip() == "", f"text lost between chunks: {gap!r}"
            rebuilt += gap + normalized[max(pos, c.char_start) : c.char_end]
            pos = max(pos, c.char_end)
        assert (rebuilt + normalized[pos:]) == normalized


def test_chunks_respect_size_limits_and_overlap() -> None:
    _, chunks = chunk_document(_doc(Block("paragraph", _sentences(80))), CONFIG)
    assert len(chunks) > 3
    for c in chunks:
        assert len(c.text.split()) <= CONFIG.target_tokens
    overlaps = [a.char_end - b.char_start for a, b in zip(chunks, chunks[1:], strict=False)]
    assert all(o > 0 for o in overlaps), "adjacent chunks of one section overlap"
    assert all(
        len(chunks[i].text[-o:].split()) <= CONFIG.overlap_tokens for i, o in enumerate(overlaps)
    )


def test_a_giant_sentence_is_split_by_words() -> None:
    _, chunks = chunk_document(_doc(Block("paragraph", "word " * 500)), CONFIG)
    assert len(chunks) > 5 and all(len(c.text.split()) <= CONFIG.target_tokens for c in chunks)


def test_sections_never_share_a_chunk_and_paths_follow_headings() -> None:
    doc = _doc(
        Block("heading", "A", 1),
        Block("paragraph", "alpha one."),
        Block("heading", "A1", 2),
        Block("paragraph", "alpha two."),
        Block("heading", "B", 1),
        Block("paragraph", "beta."),
    )
    _, chunks = chunk_document(doc, CONFIG)
    assert [c.section_path for c in chunks] == [("A",), ("A", "A1"), ("B",)]
    assert all(c.kind == "section" for c in chunks)  # each is its section's head


def test_parent_child_links_point_to_the_section_head() -> None:
    _, chunks = chunk_document(
        _doc(Block("heading", "H", 1), Block("paragraph", _sentences(60))), CONFIG
    )
    assert chunks[0].kind == "section" and chunks[0].parent_index is None
    assert len(chunks) > 2 and all(c.parent_index == 0 for c in chunks[1:])


def test_tables_are_their_own_chunk_and_big_tables_split_by_rows() -> None:
    small = Block("table", "a | b\n1 | 2")
    big = Block("table", "\n".join(f"row{i} | " + "cell " * 8 for i in range(100)))
    _, chunks = chunk_document(_doc(Block("paragraph", "intro."), small, big), CONFIG)
    assert [c.kind for c in chunks[:2]] == ["passage", "table"]
    rows = [c for c in chunks if c.kind == "table_rows"]
    assert len(rows) > 3
    assert all(re.match(r"^row\d+ \|", c.text) for c in rows), "rows are never cut mid-row"


def test_page_provenance_spans_pages() -> None:
    doc = _doc(
        Block("paragraph", "first page text.", page=3),
        Block("paragraph", "second page text.", page=4),
    )
    _, chunks = chunk_document(doc, ChunkingConfig(200, 400, 20))
    assert (chunks[0].page_start, chunks[0].page_end) == (3, 4)


def test_formats_without_pages_have_no_page_numbers() -> None:
    _, chunks = chunk_document(_doc(Block("paragraph", "plain text.")), CONFIG)
    assert chunks[0].page_start is None and chunks[0].page_end is None


def test_chunk_ids_are_deterministic_per_version_and_ordinal() -> None:
    v = uuid4()
    assert chunk_id(v, 3) == chunk_id(v, 3) != chunk_id(v, 4) != chunk_id(uuid4(), 3)


def test_chunking_is_deterministic() -> None:
    doc = _doc(Block("heading", "H", 1), Block("paragraph", _sentences(50)))
    assert chunk_document(doc, CONFIG) == chunk_document(doc, CONFIG)
