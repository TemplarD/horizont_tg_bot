"""Telegram transport adapter (aiogram 3).

The bot layer is intentionally thin: commands call use cases, but formatting
and transport details live here so other projects can reuse the core.
"""

from __future__ import annotations

import asyncio
import html
import logging
import shlex
import time
from contextlib import suppress
from datetime import UTC, date, datetime
from datetime import time as dt_time
from pathlib import Path
from typing import TYPE_CHECKING

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.filters import Command
from aiogram.types import (
    ChatMemberAdministrator,
    ChatMemberOwner,
    InlineQuery,
    InlineQueryResultArticle,
    InputTextMessageContent,
    Message,
)

from horizont import __version__
from horizont.adapters.importers.telegram_export import iter_export_chats
from horizont.adapters.telegram.convert import message_to_chat_message
from horizont.core.models import SearchHit
from horizont.core.usecases.importing import ImportProgress, ImportService
from horizont.core.usecases.searching import SearchResult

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


def _clip(text: str, limit: int) -> str:
    compact = " ".join(text.split())
    if len(compact) <= limit:
        return compact
    return compact[: limit - 1].rstrip() + "…"


def _parse_date(value: str) -> int:
    parsed = date.fromisoformat(value)
    return int(datetime.combine(parsed, dt_time.min, tzinfo=UTC).timestamp())


def _parse_search_args(
    raw: str,
    default_limit: int,
) -> tuple[str, int, int | None, int | None]:
    """Parse /search flags without forcing users to quote natural language."""
    try:
        tokens = shlex.split(raw)
    except ValueError:
        tokens = raw.split()

    query_parts: list[str] = []
    limit = default_limit
    date_from: int | None = None
    date_to: int | None = None
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token.startswith("--") and "=" in token:
            name, value = token[2:].split("=", 1)
        elif token.startswith("--") and index + 1 < len(tokens):
            name, value = token[2:], tokens[index + 1]
            index += 1
        else:
            query_parts.append(token)
            index += 1
            continue

        if name == "limit":
            try:
                limit = max(1, min(20, int(value)))
            except ValueError as exc:
                raise ValueError("--limit должен быть числом от 1 до 20") from exc
        elif name == "after":
            try:
                date_from = _parse_date(value)
            except ValueError as exc:
                raise ValueError("--after должен быть датой YYYY-MM-DD") from exc
        elif name == "before":
            try:
                date_to = _parse_date(value)
            except ValueError as exc:
                raise ValueError("--before должен быть датой YYYY-MM-DD") from exc
        else:
            query_parts.append(token)
        index += 1

    return " ".join(query_parts).strip(), limit, date_from, date_to


async def _has_search_access(message: Message, runtime: Runtime) -> bool:
    user = message.from_user
    if user is None:
        return False
    if user.id in runtime.settings.admin_id_list:
        return True
    policy = runtime.settings.search_access_default
    if policy == "all":
        return True
    if policy == "whitelist":
        return user.id in runtime.settings.search_whitelist_id_list
    return await _is_chat_admin(message, runtime)


def _has_inline_access(user_id: int, runtime: Runtime) -> bool:
    if user_id in runtime.settings.admin_id_list:
        return True
    policy = runtime.settings.inline_access_default
    if policy == "off":
        return False
    if policy == "all":
        return True
    return user_id in runtime.settings.inline_whitelist_id_list


def _format_hit(index: int, hit: SearchHit) -> str:
    message = hit.message
    author = html.escape(message.author_name or message.author_id)
    header = f"<b>{index}. {author}</b>"
    if message.date_ts:
        when = datetime.fromtimestamp(message.date_ts, tz=UTC).strftime("%d.%m.%Y")
        header += f" · {when}"
    header += f" · <code>{hit.score:.2f}</code>"
    body = html.escape(_clip(message.text, 280))
    block = f"{header}\n{body}"
    if message.permalink:
        href = html.escape(message.permalink, quote=True)
        block += f' · <a href="{href}">открыть</a>'
    return block


def _format_search_results(result: SearchResult, max_chars: int = 3900) -> str:
    query = html.escape(_clip(result.query, 80))
    header = (
        f"🔎 <b>{query}</b>\n"
        f"<code>{len(result.hits)} из {result.scanned} · {result.took_ms} мс</code>"
    )
    blocks: list[str] = []
    for index, hit in enumerate(result.hits, start=1):
        block = _format_hit(index, hit)
        candidate = "\n\n".join([header, *blocks, block])
        if len(candidate) > max_chars:
            break
        blocks.append(block)
    return "\n\n".join([header, *blocks]) if blocks else header


