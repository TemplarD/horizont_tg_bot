"""OpenAI-compatible /v1/chat/completions adapter."""

from __future__ import annotations

from collections.abc import Sequence

import httpx

from horizont.core.errors import ProviderError


class OpenAICompatLLM:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        *,
        timeout: float = 300.0,
        default_max_tokens: int = 2048,
    ) -> None:
        self.model = model
        self.default_max_tokens = default_max_tokens
        self._url = base_url.rstrip("/") + "/chat/completions"
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = httpx.AsyncClient(timeout=timeout, headers=headers)

    async def chat(
        self,
        messages: Sequence[dict[str, str]],
        *,
        temperature: float = 0.1,
        max_tokens: int | None = None,
    ) -> str:
        body = {
            "model": self.model,
            "messages": list(messages),
            "temperature": temperature,
            "max_tokens": max_tokens or self.default_max_tokens,
        }
        response: httpx.Response | None = None
        try:
            response = await self._client.post(self._url, json=body)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            text = response.text[:300] if response is not None else ""
            raise ProviderError(f"LLM request failed: {exc} {text}") from exc

        try:
            content = response.json()["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError("LLM response has an unexpected shape") from exc
        if not isinstance(content, str):
            raise ProviderError("LLM returned non-text content")
        return content

    async def health(self) -> str:
        reply = await self.chat(
            [{"role": "user", "content": "Reply with the single word: pong"}],
            temperature=0.0,
            max_tokens=12,
        )
        return reply.strip()

    async def close(self) -> None:
        await self._client.aclose()
