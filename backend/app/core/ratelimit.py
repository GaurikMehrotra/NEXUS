"""Per-user sliding-window rate limiting (in process).

Sufficient for the single-instance free-tier deployment. A multi-instance deployment needs a
shared store (documented in docs/security/security-review.md); until then each instance
enforces its own limit, which is a looser bound, never a bypass of the per-user daily budget
(that one lives in the database).
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from collections.abc import Callable
from uuid import UUID

from app.core.errors import ProblemError


class RateLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._hits: dict[tuple[str, UUID], deque[float]] = defaultdict(deque)

    def check(
        self, bucket: str, user_id: UUID, *, limit: int, window_seconds: float = 60.0
    ) -> None:
        """Count one request; raise 429 with Retry-After when the window is full. ``limit``
        of 0 disables the check."""
        if limit <= 0:
            return
        now = self._clock()
        hits = self._hits[(bucket, user_id)]
        while hits and now - hits[0] >= window_seconds:
            hits.popleft()
        if len(hits) >= limit:
            wait = max(1, int(window_seconds - (now - hits[0])) + 1)
            raise ProblemError(
                429,
                "Too many requests. Please slow down and try again shortly.",
                headers={"Retry-After": str(wait)},
            )
        hits.append(now)
        if len(self._hits) > 10_000:  # bound memory: drop idle keys
            for key in [k for k, v in self._hits.items() if not v or now - v[-1] >= window_seconds]:
                del self._hits[key]


limiter = RateLimiter()
