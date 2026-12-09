"""Ingestion measurements for docs/free-tier-constraints.md (Phase 4 acceptance).

Not part of the normal run: ``pytest tests/bench -s -m bench`` (needs the compose services).
Results print as a markdown table. The corpus is synthetic English-like text with a seeded
vocabulary, so absolute numbers indicate order of magnitude, not production content.
"""

from __future__ import annotations

import io
import random
import re
import subprocess
import time
import uuid
from typing import Any

import pytest
from docx import Document as DocxDocument
from qdrant_client import models
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.docs_harness import collection, upload
from tests.integration.harness import World, as_superuser
from tests.pdfgen import make_pdf

pytestmark = [pytest.mark.integration, pytest.mark.bench]

PAGES = 100
WORDS_PER_PAGE = 450
rng = random.Random(7)
VOCAB = [
    "".join(rng.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(rng.randint(3, 10)))
    for _ in range(4000)
]


def words(n: int) -> list[str]:
    # Zipf-like: low indices much more frequent, as in natural text.
    return [VOCAB[min(int(rng.paretovariate(1.1)) - 1, len(VOCAB) - 1)] for _ in range(n)]


def sentences(n_words: int) -> list[str]:
    ws = words(n_words)
    return [" ".join(ws[i : i + 14]).capitalize() + "." for i in range(0, len(ws), 14)]


def page_paragraphs() -> list[str]:
    s = sentences(WORDS_PER_PAGE)
    return [" ".join(s[i : i + 8]) for i in range(0, len(s), 8)]


def make_md() -> bytes:
    out = []
    for p in range(PAGES):
        out.append(f"## Section {p}\n")
        out += [para + "\n" for para in page_paragraphs()]
    return ("# Report\n\n" + "\n".join(out)).encode()


def make_html() -> bytes:
    body = "".join(
        f"<h2>Section {p}</h2>" + "".join(f"<p>{para}</p>" for para in page_paragraphs())
        for p in range(PAGES)
    )
    return f"<html><body><h1>Report</h1>{body}</body></html>".encode()


def make_docx() -> bytes:
    d = DocxDocument()
    d.add_heading("Report", level=1)
    for p in range(PAGES):
        d.add_heading(f"Section {p}", level=2)
        for para in page_paragraphs():
            d.add_paragraph(para)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def make_csv() -> bytes:
    rows = ["id,title,notes"]
    per_page = 12  # a dense CSV "page" is about a dozen long rows
    for i in range(PAGES * per_page):
        rows.append(f"{i},{' '.join(words(4))},{' '.join(words(WORDS_PER_PAGE // per_page))}")
    return "\n".join(rows).encode()


def make_pdf_bytes() -> bytes:
    pages = []
    for p in range(PAGES):
        lines: list[tuple[int, str]] = [(18, f"Section {p}")]
        ws = words(WORDS_PER_PAGE)
        lines += [(11, " ".join(ws[i : i + 12])) for i in range(0, len(ws), 12)][:48]
        pages.append(lines)
    return make_pdf(pages)


FORMATS: dict[str, tuple[str, Any]] = {
    "pdf": ("report.pdf", make_pdf_bytes),
    "docx": ("report.docx", make_docx),
    "html": ("report.html", make_html),
    "md": ("report.md", make_md),
    "csv": ("report.csv", make_csv),
}


async def relation_bytes(engine: AsyncEngine) -> dict[str, int]:
    rows = await as_superuser(
        engine,
        "SELECT relname, pg_total_relation_size(oid) AS b FROM pg_class "
        "WHERE relnamespace = 'nexus'::regnamespace AND relname IN "
        "('chunks', 'chunk_terms', 'pipeline_stage_runs')",
    )
    return {r.relname: int(r.b) for r in rows}


