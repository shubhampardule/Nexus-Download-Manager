from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from nexus.db.base import Base


class DownloadTask(Base):
	__tablename__ = "download_tasks"

	id: Mapped[str] = mapped_column(
		Uuid(as_uuid=False), primary_key=True, default=lambda: str(uuid.uuid4())
	)
	url: Mapped[str] = mapped_column(String(2048), nullable=False)
	engine_used: Mapped[str] = mapped_column(String(20), default="auto", nullable=False)
	status: Mapped[str] = mapped_column(String(20), default="queued", nullable=False)
	progress: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
	speed_bps: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
	eta_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
	file_path: Mapped[str | None] = mapped_column(String(4096), nullable=True)
	file_size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
	error_message: Mapped[str | None] = mapped_column(String(4096), nullable=True)
	created_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True), server_default=func.now(), nullable=False
	)
	updated_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
	)
	retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
	priority: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
	tags: Mapped[str | None] = mapped_column(String(2048), nullable=True)

	files: Mapped[list["FileRecord"]] = relationship(
		back_populates="task", cascade="all, delete-orphan"
	)


class ScheduledJob(Base):
	__tablename__ = "scheduled_jobs"

	id: Mapped[str] = mapped_column(
		Uuid(as_uuid=False), primary_key=True, default=lambda: str(uuid.uuid4())
	)
	name: Mapped[str] = mapped_column(String(255), nullable=False)
	url: Mapped[str] = mapped_column(String(2048), nullable=False)
	cron_expression: Mapped[str | None] = mapped_column(String(255), nullable=True)
	interval_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
	run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	engine: Mapped[str] = mapped_column(String(20), default="auto", nullable=False)
	last_run: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	next_run: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class FileRecord(Base):
	__tablename__ = "file_records"

	id: Mapped[str] = mapped_column(
		Uuid(as_uuid=False), primary_key=True, default=lambda: str(uuid.uuid4())
	)
	task_id: Mapped[str] = mapped_column(
		Uuid(as_uuid=False), ForeignKey("download_tasks.id", ondelete="CASCADE"), nullable=False
	)
	filename: Mapped[str] = mapped_column(String(1024), nullable=False)
	file_path: Mapped[str] = mapped_column(String(4096), nullable=False)
	file_type: Mapped[str] = mapped_column(String(50), nullable=False)
	size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
	organized: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
	created_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True), server_default=func.now(), nullable=False
	)

	task: Mapped[DownloadTask] = relationship(back_populates="files")
