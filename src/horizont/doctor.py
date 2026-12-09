"""`horizont doctor` — check config and every external dependency."""

from __future__ import annotations

import shutil
from importlib.util import find_spec

import httpx

from horizont.adapters.embeddings.openai_compat import OpenAICompatEmbeddings
from horizont.adapters.llm.openai_compat import OpenAICompatLLM
from horizont.config import Settings

OK = "✅"
WARN = "⚠️"
FAIL = "❌"
INFO = "·"


def _line(icon: str, name: str, detail: str) -> None:
    print(f"{icon} {name}: {detail}")


async def run_doctor(settings: Settings, *, skip_llm: bool = False) -> int:
    failures = 0

    # 1. Config / token (never print the token itself)
    if not settings.token:
        _line(FAIL, "Telegram", "TELEGRAM_BOT_TOKEN is empty")
        failures += 1
    else:
        proxy = settings.telegram_proxy or None
        try:
            async with httpx.AsyncClient(timeout=15.0, proxy=proxy) as client:
                response = await client.get(
                    f"https://api.telegram.org/bot{settings.token}/getMe"
                )
                data = response.json()
        except Exception as exc:  # noqa: BLE001 - never echo the token-bearing URL
            _line(FAIL, "Telegram", f"network error ({type(exc).__name__}); proxy={proxy or 'off'}")
            failures += 1
        else:
            if response.status_code == 200 and data.get("ok"):
                user = data["result"]
                _line(OK, "Telegram", f"@{user.get('username')} id={user.get('id')}")
            else:
                _line(
                    FAIL,
                    "Telegram",
                    f"API error: {data.get('description', response.status_code)}",
                )
                failures += 1

    # 2. Qdrant over HTTP (keeps doctor usable without qdrant-client installed)
    qdrant_url = settings.qdrant_url.rstrip("/")
    headers = {}
    api_key = settings.qdrant_api_key.get_secret_value()
    if api_key:
        headers["api-key"] = api_key
    try:
        async with httpx.AsyncClient(timeout=10.0, headers=headers) as client:
            response = await client.get(qdrant_url + "/")
            response.raise_for_status()
            info = response.json()
        async with httpx.AsyncClient(timeout=10.0, headers=headers) as client:
            collections = await client.get(qdrant_url + "/collections")
            collections.raise_for_status()
            names = [item["name"] for item in collections.json()["result"]["collections"]]
        _line(
            OK,
            "Qdrant",
            f"{qdrant_url} version={info.get('version', '?')} collections={len(names)}",
        )
    except Exception as exc:  # noqa: BLE001
        _line(FAIL, "Qdrant", f"{qdrant_url}: {type(exc).__name__}")
        failures += 1

    # 3. Embeddings
    embeddings = OpenAICompatEmbeddings(
        base_url=settings.embeddings_base_url,
        api_key=settings.embeddings_api_key.get_secret_value(),
        model=settings.embeddings_model,
        dim=settings.embeddings_dim,
        timeout=min(settings.embeddings_timeout, 60.0),
        query_prefix=settings.embeddings_query_prefix,
    )
    try:
        dim = await embeddings.health()
        _line(OK, "Embeddings", f"{settings.embeddings_model}, dim={dim}")
    except Exception as exc:  # noqa: BLE001
        _line(
            FAIL,
            "Embeddings",
            f"{settings.embeddings_base_url}: {type(exc).__name__}",
        )
        failures += 1
    finally:
        await embeddings.close()

    # 4. LLM (optional)
    if skip_llm:
        _line(INFO, "LLM", "skipped")
    else:
        llm = OpenAICompatLLM(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key.get_secret_value(),
            model=settings.llm_model,
            timeout=min(settings.llm_timeout, 60.0),
            default_max_tokens=settings.llm_max_tokens,
        )
        try:
            reply = await llm.health()
            _line(OK, "LLM", f"{settings.llm_model} -> {reply[:40]}")
        except Exception as exc:  # noqa: BLE001
            _line(WARN, "LLM", f"{settings.llm_base_url}: {type(exc).__name__} (optional)")
        finally:
            await llm.close()

    # 5. Data directory
    try:
        settings.ensure_dirs()
        usage = shutil.disk_usage(settings.data_dir)
        free_gb = usage.free / (1024**3)
        _line(OK, "Data dir", f"{settings.data_dir.resolve()} free={free_gb:.1f} GiB")
    except Exception as exc:  # noqa: BLE001
        _line(FAIL, "Data dir", f"{settings.data_dir}: {type(exc).__name__}")
        failures += 1

    # 6. Userbot (optional, read-only)
    if not settings.userbot_enabled:
        _line(INFO, "Userbot", "disabled")
    else:
        if find_spec("telethon") is None:
            _line(WARN, "Userbot", "USERBOT_ENABLED=true, but telethon is not installed")
        elif not settings.telegram_api_id or not settings.telegram_api_hash.get_secret_value():
            _line(WARN, "Userbot", "TELEGRAM_API_ID/TELEGRAM_API_HASH are empty")
        elif not settings.userbot_session_path.exists():
            _line(WARN, "Userbot", f"session not found: {settings.userbot_session_path}")
        else:
            _line(OK, "Userbot", f"telethon installed, session={settings.userbot_session_path}")

    print()
    if failures:
        print(f"{FAIL} {failures} critical check(s) failed")
        return 1
    print(f"{OK} critical checks passed")
    return 0
