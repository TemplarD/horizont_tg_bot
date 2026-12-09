"""Indexing use case and queue worker.

The use case depends only on ports; it has no idea whether embeddings come
from llama.cpp or a cloud API, or whether vectors live in Qdrant or another
store.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence

from horizont.core.models import ChatMessage
from horizont.core.ports import EmbeddingProvider, StateStore, VectorStore
from horizont.core.text import prepare_for_embedding

log = logging.getLogger(__name__)


class Indexer:
    def __init__(
        self,
        embeddings: EmbeddingProvider,
        vector_store: VectorStore,
        *,
        max_text_chars: int = 4000,
        min_text_len: int = 3,
    ) -> None:
        self.embeddings = embeddings
        self.vector_store = vector_store
        self.max_text_chars = max_text_chars
        self.min_text_len = min_text_len

    async def index(self, messages: Sequence[ChatMessage]) -> int:
        prepared: list[tuple[ChatMessage, str]] = []
        for message in messages:
            text = prepare_for_embedding(message.text, max_chars=self.max_text_chars)
            if len(text) < self.min_text_len:
                continue
            prepared.append((message, text))

        if not prepared:
            return 0

        vectors = await self.embeddings.embed([text for _, text in prepared])
        await self.vector_store.upsert([message for message, _ in prepared], vectors)
        return len(prepared)


class IndexingWorker:
    def __init__(
        self,
        state: StateStore,
        indexer: Indexer,
        *,
        batch_size: int = 32,
        poll_interval: float = 2.0,
        max_attempts: int = 3,
    ) -> None:
        self.state = state
        self.indexer = indexer
        self.batch_size = max(1, batch_size)
        self.poll_interval = max(0.1, poll_interval)
        self.max_attempts = max(1, max_attempts)

    async def process_once(self) -> int:
        batch = await self.state.claim_batch(self.batch_size)
        if not batch:
            return 0

        try:
            await self.indexer.index(batch)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - the queue is the boundary
            log.exception("indexing batch failed (%d messages)", len(batch))
            for message in batch:
                await self.state.fail(
                    message.chat_id,
                    message.message_id,
                    f"{type(exc).__name__}: {exc}",
                    self.max_attempts,
                )
            return 0

        for message in batch:
            await self.state.complete(message.chat_id, message.message_id)
        return len(batch)

    async def run(self, stop_event: asyncio.Event | None = None) -> None:
        while True:
            if stop_event is not None and stop_event.is_set():
                return
            processed = await self.process_once()
            if processed == 0:
                await asyncio.sleep(self.poll_interval)
