# ruff: noqa: S310
"""Smoke test against a running deployment. Standard library only.

    python scripts/smoke.py https://nexus-api.onrender.com
    SMOKE_TOKEN=<access token> SMOKE_ORG_ID=<org uuid> python scripts/smoke.py <api-url>

Without a token it checks health and metadata; with one it also checks sign-in state and
that a keyword search over the demo corpus returns passages. Exit code 0 means every
check passed. A cold free-tier API can take about a minute to wake: use --wait.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request


def call(
    base: str, path: str, *, token: str | None = None, body: dict | None = None
) -> tuple[int, dict]:
    headers = {"accept": "application/json"}
    data = None
    if token:
        headers["authorization"] = f"Bearer {token}"
    if body is not None:
        data = json.dumps(body).encode()
        headers["content-type"] = "application/json"
    request = urllib.request.Request(base + path, data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read() or b"{}")
        except ValueError:
            return error.code, {}


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        sys.stderr.write(__doc__ or "")
        return 2
    base = args[0].rstrip("/")
    token = os.environ.get("SMOKE_TOKEN")
    org = os.environ.get("SMOKE_ORG_ID")
    failures = 0

    def check(name: str, ok: bool, detail: str = "") -> None:
        nonlocal failures
        failures += 0 if ok else 1
        sys.stdout.write(f"{'PASS' if ok else 'FAIL'}  {name} {detail}\n")

    deadline = time.monotonic() + (240 if "--wait" in sys.argv else 0)
    while True:
        try:
            status, ready = call(base, "/api/v1/health/ready")
            if status == 200 or time.monotonic() >= deadline:
                break
        except OSError:
            if time.monotonic() >= deadline:
                status, ready = 0, {}
                break
        time.sleep(10)
    check("readiness", status == 200 and ready.get("status") == "ready", f"(HTTP {status})")
    if status == 0:
        sys.stdout.write("API unreachable: remaining checks not run\n1 failure(s)\n")
        return 1
    status, meta = call(base, "/api/v1/meta")
    check("meta", status == 200 and "version" in meta, f"(version {meta.get('version')})")
    status, _ = call(base, "/api/v1/me")
    check("anonymous requests are refused", status == 401, f"(HTTP {status})")
    if token:
        status, _ = call(base, "/api/v1/me", token=token)
        check("token accepted", status == 200, f"(HTTP {status})")
        if org and status == 200:
            status, found = call(
                base, f"/api/v1/orgs/{org}/search", token=token, body={"query": "annual leave"}
            )
            check(
                "search returns passages",
                status == 200 and bool(found.get("passages")),
                f"(HTTP {status})",
            )
    sys.stdout.write(f"{failures} failure(s)\n")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
