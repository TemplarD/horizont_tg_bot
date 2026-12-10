"""Userbot login and read-only history backfill CLI."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from horizont.config import Settings
from horizont.core.models import ChatMessage
from horizont.core.usecases.indexing import Indexer
from horizont.runtime import build_runtime


async def run_userbot_login(settings: Settings) -> int:
    if not settings.userbot_enabled:
        print("USERBOT_ENABLED=false — сначала включи userbot в .env.")
        return 1
    if not settings.telegram_api_id or not settings.telegram_api_hash.get_secret_value():
        print("Заполни TELEGRAM_API_ID и TELEGRAM_API_HASH (my.telegram.org).")
        return 1

    from telethon import TelegramClient

    session_path = Path(settings.userbot_session_path)
    session_path.parent.mkdir(parents=True, exist_ok=True)
    client = TelegramClient(
        str(session_path),
        int(settings.telegram_api_id),
        settings.telegram_api_hash.get_secret_value(),
    )
    try:
        await client.start()
        me = await client.get_me()
        username = getattr(me, "username", None) or getattr(me, "id", "?")
        print(f"Userbot сессия готова: @{username}")
        print(f"Session: {session_path} (секрет, в git не коммитить)")
    finally:
        await client.disconnect()
    return 0


def _since_ts(value: str | None) -> int | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return int(parsed.timestamp())


async def run_userbot_backfill(
    settings: Settings,
    *,
    chat: str,
    limit: int | None = None,
    since: str | None = None,
) -> int:
    from horizont.adapters.userbot.telethon import TelethonHistory

    runtime = build_runtime(settings)
    try:
        await runtime.state.initialize()
        await runtime.vector_store.ensure_collection()
        async with TelethonHistory(settings) as history:
            entity, chat_id, title = await history.resolve(chat)
            file_name = f"userbot:{chat}"
            job = await runtime.state.find_resumable_job(file_name, chat_id)
            if job is None:
                job_id = await runtime.state.create_import_job(file_name, chat_id)
                processed = 0
                last_message_id = 0
            else:
                job_id = job.id
                processed = job.processed
                last_message_id = job.last_message_id or 0

            indexer = Indexer(
                runtime.embeddings,
                runtime.vector_store,
                max_text_chars=settings.max_text_chars,
                min_text_len=settings.min_text_len,
            )
            batch: list[ChatMessage] = []

            async def flush() -> None:
                nonlocal processed, last_message_id
                if not batch:
                    return
                await indexer.index(batch)
                last_message_id = batch[-1].message_id
                processed += len(batch)
                await runtime.state.update_import_job(
                    job_id,
                    processed=processed,
                    last_message_id=last_message_id,
                )
                print(
                    f"\r  {processed} сообщений, последний id: {last_message_id}",
                    end="",
                    flush=True,
                )
                batch.clear()

            print(f"Userbot backfill: {title} ({chat_id})")
            try:
                async for message in history.iter_messages(
                    entity,
                    since_ts=_since_ts(since),
                    limit=limit,
                ):
                    if last_message_id and message.message_id <= last_message_id:
                        continue
                    batch.append(message)
                    if len(batch) >= settings.index_batch_size:
                        await flush()
                await flush()
            except Exception as exc:
                await runtime.state.finish_import_job(
                    job_id,
                    "failed",
                    f"{type(exc).__name__}: {exc}",
                )
                raise
            await runtime.state.finish_import_job(job_id, "done")
            print(f"\nГотово: {processed} сообщений")
        return 0
    finally:
        await runtime.close()
