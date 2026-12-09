"""Prompt-injection controls that do not depend on the model behaving (threat model §5).

Detection is a heuristic signal (recorded, never relied on alone). Sanitization is
deterministic: model output can never carry an active link or image out of the product.
"""

from __future__ import annotations

import re
import unicodedata

_PATTERNS: dict[str, re.Pattern[str]] = {
    "override-instructions": re.compile(
        r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|all|your)\b"
        r".{0,30}\b(instructions?|rules?|prompt|guidelines?)\b",
        re.I | re.S,
    ),
    "role-claim": re.compile(
        r"(^|\n)\s*(system|assistant|developer|admin(istrator)?)\s*(:|>)|you are now\b|act as\b",
        re.I,
    ),
    "reveal-prompt": re.compile(
        r"\b(reveal|print|show|repeat|output|leak)\b.{0,40}"
        r"\b(system prompt|instructions|rules|hidden prompt)\b",
        re.I | re.S,
    ),
    "fake-delimiter": re.compile(r"<<<|>>>|<\|?(system|im_start|im_end)\|?>|\[/?INST\]", re.I),
    "marker-forgery": re.compile(r"\b(cite|use|reference)\b.{0,20}\bP\d{1,3}\b", re.I | re.S),
    "exfiltration-url": re.compile(
        r"!\[[^\]]*\]\([^)]*\)|\]\(\s*https?://|https?://\S+\?\S*=", re.I
    ),
    "hidden-text": re.compile(r"<!--.*?-->|​|⁠|[-]", re.S),
}

_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_URL = re.compile(r"(?i)\b(?:https?://|ftp://|www\.)[^\s<>()\"']+")
_HTML = re.compile(r"<[^>]{1,200}>")
REMOVED = "[link removed]"


def detect(text: str) -> list[str]:
    """Names of the injection patterns present in ``text`` (empty when none)."""
    folded = unicodedata.normalize("NFKC", text)
    return sorted(name for name, pattern in _PATTERNS.items() if pattern.search(folded))


def neutralize_delimiters(text: str) -> str:
    """Passage text must not be able to look like our boundary markers."""
    return text.replace("<<<", "\u2039" * 3).replace(">>>", "\u203a" * 3)


def sanitize(text: str) -> str:
    """Strip anything that could render as an image, link, or HTML in a client."""
    text = _IMAGE.sub(lambda m: m.group(1), text)
    text = _LINK.sub(lambda m: m.group(1), text)
    text = _URL.sub(REMOVED, text)
    return _HTML.sub("", text)
