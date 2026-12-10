"""Import a parsed chat into Qdrant with resume checkpoints."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from horizont.core.models import ChatMessage, ImportChat
from horizont.core.ports import StateStore
from horizont.core.usecases.indexing import Indexer

log = logging.getLogger(__name__)


@dataclass(slots=True)
class ImportProgress:
    chat_id: int
    processed: int
    last_message_id: int | None


ProgressCallback = Callable[[ImportProgress], None]


class ImportService:
    def __init__(
        self,
        indexer: Indexer,
        state: StateStore,
        *,
        batch_size: int = 64,
    ) -> None:
        self.indexer = indexer
        self.state = state
        self.batch_size = max(1, batch_size)

    async def import_chat(
        self,
        chat: ImportChat,
        *,
        file_name: str,
        resume: bool = True,
        progress: ProgressCallback | None = None,
    ) -> int:
        job = await self.state.find_resumable_job(file_name, chat.chat_id) if resume else None
        if job is not None:
            job_id = job.id
            processed = job.processed
            last_message_id = job.last_message_id or 0
            log.info(
                "Resuming import job %s for chat %s at message %s",
                job_id,
                chat.chat_id,
                last_message_id,
            )
        else:
            job_id = await self.state.create_import_job(file_name, chat.chat_id)
            processed = 0
            last_message_id = 0

        batch: list[ChatMessage] = []

        async def flush() -> None:
            nonlocal processed, last_message_id
            if not batch:
                return
            await self.indexer.index(batch)
            last_message_id = batch[-1].message_id
            processed += len(batch)
            await self.state.update_import_job(
                job_id,
                processed=processed,
                last_message_id=last_message_id,
            )
            if progress is not None:
                progress(
                    ImportProgress(
                        chat_id=chat.chat_id,
                        processed=processed,
                        last_message_id=last_message_id,
                    )
                )
            batch.clear()

        try:
            for message in chat.messages:
                if last_message_id and message.message_id <= last_message_id:
                    continue
                batch.append(message)
                if len(batch) >= self.batch_size:
                    await flush()
            await flush()
        except Exception as exc:
            await self.state.finish_import_job(
                job_id,
                "failed",
                f"{type(exc).__name__}: {exc}",
            )
            raise

        await self.state.finish_import_job(job_id, "done")
        return processed
