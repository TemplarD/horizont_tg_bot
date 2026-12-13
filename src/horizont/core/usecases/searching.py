"""Semantic search use case: embed a prompt, retrieve, filter by chat."""

from __future__ import annotations

import time
from dataclasses import dataclass

from horizont.core.models import SearchFilter, SearchHit
from horizont.core.ports import EmbeddingProvider, VectorStore
from horizont.core.text import normalize_text


@dataclass(slots=True)
class SearchResult:
    query: str
    hits: list[SearchHit]
    scanned: int
    took_ms: int


class SearchService:
    """Retrieve-only search; ranking/MMR/LLM judging belong to later stages."""

    def __init__(
        self,
        embeddings: EmbeddingProvider,
        vector_store: VectorStore,
        *,
        top_n: int = 80,
        min_score: float = 0.2,
    ) -> None:
        self.embeddings = embeddings
        self.vector_store = vector_store
        self.top_n = max(1, top_n)
        self.min_score = min_score

    async def search(
        self,
        query: str,
        *,
        chat_id: int | None = None,
        limit: int = 10,
        date_from: int | None = None,
        date_to: int | None = None,
        author_id: str | None = None,
    ) -> SearchResult:
        normalized = normalize_text(query)
        if not normalized or limit <= 0:
            return SearchResult(query=normalized, hits=[], scanned=0, took_ms=0)

        started = time.perf_counter()
        vectors = await self.embeddings.embed([normalized], kind="query")
        if not vectors:
            return SearchResult(query=normalized, hits=[], scanned=0, took_ms=0)

        candidates = await self.vector_store.search(
            vectors[0],
            limit=max(self.top_n, limit),
            filters=SearchFilter(
                chat_id=chat_id,
                date_from=date_from,
                date_to=date_to,
                author_id=author_id,
            ),
        )
        hits = [hit for hit in candidates if hit.score >= self.min_score][:limit]
        took_ms = int((time.perf_counter() - started) * 1000)
        return SearchResult(
            query=normalized,
            hits=hits,
            scanned=len(candidates),
            took_ms=took_ms,
        )
