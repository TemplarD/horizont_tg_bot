from __future__ import annotations

from pathlib import Path

from horizont.config import Settings


def test_settings_parse_ids_and_defaults(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        telegram_bot_token="123:abc",
        admin_ids="1, 2, bad, 3",
        data_dir=tmp_path,
    )
    assert settings.token == "123:abc"
    assert settings.admin_id_list == [1, 2, 3]
    assert settings.qdrant_collection == "messages_v1"
    assert settings.embeddings_dim == 1024


def test_settings_judge_model_fallback(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        llm_model="big",
        llm_judge_model="",
        data_dir=tmp_path,
    )
    assert settings.judge_model == "big"
    settings = Settings(
        _env_file=None,
        llm_model="big",
        llm_judge_model="small",
        data_dir=tmp_path,
    )
    assert settings.judge_model == "small"
