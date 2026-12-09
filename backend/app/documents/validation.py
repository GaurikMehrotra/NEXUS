"""Server-side upload validation (Phase 3, docs/security/threat-model.md).

Nothing the client says about a file is trusted: the format comes from the bytes,
the display name is sanitized, and the storage key is generated elsewhere. Formats
outside the allow-list, macro-enabled and legacy Office formats, encrypted
archives and archive bombs are rejected before anything is stored.
"""

from __future__ import annotations

import codecs
import hashlib
import re
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from app.core.errors import ProblemError
from app.db.models import DocFormat

MIMES = {
    DocFormat.PDF: "application/pdf",
    DocFormat.DOCX: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    DocFormat.HTML: "text/html",
    DocFormat.MARKDOWN: "text/markdown",
    DocFormat.CSV: "text/csv",
}
TEXT_EXTENSIONS = {
    ".html": DocFormat.HTML,
    ".htm": DocFormat.HTML,
    ".md": DocFormat.MARKDOWN,
    ".markdown": DocFormat.MARKDOWN,
    ".csv": DocFormat.CSV,
}
MACRO_EXTENSIONS = frozenset(
    {".docm", ".dotm", ".xlsm", ".xltm", ".xlam", ".pptm", ".potm", ".ppsm", ".ppam", ".sldm"}
)
LEGACY_OFFICE_EXTENSIONS = frozenset({".doc", ".dot", ".xls", ".ppt", ".rtf"})
OLE_MAGIC = bytes.fromhex("D0CF11E0A1B11AE1")
HTML_MARKERS = (b"<!doctype html", b"<html", b"<head", b"<body", b"<h1", b"<p>", b"<div", b"<table")

# Archive-bomb limits for DOCX (a ZIP container). Extraction in Phase 4 enforces its own.
MAX_ZIP_ENTRIES = 5_000
MAX_ZIP_UNCOMPRESSED_BYTES = 512 * 1024 * 1024
MAX_ZIP_RATIO = 200
CHUNK = 1024 * 1024

_FORBIDDEN_NAME_CHARS = re.compile(r'[<>:"|?*\\/\x00-\x1f\x7f]')
_BIDI_CONTROLS = re.compile("[​-‏‪-‮⁦-⁩﻿]")


@dataclass(frozen=True)
class StoredUpload:
    """A file spooled to disk with the facts the server computed itself."""

    path: Path
    size: int
    sha256: bytes


@dataclass(frozen=True)
class Detected:
    format: DocFormat
    mime: str


def reject(status: int, code: str, detail: str) -> ProblemError:
    return ProblemError(status, detail, type_=code)


def sanitize_filename(name: str | None) -> str:
    """A safe display name: no path, no control or bidi characters, at most 255 chars.

    The result is for display only. It never becomes part of a storage key.
    """
    candidate = unicodedata.normalize("NFC", name or "")
    candidate = candidate.replace("\\", "/").rsplit("/", 1)[-1]
    candidate = _BIDI_CONTROLS.sub("", candidate)
    candidate = _FORBIDDEN_NAME_CHARS.sub("_", candidate)
    candidate = re.sub(r"\s+", " ", candidate).strip(" .")
    if not candidate:
        return "document"
    if len(candidate) > 255:
        stem, dot, extension = candidate.rpartition(".")
        if dot and 1 <= len(extension) <= 16:
            candidate = stem[: 255 - len(extension) - 1] + "." + extension
        else:
            candidate = candidate[:255]
    return candidate


def extension_of(filename: str) -> str:
    return Path(filename).suffix.lower()


def spool_upload(source: BinaryIO, destination: Path, *, max_bytes: int) -> StoredUpload:
    """Copy ``source`` to ``destination``, enforcing the size limit while reading."""
    digest = hashlib.sha256()
    size = 0
    with destination.open("wb") as out:
        while chunk := source.read(CHUNK):
            size += len(chunk)
            if size > max_bytes:
                raise reject(
                    413,
                    "file-too-large",
                    f"The file is larger than the {max_bytes // (1024 * 1024)} MiB limit.",
                )
            digest.update(chunk)
            out.write(chunk)
    if size == 0:
        raise reject(422, "empty-file", "The file is empty.")
    return StoredUpload(path=destination, size=size, sha256=digest.digest())


