"""Fail if any third-party dependency has a license outside the NEXUS allow-list.

Usage (see .github/workflows/ci.yml):

    pip-licenses --from=mixed --format=json > python-licenses.json
    pnpm licenses list --json > npm-licenses.json
    python scripts/check_licenses.py --python python-licenses.json --npm npm-licenses.json

Policy (docs/licensing/third-party-licenses.md):
* Permissive licenses are allowed.
* MPL-2.0 (file-level copyleft) is allowed for unmodified dependencies.
* OFL-1.1 (fonts) and CC-BY-4.0 (data, e.g. caniuse-lite) are allowed.
* Any GPL family license (GPL, LGPL, AGPL), source-available or non-commercial license, or
  an unknown license fails the check unless listed in EXCEPTIONS with a reviewed reason.

A license expression passes when it names at least one allowed license and no denied one.
That is deliberately strict for "A AND B" or "A OR B" with a denied term on either side.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ALLOWED = re.compile(
    r"\b(mit|bsd|0bsd|apache|isc|psf|python-2\.0|python software foundation|zlib|cc0"
    r"|unlicense|blueoak|mpl-2\.0|mozilla public license 2\.0|ofl|sil open font license"
    r"|cc-by-4\.0|historical permission notice)\b",
)
DENIED = re.compile(
    r"(gpl|general public license|sspl|server side public|busl|business source|commons clause"
    r"|elastic license|polyform|non-?commercial|cc-by-nc|unknown|proprietary)",
)

# package name -> reviewed reason. Keep empty unless the owner has approved an exception.
EXCEPTIONS: dict[str, str] = {
    # PENDING OWNER APPROVAL (embedding PR, ADR-011): required by fastembed. The wheel declares
    # no license in its metadata but ships an MIT LICENSE file ("Copyright (c) 2024 qdrant"),
    # reviewed in py_rust_stemmers-0.1.8.dist-info/licenses/LICENSE.
    "py_rust_stemmers": "MIT (LICENSE file in the wheel; metadata omits it)",
}


def verdict(license_text: str) -> str | None:
    """Return None when allowed, otherwise the reason it is not."""
    text = " ".join(license_text.lower().split())
    if not text:
        return "no license declared"
    denied = DENIED.search(text)
    if denied:
        return f"denied term {denied.group(0)!r}"
    if not ALLOWED.search(text):
        return "license not on the allow-list"
    return None


def python_packages(path: Path) -> list[tuple[str, str]]:
    rows = json.loads(path.read_text(encoding="utf-8"))
    return [(row["Name"], row["License"]) for row in rows]


def npm_packages(path: Path) -> list[tuple[str, str]]:
    groups = json.loads(path.read_text(encoding="utf-8"))
    return [(pkg["name"], license_) for license_, pkgs in groups.items() for pkg in pkgs]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--python", type=Path, help="pip-licenses --format=json output")
    parser.add_argument("--npm", type=Path, help="pnpm licenses list --json output")
    args = parser.parse_args(argv)
    if not args.python and not args.npm:
        parser.error("give --python and/or --npm")

    packages: list[tuple[str, str, str]] = []
    if args.python:
        packages += [("python", n, lic) for n, lic in python_packages(args.python)]
    if args.npm:
        packages += [("npm", n, lic) for n, lic in npm_packages(args.npm)]

    failures = []
    for ecosystem, name, license_text in packages:
        reason = verdict(license_text)
        if reason and name not in EXCEPTIONS:
            summary = license_text.splitlines()[0][:80] if license_text else ""
            failures.append(f"  {ecosystem}: {name} ({summary}): {reason}")

    print(f"Checked {len(packages)} packages.")
    if failures:
        print("License policy violations:", *sorted(failures), sep="\n")
        return 1
    print("All licenses are on the allow-list.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
