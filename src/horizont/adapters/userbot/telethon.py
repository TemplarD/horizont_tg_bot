"""Read-only Telethon history provider.

Telethon is imported lazily so the base package still works without the
`userbot` extra. This provider never sends messages: it only reads history.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from horizont.config import Settings
from horizont.core.models import ChatMessage


def _date_ts(message: Any) -> int:
    date = getattr(message, "date", None)
    if isinstance(date, datetime):
        if date.tzinfo is None:
            date = date.replace(tzinfo=UTC)
        return int(date.timestamp())
    return 0


def _permalink(chat_id: int, username: str | None, message_id: int) -> str | None:
    if username:
        return f"https://t.me/{username}/{message_id}"
    text_id = str(chat_id)
    if text_id.startswith("-100"):
        return f"https://t.me/c/{text_id[4:]}/{message_id}"
    return None


def telethon_message_to_domain(message: Any, chat: Any) -> ChatMessage | None:
    """Convert a Telethon message to the transport-independent model."""
    if getattr(message, "action", None) is not None:
        return None
    text = (getattr(message, "text", None) or getattr(message, "message", None) or "").strip()
    if not text:
        return None

    chat_id = int(getattr(message, "chat_id", 0))
    message_id = int(getattr(message, "id", 0))
    if chat_id == 0 or message_id <= 0:
        return None

    sender_id = getattr(message, "sender_id", None)
    if getattr(message, "post", False) or sender_id is None:
        author_id = f"channel:{chat_id}"
    else:
        author_id = f"user:{sender_id}"

    sender = getattr(message, "sender", None)
    author_name = ""
    if getattr(message, "post", False):
        author_name = str(getattr(message, "post_author", "") or "")
    elif sender is not None:
        author_name = str(getattr(sender, "name", "") or "")
    if not author_name:
        author_name = str(getattr(message, "post_author", "") or "")

    username = getattr(chat, "username", None)
    reply_to = getattr(message, "reply_to_msg_id", None)
    return ChatMessage(
        chat_id=chat_id,
        message_id=message_id,
        date_ts=_date_ts(message),
        text=text,
        author_id=author_id,
        author_name=author_name,
        source="userbot",
        reply_to=int(reply_to) if reply_to is not None else None,
        permalink=_permalink(chat_id, username, message_id),
    )


class TelethonHistory:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client: Any = None

    async def __aenter__(self) -> TelethonHistory:
        if not self.settings.userbot_enabled:
            raise RuntimeError("USERBOT_ENABLED=false; enable it explicitly in .env")
        if (
            not self.settings.telegram_api_id
            or not self.settings.telegram_api_hash.get_secret_value()
        ):
            raise RuntimeError(
                "TELEGRAM_API_ID/TELEGRAM_API_HASH are empty; get them at my.telegram.org"
            )

        from telethon import TelegramClient

        session_path = Path(self.settings.userbot_session_path)
        session_path.parent.mkdir(parents=True, exist_ok=True)
        self._client = TelegramClient(
            str(session_path),
            int(self.settings.telegram_api_id),
            self.settings.telegram_api_hash.get_secret_value(),
            flood_sleep_threshold=300,
        )
        await self._client.connect()
        if not await self._client.is_user_authorized():
            raise RuntimeError(
                "userbot session is not authorized; run `horizont userbot-login` first"
            )
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._client is not None:
            await self._client.disconnect()
            self._client = None

    async def resolve(self, chat: str) -> tuple[Any, int, str]:
        from telethon import utils

        entity = await self._client.get_entity(chat)
        chat_id = int(utils.get_peer_id(entity))
        title = str(
            getattr(entity, "title", None)
            or getattr(entity, "username", None)
            or chat_id
        )
        return entity, chat_id, title

    async def iter_messages(
        self,
        entity: Any,
        *,
        since_ts: int | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[ChatMessage]:
        async for message in self._client.iter_messages(
            entity,
            limit=limit,
            reverse=True,
        ):
            if since_ts is not None and _date_ts(message) < since_ts:
                continue
            domain = telethon_message_to_domain(message, entity)
            if domain is not None:
                yield domain
