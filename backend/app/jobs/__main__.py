"""``python -m app.jobs``: run a standalone worker process."""

import asyncio

from app.jobs.runtime import run_standalone

asyncio.run(run_standalone())
