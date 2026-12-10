"""Telegram transport adapter (aiogram 3).

The bot layer is intentionally thin: commands call use cases, but formatting
and transport details live here so other projects can reuse the core.
"""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.filters import Command
from aiogram.types import ChatMemberAdministrator, ChatMemberOwner, Message

from horizont import __version__
from horizont.adapters.importers.telegram_export import iter_export_chats
from horizont.adapters.telegram.convert import message_to_chat_message
from horizont.core.usecases.importing import ImportProgress, ImportService

if TYPE_CHECKING:
    from horizont.config import Settings
    from horizont.runtime import Runtime

log = logging.getLogger(__name__)

GROUP_TYPES = {"group", "supergroup"}


async def _is_chat_admin(message: Message, runtime: Runtime) -> bool:
    user = message.from_user
    if user is None:
        return False
    if user.id in runtime.settings.admin_id_list:
        return True
    if message.chat.type not in GROUP_TYPES:
        return False
    try:
        member = await message.bot.get_chat_member(message.chat.id, user.id)
    except Exception:  # noqa: BLE001 - permissions are best-effort
        return False
    return isinstance(member, (ChatMemberOwner, ChatMemberAdministrator))


async def _safe_edit(message: Message, text: str) -> None:
    with suppress(Exception):
        await message.edit_text(text)


async def _run_import_task(
    *,
    runtime: Runtime,
    path: Path,
    chat_filter: str | None,
    status: Message,
) -> None:
    service = ImportService(
        runtime.indexer,
        runtime.state,
        batch_size=runtime.settings.index_batch_size,
    )
    reporting = True
    last_report = 0.0
    report_tasks: set[asyncio.Task[None]] = set()

    def report(text: str) -> None:
        nonlocal last_report
        if not reporting:
            return
        now = time.monotonic()
        if now - last_report < 2.0:
            return
        last_report = now
        task = asyncio.create_task(_safe_edit(status, text))
        report_tasks.add(task)
        task.add_done_callback(report_tasks.discard)

    try:
        matched = 0
        total = 0
        for chat in iter_export_chats(path):
            if chat_filter and str(chat.chat_id) != chat_filter:
                continue
            matched += 1
            title = chat.title or str(chat.chat_id)
            report(f"Импорт: {title}...")

            def progress(update: ImportProgress, _title: str = title) -> None:
                report(f"Импорт: {_title} — {update.processed} сообщений")

            total += await service.import_chat(
                chat,
                file_name=str(path.resolve()),
                progress=progress,
            )

        reporting = False
        if report_tasks:
            await asyncio.gather(*report_tasks, return_exceptions=True)
        if matched == 0:
            await _safe_edit(status, "В файле не найден этот чат.")
            return
        await _safe_edit(status, f"Импорт завершён: {total} сообщений.")
    except Exception as exc:
        reporting = False
        if report_tasks:
            await asyncio.gather(*report_tasks, return_exceptions=True)
        log.exception("import failed")
        await _safe_edit(status, f"Импорт не удался: {type(exc).__name__}: {exc}")
    finally:
        reporting = False
        path.unlink(missing_ok=True)


