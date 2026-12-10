from __future__ import annotations

from pathlib import Path

from horizont.adapters.importers.telegram_export import iter_export_chats

FIXTURES = Path(__file__).parent / "fixtures"


def test_single_chat_export() -> None:
    chats = list(iter_export_chats(FIXTURES / "export_single.json"))
    assert len(chats) == 1
    chat = chats[0]
    assert chat.chat_id == -1001234567890
    assert chat.title == "Test Chat"
    assert chat.chat_type == "private_supergroup"

    messages = list(chat.messages)
    assert [message.message_id for message in messages] == [1, 2]
    assert messages[0].text == "Hello world"
    assert messages[0].author_id == "user:111"
    assert messages[0].permalink == "https://t.me/c/1234567890/1"
    assert messages[1].text == "https://example.com and text"
    assert messages[1].author_id == "user:222"
    assert messages[0].source == "export"


def test_multi_chat_export() -> None:
    chats = list(iter_export_chats(FIXTURES / "export_multi.json"))
    assert [chat.title for chat in chats] == ["Chat One", "Channel Two"]
    first, second = chats
    assert first.chat_id == -100111
    assert second.chat_id == -100222
    assert second.username == "bchan"

    first_messages = list(first.messages)
    second_messages = list(second.messages)
    assert first_messages[0].text == "first chat message"
    assert second_messages[0].text == "second chat message"
    assert second_messages[0].permalink == "https://t.me/bchan/7"
