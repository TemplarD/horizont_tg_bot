from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from pathlib import Path

import pytest

from horizont.adapters.storage.sqlite import SQLiteStateStore
from horizont.core.models import ChatMessage, ImportChat
from horizont.core.usecases.importing import ImportService
from horizont.core.usecases.indexing import Indexer


class FakeEmbeddings:
    model = "fake"
    dim = 2

    def __init__(self) -> None:
        self.calls = 0

    async def embed(
        self,
        texts: Sequence[str],
        *,
        kind: str = "passage",
    ) -> list[list[float]]:
        self.calls += 1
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
        self.messages.extend(messages)


def _chat() -> ImportChat:
    messages = [
        ChatMessage(chat_id=1, message_id=1, date_ts=1, text="first message"),
        ChatMessage(chat_id=1, message_id=2, date_ts=2, text="second message"),
        ChatMessage(chat_id=1, message_id=3, date_ts=3, text="third message"),
    ]
    return ImportChat(
        chat_id=1,
        title="Test",
        chat_type="private_supergroup",
        username=None,
        messages=messages,
    )


@pytest.mark.asyncio
async def test_import_chat_creates_done_job(tmp_path: Path) -> None:
    state = SQLiteStateStore(tmp_path / "state.db")
    await state.initialize()
    vectors = FakeVectorStore()
    service = ImportService(
        Indexer(FakeEmbeddings(), vectors),
        state,
        batch_size=2,
    )

    count = await service.import_chat(_chat(), file_name="fixture.json", resume=False)
    assert count == 3
    assert len(vectors.messages) == 3

    with sqlite3.connect(tmp_path / "state.db") as db:
        statuses = [row[0] for row in db.execute("SELECT status FROM import_jobs")]
    assert statuses == ["done"]
    await state.close()


@pytest.mark.asyncio
async def test_import_resumes_from_last_message(tmp_path: Path) -> None:
    state = SQLiteStateStore(tmp_path / "state.db")
    await state.initialize()
    job_id = await state.create_import_job("fixture.json", 1)
    await state.update_import_job(job_id, processed=1, last_message_id=1)

    vectors = FakeVectorStore()
    service = ImportService(
        Indexer(FakeEmbeddings(), vectors),
        state,
        batch_size=2,
    )
    count = await service.import_chat(_chat(), file_name="fixture.json", resume=True)

    # processed is cumulative across the resumed job; only messages 2 and 3
    # were embedded in this pass.
    assert count == 3
    assert [message.message_id for message in vectors.messages] == [2, 3]

    with sqlite3.connect(tmp_path / "state.db") as db:
        processed, status = db.execute(
            "SELECT processed, status FROM import_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
    assert processed == 3
    assert status == "done"
    await state.close()