async def test_measure_ingestion(
    world: World, keyword_only: Any, superuser_engine: AsyncEngine
) -> None:
    owner = await world.actor("bench")
    org_id = await owner.create_org()
    col = await collection(owner, org_id)
    results = []
    for fmt, (filename, build) in FORMATS.items():
        data = build()
        before = await relation_bytes(superuser_engine)
        response = await upload(
            owner, org_id, col["id"], filename=filename, data=data, title=f"bench-{fmt}"
        )
        assert response.status_code == 201, response.text
        version_id = response.json()["latest_version"]["id"]
        started = time.perf_counter()
        await keyword_only.drain()
        wall = time.perf_counter() - started
        after = await relation_bytes(superuser_engine)
        status = (
            await as_superuser(
                superuser_engine,
                "SELECT processing_status::text AS s, page_count FROM nexus.document_versions WHERE id = :v",
                v=version_id,
            )
        )[0]
        assert status.s == "partially_processed", (fmt, status.s)
        counts = (
            await as_superuser(
                superuser_engine,
                "SELECT (SELECT count(*) FROM nexus.chunks WHERE version_id = :v) AS chunks,"
                " (SELECT count(*) FROM nexus.chunk_terms WHERE version_id = :v) AS postings",
                v=version_id,
            )
        )[0]
        stages = await as_superuser(
            superuser_engine,
            "SELECT stage, duration_ms FROM nexus.pipeline_stage_runs WHERE version_id = :v",
            v=version_id,
        )
        db_bytes = sum(after.values()) - sum(before.values())
        results.append(
            (
                fmt,
                len(data),
                counts.chunks,
                counts.postings,
                wall,
                {s.stage: s.duration_ms for s in stages},
                db_bytes,
            )
        )

    print(
        "\n| format | file KB | chunks | postings | s / 100 pages (wall) | stage ms (extract / chunk / index) | DB MB / 100 pages |"
    )
    print("|---|---|---|---|---|---|---|")
    for fmt, size, chunks, postings, wall, st, db in results:
        stage = f"{st.get('extract')} / {st.get('chunk')} / {st.get('index')}"
        print(
            f"| {fmt} | {size // 1024} | {chunks} | {postings} | {wall:.2f} | {stage} | {db / 1e6:.2f} |"
        )


def qdrant_rss_mb() -> float:
    out = (
        subprocess.run(
            ["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", "nexus-qdrant-1"],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
        )
        .stdout.split("/")[0]
        .strip()
    )
    number = re.match(r"[\d.]+", out)
    assert number is not None, out
    value = float(number.group())
    return value * 1024 if "GiB" in out else value


@pytest.mark.parametrize("dimensions", [384, 768, 1024])
async def test_measure_qdrant_memory(world: World, dimensions: int) -> None:
    client = world.app.state.resources.vector_store.client
    name = f"bench_{dimensions}_{uuid.uuid4().hex[:6]}"
    n = 20_000
    try:
        await client.create_collection(
            name,
            vectors_config=models.VectorParams(size=dimensions, distance=models.Distance.COSINE),
        )
        for field in ("org_id", "document_id", "version_id"):
            await client.create_payload_index(name, field, models.PayloadSchemaType.KEYWORD)
        base = qdrant_rss_mb()
        org, doc, ver = (str(uuid.uuid4()) for _ in range(3))
        for start in range(0, n, 500):
            await client.upsert(
                name,
                points=[
                    models.PointStruct(
                        id=str(uuid.uuid4()),
                        vector=[rng.random() - 0.5 for _ in range(dimensions)],
                        payload={"org_id": org, "document_id": doc, "version_id": ver},
                    )
                    for _ in range(500)
                ],
                wait=True,
            )
        time.sleep(5)  # let the optimizer settle
        grown = qdrant_rss_mb() - base
        print(
            f"\nqdrant dims={dimensions}: {n} points, RSS delta {grown:.1f} MiB -> {grown / n * 1000:.1f} MiB per 1k chunks"
        )
    finally:
        await client.delete_collection(name)


