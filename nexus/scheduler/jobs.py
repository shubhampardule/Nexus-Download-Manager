from __future__ import annotations

import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from apscheduler.job import Job
from apscheduler.jobstores.base import JobLookupError
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import select, update

from nexus.config.loader import get_config
from nexus.db.base import async_session
from nexus.db.models import DownloadTask, ScheduledJob
from nexus.orchestrator.queue import download_queue

logger = logging.getLogger(__name__)


class SchedulerManager:
	def __init__(self, scheduler: AsyncIOScheduler | None = None) -> None:
		self.scheduler = scheduler or AsyncIOScheduler(timezone=timezone.utc)

	@staticmethod
	def _job_id(schedule_id: str) -> str:
		return f"schedule:{schedule_id}"

	def _resolve_timezone(self):
		try:
			configured = get_config().scheduler.timezone
			return ZoneInfo(configured)
		except Exception as exc:
			logger.warning("Invalid scheduler timezone configuration; defaulting to UTC: %s", exc)
			return timezone.utc

	def _build_trigger(self, schedule: ScheduledJob):
		if schedule.cron_expression:
			return CronTrigger.from_crontab(
				schedule.cron_expression,
				timezone=self.scheduler.timezone,
			)

		if schedule.interval_seconds is not None:
			return IntervalTrigger(
				seconds=int(schedule.interval_seconds),
				timezone=self.scheduler.timezone,
			)

		if schedule.run_at is not None:
			run_at = schedule.run_at
			if run_at.tzinfo is None:
				run_at = run_at.replace(tzinfo=self.scheduler.timezone)
			return DateTrigger(run_date=run_at, timezone=self.scheduler.timezone)

		return None

	async def _update_schedule_timestamps(
		self,
		schedule_id: str,
		*,
		last_run: datetime | None = None,
		next_run: datetime | None,
	) -> None:
		values: dict[str, datetime | None] = {"next_run": next_run}
		if last_run is not None:
			values["last_run"] = last_run

		async with async_session() as session:
			await session.execute(
				update(ScheduledJob).where(ScheduledJob.id == schedule_id).values(**values)
			)
			await session.commit()

	async def start(self) -> None:
		if self.scheduler.running:
			return

		self.scheduler.configure(timezone=self._resolve_timezone())
		self.scheduler.start()
		logger.info("APScheduler started (timezone=%s)", self.scheduler.timezone)

	async def stop(self) -> None:
		if not self.scheduler.running:
			return

		self.scheduler.shutdown(wait=False)
		logger.info("APScheduler stopped")

	async def add_job_from_schedule(self, schedule: ScheduledJob) -> Job | None:
		if not bool(schedule.active):
			await self.remove_schedule_job(schedule.id)
			return None

		trigger = self._build_trigger(schedule)
		if trigger is None:
			await self.remove_schedule_job(schedule.id)
			return None

		job = self.scheduler.add_job(
			self.run_scheduled_download,
			trigger=trigger,
			id=self._job_id(schedule.id),
			args=[schedule.id],
			replace_existing=True,
			coalesce=True,
			max_instances=1,
			misfire_grace_time=60,
		)

		await self._update_schedule_timestamps(schedule.id, next_run=job.next_run_time)
		logger.info(
			"Loaded schedule=%s into APScheduler (next_run=%s)",
			schedule.id,
			job.next_run_time,
		)
		return job

	async def remove_schedule_job(self, schedule_id: str) -> None:
		try:
			self.scheduler.remove_job(self._job_id(schedule_id))
		except JobLookupError:
			pass

		await self._update_schedule_timestamps(schedule_id, next_run=None)

	async def sync_schedule_by_id(self, schedule_id: str) -> None:
		async with async_session() as session:
			schedule = await session.scalar(select(ScheduledJob).where(ScheduledJob.id == schedule_id))

		if schedule is None:
			await self.remove_schedule_job(schedule_id)
			return

		if bool(schedule.active):
			await self.add_job_from_schedule(schedule)
		else:
			await self.remove_schedule_job(schedule_id)

	async def load_all_jobs(self) -> None:
		async with async_session() as session:
			rows = await session.scalars(select(ScheduledJob).where(ScheduledJob.active.is_(True)))
			schedules = list(rows.all())

		for schedule in schedules:
			try:
				await self.add_job_from_schedule(schedule)
			except Exception as exc:
				logger.exception("Failed loading schedule %s: %s", schedule.id, exc)

		logger.info("Loaded %s active schedule jobs", len(schedules))

	async def run_scheduled_download(self, schedule_id: str) -> None:
		async with async_session() as session:
			schedule = await session.scalar(select(ScheduledJob).where(ScheduledJob.id == schedule_id))

		if schedule is None:
			logger.warning("Scheduled run skipped; schedule not found: %s", schedule_id)
			await self.remove_schedule_job(schedule_id)
			return

		if not bool(schedule.active):
			await self.remove_schedule_job(schedule_id)
			return

		created_task = DownloadTask(
			url=schedule.url,
			engine_used=schedule.engine or "auto",
			status="queued",
			progress=0.0,
			speed_bps=0,
			eta_seconds=None,
			error_message=None,
			retry_count=0,
			priority=0,
		)

		async with async_session() as session:
			session.add(created_task)
			await session.commit()
			await session.refresh(created_task)

		try:
			await download_queue.enqueue(created_task.id, priority=created_task.priority)
		except Exception as exc:
			logger.exception(
				"Scheduled run enqueue failed for schedule=%s task=%s: %s",
				schedule_id,
				created_task.id,
				exc,
			)
			async with async_session() as session:
				await session.execute(
					update(DownloadTask)
					.where(DownloadTask.id == created_task.id)
					.values(status="failed", error_message=f"enqueue failed: {exc}")
				)
				await session.commit()

		now_utc = datetime.now(timezone.utc)
		job = self.scheduler.get_job(self._job_id(schedule_id))
		next_run = job.next_run_time if job is not None else None
		await self._update_schedule_timestamps(
			schedule_id,
			last_run=now_utc,
			next_run=next_run,
		)


scheduler_manager = SchedulerManager()
