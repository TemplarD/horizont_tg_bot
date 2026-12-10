from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import aiosqlite

from horizont.core.models import ChatMessage, ImportJob

SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
    chat_id     INTEGER PRIMARY KEY,
    title       TEXT NOT NULL,
    type        TEXT,
    enabled     INTEGER NOT NULL DEFAULT 1,
    added_by    INTEGER,
    created_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS pending_messages (
    chat_id     INTEGER NOT NULL,
    message_id  INTEGER NOT NULL,
    payload     TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'new',
    attempts    INTEGER NOT NULL DEFAULT 0,
    last_error  TEXT,
    created_at  INTEGER NOT NULL,
    updated_at  INTEGER NOT NULL,
    PRIMARY KEY (chat_id, message_id)
);

CREATE INDEX IF NOT EXISTS idx_pending_status_created
    ON pending_messages(status, created_at);

CREATE TABLE IF NOT EXISTS import_jobs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    file_name       TEXT NOT NULL,
    chat_id         INTEGER,
    status          TEXT NOT NULL,
    processed       INTEGER NOT NULL DEFAULT 0,
    last_message_id INTEGER,
    error           TEXT,
    created_at      INTEGER NOT NULL,
    updated_at      INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_import_jobs_file_chat
    ON import_jobs(file_name, chat_id, status);
