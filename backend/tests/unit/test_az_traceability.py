"""Every authorization test ID in docs/security/authorization.md has at least one test."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_every_az_case_is_referenced_by_a_test() -> None:
    documented = set(
        re.findall(r"\| (AZ-\d{2}) \|", (ROOT / "docs/security/authorization.md").read_text())
    )
    assert len(documented) == 20
    found: set[str] = set()
    for path in (ROOT / "backend" / "tests").rglob("*.py"):
        for match in re.finditer(r"az-?(\d{2})", path.read_text(), re.IGNORECASE):
            found.add(f"AZ-{match.group(1)}")
    assert documented - found == set()
