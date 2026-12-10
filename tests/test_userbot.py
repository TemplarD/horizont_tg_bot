from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from horizont.adapters.userbot.telethon import telethon_message_to_domain


def _message(**overrides):
    base = {
        "action": None,
        "text": "hello from userbot",
        "chat_id": -1001234567890,
        "id": 42,
        "date": datetime(2025, 1, 1, 12, 0, tzinfo=UTC),
        "sender_id": 777,
        "sender": SimpleNamespace(name="Alice"),
        "post": False,
        "post_author": None,
        "reply_to_msg_id": 41,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_telethon_message_conversion() -> None:
    chat = SimpleNamespace(username=None)
    message = telethon_message_to_domain(_message(), chat)

    assert message is not None
    assert message.chat_id == -1001234567890
    assert message.message_id == 42
    assert message.text == "hello from userbot"
    assert message.author_id == "user:777"
    assert message.author_name == "Alice"
    assert message.reply_to == 41
    assert message.permalink == "https://t.me/c/1234567890/42"
    assert message.source == "userbot"


def test_telethon_channel_post() -> None:
    chat = SimpleNamespace(username="public_channel")
    message = telethon_message_to_domain(
        _message(sender_id=None, post=True, post_author="Editor"),
        chat,
    )

    assert message is not None
    assert message.author_id == "channel:-1001234567890"
    assert message.author_name == "Editor"
    assert message.permalink == "https://t.me/public_channel/42"


def test_telethon_skips_service_and_empty() -> None:
    chat = SimpleNamespace(username=None)
    assert telethon_message_to_domain(_message(action=object()), chat) is None
    assert telethon_message_to_domain(_message(text=""), chat) is None
