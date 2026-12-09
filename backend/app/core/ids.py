"""Identifier helpers."""

from __future__ import annotations

import secrets
import time
from uuid import UUID


def uuid7() -> UUID:
    """A version 7 UUID (RFC 9562): 48-bit Unix milliseconds, then 74 random bits.

    Time-ordered, so new rows land at the end of B-tree indexes. The random part
    comes from ``secrets``; identifiers are not secrets, but must not be guessable
    in sequence either.
    """
    millis = time.time_ns() // 1_000_000
    value = (millis & ((1 << 48) - 1)) << 80
    value |= 0x7 << 76  # version
    value |= secrets.randbits(12) << 64  # rand_a
    value |= 0b10 << 62  # variant
    value |= secrets.randbits(62)  # rand_b
    return UUID(int=value)
