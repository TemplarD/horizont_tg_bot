"""Text helpers independent of any model or transport."""

from __future__ import annotations

import hashlib
import re

_WHITESPACE = re.compile(r"\s+")


def normalize_text(text: str) -> str:
    """Collapse whitespace and drop NULs while preserving the language."""
    return _WHITESPACE.sub(" ", text.replace("\x00", " ")).strip()


def prepare_for_embedding(text: str, *, max_chars: int = 4000) -> str:
    normalized = normalize_text(text)
    if max_chars > 0:
        return normalized[:max_chars]
    return normalized


def text_hash(text: str) -> str:
    """Stable hash of normalized text; used to skip unchanged messages."""
    return hashlib.blake2b(normalize_text(text).encode(), digest_size=16).hexdigest()