def _check_zip(path: Path, size: int) -> tuple[set[str], str]:
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise reject(422, "archive-bomb", "The archive contains too many entries.")
            if any(info.flag_bits & 0x1 for info in infos):
                raise reject(422, "encrypted-file", "Encrypted files are not supported.")
            uncompressed = sum(info.file_size for info in infos)
            if uncompressed > MAX_ZIP_UNCOMPRESSED_BYTES or uncompressed > size * MAX_ZIP_RATIO:
                raise reject(422, "archive-bomb", "The archive expands to an unsafe size.")
            names = {info.filename for info in infos}
            content_types = (
                archive.read("[Content_Types].xml").decode("utf-8", "replace")
                if "[Content_Types].xml" in names
                else ""
            )
    except zipfile.BadZipFile as exc:
        raise reject(415, "unsupported-format", "The file is not a readable document.") from exc
    return names, content_types


def _looks_like_utf8_text(path: Path) -> bool:
    decoder = codecs.getincrementaldecoder("utf-8")()
    with path.open("rb") as handle:
        first = True
        while chunk := handle.read(CHUNK):
            if first and chunk.startswith(codecs.BOM_UTF8):
                chunk = chunk[len(codecs.BOM_UTF8) :]
            first = False
            if b"\x00" in chunk:
                return False
            try:
                decoder.decode(chunk)
            except UnicodeDecodeError:
                return False
    try:
        decoder.decode(b"", final=True)
    except UnicodeDecodeError:
        return False
    return True


def detect_format(upload: StoredUpload, filename: str) -> Detected:
    """Decide the format from the file's bytes and check the name agrees.

    Raises ``ProblemError`` (415/422) for anything outside the allow-list.
    """
    extension = extension_of(filename)
    if extension in MACRO_EXTENSIONS:
        raise reject(415, "macro-enabled-format", "Macro-enabled Office files are not accepted.")
    with upload.path.open("rb") as handle:
        head = handle.read(8192)

    if head.startswith(OLE_MAGIC) or extension in LEGACY_OFFICE_EXTENSIONS:
        raise reject(
            415,
            "legacy-office-format",
            "Legacy Office formats can carry macros and are not accepted. Save as DOCX or PDF.",
        )

    if b"%PDF-" in head[:1024]:
        found = DocFormat.PDF
        if extension != ".pdf":
            raise reject(415, "format-mismatch", "The file is a PDF but its name says otherwise.")
        return Detected(found, MIMES[found])

    if head.startswith(b"PK\x03\x04"):
        names, content_types = _check_zip(upload.path, upload.size)
        if "macroEnabled" in content_types or any(
            name.lower().endswith("vbaproject.bin") for name in names
        ):
            raise reject(
                415, "macro-enabled-format", "Macro-enabled Office files are not accepted."
            )
        if "word/document.xml" not in names:
            raise reject(
                415,
                "unsupported-format",
                "Only PDF, DOCX, HTML, Markdown and CSV documents are supported.",
            )
        if extension != ".docx":
            raise reject(415, "format-mismatch", "The file is a DOCX but its name says otherwise.")
        return Detected(DocFormat.DOCX, MIMES[DocFormat.DOCX])

    expected = TEXT_EXTENSIONS.get(extension)
    if expected is None or not _looks_like_utf8_text(upload.path):
        raise reject(
            415,
            "unsupported-format",
            "Only PDF, DOCX, HTML, Markdown and CSV documents are supported.",
        )
    if expected is DocFormat.HTML and not any(marker in head.lower() for marker in HTML_MARKERS):
        raise reject(415, "format-mismatch", "The file does not look like HTML.")
    return Detected(expected, MIMES[expected])
