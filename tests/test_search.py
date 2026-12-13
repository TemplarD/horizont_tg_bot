from __future__ import annotations

from datetime import UTC, datetime

import pytest

from horizont.adapters.telegram.bot import (
    _format_search_results,
    _parse_search_args,
)
from horizont.core.models import ChatMessage, SearchFilter, SearchHit
from horizont.core.usecases.searching import SearchResult, SearchService


class FakeEmbeddings:
    model = "fake"
    dim = 2

    def __init__(self) -> None:
        self.kinds: list[str] = []

    async def embed(self, texts, *, kind="passage"):
        self.kinds.append(kind)
        return [[1.0, 0.0] for _ in texts]

    async def health(self) -> int:
        return 2

    async def close(self) -> None:
        pass


class FakeVectorStore:
    def __init__(self, hits: list[SearchHit]) -> None:
        self.hits = hits
        self.last_limit = 0
        self.last_filters: SearchFilter | None = None

    async def search(self, vector, *, limit, filters=None):
        self.last_limit = limit
        self.last_filters = filters
        return self.hits


def _hit(message_id: int, score: float, text: str = "hello") -> SearchHit:
    return SearchHit(
        message=ChatMessage(
            chat_id=-100123,
            message_id=message_id,
            date_ts=1735689600,
            text=text,
            author_name="Alice",
            permalink=f"https://t.me/c/123/{message_id}",
        ),
        score=score,
    )


@pytest.mark.asyncio
async def test_search_filters_min_score_and_chat() -> None:
    embeddings = FakeEmbeddings()
    vector_store = FakeVectorStore([_hit(1, 0.9), _hit(2, 0.2), _hit(3, 0.5)])
    service = SearchService(embeddings, vector_store, top_n=50, min_score=0.3)

    result = await service.search("  Hello   world ", chat_id=-100123, limit=2)

    assert result.query == "Hello world"
    assert [hit.message.message_id for hit in result.hits] == [1, 3]
    assert result.scanned == 3
    assert embeddings.kinds == ["query"]
    assert vector_store.last_limit == 50
    assert vector_store.last_filters is not None
    assert vector_store.last_filters.chat_id == -100123


@pytest.mark.asyncio
async def test_search_empty_query_does_not_embed() -> None:
    embeddings = FakeEmbeddings()
    service = SearchService(embeddings, FakeVectorStore([]))

    result = await service.search("   ", chat_id=1)

    assert result.hits == []
    assert embeddings.kinds == []


def test_parse_search_args() -> None:
    query, limit, date_from, date_to = _parse_search_args(
        "почему тариф дорогой --limit 3 --after 2025-01-01 --before 2025-02-01",
        10,
    )

    assert query == "почему тариф дорогой"
    assert limit == 3
    assert date_from == int(datetime(2025, 1, 1, tzinfo=UTC).timestamp())
    assert date_to == int(datetime(2025, 2, 1, tzinfo=UTC).timestamp())


def test_parse_search_args_rejects_bad_date() -> None:
    with pytest.raises(ValueError, match="after"):
        _parse_search_args("hello --after not-a-date", 10)


def test_format_search_results_escapes_html() -> None:
    result = SearchResult(
        query="<script>",
        hits=[
            SearchHit(
                message=ChatMessage(
                    chat_id=-100123,
                    message_id=1,
                    date_ts=1735689600,
                    text="<b>hello</b>",
                    author_name="A&B",
                    permalink="https://t.me/c/123/1?x=1&y=2",
                ),
                score=0.75,
            )
        ],
        scanned=1,
        took_ms=12,
    )

    text = _format_search_results(result)

    assert "&lt;script&gt;" in text
    assert "&lt;b&gt;hello&lt;/b&gt;" in text
    assert "A&amp;B" in text
    assert "https://t.me/c/123/1?x=1&amp;y=2" in text
    assert "0.75" in text
