"""Pinned, checksum-verified model files for the local embedding provider.

The owner approved exactly one local model: ``BAAI/bge-small-en-v1.5`` (MIT), in the ONNX export
FastEmbed uses for it (``Qdrant/bge-small-en-v1.5-onnx-Q``, file ``model_optimized.onnx``).
Files are fetched only by the explicit preparation step below (at image build time or by an
operator), from a pinned revision, and every file's SHA-256 is checked. The API never downloads
model files: it loads them from ``NEXUS_EMBEDDING_CACHE_DIR`` after verifying the same checksums.

    python -m app.ingestion.model_files prepare [--cache-dir DIR]
    python -m app.ingestion.model_files verify [--cache-dir DIR]
"""

from __future__ import annotations

import hashlib
import os
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ModelFiles:
    model: str
    repo: str
    revision: str
    license: str
    files: dict[str, str]  # file name -> SHA-256

    @property
    def directory_name(self) -> str:
        return f"{self.repo.replace('/', '--')}@{self.revision}"

    def path(self, cache_dir: str | Path) -> Path:
        return Path(cache_dir) / self.directory_name


BGE_SMALL = ModelFiles(
    model="BAAI/bge-small-en-v1.5",
    repo="Qdrant/bge-small-en-v1.5-onnx-Q",
    revision="aa8f8b060edb00e03bfdd08813a2949946c8ba55",
    license="MIT",
    files={
        "config.json": "13582bcf2effc85b7bf3d3f5532e686bc1c9ce86bb009d10f0ec33cbe92299dd",
        "model_optimized.onnx": "51f1bd0addd6e859e42c2c8021a5e5461385bb676a649f4b269aa445449f2431",
        "special_tokens_map.json": (
            "5d5b662e421ea9fac075174bb0688ee0d9431699900b90662acd44b2a350503a"
        ),
        "tokenizer.json": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
        "tokenizer_config.json": "0b29c7bfc889e53b36d9dd3e686dd4300f6525110eaa98c76a5dafceb2029f53",
    },
)
# Download sizes in bytes (66.5 MB of ONNX weights plus tokenizer files): about 67.2 MB.
BGE_SMALL_SIZES = {
    "config.json": 706,
    "model_optimized.onnx": 66_465_124,
    "special_tokens_map.json": 695,
    "tokenizer.json": 711_396,
    "tokenizer_config.json": 1_242,
}


class ModelFilesError(RuntimeError):
    """The model cache is missing or does not match the pinned checksums."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def verify(spec: ModelFiles, cache_dir: str | Path) -> Path:
    """Return the model directory if every pinned file is present with the right SHA-256."""
    directory = spec.path(cache_dir)
    for name, expected in spec.files.items():
        path = directory / name
        if not path.is_file():
            raise ModelFilesError(
                f"model file {name} for {spec.model} is missing from {directory}; run "
                "`python -m app.ingestion.model_files prepare` (see docs/testing-and-deployment.md)"
            )
        actual = _sha256(path)
        if actual != expected:
            raise ModelFilesError(
                f"model file {name} for {spec.model} has SHA-256 {actual}, expected {expected}; "
                "delete the cache directory and prepare it again"
            )
    return directory


def prepare(spec: ModelFiles, cache_dir: str | Path) -> Path:
    """Download the pinned revision (only missing or mismatching files) and verify it."""
    from huggingface_hub import hf_hub_download

    directory = spec.path(cache_dir)
    directory.mkdir(parents=True, exist_ok=True)
    for name, expected in spec.files.items():
        path = directory / name
        if path.is_file() and _sha256(path) == expected:
            continue
        downloaded = Path(
            hf_hub_download(spec.repo, name, revision=spec.revision, local_dir=directory)
        )
        actual = _sha256(downloaded)
        if actual != expected:
            downloaded.unlink(missing_ok=True)
            raise ModelFilesError(f"downloaded {name} has SHA-256 {actual}, expected {expected}")
    return verify(spec, cache_dir)


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in {"prepare", "verify"}:
        sys.stderr.write(__doc__ or "")
        return 2
    cache_dir = os.environ.get("NEXUS_EMBEDDING_CACHE_DIR", "models")
    if "--cache-dir" in argv:
        cache_dir = argv[argv.index("--cache-dir") + 1]
    try:
        directory = (prepare if argv[0] == "prepare" else verify)(BGE_SMALL, cache_dir)
    except ModelFilesError as error:
        sys.stderr.write(f"{error}\n")
        return 1
    sys.stdout.write(f"{BGE_SMALL.model} @ {BGE_SMALL.revision}: verified in {directory}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
