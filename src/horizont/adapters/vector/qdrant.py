"""Qdrant adapter implementing the VectorStore port."""

from __future__ import annotations

from collections.abc import Sequence

from qdrant_client import AsyncQdrantClient, models

from horizont.core.errors import DimensionMismatch
from horizont.core.ids import point_id
from horizont.core.models import ChatMessage, SearchFilter, SearchHit


class QdrantStore:
    def __init__(
        self,
        url: str,
        collection: str,
        dim: int,
        *,
        api_key: str = "",
    ) -> None:
        self.collection = collection
        self.dim = dim
        self._client = AsyncQdrantClient(
            url=url,
            api_key=api_key or None,
            prefer_grpc=True,
            timeout=10,
        )

    async def ensure_collection(self) -> None:
        existing = {item.name for item in (await self._client.get_collections()).collections}
        if self.collection in existing:
            info = await self._client.get_collection(self.collection)
            vectors = info.config.params.vectors
            if isinstance(vectors, dict):
                sizes = {params.size for params in vectors.values()}
                actual = sizes.pop() if len(sizes) == 1 else None
            else:
                actual = vectors.size
            if actual is not None and actual != self.dim:
                raise DimensionMismatch(
                    f"collection '{self.collection}' has dim {actual}, "
                    f"but EMBEDDINGS_DIM={self.dim}; use a new collection or reindex"
                )
            return

        await self._client.create_collection(
            collection_name=self.collection,
            vectors_config=models.VectorParams(
                size=self.dim,
                distance=models.Distance.COSINE,
                on_disk=True,
            ),
        )
        for field, schema in (
            ("chat_id", models.PayloadSchemaType.INTEGER),
            ("message_id", models.PayloadSchemaType.INTEGER),
            ("date_ts", models.PayloadSchemaType.INTEGER),
            ("author_id", models.PayloadSchemaType.KEYWORD),
            ("source", models.PayloadSchemaType.KEYWORD),
            ("text_hash", models.PayloadSchemaType.KEYWORD),
        ):
            await self._client.create_payload_index(
                collection_name=self.collection,
                field_name=field,
                field_schema=schema,
            )

    async def upsert(
        self,
        messages: Sequence[ChatMessage],
        vectors: Sequence[Sequence[float]],
    ) -> None:
        if len(messages) != len(vectors):
            raise ValueError("messages and vectors must have the same length")
        points = [
            models.PointStruct(
                id=point_id(message.chat_id, message.message_id),
                vector=list(vector),
                payload=message.to_payload(),
            )
            for message, vector in zip(messages, vectors, strict=True)
        ]
        if points:
            await self._client.upsert(
                collection_name=self.collection,
                points=points,
                wait=True,
            )

    async def search(
        self,
        vector: Sequence[float],
        *,
        limit: int,
        filters: SearchFilter | None = None,
    ) -> list[SearchHit]:
        query_filter = self._to_filter(filters)
        response = await self._client.query_points(
            collection_name=self.collection,
            query=list(vector),
            query_filter=query_filter,
            limit=limit,
            with_payload=True,
        )
        hits: list[SearchHit] = []
        for point in response.points:
            if not point.payload:
                continue
            hits.append(
                SearchHit(
                    message=ChatMessage.from_payload(point.payload),
                    score=float(point.score),
                )
            )
        return hits

    async def delete_chat(self, chat_id: int) -> None:
        await self._client.delete(
            collection_name=self.collection,
            points_selector=models.FilterSelector(
                filter=models.Filter(
                    must=[
                        models.FieldCondition(
                            key="chat_id",
                            match=models.MatchValue(value=chat_id),
                        )
                    ]
                )
            ),
            wait=True,
        )

    async def count(self, chat_id: int | None = None) -> int:
        count_filter = None
        if chat_id is not None:
            count_filter = models.Filter(
                must=[
                    models.FieldCondition(
                        key="chat_id",
                        match=models.MatchValue(value=chat_id),
                    )
                ]
            )
        result = await self._client.count(
            collection_name=self.collection,
            count_filter=count_filter,
            exact=True,
        )
        return int(result.count)

    async def health(self) -> str:
        names = [item.name for item in (await self._client.get_collections()).collections]
        if self.collection not in names:
            return f"Qdrant reachable, collection '{self.collection}' not created yet"
        info = await self._client.get_collection(self.collection)
        return f"Qdrant OK, '{self.collection}': {info.points_count} points"

    async def close(self) -> None:
        await self._client.close()

    @staticmethod
    def _to_filter(filters: SearchFilter | None) -> models.Filter | None:
        if filters is None:
            return None
        must: list[models.Condition] = []
        if filters.chat_id is not None:
            must.append(
                models.FieldCondition(
                    key="chat_id",
                    match=models.MatchValue(value=filters.chat_id),
                )
            )
        if filters.author_id is not None:
            must.append(
                models.FieldCondition(
                    key="author_id",
                    match=models.MatchValue(value=filters.author_id),
                )
            )
        if filters.date_from is not None or filters.date_to is not None:
            must.append(
                models.FieldCondition(
                    key="date_ts",
                    range=models.Range(
                        gte=filters.date_from,
                        lte=filters.date_to,
                    ),
                )
            )
        return models.Filter(must=must) if must else None
