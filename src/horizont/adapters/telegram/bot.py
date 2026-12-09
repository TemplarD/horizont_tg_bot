"""Telegram transport adapter (aiogram 3).

The bot layer is intentionally thin: commands call use cases, but formatting
and transport details live here so other projects can reuse the core.
"""

from __future__ import annotations

import logging

from aiogram import Bot, Dispatcher, Router
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.filters import Command
from aiogram.types import Message

from horizont import __version__

log = logging.getLogger(__name__)


def build_router() -> Router:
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
            "/version — версия\n\n"
            "Дальше: /search, /top, /digest, /stats."
        )

    return router


def build_bot(token: str, proxy: str = "") -> Bot:
    session = AiohttpSession(proxy=proxy or None)
    return Bot(token=token, session=session)


async def run_bot(settings) -> None:
    from horizont.runtime import build_runtime

    if not settings.token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is empty; fill .env before starting the bot")

    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    runtime = build_runtime(settings)
    bot = build_bot(settings.token, settings.telegram_proxy)
    dispatcher = Dispatcher()
    dispatcher.include_router(build_router())

    try:
        me = await bot.get_me()
        log.info("Starting Horizont %s as @%s", __version__, me.username)
        await dispatcher.start_polling(
            bot,
            allowed_updates=dispatcher.resolve_used_update_types(),
        )
    finally:
        await bot.session.close()
        await runtime.close()
