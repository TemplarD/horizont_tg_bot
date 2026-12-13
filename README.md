# Horizont — смысловой поиск по Telegram-чатам

> **Статус:** этап 4 — смысловой поиск готов: `/search` с фильтрами, `/settings`, inline-режим (включается в BotFather). Бот и прокси запущены, `doctor` зелёный.

**Horizont** — бот, который подключается к Telegram-чату, индексирует историю и новые сообщения и позволяет искать, сортировать и фильтровать их **по смыслу**, а не по точному совпадению слов.

Обычный поиск в Telegram ищет подстроку. В живом обсуждении ценность не в словах, а в смысле: одно и то же мнение можно сказать десятью способами, а десять сообщений могут повторять один тезис. Horizont решает две задачи:

1. **Смысловой поиск** — находит сообщения, близкие к промту по эмбеддингам.
2. **Смысловая сортировка** — ранжирует найденное по релевантности и «качеству» (аргументированность, уникальность), схлопывает дубли мнений и собирает дайджест: N разных позиций со ссылками на исходники.

## Возможности (план)

- `/search <промт>` — семантический поиск по проиндексированным сообщениям чата.
- `/top <промт> [N]` — «лучшие по сути»: релевантность + разнообразие (MMR) + слой качества (reranker и/или LLM-судья).
- `/digest <промт>` — дайджест уникальных мнений: кластеры позиций и ссылки на лучшие сообщения.
- Inline-режим: `@bot <промт>` в любом чате (доступ настраивается).
- Импорт истории из экспорта Telegram Desktop (JSON): CLI для больших файлов, загрузка через бота для небольших.
- **Userbot-бэкфилл** (Telethon, read-only): история без ручного экспорта, включается явно.
- Live-индексация новых сообщений.
- **Мультиязычность**: любой язык нативно, без перевода; кросс-язычный поиск.
- **Настраиваемый доступ**: поиск — `all`/`admins`/`whitelist`, inline — `off`/`whitelist`/`all`.
- **Медиа** (голос/фото/видео) — этап 7: ASR, OCR, vision-caption.
- `/stats`, `/forget` (удаление данных чата).

## Как мы сортируем

1. **Retrieve** — мультиязычные эмбеддинги → Qdrant top-80 с фильтрами. Это дешёвый слой, он масштабируется на миллионы сообщений.
2. **Diversity** — MMR (λ=0.7) и жёсткое схлопывание near-duplicate (cosine > 0.95): в топе не должно быть десяти повторов одного тезиса.
3. **Precision** — cross-encoder reranker (`bge-reranker-v2-m3`) и/или LLM-судья только по top-10–20. Здесь большая LLM уместна: она оценивает аргументированность, уникальность и соответствие рубрике промта.
4. **Digest** — большая LLM собирает 3–7 тезисов по кластерам, со ссылками на исходники.