def _format_inline_message(hit: SearchHit) -> str:
    message = hit.message
    author = html.escape(message.author_name or message.author_id)
    when = (
        datetime.fromtimestamp(message.date_ts, tz=UTC).strftime("%d.%m.%Y")
        if message.date_ts
        else ""
    )
    header = f"<b>{author}</b>"
    if when:
        header += f" · {when}"
    body = html.escape(_clip(message.text, 600))
    text = f"{header}\n\n{body}\n\n<code>score {hit.score:.2f}</code>"
    if message.permalink:
        href = html.escape(message.permalink, quote=True)
        text += f'\n<a href="{href}">Открыть сообщение</a>'
    return text[:4000]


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
            "/import — загрузить result.json (админ чата)\n"
            "/search <промт> — смысловой поиск\n"
            "/settings — текущие права (админ)\n"
            "Inline: @Horizont_TGBot <промт> — если включён в BotFather.\n\n"
            "Дальше: /top, /digest."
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

    @router.message(Command("settings"))
    async def settings_handler(message: Message) -> None:
        if not await _is_chat_admin(message, runtime):
            await message.answer("Настройки доступны администратору чата.")
            return
        settings = runtime.settings
        await message.answer(
            f"Поиск: {settings.search_access_default}\n"
            f"Inline: {settings.inline_access_default}\n"
            f"Результатов: {settings.search_results}, кандидатов: {settings.search_top_n}, "
            f"min score: {settings.search_min_score}"
        )

    @router.message(Command("search"))
    async def search_handler(message: Message) -> None:
        user = message.from_user
        if user is None:
            return
        if not await _has_search_access(message, runtime):
            await message.answer(
                "Смысловой поиск сейчас доступен по настройке доступа "
                f"`{runtime.settings.search_access_default}`."
            )
            return
        if message.chat.type not in GROUP_TYPES and user.id not in runtime.settings.admin_id_list:
            await message.answer(
                "В личке поиск доступен только глобальному админу; добавь бота в группу."
            )
            return

        raw = (message.text or "").partition(" ")[2].strip()
        if not raw:
            await message.answer(
                "Напиши: /search <что искать> "
                "[--after YYYY-MM-DD] [--before YYYY-MM-DD] [--limit N]"
            )
            return

        try:
            query, limit, date_from, date_to = _parse_search_args(
                raw,
                runtime.settings.search_results,
            )
        except ValueError as exc:
            await message.answer(str(exc))
            return
        if not query:
            await message.answer("Пустой запрос: добавь текст после /search.")
            return

        scope = message.chat.id if message.chat.type in GROUP_TYPES else None
        try:
            result = await runtime.search.search(
                query,
                chat_id=scope,
                limit=limit,
                date_from=date_from,
                date_to=date_to,
            )
        except Exception:  # noqa: BLE001 - Qdrant/embeddings may be down
            log.exception("search failed")
            await message.answer("Поиск не удался: Qdrant или эмбеддинги не отвечают.")
            return

        if not result.hits:
            await message.answer(
                f"Ничего не нашла по «{_clip(query, 100)}».\n"
                "Проверь /stats — возможно, история ещё не проиндексирована."
            )
            return
        await message.answer(
            _format_search_results(result),
            parse_mode="HTML",
            disable_web_page_preview=True,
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

    @router.inline_query()
    async def inline_handler(query: InlineQuery) -> None:
        if not _has_inline_access(query.from_user.id, runtime):
            await query.answer([], cache_time=0, is_personal=True)
            return
        text = query.query.strip()
        if len(text) < 2:
            await query.answer([], cache_time=0, is_personal=True)
            return
        try:
            result = await runtime.search.search(text, chat_id=None, limit=8)
        except Exception:  # noqa: BLE001 - inline must never throw at the user
            log.exception("inline search failed")
            await query.answer([], cache_time=0, is_personal=True)
            return

        items: list[InlineQueryResultArticle] = []
        for hit in result.hits:
            message = hit.message
            author = message.author_name or message.author_id
            when = (
                datetime.fromtimestamp(message.date_ts, tz=UTC).strftime("%d.%m.%Y")
                if message.date_ts
                else ""
            )
            title = f"{author} · {when}".strip(" ·")
            items.append(
                InlineQueryResultArticle(
                    id=f"{message.chat_id}:{message.message_id}",
                    title=title[:100],
                    description=_clip(message.text, 120),
                    input_message_content=InputTextMessageContent(
                        message_text=_format_inline_message(hit),
                        parse_mode="HTML",
                        disable_web_page_preview=True,
                    ),
                )
            )
        await query.answer(items, cache_time=0, is_personal=True)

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
