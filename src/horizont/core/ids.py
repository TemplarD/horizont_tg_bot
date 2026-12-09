"""Deterministic point IDs.

The same (chat_id, message_id) pair must always map to the same Qdrant point,
so import, userbot backfill and live ingestion are idempotent.
"""

from __future__ import annotations

import hashlib


def point_id(chat_id: int, message_id: int) -> int:
    """Return a stable unsigned 64-bit ID for a Telegram message."""
    digest = hashlib.blake2b(f"{chat_id}:{message_id}".encode(), digest_size=8).digest()
    return int.from_bytes(digest, "big", signed=False)
