# Структура Horizont: портируемое ядро

Цель — чтобы логика бота (модели, поиск, ранжирование, индексация) не была
привязана к Telegram. Тот же код должен подойти для Discord, Matrix, веба или
CLI-инструмента: меняется только адаптер и точка сборки.

## Принцип: зависимости только внутрь

```
Telegram / CLI / другой транспорт
              │
              ▼
        runtime (composition root)
              │
              ▼
     use cases / доменные сервисы        ← core
              │
              ▼
           ports (Protocol)
              ▲
              │
        adapters (Qdrant, OpenAI-compatible, Telethon, SQLite)
```

`core` ничего не знает о внешнем мире. Адаптеры знают про core и про свои
библиотеки. `runtime` — единственное место, где всё собирается вместе.

## Каталоги

| Путь | Что внутри | Можно импортировать |
|------|------------|---------------------|
| `src/horizont/core/models.py` | `ChatMessage`, `ChatRef`, `SearchHit`, `SearchFilter`, `Modality` | stdlib |
| `src/horizont/core/ports.py` | `EmbeddingProvider`, `LLMProvider`, `VectorStore`, `StateStore`, `HistoryProvider` | stdlib + core |
| `src/horizont/core/ranking.py` | cosine, MMR, blend scores | stdlib + core |
| `src/horizont/core/ids.py` | детерминированный `point_id` | stdlib |
| `src/horizont/core/text.py` | нормализация, обрезка, `text_hash` | stdlib |
| `src/horizont/core/usecases/searching.py` | `SearchService`: embed → Qdrant → min score | core |
| `src/horizont/core/errors.py` | ошибки домена | stdlib |
| `src/horizont/adapters/embeddings/` | OpenAI-compatible `/v1/embeddings` | core + httpx |
| `src/horizont/adapters/llm/` | OpenAI-compatible `/v1/chat/completions` | core + httpx |
| `src/horizont/adapters/vector/qdrant.py` | Qdrant: коллекции, upsert, search, delete | core + qdrant-client |
| `src/horizont/adapters/storage/sqlite.py` | SQLite: очередь, чаты, retry | core + aiosqlite |
| `src/horizont/adapters/importers/telegram_export.py` | парсер Telegram Desktop JSON | core + ijson |
| `src/horizont/adapters/telegram/` | aiogram: команды, inline, форматирование | core + aiogram |
| `src/horizont/adapters/userbot/` | Telethon: read-only история, конвертация | core + telethon |
| `src/horizont/runtime.py` | сборка адаптеров по конфигу | все адаптеры (лениво) |
| `src/horizont/config.py` | pydantic-settings, `.env` | pydantic |
| `src/horizont/doctor.py` | проверка окружения | adapters + httpx |
| `src/horizont/cli.py` | `run`, `doctor`, `import`, `userbot-*` | runtime/doctor |

## Правила

1. **core — только stdlib.** Никаких `aiogram`, `qdrant_client`, `telethon`, `httpx` в `core/`. Это проверяется ревью и импортами.
2. **Порты — `typing.Protocol`.** Use case принимает порт, а не конкретный клиент; подмена адаптера не меняет бизнес-логику.
3. **Один адаптер — одна технология.** Qdrant-адаптер не импортирует aiogram; Telegram-адаптер не ходит в Qdrant напрямую, только через use case.
4. **Конфиг — на границе.** `.env` читает `config.py`; core-сервисы получают типизированные значения, а не `os.environ`.
5. **Секреты — только в `.env`/окружении.** Токены, session-файлы и ключи не попадают в git и логи.
6. **Форматирование — в транспорте.** Сниппеты, ссылки, лимит 4096 символов — забота Telegram-адаптера, не ядра.
7. **Ленивые импорты в runtime.** Базовые зависимости (pydantic, httpx) позволяют запускать `--version` и doctor без aiogram/Qdrant.

## Как переиспользовать в другом боте

Например, для Discord:

```python
from horizont.core.models import ChatMessage, SearchFilter
from horizont.core.ranking import mmr_select
from horizont.adapters.embeddings.openai_compat import OpenAICompatEmbeddings
from horizont.adapters.vector.qdrant import QdrantStore

# 1. Собрать адаптеры под свой конфиг
embeddings = OpenAICompatEmbeddings(base_url=..., api_key=..., model=..., dim=...)
vector = QdrantStore(url=..., collection="discord_messages", dim=...)

# 2. Использовать core-модели и алгоритмы
messages = [ChatMessage(chat_id=..., message_id=..., date_ts=..., text=...)]
vectors = await embeddings.embed([m.text for m in messages])
await vector.upsert(messages, vectors)

# 3. Своя доставка результата: Discord embed, веб-страница, CLI
```

Telegram-адаптер в этом сценарии не импортируется вообще. Если нужен другой
транспорт для истории (например, Discord API), реализуется свой
`HistoryProvider`; импорт из экспорта и userbot остаются в core-протоколе.

## Что уже есть

- `core`: модели, порты, `point_id`, нормализация текста, cosine, MMR, blend, ошибки, `Indexer`, `IndexingWorker`, `ImportService`, `SearchService`.
- `adapters`: embeddings, LLM, Qdrant, SQLite (`StateStore`), парсер экспорта, Telegram (`/ping`, `/version`, `/help`, `/stats`, `/search`, `/settings`, inline, live-индексация).
- `runtime`: сборка по `.env`, ленивые импорты.
- `doctor`: Telegram, Qdrant, эмбеддинги, LLM, диск, userbot-статус.
- Тесты: 29 unit-тестов на ядро, конфиг, очередь, воркер, импорт, поиск и конвертацию userbot.

## Что появится дальше

- ✅ Загрузка JSON через бота (`/import`, ≤20 МБ) и userbot-бэкфилл через Telethon (этап 3b).
- ✅ `core/usecases/searching.py` — поиск MVP и `/search` (этап 4).
- `core/usecases/ranking.py` — MMR, reranker/LLM-судья, `/top` и `/digest` (этап 5).
- `adapters/storage/postgres.py` — `StateStore` для мультиинстанса (этап 6).

Каждый этап — отдельный коммит и обновление docs/TZ.md.
