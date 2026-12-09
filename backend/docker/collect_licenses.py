"""Copy the license files of every installed distribution into a directory.

Run inside the image build with the virtualenv's Python:
    /app/.venv/bin/python docker/collect_licenses.py /licenses/python

Writes <dest>/<name>-<version>/... for each distribution plus <dest>/INDEX.tsv
(name, version, declared license). Distributions shipping no license file are
listed in INDEX.tsv with "no-license-file" so they can be reviewed.
"""

from __future__ import annotations

import shutil
import sys
from importlib.metadata import distributions
from pathlib import Path, PurePosixPath

PREFIXES = ("license", "licence", "copying", "notice", "authors")


def is_license_file(path: PurePosixPath) -> bool:
    if ".dist-info" not in str(path):
        return False
    return "licenses" in path.parts or path.name.lower().startswith(PREFIXES)


def main(dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    rows = []
    for dist in sorted(distributions(), key=lambda d: d.metadata["Name"].lower()):
        name, version = dist.metadata["Name"], dist.version
        declared = dist.metadata.get("License-Expression") or dist.metadata.get("License") or ""
        copied = 0
        for file in dist.files or []:
            relative = PurePosixPath(str(file))
            if not is_license_file(relative):
                continue
            source = Path(str(dist.locate_file(file)))
            target = dest / f"{name}-{version}" / Path(*relative.parts[1:])
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            copied += 1
        summary = " ".join(declared.split())[:120] if declared else "undeclared"
        rows.append(f"{name}\t{version}\t{summary}\t{'ok' if copied else 'no-license-file'}")
    (dest / "INDEX.tsv").write_text("\n".join(rows) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
