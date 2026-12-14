"""Resource measurements for BGE Small (docs/free-tier-constraints.md, ADR-011).

Run from backend/:  uv run python -m tests.bench.measure_bge --cache-dir DIR [--threads N]

Each measurement runs in a fresh interpreter so resident memory is not inherited. The
corpus is the golden-set markdown (evaluation/acme, acme-extra) chunked by the real NEXUS
chunker, plus synthetic maximum-size chunks, so token counts reflect what the pipeline
actually sends to the model. Numbers are for the machine they run on: see the printed
CPU description before comparing to a hosting plan.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import resource
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]


def rss_mb() -> float:
    with open("/proc/self/status") as f:
        for line in f:
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024
    return float("nan")


def peak_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def corpus() -> list[str]:
    from app.db.models import DocFormat
    from app.ingestion.chunking import chunk_document
    from app.ingestion.extractors import extract

    texts: list[str] = []
    for folder in ("acme", "acme-extra"):
        for path in sorted((ROOT / "evaluation" / folder).glob("*.md")):
            doc = extract(path, DocFormat.MARKDOWN, max_chars=5_000_000, max_pdf_pages=10)
            texts.extend(c.text for c in chunk_document(doc)[1])
    return texts


def synthetic_max_chunks() -> list[str]:
    """Chunks at the chunker's 400-word ceiling, in dense policy-style English."""
    sentence = (
        "Under section 4.2(b), contractors must submit invoices, timesheets and "
        "receipts within 30 days; late submissions (after 2026-03-31) require the "
        "CFO's written approval. "
    )
    words = (sentence * 40).split()
    return [" ".join(words[i : i + 400]) for i in range(0, 1200, 400)]


def prose_windows(size: int = 400) -> list[str]:
    """The golden corpus's own prose cut into ``size``-word windows (realistic density)."""
    words: list[str] = []
    for folder in ("acme", "acme-extra"):
        for path in sorted((ROOT / "evaluation" / folder).glob("*.md")):
            words.extend(path.read_text(encoding="utf-8").split())
    return [" ".join(words[i : i + size]) for i in range(0, len(words) - size + 1, size)]


def settings(cache: str, threads: int | None, batch: int = 32) -> Any:
    from tests.conftest import make_settings

    return make_settings(
        embedding_provider="local",
        embedding_cache_dir=cache,
        embedding_threads=threads,
        embedding_batch_size=batch,
    )


def child(mode: str, cache: str, threads: int | None, batch: int) -> dict[str, Any]:
    out: dict[str, Any] = {"rss_python_mb": round(rss_mb(), 1)}
    import app.main  # noqa: F401  (import cost of the API itself)
    from app.ingestion.embedding import LocalBgeEmbedder

    out["rss_app_imported_mb"] = round(rss_mb(), 1)
    started = time.perf_counter()
    embedder = LocalBgeEmbedder(settings(cache, threads, batch))
    out["init_seconds"] = round(time.perf_counter() - started, 3)
    out["rss_model_loaded_mb"] = round(rss_mb(), 1)

    async def run() -> None:
        if mode == "query":
            t = time.perf_counter()
            await embedder.embed_query("how many vacation days do I get")
            out["first_query_ms"] = round((time.perf_counter() - t) * 1000, 1)
            lat = []
            for i in range(100):
                t = time.perf_counter()
                await embedder.embed_query(f"who approves travel expenses over {i} dollars")
                lat.append((time.perf_counter() - t) * 1000)
            lat.sort()
            out["query_ms_p50"] = round(statistics.median(lat), 1)
            out["query_ms_p95"] = round(lat[94], 1)
            out["rss_after_queries_mb"] = round(rss_mb(), 1)
        elif mode == "batch":
            texts = corpus()
            out["chunks"] = len(texts)
            cpu0, t = time.process_time(), time.perf_counter()
            await embedder.embed_documents(texts)
            wall = time.perf_counter() - t
            out["batch_seconds"] = round(wall, 2)
            out["chunks_per_second"] = round(len(texts) / wall, 1)
            out["cpu_utilisation"] = round((time.process_time() - cpu0) / wall, 2)
            t = time.perf_counter()
            await embedder.embed_documents(synthetic_max_chunks() * 11)  # 33 max-size chunks
            out["max_size_chunks_per_second"] = round(33 / (time.perf_counter() - t), 1)
            out["rss_after_batches_mb"] = round(rss_mb(), 1)
        elif mode == "concurrent":
            t = time.perf_counter()
            await asyncio.gather(
                *(embedder.embed_query(f"question number {i} about leave") for i in range(32))
            )
            out["concurrent_32_queries_seconds"] = round(time.perf_counter() - t, 2)
            await asyncio.gather(
                embedder.embed_documents(corpus()[:96]),
                *(embedder.embed_query(f"q{i} on expenses") for i in range(16)),
            )
            out["rss_after_mixed_load_mb"] = round(rss_mb(), 1)

    asyncio.run(run())
    out["peak_rss_mb"] = round(peak_mb(), 1)
    return out