Крупная LLM **не заменяет поисковый индекс**: прогон миллиона сообщений — это ~40 млн токенов на запрос (минуты/часы и деньги), да и в контекст столько не влезет. Поэтому LLM работает по top-K, а не по всему корпусу. Подробнее — [ТЗ, раздел 10](docs/TZ.md#10-пайплайн-поиска-и-ранжирования).

## Портируемое ядро

Код разделён на три слоя с зависимостями «только внутрь»:

```
Telegram / CLI → runtime → use cases (core) → ports ← adapters
```

`core/` не импортирует aiogram, Qdrant, Telethon или httpx — только stdlib. Telegram — один из адаптеров; другой бот (Discord, Matrix, веб) может взять ядро и подключить свои адаптеры. Правила и рецепт переиспользования — в [docs/STRUCTURE.md](docs/STRUCTURE.md).

## Важно: Bot API не отдаёт историю

Бот видит только сообщения **с момента добавления в чат** (и только при выключенном privacy mode). Метода «прочитать историю» в Bot API нет. Поэтому:

- **история** загружается из экспорта Telegram Desktop (JSON) — через CLI или загрузку файла боту;
- либо через **userbot-бэкфилл** (Telethon/MTProto, read-only, включается явно; риск блокировки аккаунта сохраняется);
- **новые сообщения** индексируются автоматически.

Подробный разбор ограничений — в [ТЗ, раздел 5](docs/TZ.md#5-ограничения-telegram-и-их-последствия).

## Мультиязычность

Текст не переводим: все слои работают с оригиналом. Мультиязычные эмбеддинги (`bge-m3`, `EmbeddingGemma`, опционально `Qwen3-Embedding` и др.) живут в общем векторном пространстве, поэтому запрос на русском находит сообщения на английском и наоборот. LLM-судья и дайджест — тоже мультиязычные модели с инструкцией отвечать на языке запроса. Язык интерфейса (RU/EN) — отдельная настройка.

## Как это работает

```
Telegram Bot API ──► live-ингестор ─────┐
Экспорт JSON ──────► импортёр ──────────┼──► embeddings ──► Qdrant
Userbot (read-only) ► backfill ─────────┘                      │
                        строки ◄── поиск + MMR + reranker/LLM ◄┘
```

- **Эмбеддинги** — любой OpenAI-совместимый endpoint: локальный llama.cpp или облачный сервис.
- **Хранилище** — Qdrant (HNSW, payload-фильтры, квантование, on-disk), SQLite для состояния.
- **LLM** — тоже любой OpenAI-совместимый endpoint; используется для судьи, разбора промта и дайджестов.
- **Reranker** — опциональный cross-encoder (`/v1/rerank`) как быстрый слой качества.

## Быстрый старт

```bash
cp .env.example .env
# заполнить TELEGRAM_BOT_TOKEN и провайдеров (эмбеддинги, LLM)

# venv создавайте на POSIX-ФС, не на NTFS: там не сохраняются биты исполнения
python3.12 -m venv ~/.venvs/horizont
~/.venvs/horizont/bin/pip install -e ".[telegram,qdrant,storage,dev]"

# Qdrant (данные — в ./data/qdrant на большом диске)
docker compose up -d qdrant

~/.venvs/horizont/bin/horizont doctor
~/.venvs/horizont/bin/horizont run

# импорт истории из Telegram Desktop JSON
~/.venvs/horizont/bin/horizont import --file result.json --chat "Название чата"

# userbot: логин (интерактивно) и read-only бэкфилл
~/.venvs/horizont/bin/horizont userbot-login
~/.venvs/horizont/bin/horizont userbot-backfill --chat @username
```

Если Docker Hub недоступен, можно запустить официальный бинарник Qdrant из GitHub Releases, указав `QDRANT__STORAGE__STORAGE_PATH` на большой диск. Docker-конфиг остаётся основным для нормальной сети.

## Что уже работает

- `/ping`, `/version`, `/help` в Telegram-адаптере.
- `/stats` — сколько сообщений в Qdrant и сколько в очереди (для админа чата).
- `/search <промт>` — семантический поиск по чату (или по всем чатам для глобального админа в личке), с `--after`, `--before`, `--limit`.
- `/settings` — текущая политика доступа (админ).
- Inline-режим — `@Horizont_TGBot <промт>`; включается в BotFather, доступ — `off`/`whitelist`/`all`.
- Inline `all` ищет по **всем** проиндексированным чатам — включай осознанно; по умолчанию inline выключен.
- `/import` — загрузка `result.json` документом ≤20 МБ; фон, прогресс, фильтр по чату для группового импорта.
- `horizont userbot-login` и `horizont userbot-backfill --chat ...` — Telethon read-only, resume по `message_id`, FloodWait.
- `horizont doctor`: проверяет токен (`getMe`), Qdrant, эмбеддинги, LLM и свободное место.
- Qdrant-адаптер: создание коллекции с payload-индексами, upsert, semantic search, count, delete, guard по размерности.
- Live-индексация: SQLite-очередь (WAL, retry, восстановление после падения), воркер батчами, upsert в Qdrant, обработка edited_message.
- Импорт экспорта Telegram Desktop: CLI `horizont import --file result.json`, стриминг `ijson`, батчи, resume по `last_message_id`, прогресс. Мультичатный экспорт — по одному чату.
- Проверка бот-импорта на fixture: 2 сообщения → Qdrant; `/import`-задача завершилась с итогом.
- `SearchService`: embedding запроса → Qdrant top-N → фильтр `chat_id`/дат/автора → min score. Live-проверка на fixture: запрос «привет как дела» → 2 кандидата, 92 мс, score 0.782/0.668.
- Чистое ядро: `point_id`, текст, cosine, MMR, blend scores; `StateStore` — порт, SQLite — адаптер по умолчанию (Postgres — для мультиинстанса).
- Проверено на живом контуре: Qdrant 1.20.3 + EmbeddingGemma-2 (768d) + Qwen4-35B-A3B; enqueue → embed → search (score 0.783) → delete.
- Telegram polling проверен через локальный прокси: бот стартует как @Horizont_TGBot и корректно останавливается.
- 29 unit-тестов, ruff чистый.

## Roadmap

| Этап | Название | Статус | Результат |
|------|----------|--------|-----------|
| 0 | Исследование и ТЗ | ✅ готово | Репозиторий, `docs/TZ.md`, план |
| 1 | Скелет и инфраструктура | ✅ готово | `pyproject`, конфиг, Qdrant, `/ping`, `doctor`, портируемое ядро |
| 2 | Live-индексация | ✅ готово | Очередь SQLite, воркер, upsert, `/stats`, retry |
| 3 | Импорт: экспорт + userbot | ✅ готово | CLI-экспорт, `/import` в боте, userbot-бэкфилл (read-only); live userbot — после api_id |
| 4 | Поиск MVP | ✅ готово | `/search` + фильтры, `/settings`, inline; доступ по `all`/`admins`/`whitelist` |
| 5 | Ранжирование и дайджесты | ⬜ | `/top` с MMR, reranker/LLM-судья, `/digest` |
| 6 | Прод и эксплуатация | ⬜ | `/stats`, `/forget`, retention, docker/systemd, CI, v0.1.0 |
| 7 | Медиа | ⬜ | Голос (ASR), фото (OCR + vision), видео (keyframes) |

Текущий этап: **4 завершён, следующий — 5: ранжирование и дайджесты**. Критерии приёмки каждого этапа — в [ТЗ, раздел 18](docs/TZ.md#18-этапы-и-критерии-приёмки).

## Стек

- Python 3.12, aiogram 3.x, qdrant-client, httpx, pydantic-settings, aiosqlite, ijson
- Telethon — userbot-бэкфилл (опция)
- Qdrant (Docker или официальный бинарник) — векторная БД
- SQLite — состояние бота, задачи импорта, очередь
- Эмбеддинги, LLM и reranker — OpenAI-совместимые endpoints (llama.cpp / Ollama / vLLM или облако)
- Медиа (этап 7): faster-whisper, PaddleOCR, Qwen2.5-VL / Gemma 3
- pytest + ruff — качество

## Структура

```
src/horizont/
├── core/                # домен, порты, ranking, ids, text — без внешних зависимостей
│   └── usecases/        # Indexer, IndexingWorker, SearchService
├── adapters/
│   ├── embeddings/      # OpenAI-compatible /v1/embeddings
│   ├── llm/             # OpenAI-compatible /v1/chat/completions
│   ├── storage/         # SQLite StateStore (очередь/чаты)
│   ├── vector/          # Qdrant
│   ├── telegram/        # aiogram 3 + convert.py
│   └── userbot/         # Telethon read-only backfill
├── config.py            # pydantic-settings
├── runtime.py           # composition root
├── doctor.py            # проверка окружения
├── cli.py
└── __main__.py
```

## Документация

- [docs/TZ.md](docs/TZ.md) — техническое задание v0.5
- [docs/STRUCTURE.md](docs/STRUCTURE.md) — портируемое ядро и правила слоёв

## Монетизация

Сейчас — бесплатно для ознакомления и исследования. Архитектура chat-scoped, чтобы позже добавить freemium: бесплатный лимит, платные тарифы на чат (объём, LLM-судья, дайджесты). Биллинг — этап 8+.

## Лицензия

TBD (решим до публичного релиза).
