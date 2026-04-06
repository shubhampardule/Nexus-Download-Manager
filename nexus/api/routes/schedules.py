from __future__ import annotations

from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import select

from nexus.api.schemas import ScheduleCreateRequest, ScheduleResponse, ScheduleToggleRequest
from nexus.db.base import async_session
from nexus.db.models import ScheduledJob
from nexus.scheduler.jobs import scheduler_manager

router = APIRouter(prefix="/schedules", tags=["schedules"])


def _derive_schedule_name(url: str) -> str:
	parsed = urlparse(url)
	base = (parsed.path.rsplit("/", 1)[-1] if parsed.path else "") or parsed.netloc or "download"
	name = base.strip()[:120] or "download"
	return f"schedule-{name}"


def _serialize_schedule(schedule: ScheduledJob) -> ScheduleResponse:
	return ScheduleResponse(
		id=schedule.id,
		name=schedule.name,
		url=schedule.url,
		cron_expression=schedule.cron_expression,
		interval_seconds=schedule.interval_seconds,
		run_at=schedule.run_at,
		engine=schedule.engine,
		last_run=schedule.last_run,
		next_run=schedule.next_run,
		active=bool(schedule.active),
	)


async def _load_schedule_or_404(schedule_id: str) -> ScheduledJob:
	async with async_session() as session:
		schedule = await session.scalar(select(ScheduledJob).where(ScheduledJob.id == schedule_id))
		if schedule is None:
			raise HTTPException(status_code=404, detail=f"Schedule '{schedule_id}' not found")
		return schedule


@router.post("", response_model=ScheduleResponse, status_code=status.HTTP_201_CREATED)
async def create_schedule(payload: ScheduleCreateRequest) -> ScheduleResponse:
	schedule = ScheduledJob(
		name=payload.name or _derive_schedule_name(payload.url),
		url=payload.url,
		cron_expression=payload.cron,
		interval_seconds=payload.interval_seconds,
		run_at=payload.run_at,
		engine=payload.engine.value,
		active=True,
	)

	async with async_session() as session:
		session.add(schedule)
		await session.commit()
		await session.refresh(schedule)

	await scheduler_manager.add_job_from_schedule(schedule)

	return _serialize_schedule(schedule)


@router.get("", response_model=list[ScheduleResponse])
async def list_schedules(limit: int = Query(default=100, ge=1, le=1000)) -> list[ScheduleResponse]:
	stmt = select(ScheduledJob).order_by(ScheduledJob.name.asc()).limit(limit)

	async with async_session() as session:
		rows = await session.scalars(stmt)
		schedules = list(rows.all())

	return [_serialize_schedule(s) for s in schedules]


@router.delete("/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_schedule(schedule_id: str) -> Response:
	async with async_session() as session:
		schedule = await session.scalar(select(ScheduledJob).where(ScheduledJob.id == schedule_id))
		if schedule is None:
			raise HTTPException(status_code=404, detail=f"Schedule '{schedule_id}' not found")

		await session.delete(schedule)
		await session.commit()

	await scheduler_manager.remove_schedule_job(schedule_id)

	return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/{schedule_id}/toggle", response_model=ScheduleResponse)
async def toggle_schedule(schedule_id: str, payload: ScheduleToggleRequest | None = None) -> ScheduleResponse:
	schedule = await _load_schedule_or_404(schedule_id)
	new_active = (not bool(schedule.active)) if payload is None or payload.active is None else bool(payload.active)

	async with async_session() as session:
		row = await session.scalar(select(ScheduledJob).where(ScheduledJob.id == schedule_id))
		if row is None:
			raise HTTPException(status_code=404, detail=f"Schedule '{schedule_id}' not found")

		row.active = new_active
		await session.commit()
		await session.refresh(row)

	if bool(row.active):
		await scheduler_manager.add_job_from_schedule(row)
	else:
		await scheduler_manager.remove_schedule_job(schedule_id)

	return _serialize_schedule(row)