"""


class SQLiteStateStore:
    """Persistent queue and chat registry.

    SQLite is deliberately the *auxiliary* store here: Qdrant owns messages
    and vectors. The protocol allows a Postgres adapter for multi-instance
    deployments without touching use cases.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._db: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    async def initialize(self) -> None:
        if self._db is not None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        db = await aiosqlite.connect(self._path)
        self._db = db
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA journal_mode=WAL")
        await db.execute("PRAGMA synchronous=NORMAL")
        await db.executescript(SCHEMA)
        # A previous process may have died while a batch was in flight.
        await db.execute(
            "UPDATE pending_messages SET status='new', updated_at=? WHERE status='processing'",
            (int(time.time()),),
        )
        await db.commit()

    def _require_db(self) -> aiosqlite.Connection:
        if self._db is None:
            raise RuntimeError("SQLiteStateStore is not initialized")
        return self._db

    async def register_chat(
        self,
        chat_id: int,
        title: str,
        chat_type: str,
        added_by: int | None = None,
    ) -> None:
        db = self._require_db()
        await db.execute(
            """
            INSERT INTO chats (chat_id, title, type, added_by, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET
                title = excluded.title,
                type = excluded.type
            """,
            (chat_id, title, chat_type, added_by, int(time.time())),
        )
        await db.commit()

    async def enqueue(self, message: ChatMessage) -> None:
        db = self._require_db()
        now = int(time.time())
        payload = json.dumps(message.to_payload(), ensure_ascii=False)
        await db.execute(
            """
            INSERT INTO pending_messages
                (chat_id, message_id, payload, status, attempts, created_at, updated_at)
            VALUES (?, ?, ?, 'new', 0, ?, ?)
            ON CONFLICT(chat_id, message_id) DO UPDATE SET
                payload = excluded.payload,
                status = 'new',
                attempts = 0,
                last_error = NULL,
                updated_at = excluded.updated_at
            """,
            (message.chat_id, message.message_id, payload, now, now),
        )
        await db.commit()

    async def claim_batch(self, limit: int) -> list[ChatMessage]:
        if limit <= 0:
            return []
        db = self._require_db()
        async with self._lock:
            async with db.execute(
                """
                SELECT chat_id, message_id, payload
                FROM pending_messages
                WHERE status = 'new'
                ORDER BY created_at
                LIMIT ?
                """,
                (limit,),
            ) as cursor:
                rows = await cursor.fetchall()
            if not rows:
                return []
            now = int(time.time())
            await db.executemany(
                """
                UPDATE pending_messages
                SET status = 'processing', updated_at = ?
                WHERE chat_id = ? AND message_id = ?
                """,
                [(now, row["chat_id"], row["message_id"]) for row in rows],
            )
            await db.commit()

        messages: list[ChatMessage] = []
        for row in rows:
            messages.append(ChatMessage.from_payload(json.loads(row["payload"])))
        return messages

    async def complete(self, chat_id: int, message_id: int) -> None:
        db = self._require_db()
        await db.execute(
            "DELETE FROM pending_messages WHERE chat_id = ? AND message_id = ?",
            (chat_id, message_id),
        )
        await db.commit()

    async def fail(
        self,
        chat_id: int,
        message_id: int,
        error: str,
        max_attempts: int,
    ) -> None:
        db = self._require_db()
        async with self._lock:
            async with db.execute(
                "SELECT attempts FROM pending_messages WHERE chat_id = ? AND message_id = ?",
                (chat_id, message_id),
            ) as cursor:
                row = await cursor.fetchone()
            if row is None:
                return
            attempts = int(row["attempts"]) + 1
            status = "new" if attempts < max_attempts else "failed"
            await db.execute(
                """
                UPDATE pending_messages
                SET attempts = ?, status = ?, last_error = ?, updated_at = ?
                WHERE chat_id = ? AND message_id = ?
                """,
                (attempts, status, error[:1000], int(time.time()), chat_id, message_id),
            )
            await db.commit()

    async def pending_count(self, chat_id: int | None = None) -> int:
        db = self._require_db()
        if chat_id is None:
            cursor = await db.execute(
                "SELECT COUNT(*) AS n FROM pending_messages WHERE status IN ('new', 'processing')"
            )
        else:
            cursor = await db.execute(
                """
                SELECT COUNT(*) AS n FROM pending_messages
                WHERE status IN ('new', 'processing') AND chat_id = ?
                """,
                (chat_id,),
            )
        row = await cursor.fetchone()
        await cursor.close()
        return int(row["n"]) if row else 0

    async def create_import_job(self, file_name: str, chat_id: int | None) -> int:
        db = self._require_db()
        now = int(time.time())
        cursor = await db.execute(
            """
            INSERT INTO import_jobs
                (file_name, chat_id, status, processed, created_at, updated_at)
            VALUES (?, ?, 'running', 0, ?, ?)
            """,
            (file_name, chat_id, now, now),
        )
        job_id = int(cursor.lastrowid or 0)
        await cursor.close()
        await db.commit()
        return job_id

    async def find_resumable_job(
        self,
        file_name: str,
        chat_id: int | None,
    ) -> ImportJob | None:
        db = self._require_db()
        if chat_id is None:
            cursor = await db.execute(
                """
                SELECT id, file_name, chat_id, status, processed, last_message_id
                FROM import_jobs
                WHERE file_name = ? AND chat_id IS NULL AND status = 'running'
                ORDER BY id DESC LIMIT 1
                """,
                (file_name,),
            )
        else:
            cursor = await db.execute(
                """
                SELECT id, file_name, chat_id, status, processed, last_message_id
                FROM import_jobs
                WHERE file_name = ? AND chat_id = ? AND status = 'running'
                ORDER BY id DESC LIMIT 1
                """,
                (file_name, chat_id),
            )
        row = await cursor.fetchone()
        await cursor.close()
        if row is None:
            return None
        return ImportJob(
            id=int(row["id"]),
            file_name=str(row["file_name"]),
            chat_id=row["chat_id"],
            status=str(row["status"]),
            processed=int(row["processed"]),
            last_message_id=row["last_message_id"],
        )

    async def update_import_job(
        self,
        job_id: int,
        *,
        processed: int,
        last_message_id: int | None,
    ) -> None:
        db = self._require_db()
        await db.execute(
            """
            UPDATE import_jobs
            SET processed = ?, last_message_id = ?, updated_at = ?
            WHERE id = ?
            """,
            (processed, last_message_id, int(time.time()), job_id),
        )
        await db.commit()

    async def finish_import_job(
        self,
        job_id: int,
        status: str,
        error: str | None = None,
    ) -> None:
        db = self._require_db()
        await db.execute(
            """
            UPDATE import_jobs
            SET status = ?, error = ?, updated_at = ?
            WHERE id = ?
            """,
            (status, error[:1000] if error else None, int(time.time()), job_id),
        )
        await db.commit()

    async def close(self) -> None:
        if self._db is not None:
            await self._db.close()
            self._db = None
