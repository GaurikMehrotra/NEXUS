"""Verify the BM25 SQL in ADR-002 against an independent Python implementation.

Phase 0 evidence script. It extracts the SQL block from
docs/adr/002-exact-bm25-in-postgres.md, runs it on randomized corpora in a scratch
database, and checks:

1. Scores equal a reference implementation of the formula (|diff| < 1e-9), and
   rankings agree once float-level ties are broken by chunk ID.
2. Chunks outside the authorized version set (same organization or another one)
   do not change any score (threat T-08).

WARNING: drops and recreates schema "nexus" in the target database.
Use a throwaway database.

Usage:
    BM25_CHECK_DSN=postgresql://user:pass@localhost/scratch \\
        uv run --no-project --with "psycopg[binary]" \\
        python scripts/verify_bm25_sql.py
"""

from __future__ import annotations

import math
import os
import pathlib
import random
import re
import uuid
from typing import Any

import psycopg

ADR = pathlib.Path(__file__).resolve().parents[1] / "docs/adr/002-exact-bm25-in-postgres.md"
K1, B = 1.2, 0.75
TOLERANCE = 1e-9
VOCAB = [f"w{i}" for i in range(60)]

Chunk = dict[str, Any]
Scores = dict[uuid.UUID, float]


def load_sql() -> str:
    match = re.search(r"```sql\n(.*?)```", ADR.read_text(), re.S)
    if match is None:
        raise SystemExit("no ```sql block found in ADR-002")
    # :name -> %(name)s for psycopg, leaving ::casts untouched
    return re.sub(r"(?<![:\w]):(\w+)", lambda m: f"%({m.group(1)})s", match.group(1))


def reference(chunks: list[Chunk], authorized: set[uuid.UUID], terms: list[str]) -> Scores:
    corpus = [c for c in chunks if c["version_id"] in authorized]
    n_docs = len(corpus)
    avgdl = sum(c["len"] for c in corpus) / n_docs
    unique_terms = set(terms)
    df = {t: sum(1 for c in corpus if t in c["tf"]) for t in unique_terms}
    scores: Scores = {}
    for c in corpus:
        matched = [t for t in unique_terms if c["tf"].get(t)]
        if not matched:
            continue
        score = 0.0
        for t in matched:
            tf = c["tf"][t]
            idf = math.log(1 + (n_docs - df[t] + 0.5) / (df[t] + 0.5))
            norm = tf + K1 * (1 - B + B * c["len"] / avgdl)
            score += idf * tf * (K1 + 1) / norm
        scores[c["id"]] = score
    return scores


def ranking(scores: Scores) -> list[uuid.UUID]:
    # Round so that scores equal up to float noise count as ties, then break by ID.
    return sorted(scores, key=lambda k: (-round(scores[k], 9), str(k)))


def build_corpus(rng: random.Random, orgs: list[uuid.UUID]) -> list[Chunk]:
    chunks = []
    for org in orgs:
        for _ in range(40):  # versions per org
            version = uuid.uuid4()
            for _ in range(rng.randint(1, 6)):  # chunks per version
                vocab = VOCAB[: rng.randint(10, 60)]
                tokens = [rng.choice(vocab) for _ in range(rng.randint(5, 80))]
                tf: dict[str, int] = {}
                for t in tokens:
                    tf[t] = tf.get(t, 0) + 1
                chunks.append(
                    {
                        "id": uuid.uuid4(),
                        "org": org,
                        "version_id": version,
                        "len": len(tokens),
                        "tf": tf,
                    }
                )
    return chunks


def insert(cur: psycopg.Cursor, chunks: list[Chunk]) -> None:
    cur.executemany(
        "INSERT INTO nexus.chunks VALUES (%s, %s, %s, %s)",
        [(c["id"], c["org"], c["version_id"], c["len"]) for c in chunks],
    )
    cur.executemany(
        "INSERT INTO nexus.chunk_terms VALUES (%s, %s, %s, %s, %s)",
        [(c["org"], c["id"], c["version_id"], t, n) for c in chunks for t, n in c["tf"].items()],
    )


def main() -> None:
    sql = load_sql()
    rng = random.Random(7)
    orgs = [uuid.uuid4(), uuid.uuid4()]
    chunks = build_corpus(rng, orgs)

    with psycopg.connect(os.environ["BM25_CHECK_DSN"], autocommit=True) as db:
        db.execute("DROP SCHEMA IF EXISTS nexus CASCADE")
        db.execute("CREATE SCHEMA nexus")
        db.execute(
            "CREATE TABLE nexus.chunks"
            " (id uuid PRIMARY KEY, org_id uuid, version_id uuid, token_count int)"
        )
        db.execute(
            "CREATE TABLE nexus.chunk_terms (org_id uuid, chunk_id uuid, version_id uuid,"
            " term text, tf int, PRIMARY KEY (chunk_id, term))"
        )
        with db.cursor() as cur:
            insert(cur, chunks)

        def run(org: uuid.UUID, authorized: set[uuid.UUID], terms: list[str]) -> Scores:
            params = {
                "terms": terms,
                "authorized_versions": list(authorized),
                "org_id": org,
                "k1": K1,
                "b": B,
                "candidates": 100_000,
            }
            return {row[0]: float(row[1]) for row in db.execute(sql, params).fetchall()}

        worst = 0.0
        trials = 200
        for trial in range(trials):
            org = rng.choice(orgs)
            org_chunks = [c for c in chunks if c["org"] == org]
            versions = sorted({c["version_id"] for c in org_chunks})
            authorized = set(rng.sample(versions, rng.randint(1, len(versions))))
            terms = rng.sample(VOCAB, rng.randint(1, 5))
            terms += rng.sample(terms, rng.randint(0, len(terms)))  # duplicates are ignored
            got = run(org, authorized, terms)
            want = reference(org_chunks, authorized, terms)
            if got.keys() != want.keys():
                raise SystemExit(f"trial {trial}: candidate sets differ")
            worst = max([worst, *(abs(got[k] - want[k]) for k in want)])
            if ranking(got) != ranking(want):
                raise SystemExit(f"trial {trial}: rankings differ")
        if worst >= TOLERANCE:
            raise SystemExit(f"max score difference {worst:.3e} exceeds {TOLERANCE}")
        print(f"agreement: {trials} randomized queries, max |sql - reference| = {worst:.3e}")

        # T-08: content outside the authorized set must not change any score.
        org = orgs[0]
        versions = sorted({c["version_id"] for c in chunks if c["org"] == org})
        authorized = set(versions[:10])
        terms = VOCAB[:4]
        before = run(org, authorized, terms)
        hostile = [
            {
                "id": uuid.uuid4(),
                "org": target,
                "version_id": uuid.uuid4(),
                "len": 50,
                "tf": dict.fromkeys(terms, 25),
            }
            for target in orgs  # unauthorized version in same org, and another org
        ]
        with db.cursor() as cur:
            insert(cur, hostile)
        if run(org, authorized, terms) != before:
            raise SystemExit("T-08 failed: unauthorized content changed scores")
        print(
            f"T-08 isolation: {len(before)} scores unchanged after adding unauthorized "
            "and cross-tenant chunks containing every query term"
        )


if __name__ == "__main__":
    main()
