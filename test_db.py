from __future__ import annotations

import asyncio
import os
from pathlib import Path

from sqlalchemy import select

from nexus.db.base import async_session, init_db
from nexus.db.models import DownloadTask


async def main() -> None:
    db_path = Path(os.getenv("NEXUS_DB_PATH", "./nexus.db")).expanduser().resolve()

    await init_db()

    async with async_session() as session:
        task = DownloadTask(
            url="https://example.com/1MB.zip",
            engine_used="auto",
            status="queued",
            progress=0.0,
            speed_bps=0,
            eta_seconds=None,
            file_path=None,
            file_size_bytes=None,
            error_message=None,
            retry_count=0,
            priority=0,
            tags='["smoke-test"]',
        )

        session.add(task)
        await session.commit()
        await session.refresh(task)

        task_id = task.id
        print(f"Inserted task id: {task_id}")

        fetched = await session.scalar(select(DownloadTask).where(DownloadTask.id == task_id))
        if fetched is None:
            raise RuntimeError("Failed to read back inserted DownloadTask")

        print(
            "Fetched task:",
            {
                "id": fetched.id,
                "url": fetched.url,
                "status": fetched.status,
                "engine_used": fetched.engine_used,
            },
        )

        await session.delete(fetched)
        await session.commit()

        deleted_check = await session.scalar(select(DownloadTask).where(DownloadTask.id == task_id))
        if deleted_check is not None:
            raise RuntimeError("Failed to delete DownloadTask in cleanup step")

        print("Deleted task successfully")

    print(f"SQLite file exists: {db_path.exists()} ({db_path})")


if __name__ == "__main__":
    asyncio.run(main())
