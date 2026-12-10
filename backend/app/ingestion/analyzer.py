"""``analyzer_v1``: the text analyzer shared by indexing and (Phase 5) querying (ADR-002).

NFKC -> casefold -> ``\\w+`` tokens -> drop tokens over 64 characters -> drop English stop
words -> Snowball English stemmer. Any change to this module's behaviour must bump
``ANALYZER_VERSION`` and be followed by a reindex.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter

import snowballstemmer

ANALYZER_VERSION = "analyzer_v1"
MAX_TOKEN_LENGTH = 64

_TOKEN = re.compile(r"\w+", re.UNICODE)
_STEMMER = snowballstemmer.stemmer("english")

# A fixed, versioned list. Changing it requires a new analyzer version.
STOP_WORDS: frozenset[str] = frozenset(
    [
        "a",
        "about",
        "above",
        "after",
        "again",
        "against",
        "all",
        "am",
        "an",
        "and",
        "any",
        "are",
        "aren't",
        "as",
        "at",
        "be",
        "because",
        "been",
        "before",
        "being",
        "below",
        "between",
        "both",
        "but",
        "by",
        "can",
        "can't",
        "cannot",
        "could",
        "couldn't",
        "did",
        "didn't",
        "do",
        "does",
        "doesn't",
        "doing",
        "don't",
        "down",
        "during",
        "each",
        "few",
        "for",
        "from",
        "further",
        "had",
        "hadn't",
        "has",
        "hasn't",
        "have",
        "haven't",
        "having",
        "he",
        "he'd",
        "he'll",
        "he's",
        "her",
        "here",
        "here's",
        "hers",
        "herself",
        "him",
        "himself",
        "his",
        "how",
        "how's",
        "i",
        "i'd",
        "i'll",
        "i'm",
        "i've",
        "if",
        "in",
        "into",
        "is",
        "isn't",
        "it",
        "it's",
        "its",
        "itself",
        "let's",
        "me",
        "more",
        "most",
        "mustn't",
        "my",
        "myself",
        "no",
        "nor",
        "not",
        "of",
        "off",
        "on",
        "once",
        "only",
        "or",
        "other",
        "ought",
        "our",
        "ours",
        "ourselves",
        "out",
        "over",
        "own",
        "same",
        "shan't",
        "she",
        "she'd",
        "she'll",
        "she's",
        "should",
        "shouldn't",
        "so",
        "some",
        "such",
        "than",
        "that",
        "that's",
        "the",
        "their",
        "theirs",
        "them",
        "themselves",
        "then",
        "there",
        "there's",
        "these",
        "they",
        "they'd",
        "they'll",
        "they're",
        "they've",
        "this",
        "those",
        "through",
        "to",
        "too",
        "under",
        "until",
        "up",
        "very",
        "was",
        "wasn't",
        "we",
        "we'd",
        "we'll",
        "we're",
        "we've",
        "were",
        "weren't",
        "what",
        "what's",
        "when",
        "when's",
        "where",
        "where's",
        "which",
        "while",
        "who",
        "who's",
        "whom",
        "why",
        "why's",
        "with",
        "won't",
        "would",
        "wouldn't",
        "you",
        "you'd",
        "you'll",
        "you're",
        "you've",
        "your",
        "yours",
        "yourself",
        "yourselves",
    ]
)

# Apostrophes split tokens (``\w+``), so "don't" becomes "don" and "t"; cover those pieces.
_STOP_TOKENS = frozenset(
    {w for word in STOP_WORDS for w in _TOKEN.findall(word)}
    | {"t", "s", "d", "ll", "re", "ve", "m"}
)


def analyze(text: str) -> list[str]:
    """Analyzed tokens of ``text``, in order, with duplicates."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    tokens = [t for t in _TOKEN.findall(folded) if len(t) <= MAX_TOKEN_LENGTH]
    kept = [t for t in tokens if t not in _STOP_TOKENS]
    return [str(s) for s in _STEMMER.stemWords(kept)]


def term_frequencies(text: str) -> tuple[Counter[str], int]:
    """Term -> frequency, and the total analyzed token count (the BM25 document length)."""
    tokens = analyze(text)
    return Counter(tokens), len(tokens)
