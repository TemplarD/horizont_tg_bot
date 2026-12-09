"""OpenAI-compatible /v1/embeddings adapter.

Works with llama.cpp, Ollama, vLLM, LM Studio and cloud providers. The
provider is intentionally chosen in .env, not in code.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

import httpx

from horizont.core.errors import DimensionMismatch, ProviderError


class OpenAICompatEmbeddings:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        dim: int,
        *,
        timeout: float = 120.0,
        query_prefix: str = "",
    ) -> None:
        self.model = model
        self.dim = dim
        self.query_prefix = query_prefix
        self._url = base_url.rstrip("/") + "/embeddings"
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = httpx.AsyncClient(timeout=timeout, headers=headers)

    async def embed(
        self,
        texts: Sequence[str],
        *,
        kind: Literal["passage", "query"] = "passage",
    ) -> list[list[float]]:
        if not texts:
            return []
        payload_texts = list(texts)
        if kind == "query" and self.query_prefix:
            payload_texts = [self.query_prefix + text for text in payload_texts]

        response: httpx.Response | None = None
        try:
            response = await self._client.post(
                self._url,
                json={"model": self.model, "input": payload_texts},
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            body = response.text[:300] if response is not None else ""
            raise ProviderError(f"embeddings request failed: {exc} {body}") from exc

        data = response.json().get("data")
        if not isinstance(data, list) or len(data) != len(payload_texts):
            raise ProviderError("embeddings response has an unexpected shape")

        ordered = sorted(data, key=lambda item: item.get("index", 0))
        vectors = [item.get("embedding") for item in ordered]
        for vector in vectors:
            if not isinstance(vector, list) or len(vector) != self.dim:
                actual = len(vector) if isinstance(vector, list) else "n/a"
                raise DimensionMismatch(
                    f"embedding size {actual} != EMBEDDINGS_DIM {self.dim}; "
                    "change the model or update EMBEDDINGS_DIM"
                )
        return vectors

    async def health(self) -> int:
        vectors = await self.embed(["ping"], kind="query")
        return len(vectors[0])

    async def close(self) -> None:
        await self._client.aclose()
