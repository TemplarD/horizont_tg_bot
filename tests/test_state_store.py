from __future__ import annotations

from pathlib import Path

import pytest

from horizont.adapters.storage.sqlite import SQLiteStateStore
from horizont.core.models import ChatMessage


def _message(message_id: int, chat_id: int = 1) -> ChatMessage:
    return ChatMessage(
        chat_id=chat_id,
        message_id=message_id,
        date_ts=1,
        text=f"message {message_id}",
    )


@pytest.mark.asyncio
async def test_enqueue_claim_complete(tmp_path: Path) -> None:
    store = SQLiteStateStore(tmp_path / "state.db")
    await store.initialize()
    await store.register_chat(1, "Test chat", "supergroup", 42)
    await store.enqueue(_message(1))
    await store.enqueue(_message(2))

    assert await store.pending_count() == 2
    batch = await store.claim_batch(10)
    assert {item.message_id for item in batch} == {1, 2}
    assert await store.pending_count() == 2  # processing is still pending

    await store.complete(1, 1)
    await store.complete(1, 2)
    assert await store.pending_count() == 0
    assert await store.claim_batch(10) == []
    await store.close()


@pytest.mark.asyncio
async def test_fail_requeues_then_marks_failed(tmp_path: Path) -> None:
    store = SQLiteStateStore(tmp_path / "state.db")
    await store.initialize()
    await store.enqueue(_message(1))

    batch = await store.claim_batch(10)
    assert len(batch) == 1
    await store.fail(1, 1, "boom", max_attempts=2)
    assert await store.pending_count() == 1

    batch = await store.claim_batch(10)
    assert len(batch) == 1
    await store.fail(1, 1, "boom again", max_attempts=2)
    assert await store.pending_count() == 0
    assert await store.claim_batch(10) == []
    await store.close()


@pytest.mark.asyncio
async def test_restart_resets_processing(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    store = SQLiteStateStore(path)
    await store.initialize()
    await store.enqueue(_message(7))
    assert len(await store.claim_batch(10)) == 1
    await store.close()

    store = SQLiteStateStore(path)
    await store.initialize()
    batch = await store.claim_batch(10)
    assert [item.message_id for item in batch] == [7]
    await store.complete(1, 7)
    await store.close()


@pytest.mark.asyncio
async def test_enqueue_upserts_edited_message(tmp_path: Path) -> None:
    store = SQLiteStateStore(tmp_path / "state.db")
    await store.initialize()
    await store.enqueue(_message(1))
    edited = _message(1)
    edited.text = "edited text"
    await store.enqueue(edited)

    batch = await store.claim_batch(10)
    assert len(batch) == 1
    assert batch[0].text == "edited text"
    await store.close()
