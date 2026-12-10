"""Ports (Protocols) that every adapter implements.

Use cases depend on these protocols, never on concrete libraries, which keeps
the core portable to other bots and transports.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from typing import Literal, Protocol, runtime_checkable

from .models import ChatMessage, ChatRef, ImportJob, SearchFilter, SearchHit


@runtime_checkable
class EmbeddingProvider(Protocol):
    model: str
    dim: int

    async def embed(
        self,
        texts: Sequence[str],
        *,
        kind: Literal["passage", "query"] = "passage",
    ) -> list[list[float]]: ...

    async def health(self) -> int:
        """Return the embedding dimension of a test vector."""
        ...

    async def close(self) -> None: ...


@runtime_checkable
class LLMProvider(Protocol):
    model: str

    async def chat(
        self,
        messages: Sequence[dict[str, str]],
        *,
        temperature: float = 0.1,
        max_tokens: int | None = None,
    ) -> str: ...

    async def health(self) -> str:
        """Return a short model reply for diagnostics."""
        ...

    async def close(self) -> None: ...


@runtime_checkable
class VectorStore(Protocol):
    async def ensure_collection(self) -> None: ...

    async def upsert(
        self,
        messages: Sequence[ChatMessage],
        vectors: Sequence[Sequence[float]],
    ) -> None: ...

    async def search(
        self,
        vector: Sequence[float],
        *,
        limit: int,
        filters: SearchFilter | None = None,
    ) -> list[SearchHit]: ...

    async def delete_chat(self, chat_id: int) -> None: ...

    async def count(self, chat_id: int | None = None) -> int: ...

    async def health(self) -> str: ...

    async def close(self) -> None: ...


@runtime_checkable
class StateStore(Protocol):
    """Queue and chat state; SQLite is the default, Postgres is a later adapter."""

    async def initialize(self) -> None: ...

    async def register_chat(
        self,
        chat_id: int,
        title: str,
        chat_type: str,
        added_by: int | None = None,
    ) -> None: ...

    async def enqueue(self, message: ChatMessage) -> None: ...

    async def claim_batch(self, limit: int) -> list[ChatMessage]: ...

    async def complete(self, chat_id: int, message_id: int) -> None: ...

    async def fail(
        self,
        chat_id: int,
        message_id: int,
        error: str,
        max_attempts: int,
    ) -> None: ...

    async def pending_count(self, chat_id: int | None = None) -> int: ...

    async def create_import_job(self, file_name: str, chat_id: int | None) -> int: ...

    async def find_resumable_job(
        self,
        file_name: str,
        chat_id: int | None,
    ) -> ImportJob | None: ...

    async def update_import_job(
        self,
        job_id: int,
        *,
        processed: int,
        last_message_id: int | None,
    ) -> None: ...

    async def finish_import_job(
        self,
        job_id: int,
        status: str,
        error: str | None = None,
    ) -> None: ...

    async def close(self) -> None: ...


@runtime_checkable
class HistoryProvider(Protocol):
    """Backfill source (export file or userbot)."""

    async def iter_messages(
        self,
        chat: ChatRef,
        *,
        since_ts: int | None = None,
    ) -> AsyncIterator[ChatMessage]: ...
