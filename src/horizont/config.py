"""Typed configuration. Secrets stay in .env/environment, never in code."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


def _parse_ids(raw: str) -> list[int]:
    result: list[int] = []
    for chunk in raw.replace(";", ",").replace(" ", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            result.append(int(chunk))
        except ValueError:
            continue
    return result


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Telegram bot
    telegram_bot_token: SecretStr = SecretStr("")
    telegram_proxy: str = ""
    admin_ids: str = ""

    # Userbot backfill (read-only, opt-in)
    userbot_enabled: bool = False
    telegram_api_id: str = ""
    telegram_api_hash: SecretStr = SecretStr("")
    userbot_session_path: Path = Path("./data/userbot.session")

    # Qdrant
    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_api_key: SecretStr = SecretStr("")
    qdrant_collection: str = "messages_v1"

    # Embeddings (OpenAI-compatible)
    embeddings_base_url: str = "http://127.0.0.1:8080/v1"
    embeddings_api_key: SecretStr = SecretStr("local")
    embeddings_model: str = "bge-m3"
    embeddings_dim: int = 1024
    embeddings_batch_size: int = 32
    embeddings_query_prefix: str = ""
    embeddings_timeout: float = 120.0

    # LLM (OpenAI-compatible)
    llm_base_url: str = "http://127.0.0.1:8805/v1"
    llm_api_key: SecretStr = SecretStr("local")
    llm_model: str = "qwen4-35b-a3b"
    llm_judge_model: str = ""
    llm_timeout: float = 300.0
    llm_max_tokens: int = 2048

    # Optional cross-encoder reranker
    rerank_enabled: bool = False
    rerank_base_url: str = ""
    rerank_model: str = "bge-reranker-v2-m3"

    # Search / ranking
    search_top_n: int = 80
    search_results: int = 10
    search_min_score: float = 0.2
    mmr_lambda: float = 0.7
    llm_rerank_enabled: bool = False
    llm_rerank_top_k: int = 15

    # Access policy
    search_access_default: Literal["all", "admins", "whitelist"] = "admins"
    search_whitelist_ids: str = ""
    inline_access_default: Literal["off", "whitelist", "all"] = "off"
    inline_whitelist_ids: str = ""

    # Ingestion
    import_max_file_mb: int = 20
    max_text_chars: int = 4000
    min_text_len: int = 3

    # Live indexing
    index_enabled: bool = True
    index_batch_size: int = 32
    index_poll_interval: float = 2.0
    index_max_attempts: int = 3

    # Runtime
    data_dir: Path = Path("./data")
    log_level: str = "INFO"

    @property
    def token(self) -> str:
        return self.telegram_bot_token.get_secret_value().strip()

    @property
    def admin_id_list(self) -> list[int]:
        return _parse_ids(self.admin_ids)

    @property
    def search_whitelist_id_list(self) -> list[int]:
        return _parse_ids(self.search_whitelist_ids)

    @property
    def inline_whitelist_id_list(self) -> list[int]:
        return _parse_ids(self.inline_whitelist_ids)

    @property
    def judge_model(self) -> str:
        return self.llm_judge_model.strip() or self.llm_model

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
