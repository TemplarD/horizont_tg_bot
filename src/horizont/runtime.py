"""Composition root: config + adapters -> runtime.

Adapters are imported lazily so the core package stays usable without the
optional Telegram/Qdrant extras installed.
"""

from __future__ import annotations

from dataclasses import dataclass

from horizont.config import Settings
from horizont.core.ports import EmbeddingProvider, LLMProvider, VectorStore


@dataclass
class Runtime:
    settings: Settings
    embeddings: EmbeddingProvider
    llm: LLMProvider
    vector_store: VectorStore

    async def close(self) -> None:
        await self.embeddings.close()
        await self.llm.close()
        await self.vector_store.close()


def build_runtime(settings: Settings) -> Runtime:
    from horizont.adapters.embeddings.openai_compat import OpenAICompatEmbeddings
    from horizont.adapters.llm.openai_compat import OpenAICompatLLM
    from horizont.adapters.vector.qdrant import QdrantStore

    settings.ensure_dirs()

    embeddings = OpenAICompatEmbeddings(
        base_url=settings.embeddings_base_url,
        api_key=settings.embeddings_api_key.get_secret_value(),
        model=settings.embeddings_model,
        dim=settings.embeddings_dim,
        timeout=settings.embeddings_timeout,
        query_prefix=settings.embeddings_query_prefix,
    )
    llm = OpenAICompatLLM(
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key.get_secret_value(),
        model=settings.llm_model,
        timeout=settings.llm_timeout,
        default_max_tokens=settings.llm_max_tokens,
    )
    vector_store = QdrantStore(
        url=settings.qdrant_url,
        collection=settings.qdrant_collection,
        dim=settings.embeddings_dim,
        api_key=settings.qdrant_api_key.get_secret_value(),
    )
    return Runtime(
        settings=settings,
        embeddings=embeddings,
        llm=llm,
        vector_store=vector_store,
    )
