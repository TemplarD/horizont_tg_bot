"""Convert aiogram messages into transport-independent domain messages."""

from __future__ import annotations

from aiogram.types import Message

from horizont.core.models import ChatMessage


def _permalink(message: Message) -> str | None:
    chat = message.chat
    if chat.username:
        return f"https://t.me/{chat.username}/{message.message_id}"
    if str(chat.id).startswith("-100"):
        # t.me/c/ links use the internal supergroup id without the -100 prefix.
        return f"https://t.me/c/{str(chat.id)[4:]}/{message.message_id}"
    return None


def message_to_chat_message(message: Message) -> ChatMessage | None:
    text = (message.text or message.caption or "").strip()
    if not text:
        return None

    author_id = "unknown"
    author_name = ""
    if message.from_user is not None:
        if message.from_user.is_bot:
            return None
        author_id = f"user:{message.from_user.id}"
        author_name = message.from_user.full_name
    elif message.sender_chat is not None:
        author_id = f"channel:{message.sender_chat.id}"
        author_name = message.sender_chat.title or ""

    return ChatMessage(
        chat_id=message.chat.id,
        message_id=message.message_id,
        date_ts=int(message.date.timestamp()),
        text=text,
        author_id=author_id,
        author_name=author_name,
        source="live",
        reply_to=(
            message.reply_to_message.message_id
            if message.reply_to_message is not None
            else None
        ),
        permalink=_permalink(message),
    )
