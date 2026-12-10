# ruff: noqa: E501, S310
"""Seed the fictional Acme demo organization through the public API. Standard library only.

    SEED_TOKEN=<access token of the demo owner> python scripts/seed_demo.py https://nexus-api.onrender.com

Safe to re-run: documents whose title already exists are skipped. Everything seeded is
fictional (backend/evaluation/acme*). Never point this at an organization with real data.
`executive-compensation` is uploaded as *restricted*, so the demo shows least privilege.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "backend" / "evaluation"
FOLDERS = ("acme", "acme-extra")
RESTRICTED = {"executive-compensation"}
ORG_NAME = "Acme Corp (demo)"
ORG_SLUG = "acme-demo"


def call(
    base: str,
    token: str,
    method: str,
    path: str,
    body: dict | None = None,
    raw: tuple | None = None,
):
    headers = {"authorization": f"Bearer {token}", "accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["content-type"] = "application/json"
    if raw is not None:
        data, content_type = raw
        headers["content-type"] = content_type
    request = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            payload = response.read()
            return response.status, (json.loads(payload) if payload else {})
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


def multipart(fields: dict[str, str], filename: str, content: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    out = b""
    for name, value in fields.items():
        out += f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
    out += (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: text/markdown\r\n\r\n"
        ).encode()
        + content
        + f"\r\n--{boundary}--\r\n".encode()
    )
    return out, f"multipart/form-data; boundary={boundary}"


def main() -> int:
    token = os.environ.get("SEED_TOKEN")
    if len(sys.argv) < 2 or not token:
        sys.stderr.write(__doc__ or "")
        return 2
    base = sys.argv[1].rstrip("/")
    status, orgs = call(base, token, "GET", "/api/v1/me/organizations")
    existing = [o for o in orgs if o["name"] == ORG_NAME] if status == 200 else []
    if existing:
        org_id = existing[0]["id"]
    else:
        status, created = call(
            base, token, "POST", "/api/v1/orgs", {"name": ORG_NAME, "slug": ORG_SLUG}
        )
        if status != 201:
            sys.stderr.write(f"could not create the organization: HTTP {status} {created}\n")
            return 1
        org_id = created["id"]
    status, cols = call(base, token, "GET", f"/api/v1/orgs/{org_id}/collections")
    items = cols.get("items", cols) if isinstance(cols, dict) else cols
    col = next((c for c in items if c["name"] == "Company policies"), None)
    if col is None:
        status, col = call(
            base, token, "POST", f"/api/v1/orgs/{org_id}/collections", {"name": "Company policies"}
        )
        if status != 201:
            sys.stderr.write(f"could not create the collection: HTTP {status} {col}\n")
            return 1
    status, docs = call(base, token, "GET", f"/api/v1/orgs/{org_id}/documents?limit=100")
    have = {d["title"] for d in docs.get("items", [])} if status == 200 else set()
    failures = 0
    for folder in FOLDERS:
        for path in sorted((ROOT / folder).glob("*.md")):
            if path.stem in have:
                sys.stdout.write(f"skip    {path.stem}\n")
                continue
            body, content_type = multipart(
                {
                    "collection_id": col["id"],
                    "title": path.stem,
                    "classification": "restricted" if path.stem in RESTRICTED else "internal",
                },
                path.name,
                path.read_bytes(),
            )
            status, _result = call(
                base, token, "POST", f"/api/v1/orgs/{org_id}/documents", raw=(body, content_type)
            )
            failures += status != 201
            sys.stdout.write(
                f"{'ok     ' if status == 201 else 'FAILED '} {path.stem} (HTTP {status})\n"
            )
    sys.stdout.write(
        f"organization {org_id}; {failures} failure(s). Documents are indexed by the worker shortly.\n"
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