def build_router(runtime: Runtime) -> Router:
    router = Router(name="base")

    @router.message(Command("ping"))
    async def ping_handler(message: Message) -> None:
        await message.answer(f"pong · Horizont {__version__}")

    @router.message(Command("version"))
    async def version_handler(message: Message) -> None:
        await message.answer(f"Horizont {__version__}")

    @router.message(Command("start", "help"))
    async def help_handler(message: Message) -> None:
        await message.answer(
            "Horizont — смысловой поиск по сообщениям чата.\n\n"
            "Пока доступно:\n"
            "/ping — проверка живости\n"
            "/version — версия\n"
            "/stats — что проиндексировано (админ чата)\n"
            "/import — загрузить result.json (админ чата)\n\n"
            "Дальше: /search, /top, /digest."
        )

    @router.message(Command("stats"))
    async def stats_handler(message: Message) -> None:
        if not await _is_chat_admin(message, runtime):
            await message.answer("Статистика доступна администратору чата.")
            return
        try:
            total = await runtime.vector_store.count()
            chat_total = await runtime.vector_store.count(message.chat.id)
            pending = await runtime.state.pending_count(message.chat.id)
        except Exception:  # noqa: BLE001 - report, do not crash the bot
            log.exception("stats failed")
            await message.answer("Статистика недоступна: Qdrant или очередь не отвечают.")
            return
        await message.answer(
            f"В базе: {total} сообщений (этот чат: {chat_total})\n"
            f"В очереди: {pending}\n"
            f"Модель: {runtime.settings.embeddings_model} "
            f"({runtime.settings.embeddings_dim}d)"
        )

    @router.message(Command("import"))
    async def import_command(message: Message) -> None:
        if not await _is_chat_admin(message, runtime):
            await message.answer("Импорт доступен администратору чата.")
            return
        await message.answer(
            "Отправь JSON-экспорт Telegram Desktop (`result.json`) документом. "
            f"Лимит: {runtime.settings.import_max_file_mb} МБ."
        )

    @router.message(F.document.file_name.endswith(".json"))
    async def import_document(message: Message) -> None:
        document = message.document
        if document is None:
            return
        if not await _is_chat_admin(message, runtime):
            await message.answer("Импорт доступен администратору чата.")
            return

        limit = runtime.settings.import_max_file_mb * 1024 * 1024
        if (document.file_size or 0) > limit:
            await message.answer(
                f"Файл больше {runtime.settings.import_max_file_mb} МБ. "
                "Большие экспорты загрузи через CLI: `horizont import --file ...`."
            )
            return

        imports_dir = runtime.settings.data_dir / "imports"
        imports_dir.mkdir(parents=True, exist_ok=True)
        path = imports_dir / f"import_{message.chat.id}_{document.file_unique_id}.json"
        status = await message.answer("Скачиваю файл...")
        try:
            await message.bot.download(document, destination=path)
        except Exception:  # noqa: BLE001
            log.exception("import download failed")
            await status.edit_text("Не удалось скачать файл.")
            return

        await status.edit_text("Импорт начался...")
        chat_filter = str(message.chat.id) if message.chat.type in GROUP_TYPES else None
        asyncio.create_task(
            _run_import_task(
                runtime=runtime,
                path=path,
                chat_filter=chat_filter,
                status=status,
            ),
            name="horizont-import",
        )

    @router.message(F.chat.type.in_(GROUP_TYPES))
    async def ingest_handler(message: Message) -> None:
        if not runtime.settings.index_enabled:
            return
        if message.text and message.text.startswith("/"):
            return
        domain_message = message_to_chat_message(message)
        if domain_message is None:
            return
        try:
            await runtime.state.register_chat(
                chat_id=message.chat.id,
                title=message.chat.title or "",
                chat_type=message.chat.type,
                added_by=message.from_user.id if message.from_user else None,
            )
            await runtime.state.enqueue(domain_message)
        except Exception:  # noqa: BLE001 - never break the chat on a queue error
            log.exception(
                "failed to enqueue message %s/%s",
                message.chat.id,
                message.message_id,
            )

    @router.edited_message(F.chat.type.in_(GROUP_TYPES))
    async def edited_handler(message: Message) -> None:
        if not runtime.settings.index_enabled:
            return
        domain_message = message_to_chat_message(message)
        if domain_message is None:
            return
        try:
            await runtime.state.enqueue(domain_message)
        except Exception:  # noqa: BLE001
            log.exception(
                "failed to enqueue edited message %s/%s",
                message.chat.id,
                message.message_id,
            )

    return router


def build_bot(token: str, proxy: str = "") -> Bot:
    session = AiohttpSession(proxy=proxy or None)
    return Bot(token=token, session=session)


async def run_bot(settings: Settings) -> None:
    from horizont.runtime import build_runtime

    if not settings.token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is empty; fill .env before starting the bot")

    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    runtime = build_runtime(settings)
    await runtime.state.initialize()

    try:
        await runtime.vector_store.ensure_collection()
    except Exception:  # noqa: BLE001 - /ping must survive a missing Qdrant
        log.exception("could not ensure the Qdrant collection; indexing will retry")

    bot = build_bot(settings.token, settings.telegram_proxy)
    dispatcher = Dispatcher()
    dispatcher.include_router(build_router(runtime))
    worker_task: asyncio.Task[None] | None = None

    try:
        me = await bot.get_me()
        log.info("Starting Horizont %s as @%s", __version__, me.username)
        if settings.index_enabled:
            worker_task = asyncio.create_task(
                runtime.indexing_worker.run(),
                name="horizont-indexing-worker",
            )
        await dispatcher.start_polling(
            bot,
            allowed_updates=dispatcher.resolve_used_update_types(),
        )
    finally:
        if worker_task is not None:
            worker_task.cancel()
            with suppress(asyncio.CancelledError):
                await worker_task
        await bot.session.close()
        await runtime.close()
