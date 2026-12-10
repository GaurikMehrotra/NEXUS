"""Exact Okapi BM25 in PostgreSQL over the caller's authorized version set (ADR-002).

Corpus statistics (N, n(t), avgdl) are computed over the versions the caller may read, so
a score never depends on documents they cannot see. Filters narrow the returned rows only;
they do not change the statistics.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.types import Text

from app.ingestion.analyzer import analyze
from app.retrieval.authorized import authorized_version_ids

DEFAULT_K1 = 1.2
DEFAULT_B = 0.75

_SQL = text("""
WITH q(term) AS (SELECT DISTINCT unnest(CAST(:terms AS text[]))),
v AS MATERIALIZED (SELECT unnest(CAST(:version_ids AS uuid[])) AS version_id),
corpus AS (
  SELECT count(*)::float8 AS n_docs, avg(c.token_count)::float8 AS avgdl
  FROM nexus.chunks c JOIN v USING (version_id)
  WHERE c.org_id = :org_id
),
df AS (
  SELECT ct.term, count(*)::float8 AS n_t
  FROM nexus.chunk_terms ct JOIN v USING (version_id) JOIN q USING (term)
  WHERE ct.org_id = :org_id
  GROUP BY ct.term
),
scored AS (
  SELECT ct.chunk_id,
         sum( ln(1 + (corpus.n_docs - df.n_t + 0.5) / (df.n_t + 0.5))
              * (ct.tf * (CAST(:k1 AS float8) + 1))
              / (ct.tf + CAST(:k1 AS float8)
                * (1 - CAST(:b AS float8)
                   + CAST(:b AS float8) * c.token_count / corpus.avgdl)) ) AS score
  FROM nexus.chunk_terms ct
  JOIN v USING (version_id)
  JOIN df USING (term)
  JOIN nexus.chunks c ON c.id = ct.chunk_id AND c.org_id = ct.org_id
  CROSS JOIN corpus
  WHERE ct.org_id = :org_id
  GROUP BY ct.chunk_id
)
SELECT s.chunk_id, c.document_id, c.version_id, s.score,
       (SELECT n_docs FROM corpus) AS n_docs, (SELECT avgdl FROM corpus) AS avgdl,
       (SELECT coalesce(jsonb_object_agg(term, n_t), '{}'::jsonb) FROM df) AS df
FROM scored s
JOIN nexus.chunks c ON c.id = s.chunk_id AND c.org_id = :org_id
JOIN nexus.documents d ON d.id = c.document_id AND d.org_id = c.org_id
WHERE (CAST(:document_ids AS uuid[]) IS NULL OR c.document_id = ANY(CAST(:document_ids AS uuid[])))
  AND (CAST(:collection_ids AS uuid[]) IS NULL
       OR d.collection_id = ANY(CAST(:collection_ids AS uuid[])))
  AND (CAST(:tags AS text[]) IS NULL OR d.tags && CAST(:tags AS text[]))
  AND (CAST(:classifications AS text[]) IS NULL
       OR CAST(d.classification AS text) = ANY(CAST(:classifications AS text[])))
ORDER BY s.score DESC, s.chunk_id
LIMIT :limit
""").bindparams(
    bindparam("terms", type_=ARRAY(Text)),
    bindparam("version_ids", type_=ARRAY(PG_UUID(as_uuid=True))),
    bindparam("document_ids", type_=ARRAY(PG_UUID(as_uuid=True))),
    bindparam("collection_ids", type_=ARRAY(PG_UUID(as_uuid=True))),
    bindparam("tags", type_=ARRAY(Text)),
    bindparam("classifications", type_=ARRAY(Text)),
)


@dataclass(frozen=True)
class Hit:
    chunk_id: UUID
    document_id: UUID
    version_id: UUID
    score: float


@dataclass
class Bm25Result:
    hits: list[Hit]
    terms: list[str]
    stats: dict[str, object] = field(default_factory=dict)


async def bm25_search(
    session: AsyncSession,
    *,
    org_id: UUID,
    user_id: UUID,
    query: str,
    version_ids: list[UUID] | None = None,
    limit: int,
    k1: float = DEFAULT_K1,
    b: float = DEFAULT_B,
    document_ids: list[UUID] | None = None,
    collection_ids: list[UUID] | None = None,
    tags: list[str] | None = None,
    classifications: list[str] | None = None,
) -> Bm25Result:
    terms = sorted(set(analyze(query)))
    if version_ids is None:  # callers that did not resolve the authorized set yet
        version_ids = await authorized_version_ids(session, user_id, org_id)
    if not terms:
        return Bm25Result([], [], {"n_docs": 0, "avgdl": None, "df": {}})
    # The query's shape depends heavily on the terms' document frequencies, so a cached
    # generic plan is far slower than a plan made for the actual parameters.
    await session.execute(text("SET LOCAL plan_cache_mode = force_custom_plan"))
    rows = (
        await session.execute(
            _SQL,
            {
                "terms": terms,
                "org_id": org_id,
                "version_ids": version_ids,
                "k1": k1,
                "b": b,
                "limit": limit,
                "document_ids": document_ids or None,
                "collection_ids": collection_ids or None,
                "tags": tags or None,
                "classifications": classifications or None,
            },
        )
    ).all()
    hits = [Hit(r.chunk_id, r.document_id, r.version_id, float(r.score)) for r in rows]
    if rows:
        stats: dict[str, object] = {
            "n_docs": int(rows[0].n_docs),
            "avgdl": rows[0].avgdl,
            "df": rows[0].df,
        }
    else:
        stats = {"n_docs": 0, "avgdl": None, "df": {}}
    return Bm25Result(hits, terms, stats)
