"""CLI import of Telegram Desktop JSON exports."""

from __future__ import annotations

from pathlib import Path

from horizont.adapters.importers.telegram_export import iter_export_chats
from horizont.config import Settings
from horizont.core.models import ImportChat
from horizont.core.usecases.importing import ImportProgress, ImportService
from horizont.runtime import build_runtime


def _matches(chat: ImportChat, flt: str) -> bool:
    value = flt.strip()
    if value.lstrip("-").isdigit():
        return str(chat.chat_id) == value
    return value.lower() in (chat.title or "").lower()


async def run_import(
    settings: Settings,
    *,
    path: Path,
    chat_filter: str | None = None,
    batch_size: int = 64,
    resume: bool = True,
) -> int:
    if not path.exists():
        print(f"Файл не найден: {path}")
        return 1

    runtime = build_runtime(settings)
    try:
        await runtime.state.initialize()
        await runtime.vector_store.ensure_collection()
        service = ImportService(runtime.indexer, runtime.state, batch_size=batch_size)
        matched = 0
        for chat in iter_export_chats(path):
            if chat_filter and not _matches(chat, chat_filter):
                continue
            matched += 1
            print(f"Импорт: {chat.title or '<без названия>'} (chat_id={chat.chat_id})")

            def progress(update: ImportProgress) -> None:
                print(
                    f"\r  обработано: {update.processed}, "
                    f"последний message_id: {update.last_message_id}",
                    end="",
                    flush=True,
                )

            count = await service.import_chat(
                chat,
                file_name=str(path.resolve()),
                resume=resume,
                progress=progress,
            )
            print(f"\n  готово: {count} сообщений")
        if matched == 0:
            print("Подходящих чатов не найдено.")
            return 1
        return 0
    finally:
        await runtime.close()
