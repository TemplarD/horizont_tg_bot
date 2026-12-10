"""Parser for Telegram Desktop JSON exports.

Supports a single-chat `result.json` (streamed message by message) and a
multi-chat export (`chats.list`), which is loaded per chat because the export
format nests messages inside each chat object.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import ijson

from horizont.core.models import ChatMessage, ImportChat

SUPERGROUP_TYPES = {
    "private_supergroup",
    "public_supergroup",
    "private_channel",
    "public_channel",
}


def _extract_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if not isinstance(value, list):
        return ""
    parts: list[str] = []
    for item in value:
        if isinstance(item, str):
            parts.append(item)
        elif isinstance(item, dict):
            text = item.get("text")
            if isinstance(text, str):
                parts.append(text)
    return "".join(parts)


def _normalize_chat_id(raw_id: Any, chat_type: str) -> int:
    chat_id = int(raw_id)
    if chat_id > 0 and chat_type in SUPERGROUP_TYPES:
        # Bot API/userbot use -100<internal_id>; the export stores the internal id.
        return int(f"-100{chat_id}")
    return chat_id


def _date_ts(raw: dict[str, Any]) -> int:
    unixtime = raw.get("date_unixtime")
    if unixtime:
        try:
            return int(unixtime)
        except (TypeError, ValueError):
            pass
    date = raw.get("date")
    if isinstance(date, str) and date:
        try:
            return int(datetime.fromisoformat(date.replace("Z", "+00:00")).timestamp())
        except ValueError:
            pass
    return 0


def _author(raw: dict[str, Any]) -> tuple[str, str]:
    raw_id = str(raw.get("from_id") or "")
    name = str(raw.get("from") or "")
    if raw_id.startswith("user"):
        return f"user:{raw_id[4:]}", name
    if raw_id.startswith("channel"):
        return f"channel:{raw_id[7:]}", name
    return "unknown", name


def _permalink(chat_id: int, username: str | None, message_id: int) -> str | None:
    if username:
        return f"https://t.me/{username}/{message_id}"
    text_id = str(chat_id)
    if text_id.startswith("-100"):
        return f"https://t.me/c/{text_id[4:]}/{message_id}"
    return None


def _message_to_domain(
    raw: dict[str, Any],
    *,
    chat_id: int,
    username: str | None,
) -> ChatMessage | None:
    if raw.get("type") != "message":
        return None
    text = _extract_text(raw.get("text")) or _extract_text(raw.get("caption"))
    text = text.strip()
    if not text:
        return None
    message_id = int(raw.get("id") or 0)
    if message_id <= 0:
        return None
    author_id, author_name = _author(raw)
    reply_to = raw.get("reply_to_message_id")
    return ChatMessage(
        chat_id=chat_id,
        message_id=message_id,
        date_ts=_date_ts(raw),
        text=text,
        author_id=author_id,
        author_name=author_name,
        source="export",
        reply_to=int(reply_to) if reply_to is not None else None,
        permalink=_permalink(chat_id, username, message_id),
    )


def _detect_kind(path: Path) -> str:
    with path.open("rb") as handle:
        for prefix, event, _value in ijson.parse(handle):
            if prefix == "chats" and event == "start_map":
                return "multi"
            if prefix == "messages" and event == "start_array":
                return "single"
    return "single"


def _read_single_meta(path: Path) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    with path.open("rb") as handle:
        for prefix, event, value in ijson.parse(handle):
            if prefix in {"name", "type", "username"} and event == "string":
                meta[prefix] = value
            elif prefix == "id" and event in {"number", "integer"}:
                meta[prefix] = value
            if prefix == "messages" and event == "start_array":
                break
    return meta


def _iter_single_messages(path: Path, chat_id: int, username: str | None) -> Iterator[ChatMessage]:
    with path.open("rb") as handle:
        for raw in ijson.items(handle, "messages.item"):
            message = _message_to_domain(raw, chat_id=chat_id, username=username)
            if message is not None:
                yield message


def iter_export_chats(path: Path) -> Iterator[ImportChat]:
    """Yield chats from a Telegram Desktop JSON export.

    Single-chat exports are streamed message-by-message. Multi-chat exports are
    read chat-by-chat because `chats.list.item` contains the whole message
    array of a chat.
    """
    kind = _detect_kind(path)
    if kind == "single":
        meta = _read_single_meta(path)
        chat_type = str(meta.get("type") or "")
        chat_id = _normalize_chat_id(meta.get("id") or 0, chat_type)
        username = meta.get("username")
        yield ImportChat(
            chat_id=chat_id,
            title=str(meta.get("name") or ""),
            chat_type=chat_type,
            username=str(username) if username else None,
            messages=_iter_single_messages(
                path,
                chat_id,
                str(username) if username else None,
            ),
        )
        return

    with path.open("rb") as handle:
        for raw_chat in ijson.items(handle, "chats.list.item"):
            chat_type = str(raw_chat.get("type") or "")
            chat_id = _normalize_chat_id(raw_chat.get("id") or 0, chat_type)
            username = raw_chat.get("username")
            username = str(username) if username else None
            messages: Iterable[ChatMessage] = [
                message
                for raw in raw_chat.get("messages", [])
                if (
                    message := _message_to_domain(
                        raw,
                        chat_id=chat_id,
                        username=username,
                    )
                )
                is not None
            ]
            yield ImportChat(
                chat_id=chat_id,
                title=str(raw_chat.get("name") or ""),
                chat_type=chat_type,
                username=username,
                messages=messages,
            )
