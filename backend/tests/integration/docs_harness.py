"""Helpers shared by the document and access API tests."""

from __future__ import annotations

import io
import uuid
import zipfile
from typing import Any

import httpx

from tests.integration.harness import Actor, unique


def pdf_bytes(marker: str | None = None) -> bytes:
    """A tiny PDF-looking file; ``marker`` makes its content (and hash) unique."""
    marker = marker or uuid.uuid4().hex
    return f"%PDF-1.7\n% {marker}\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n".encode()


def docx_bytes(marker: str | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr(
            "word/document.xml", f"<w:document>{marker or uuid.uuid4().hex}</w:document>"
        )
    return buffer.getvalue()


async def collection(
    actor: Actor, org_id: uuid.UUID, name: str | None = None, **body: Any
) -> dict[str, Any]:
    response = await actor.post(
        f"/api/v1/orgs/{org_id}/collections", json={"name": name or unique("col-"), **body}
    )
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


async def upload(
    actor: Actor,
    org_id: uuid.UUID,
    collection_id: str,
    *,
    filename: str = "report.pdf",
    data: bytes | None = None,
    **form: Any,
) -> httpx.Response:
    fields = {"collection_id": str(collection_id), **{k: str(v) for k, v in form.items()}}
    return await actor.post(
        f"/api/v1/orgs/{org_id}/documents",
        data=fields,
        files={"file": (filename, data if data is not None else pdf_bytes(), "application/pdf")},
    )


async def document(
    actor: Actor,
    org_id: uuid.UUID,
    collection_id: str,
    *,
    title: str | None = None,
    classification: str = "internal",
    **form: Any,
) -> dict[str, Any]:
    response = await upload(
        actor,
        org_id,
        collection_id,
        title=title or unique("doc-"),
        classification=classification,
        **form,
    )
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


async def grant(
    actor: Actor,
    org_id: uuid.UUID,
    document_id: str,
    *,
    principal_type: str = "user",
    principal_id: uuid.UUID | str | None = None,
    principal_role: str | None = None,
    permission: str = "read",
    effect: str = "allow",
) -> httpx.Response:
    body: dict[str, Any] = {
        "principal_type": principal_type,
        "permission": permission,
        "effect": effect,
    }
    if principal_id is not None:
        body["principal_id"] = str(principal_id)
    if principal_role is not None:
        body["principal_role"] = principal_role
    return await actor.post(f"/api/v1/orgs/{org_id}/documents/{document_id}/acl", json=body)


async def titles(actor: Actor, org_id: uuid.UUID, **params: Any) -> list[str]:
    response = await actor.get(f"/api/v1/orgs/{org_id}/documents", params={"limit": 100, **params})
    assert response.status_code == 200, response.text
    return [item["title"] for item in response.json()["items"]]
