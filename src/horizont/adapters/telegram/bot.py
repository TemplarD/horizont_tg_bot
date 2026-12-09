"""Telegram transport adapter (aiogram 3).

The bot layer is intentionally thin: commands call use cases, but formatting
and transport details live here so other projects can reuse the core.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from typing import TYPE_CHECKING

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.filters import Command
from aiogram.types import ChatMemberAdministrator, ChatMemberOwner, Message

from horizont import __version__
from horizont.adapters.telegram.convert import message_to_chat_message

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
            "/stats — что проиндексировано (админ чата)\n\n"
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