@pytest.mark.parametrize(("docs", "chunks_per_doc"), [(100, 10), (1000, 10), (1000, 1), (10000, 1)])
async def test_measure_retrieval(
    world: World, superuser_engine: AsyncEngine, docs: int, chunks_per_doc: int
) -> None:
    """BM25 latency and authorized-set cost on synthetic postings (inserted directly)."""
    from app.db.session import scoped_transaction
    from app.retrieval.bm25 import bm25_search

    owner = await world.actor("bench-ret-owner")
    org_id = await owner.create_org()
    col = (await collection(owner, org_id))["id"]
    member = await world.actor("bench-ret-member")
    await member.join(owner, org_id, "member")
    docs_sql = """
    WITH d AS (
      INSERT INTO nexus.documents (id, org_id, collection_id, owner_user_id, title, classification)
      SELECT gen_random_uuid(), :o, :c, :u, 'doc ' || g, 'internal' FROM generate_series(1, :n) g
      RETURNING id
    )
    INSERT INTO nexus.document_versions (id, org_id, document_id, version_no, storage_key,
      original_filename, detected_format, detected_mime, size_bytes, sha256, processing_status,
      uploaded_by)
    SELECT gen_random_uuid(), :o, d.id, 1, 'k/' || d.id, 'f.md', 'markdown', 'text/markdown', 1,
           decode(md5(random()::text) || md5(random()::text), 'hex'), 'partially_processed', :u
    FROM d
    """
    point_sql = """
    UPDATE nexus.documents x SET current_version_id = v.id
    FROM nexus.document_versions v WHERE v.document_id = x.id AND x.org_id = :o
    """
    chunks_sql = """
    INSERT INTO nexus.chunks (id, org_id, document_id, version_id, ordinal, kind, text,
      char_start, char_end, token_count, content_hash)
    SELECT gen_random_uuid(), :o, v.document_id, v.id, g, 'passage', 'synthetic', 0, 9, 40,
           decode(md5(random()::text), 'hex')
    FROM nexus.document_versions v, generate_series(0, :m - 1) g WHERE v.org_id = :o
    """
    terms_sql = """
    INSERT INTO nexus.chunk_terms (org_id, chunk_id, version_id, term, tf)
    SELECT :o, c.id, c.version_id, 't' || x.t, 1 + (random() * 3)::int
    FROM nexus.chunks c
    CROSS JOIN LATERAL (SELECT DISTINCT floor(power(random(), 3) * 3000)::int AS t
                        FROM generate_series(1, 25) WHERE c.id IS NOT NULL) x
    WHERE c.org_id = :o
    """
    args = {"o": org_id, "c": col, "u": owner.user_id}
    await as_superuser(superuser_engine, docs_sql, n=docs, **args)
    await as_superuser(superuser_engine, point_sql, o=org_id)
    await as_superuser(superuser_engine, chunks_sql, o=org_id, m=chunks_per_doc)
    await as_superuser(superuser_engine, terms_sql, o=org_id)
    await as_superuser(superuser_engine, "ANALYZE nexus.chunk_terms")
    sessions = world.app.state.resources.sessions
    timings, auth = [], []
    for i in range(30):
        query = f"t{i % 7} t{(i * 13) % 300} t{(i * 31) % 2500}"
        async with scoped_transaction(sessions, user_id=member.user_id, org_id=org_id) as session:
            t0 = time.perf_counter()
            result = await bm25_search(
                session, org_id=org_id, user_id=member.user_id, query=query, limit=50
            )
            assert result.stats["n_docs"] == docs * chunks_per_doc
            timings.append((time.perf_counter() - t0) * 1000)
        async with scoped_transaction(sessions, user_id=member.user_id, org_id=org_id) as session:
            from sqlalchemy import text as sql_text

            t0 = time.perf_counter()
            await session.execute(
                sql_text("SELECT count(*) FROM nexus.authorized_versions(:u, :o)"),
                {"u": member.user_id, "o": org_id},
            )
            auth.append((time.perf_counter() - t0) * 1000)
    timings.sort()
    auth.sort()
    print(
        f"\nretrieval docs={docs} chunks={docs * chunks_per_doc}: bm25 p50 {timings[15]:.1f} ms "
        f"p95 {timings[28]:.1f} ms; authorized set p50 {auth[15]:.1f} ms p95 {auth[28]:.1f} ms"
    )
