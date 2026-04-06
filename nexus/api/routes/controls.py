from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from nexus.api.schemas import (
	DownloadControlsResponse,
	DownloadControlsUpdateRequest,
	TaskSpeedLimitResponse,
	TaskSpeedLimitUpdateRequest,
)
from nexus.config.loader import get_config
from nexus.db.base import async_session
from nexus.db.models import DownloadTask
from nexus.engines.aria2_engine import aria2_engine
from nexus.orchestrator.controls import download_controls_state
from nexus.orchestrator.queue import download_queue

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/controls", tags=["controls"])


def _sync_runtime_download_config(values: dict[str, int | str | bool | None]) -> None:
	try:
		cfg = get_config()
		cfg.download.global_bandwidth_kbps = values.get("global_bandwidth_kbps")  # type: ignore[assignment]
		cfg.download.active_window_start = values.get("active_window_start")  # type: ignore[assignment]
		cfg.download.active_window_end = values.get("active_window_end")  # type: ignore[assignment]
		default_dir = values.get("default_dir")
		if isinstance(default_dir, str) and default_dir.strip():
			cfg.download.default_dir = default_dir
	except Exception:
		# Config sync is best-effort because runtime controls are source of truth.
		pass

	default_dir = values.get("default_dir")
	if isinstance(default_dir, str) and default_dir.strip():
		download_queue.default_download_dir = default_dir


async def _load_task_or_404(task_id: str) -> DownloadTask:
	async with async_session() as session:
		task = await session.scalar(select(DownloadTask).where(DownloadTask.id == task_id))
		if task is None:
			raise HTTPException(status_code=404, detail=f"Task '{task_id}' not found")
		return task


@router.get("/download", response_model=DownloadControlsResponse)
async def get_download_controls() -> DownloadControlsResponse:
	return DownloadControlsResponse.model_validate(download_controls_state.get_download_controls())


@router.patch("/download", response_model=DownloadControlsResponse)
async def update_download_controls(payload: DownloadControlsUpdateRequest) -> DownloadControlsResponse:
	updates = payload.model_dump(exclude_unset=True)

	if "active_window_start" in updates or "active_window_end" in updates:
		start = updates.get("active_window_start", download_controls_state.active_window_start)
		end = updates.get("active_window_end", download_controls_state.active_window_end)

		if bool(start) != bool(end):
			raise HTTPException(
				status_code=422,
				detail="Provide both active_window_start and active_window_end, or clear both.",
			)

		updates["active_window_start"] = start
		updates["active_window_end"] = end

	if not updates:
		return DownloadControlsResponse.model_validate(download_controls_state.get_download_controls())

	try:
		updated = download_controls_state.update_download_controls(**updates)
	except ValueError as exc:
		raise HTTPException(status_code=422, detail=str(exc)) from exc

	_sync_runtime_download_config(updated)

	try:
		await aria2_engine.set_global_bandwidth_cap(updated.get("global_bandwidth_kbps"))
	except Exception as exc:
		logger.warning("Failed applying aria2 global bandwidth cap immediately: %s", exc)

	return DownloadControlsResponse.model_validate(updated)


@router.get("/tasks/{task_id}/speed", response_model=TaskSpeedLimitResponse)
async def get_task_speed_limit(task_id: str) -> TaskSpeedLimitResponse:
	_ = await _load_task_or_404(task_id)

	return TaskSpeedLimitResponse(
		task_id=task_id,
		speed_limit_kbps=download_controls_state.get_task_speed_limit(task_id),
	)


@router.patch("/tasks/{task_id}/speed", response_model=TaskSpeedLimitResponse)
async def update_task_speed_limit(
	task_id: str,
	payload: TaskSpeedLimitUpdateRequest,
) -> TaskSpeedLimitResponse:
	task = await _load_task_or_404(task_id)
	status = (task.status or "").strip().lower()
	engine = (task.engine_used or "").strip().lower()

	try:
		download_controls_state.set_task_speed_limit(task_id, payload.speed_limit_kbps)
	except ValueError as exc:
		raise HTTPException(status_code=422, detail=str(exc)) from exc

	note: str | None = None
	applied_immediately = False

	if status in {"downloading", "paused"}:
		if engine == "aria2":
			try:
				await aria2_engine.set_task_speed_limit(task_id, payload.speed_limit_kbps)
				applied_immediately = True
				note = "Applied immediately to active aria2 task"
			except Exception as exc:
				note = f"Saved. Immediate apply failed: {exc}"
		else:
			note = "Saved. This engine applies speed limits on next start/retry."
	else:
		note = "Saved. Will apply when the task starts."

	return TaskSpeedLimitResponse(
		task_id=task_id,
		speed_limit_kbps=download_controls_state.get_task_speed_limit(task_id),
		applied_immediately=applied_immediately,
		note=note,
	)
