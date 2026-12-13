"""Composition root: config + adapters -> runtime.

Adapters are imported lazily so the core package stays usable without the
optional Telegram/Qdrant extras installed.
"""

from __future__ import annotations

from dataclasses import dataclass

from horizont.config import Settings
from horizont.core.ports import EmbeddingProvider, LLMProvider, StateStore, VectorStore
from horizont.core.usecases.indexing import Indexer, IndexingWorker
from horizont.core.usecases.searching import SearchService


@dataclass
class Runtime:
    settings: Settings
    embeddings: EmbeddingProvider
    llm: LLMProvider
    vector_store: VectorStore
    state: StateStore
    indexer: Indexer
    indexing_worker: IndexingWorker
    search: SearchService

    async def close(self) -> None:
        await self.embeddings.close()
        await self.llm.close()
        await self.vector_store.close()
        await self.state.close()


def build_runtime(settings: Settings) -> Runtime:
    from horizont.adapters.embeddings.openai_compat import OpenAICompatEmbeddings
    from horizont.adapters.llm.openai_compat import OpenAICompatLLM
    from horizont.adapters.storage.sqlite import SQLiteStateStore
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
    state = SQLiteStateStore(settings.data_dir / "horizont.db")
    indexer = Indexer(
        embeddings,
        vector_store,
        max_text_chars=settings.max_text_chars,
        min_text_len=settings.min_text_len,
    )
    worker = IndexingWorker(
        state,
        indexer,
        batch_size=settings.index_batch_size,
        poll_interval=settings.index_poll_interval,
        max_attempts=settings.index_max_attempts,
    )
    search = SearchService(
        embeddings,
        vector_store,
        top_n=settings.search_top_n,
        min_score=settings.search_min_score,
    )
    return Runtime(
        settings=settings,
        embeddings=embeddings,
        llm=llm,
        vector_store=vector_store,
        state=state,
        indexer=indexer,
        indexing_worker=worker,
        search=search,
    )