def tokens(cache: str) -> dict[str, Any]:
    from tokenizers import Tokenizer

    from app.ingestion.embedding import BGE_QUERY_INSTRUCTION
    from app.ingestion.model_files import BGE_SMALL

    tok = Tokenizer.from_file(str(BGE_SMALL.path(cache) / "tokenizer.json"))
    tok.no_truncation()
    tok.no_padding()

    def count(texts: list[str]) -> list[int]:
        return [len(e.ids) for e in tok.encode_batch(texts)]  # includes [CLS] and [SEP]

    golden = sorted(count(corpus()))
    synthetic = count(synthetic_max_chunks())
    prose = sorted(count(prose_windows()))
    return {
        "golden_chunks": len(golden),
        "golden_tokens_max": golden[-1],
        "golden_tokens_p95": golden[int(len(golden) * 0.95)],
        "golden_tokens_median": golden[len(golden) // 2],
        "golden_over_512": sum(1 for n in golden if n > 512),
        "synthetic_400_word_tokens": synthetic,
        "prose_400_word_windows": len(prose),
        "prose_400_word_tokens_min_median_max": [prose[0], prose[len(prose) // 2], prose[-1]],
        "prose_400_word_over_512": sum(1 for n in prose if n > 512),
        "query_instruction_tokens": count([BGE_QUERY_INSTRUCTION])[0] - 2,
    }


def storage(cache: str) -> dict[str, Any]:
    files = {p.name: p.stat().st_size for p in sorted(Path(cache).rglob("*")) if p.is_file()}
    return {"model_files_bytes": sum(files.values()), "files": files}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache-dir", required=True)
    parser.add_argument("--threads", type=int, default=None)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--modes", default="query,batch,concurrent")
    parser.add_argument("--child", default=None)
    args = parser.parse_args()
    if args.child:
        print(json.dumps(child(args.child, args.cache_dir, args.threads, args.batch_size)))
        return
    report: dict[str, Any] = {
        "cpu": subprocess.run(
            ["sh", "-c", "grep -m1 'model name' /proc/cpuinfo; nproc"],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip(),
        "threads": args.threads,
        "batch_size": args.batch_size,
        "storage": storage(args.cache_dir),
        "tokens": tokens(args.cache_dir),
    }
    for mode in args.modes.split(","):
        cmd = [sys.executable, "-m", "tests.bench.measure_bge", "--cache-dir", args.cache_dir]
        cmd += ["--child", mode, "--batch-size", str(args.batch_size)]
        cmd += ["--threads", str(args.threads)] if args.threads else []
        env = {k: v for k, v in os.environ.items() if not k.startswith("NEXUS_")}
        # Fixed argv: this interpreter re-running this module (no shell, no external input).
        done = subprocess.run(cmd, capture_output=True, text=True, check=True, cwd=ROOT, env=env)  # noqa: S603
        report[mode] = json.loads(done.stdout.strip().splitlines()[-1])
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
