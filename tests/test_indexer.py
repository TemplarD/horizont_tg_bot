from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from horizont.adapters.storage.sqlite import SQLiteStateStore
from horizont.core.models import ChatMessage
from horizont.core.usecases.indexing import Indexer, IndexingWorker


class FakeEmbeddings:
    model = "fake"
    dim = 2

    def __init__(self) -> None:
        self.texts: list[str] = []

    async def embed(
        self,
        texts: Sequence[str],
        *,
        kind: str = "passage",
    ) -> list[list[float]]:
        self.texts.extend(texts)
        return [[1.0, 0.0] for _ in texts]

    async def health(self) -> int:
        return self.dim

    async def close(self) -> None:
        return None


class FakeVectorStore:
    def __init__(self) -> None:
        self.messages: list[ChatMessage] = []

    async def upsert(
        self,
        messages: Sequence[ChatMessage],
        vectors: Sequence[Sequence[float]],
    ) -> None:
        assert len(messages) == len(vectors)
        self.messages.extend(messages)


class FailingIndexer:
    def __init__(self) -> None:
        self.calls = 0

    async def index(self, messages: Sequence[ChatMessage]) -> int:
        self.calls += 1
        raise RuntimeError("embedding server is down")


def _message(message_id: int, text: str) -> ChatMessage:
    return ChatMessage(chat_id=1, message_id=message_id, date_ts=1, text=text)


@pytest.mark.asyncio
async def test_indexer_skips_short_and_truncates() -> None:
    embeddings = FakeEmbeddings()
    vectors = FakeVectorStore()
    indexer = Indexer(embeddings, vectors, max_text_chars=5, min_text_len=3)

    count = await indexer.index(
        [
            _message(1, "ok"),
            _message(2, "abcdefghij"),
            _message(3, "long enough"),
        ]
    )

    assert count == 2
    assert embeddings.texts == ["abcde", "long "]
    assert [item.message_id for item in vectors.messages] == [2, 3]


@pytest.mark.asyncio
async def test_indexer_empty_batch() -> None:
    indexer = Indexer(FakeEmbeddings(), FakeVectorStore())
    assert await indexer.index([]) == 0


@pytest.mark.asyncio
async def test_worker_processes_batch(tmp_path: Path) -> None:
    state = SQLiteStateStore(tmp_path / "state.db")
    await state.initialize()
    await state.enqueue(_message(1, "hello world"))

    embeddings = FakeEmbeddings()
    indexer = Indexer(embeddings, FakeVectorStore())
    worker = IndexingWorker(state, indexer, batch_size=10, poll_interval=0.1)

    assert await worker.process_once() == 1
    assert await state.pending_count() == 0
    assert embeddings.texts == ["hello world"]
    await state.close()


@pytest.mark.asyncio
async def test_worker_fails_batch(tmp_path: Path) -> None:
    state = SQLiteStateStore(tmp_path / "state.db")
    await state.initialize()
    await state.enqueue(_message(1, "hello world"))

    failing = FailingIndexer()
    worker = IndexingWorker(
        state,
        failing,  # type: ignore[arg-type]
        batch_size=10,
        poll_interval=0.1,
        max_attempts=1,
    )

    assert await worker.process_once() == 0
    assert failing.calls == 1
    assert await state.pending_count() == 0  # marked failed, not pending
    await state.close()
