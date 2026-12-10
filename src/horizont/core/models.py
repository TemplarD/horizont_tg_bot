"""Domain models shared by every adapter and use case.

This module is dependency-free on purpose: it must stay importable without
aiogram, Qdrant, Telethon or httpx installed.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal


class Modality(StrEnum):
    TEXT = "text"
    VOICE = "voice"
    PHOTO = "photo"
    VIDEO = "video"
    DOC = "doc"


@dataclass(slots=True)
class ChatMessage:
    """One indexed message, independent of the transport it came from."""

    chat_id: int
    message_id: int
    date_ts: int
    text: str
    author_id: str = "unknown"
    author_name: str = ""
    source: Literal["live", "export", "userbot"] = "live"
    reply_to: int | None = None
    permalink: str | None = None
    modality: Modality = Modality.TEXT
    media_file_id: str | None = None
    ts_start: int | None = None
    ts_end: int | None = None

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": self.chat_id,
            "message_id": self.message_id,
            "date_ts": self.date_ts,
            "author_id": self.author_id,
            "author_name": self.author_name,
            "text": self.text,
            "source": self.source,
            "modality": self.modality.value,
        }
        optional = {
            "reply_to": self.reply_to,
            "permalink": self.permalink,
            "media_file_id": self.media_file_id,
            "ts_start": self.ts_start,
            "ts_end": self.ts_end,
        }
        payload.update({key: value for key, value in optional.items() if value is not None})
        return payload

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> ChatMessage:
        return cls(
            chat_id=int(payload["chat_id"]),
            message_id=int(payload["message_id"]),
            date_ts=int(payload.get("date_ts", 0)),
            text=str(payload.get("text", "")),
            author_id=str(payload.get("author_id", "unknown")),
            author_name=str(payload.get("author_name", "")),
            source=payload.get("source", "live"),
            reply_to=payload.get("reply_to"),
            permalink=payload.get("permalink"),
            modality=Modality(payload.get("modality", Modality.TEXT.value)),
            media_file_id=payload.get("media_file_id"),
            ts_start=payload.get("ts_start"),
            ts_end=payload.get("ts_end"),
        )


@dataclass(slots=True)
class ChatRef:
    chat_id: int
    title: str = ""
    type: str = ""
    username: str | None = None


@dataclass(slots=True)
class SearchFilter:
    chat_id: int | None = None
    date_from: int | None = None
    date_to: int | None = None
    author_id: str | None = None


@dataclass(slots=True)
class ScoredVector:
    """A candidate with its embedding, ready for MMR."""

    message: ChatMessage
    vector: tuple[float, ...]
    score: float


@dataclass(slots=True)
class SearchHit:
    message: ChatMessage
    score: float
    vector: tuple[float, ...] | None = None


@dataclass(slots=True)
class ImportChat:
    """A chat yielded by an export parser, already in domain form."""

    chat_id: int
    title: str
    chat_type: str
    username: str | None
    messages: Iterable[ChatMessage]


@dataclass(slots=True)
class ImportJob:
    id: int
    file_name: str
    chat_id: int | None
    status: str
    processed: int
    last_message_id: int | None
