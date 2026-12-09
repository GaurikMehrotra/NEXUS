"""Upload validation: formats come from bytes, hostile inputs are rejected."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from app.core.errors import ProblemError
from app.db.models import DocFormat
from app.documents.validation import (
    StoredUpload,
    detect_format,
    sanitize_filename,
    spool_upload,
)

PDF = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"


def docx_bytes(extra: dict[str, bytes] | None = None, *, content_types: str = "") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types or "<Types/>")
        archive.writestr("word/document.xml", "<w:document/>")
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return buffer.getvalue()


def stage(tmp_path: Path, data: bytes, max_bytes: int = 10_000_000) -> StoredUpload:
    source = tmp_path / "upload.bin"
    source.write_bytes(data)
    with source.open("rb") as handle:
        return spool_upload(handle, tmp_path / "spooled.bin", max_bytes=max_bytes)


def rejection(tmp_path: Path, data: bytes, filename: str) -> ProblemError:
    upload = stage(tmp_path, data)
    with pytest.raises(ProblemError) as caught:
        detect_format(upload, filename)
    return caught.value


@pytest.mark.parametrize(
    ("data", "filename", "expected"),
    [
        (PDF, "report.PDF", DocFormat.PDF),
        (docx_bytes(), "Policy.docx", DocFormat.DOCX),
        (b"<!DOCTYPE html><html><body>hi</body></html>", "page.html", DocFormat.HTML),
        (b"<p>fragment</p>", "page.htm", DocFormat.HTML),
        (b"# Title\n\nText", "notes.md", DocFormat.MARKDOWN),
        (b"\xef\xbb\xbfa,b\n1,2\n", "table.csv", DocFormat.CSV),
        ("naïve,café\n1,2\n".encode(), "unicode.csv", DocFormat.CSV),
    ],
)
def test_supported_formats_are_detected_from_content(
    tmp_path: Path, data: bytes, filename: str, expected: DocFormat
) -> None:
    detected = detect_format(stage(tmp_path, data), filename)
    assert detected.format is expected


def test_size_is_measured_and_hashed_by_the_server(tmp_path: Path) -> None:
    import hashlib

    upload = stage(tmp_path, PDF)
    assert upload.size == len(PDF)
    assert upload.sha256 == hashlib.sha256(PDF).digest()


def test_oversized_file_is_rejected_while_streaming(tmp_path: Path) -> None:
    with pytest.raises(ProblemError) as caught:
        stage(tmp_path, b"x" * 2048, max_bytes=1024)
    assert caught.value.status == 413
    assert caught.value.type_ == "file-too-large"


def test_empty_file_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ProblemError) as caught:
        stage(tmp_path, b"")
    assert caught.value.type_ == "empty-file"


def test_macro_enabled_extension_is_rejected_even_with_innocent_content(tmp_path: Path) -> None:
    assert rejection(tmp_path, docx_bytes(), "report.docm").type_ == "macro-enabled-format"


def test_macro_payload_is_rejected_even_when_renamed_to_docx(tmp_path: Path) -> None:
    with_macro = docx_bytes({"word/vbaProject.bin": b"\x00macro"})
    assert rejection(tmp_path, with_macro, "report.docx").type_ == "macro-enabled-format"


def test_macro_enabled_content_type_is_rejected(tmp_path: Path) -> None:
    flagged = docx_bytes(content_types="application/vnd.ms-word.document.macroEnabled.main+xml")
    assert rejection(tmp_path, flagged, "report.docx").type_ == "macro-enabled-format"


@pytest.mark.parametrize("filename", ["old.doc", "old.xls", "old.ppt", "old.rtf"])
def test_legacy_office_formats_are_rejected(tmp_path: Path, filename: str) -> None:
    ole = bytes.fromhex("D0CF11E0A1B11AE1") + b"\x00" * 512
    assert rejection(tmp_path, ole, filename).type_ == "legacy-office-format"


def test_ole_container_is_rejected_whatever_its_name(tmp_path: Path) -> None:
    ole = bytes.fromhex("D0CF11E0A1B11AE1") + b"\x00" * 512
    assert rejection(tmp_path, ole, "innocent.pdf").type_ == "legacy-office-format"


def test_mislabelled_extension_is_rejected(tmp_path: Path) -> None:
    assert rejection(tmp_path, docx_bytes(), "report.pdf").type_ == "format-mismatch"
    assert rejection(tmp_path, PDF, "report.docx").type_ == "format-mismatch"
    assert rejection(tmp_path, b"just text", "page.html").type_ == "format-mismatch"


def test_other_zip_containers_are_rejected(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("a.txt", "hello")
    assert rejection(tmp_path, buffer.getvalue(), "a.docx").type_ == "unsupported-format"


@pytest.mark.parametrize("filename", ["tool.exe", "script.sh", "archive.zip", "image.png", "noext"])
def test_formats_outside_the_allow_list_are_rejected(tmp_path: Path, filename: str) -> None:
    assert rejection(tmp_path, b"MZ\x90\x00binary", filename).type_ == "unsupported-format"
    assert rejection(tmp_path, b"plain text", filename).type_ == "unsupported-format"


def test_binary_data_posing_as_text_is_rejected(tmp_path: Path) -> None:
    assert rejection(tmp_path, b"a,b\n\x00\x01\x02\n", "x.csv").type_ == "unsupported-format"
    assert rejection(tmp_path, b"a,b\n\xff\xfe\xfa\n", "x.csv").type_ == "unsupported-format"


def test_archive_bomb_is_rejected(tmp_path: Path) -> None:
    bomb = docx_bytes({"word/media/zeros.bin": b"\x00" * 20_000_000})
    assert len(bomb) < 100_000
    assert rejection(tmp_path, bomb, "bomb.docx").type_ == "archive-bomb"


def test_archive_with_too_many_entries_is_rejected(tmp_path: Path) -> None:
    many = docx_bytes({f"word/part{i}.xml": b"<a/>" for i in range(5_100)})
    assert rejection(tmp_path, many, "many.docx").type_ == "archive-bomb"


def test_encrypted_archive_entries_are_rejected(tmp_path: Path) -> None:
    data = bytearray(docx_bytes())
    central = data.rindex(b"PK\x01\x02")
    data[central + 8] |= 0x01  # general-purpose flag bit 0: entry is encrypted
    assert rejection(tmp_path, bytes(data), "secret.docx").type_ == "encrypted-file"


def test_truncated_zip_is_rejected(tmp_path: Path) -> None:
    broken = docx_bytes()[:40]
    assert rejection(tmp_path, broken, "broken.docx").type_ == "unsupported-format"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("report.pdf", "report.pdf"),
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\me\\secret.docx", "secret.docx"),
        ("a/b/c.md", "c.md"),
        ("bad<name>?.csv", "bad_name__.csv"),
        ("  ...hidden.pdf ", "hidden.pdf"),
        ("report\u202egnp.exe.pdf", "reportgnp.exe.pdf"),
        ("line\nbreak\x00.pdf", "line_break_.pdf"),
        ("", "document"),
        (None, "document"),
        ("...", "document"),
    ],
)
def test_filenames_are_sanitized_for_display(raw: str | None, expected: str) -> None:
    assert sanitize_filename(raw) == expected


def test_long_filenames_keep_their_extension() -> None:
    name = sanitize_filename("a" * 400 + ".pdf")
    assert len(name) == 255
    assert name.endswith(".pdf")
