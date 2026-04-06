from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase


def _resolve_db_path() -> Path:
	configured_path = os.getenv("NEXUS_DB_PATH", "./nexus.db")
	return Path(configured_path).expanduser().resolve()


def _build_database_url() -> str:
	db_path = _resolve_db_path()
	return f"sqlite+aiosqlite:///{db_path.as_posix()}"


engine = create_async_engine(_build_database_url(), echo=False)
async_session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


class Base(DeclarativeBase):
	pass


async def init_db() -> None:
	# Import models so SQLAlchemy metadata includes all tables before create_all.
	from nexus.db import models  # noqa: F401

	async with engine.begin() as conn:
		await conn.run_sync(Base.metadata.create_all)
