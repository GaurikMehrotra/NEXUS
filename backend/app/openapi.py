"""Print the OpenAPI document as stable JSON: ``python -m app.openapi``.

Used to generate the frontend's TypeScript API types. Builds the app with
placeholder settings; no connection to any dependency is made.
"""

from __future__ import annotations

import json
import sys

from app.core.settings import Settings
from app.main import create_app

PLACEHOLDERS = {
    "env": "development",
    "database_url": "postgresql+asyncpg://openapi:openapi@localhost/openapi",
    "qdrant_url": "http://localhost:6333",
    "s3_bucket": "openapi",
    "s3_access_key_id": "openapi",
    "s3_secret_access_key": "openapi",
}


def main() -> None:
    app = create_app(Settings(_env_file=None, **PLACEHOLDERS))  # type: ignore[arg-type]
    sys.stdout.write(json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
