from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import select, update

from nexus.api.schemas import EngineChoice, TaskCreateRequest, TaskResponse, TaskStatusChoice, parse_tags
from nexus.config.loader import get_config
from nexus.db.base import async_session
from nexus.db.models import DownloadTask, FileRecord
from nexus.orchestrator.events import event_bus
from nexus.orchestrator.queue import download_queue
from nexus.orchestrator.selector import engine_selector
from nexus.orchestrator.controls import download_controls_state

router = APIRouter(prefix="/tasks", tags=["tasks"])


def _encode_tags(tags: list[str] | None) -> str | None:
	if not tags:
		return None

	cleaned = [tag.strip() for tag in tags if tag and tag.strip()]
	if not cleaned:
		return None

	return json.dumps(cleaned, ensure_ascii=False)


def _derive_downloaded_bytes(task: DownloadTask) -> int | None:
	total = int(task.file_size_bytes or 0)
	if total <= 0:
		return None

	progress = max(0.0, min(100.0, float(task.progress or 0.0)))
	return int(round((progress / 100.0) * total))


def _serialize_task(task: DownloadTask) -> TaskResponse:
	return TaskResponse(
		id=task.id,
		url=task.url,
		engine_used=task.engine_used,
		status=task.status,
		progress=float(task.progress or 0.0),
		speed_bps=int(task.speed_bps or 0),
		speed_limit_kbps=download_controls_state.get_task_speed_limit(task.id),
		eta_seconds=task.eta_seconds,
		file_path=task.file_path,
		file_size_bytes=task.file_size_bytes,
		downloaded_bytes=_derive_downloaded_bytes(task),
		error_message=task.error_message,
		created_at=task.created_at,
		updated_at=task.updated_at,
		retry_count=int(task.retry_count or 0),
		priority=int(task.priority or 0),
		tags=parse_tags(task.tags),
	)


async def _load_task_or_404(task_id: str) -> DownloadTask:
	async with async_session() as session:
		task = await session.scalar(select(DownloadTask).where(DownloadTask.id == task_id))
		if task is None:
			raise HTTPException(status_code=404, detail=f"Task '{task_id}' not found")
		return task


def _resolve_controllable_engine(task: DownloadTask):
	engine_name = (task.engine_used or "").strip().lower()
	if engine_name not in {"aria2", "ytdlp", "curl"}:
		raise HTTPException(
			status_code=409,
			detail=(
				"Task is not bound to a controllable engine yet. "
				"Wait until it starts downloading and receives a concrete engine assignment."
			),
		)

	return engine_name, engine_selector._get_engine_by_name(engine_name)


def _path_candidates(raw_path: str | None) -> list[Path]:
	if not raw_path or not raw_path.strip():
		return []

	raw = Path(raw_path.strip()).expanduser()
	candidates: list[Path] = [raw]

	if raw.is_absolute():
		candidates.append(raw.resolve(strict=False))
	else:
		cwd_candidate = (Path.cwd() / raw).expanduser()
		candidates.extend([
			cwd_candidate,
			cwd_candidate.resolve(strict=False),
		])

		try:
			cfg = get_config()
			default_dir = Path(cfg.download.default_dir).expanduser()
			default_candidate = default_dir / raw
			candidates.extend([
				default_candidate,
				default_candidate.resolve(strict=False),
			])
		except Exception:
			pass

	seen: set[str] = set()
	unique: list[Path] = []
	for candidate in candidates:
		key = str(candidate)
		if key in seen:
			continue
		seen.add(key)
		unique.append(candidate)

	return unique


async def _delete_candidates(candidates: list[Path]) -> None:
	for path in candidates:
		if not path.exists():
			continue

		if not path.is_file():
			raise HTTPException(
				status_code=409,
				detail=f"Path '{path}' exists but is not a file; refusing delete.",
			)

		try:
			await asyncio.to_thread(path.unlink)
		except OSError as exc:
			raise HTTPException(
				status_code=409,
				detail=f"Failed to delete file '{path}': {exc}",
			) from exc


@router.post("", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
async def create_task(payload: TaskCreateRequest) -> TaskResponse:
	new_task = DownloadTask(
		url=payload.url,
		engine_used=payload.engine.value,
		status="queued",
		progress=0.0,
		speed_bps=0,
		eta_seconds=None,
		error_message=None,
		retry_count=0,
		priority=int(payload.priority),
		tags=_encode_tags(payload.tags),
	)

	async with async_session() as session:
		session.add(new_task)
		await session.commit()
		await session.refresh(new_task)

	try:
		await download_queue.enqueue(new_task.id, priority=new_task.priority)
	except Exception as exc:
		async with async_session() as session:
			await session.execute(
				update(DownloadTask)
				.where(DownloadTask.id == new_task.id)
				.values(status="failed", error_message=f"enqueue failed: {exc}")
			)
			await session.commit()
		raise HTTPException(status_code=500, detail=f"Failed to enqueue task: {exc}") from exc

	return _serialize_task(new_task)


@router.get("", response_model=list[TaskResponse])
async def list_tasks(
	status_filter: TaskStatusChoice | None = Query(default=None, alias="status"),
	limit: int = Query(default=50, ge=1, le=500),
) -> list[TaskResponse]:
	stmt = select(DownloadTask).order_by(DownloadTask.created_at.desc()).limit(limit)
	if status_filter is not None:
		stmt = stmt.where(DownloadTask.status == status_filter.value)

	async with async_session() as session:
		rows = await session.scalars(stmt)
		tasks = list(rows.all())

	return [_serialize_task(task) for task in tasks]


@router.get("/{task_id}", response_model=TaskResponse)
async def get_task(task_id: str) -> TaskResponse:
	task = await _load_task_or_404(task_id)
	return _serialize_task(task)


@router.patch("/{task_id}/pause", response_model=TaskResponse)
async def pause_task(task_id: str) -> TaskResponse:
	task = await _load_task_or_404(task_id)
	if task.status != "downloading":
		raise HTTPException(
			status_code=409,
			detail=(
				f"Task '{task_id}' is in status '{task.status}'. "
				"Only tasks in 'downloading' state can be paused."
			),
		)

	engine_name, engine = _resolve_controllable_engine(task)

	try:
		await engine.pause(task_id)
	except Exception as exc:
		raise HTTPException(
			status_code=409,
			detail=f"Unable to pause task via engine '{engine_name}': {exc}",
		) from exc

	await event_bus.publish("task.paused", {"task_id": task_id, "engine": engine_name})
	updated = await _load_task_or_404(task_id)
	return _serialize_task(updated)


@router.patch("/{task_id}/resume", response_model=TaskResponse)
async def resume_task(task_id: str) -> TaskResponse:
	task = await _load_task_or_404(task_id)
	if task.status != "paused":
		raise HTTPException(
			status_code=409,
			detail=(
				f"Task '{task_id}' is in status '{task.status}'. "
				"Only tasks in 'paused' state can be resumed."
			),
		)

	engine_name, engine = _resolve_controllable_engine(task)

	try:
		await engine.resume(task_id)
	except Exception as exc:
		raise HTTPException(
			status_code=409,
			detail=f"Unable to resume task via engine '{engine_name}': {exc}",
		) from exc

	updated = await _load_task_or_404(task_id)
	return _serialize_task(updated)


@router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_task(task_id: str) -> Response:
	task = await _load_task_or_404(task_id)

	engine_name = (task.engine_used or "").strip().lower()
	if task.status in {"downloading", "paused"} and engine_name in {"aria2", "ytdlp", "curl"}:
		engine = engine_selector._get_engine_by_name(engine_name)
		try:
			await engine.cancel(task_id)
		except Exception:
			# Continue deleting DB record even if process/gid mapping is already gone.
			pass

	raw_paths: list[str | None] = [task.file_path]
	async with async_session() as session:
		file_rows = await session.scalars(
			select(FileRecord.file_path).where(FileRecord.task_id == task_id)
		)
		raw_paths.extend(list(file_rows.all()))

	all_candidates: list[Path] = []
	for raw_path in raw_paths:
		all_candidates.extend(_path_candidates(raw_path))

	await _delete_candidates(all_candidates)

	async with async_session() as session:
		task_row = await session.scalar(select(DownloadTask).where(DownloadTask.id == task_id))
		if task_row is None:
			return Response(status_code=status.HTTP_204_NO_CONTENT)

		await session.delete(task_row)
		await session.commit()

	return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{task_id}/retry", response_model=TaskResponse)
async def retry_task(task_id: str) -> TaskResponse:
	task = await _load_task_or_404(task_id)
	if task.status == "downloading":
		raise HTTPException(
			status_code=409,
			detail=f"Task '{task_id}' is currently downloading. Pause/cancel it before retrying.",
		)
	if task.status == "queued":
		raise HTTPException(status_code=409, detail=f"Task '{task_id}' is already queued.")

	async with async_session() as session:
		await session.execute(
			update(DownloadTask)
			.where(DownloadTask.id == task_id)
			.values(
				status="queued",
				progress=0.0,
				speed_bps=0,
				eta_seconds=None,
				error_message=None,
				retry_count=0,
			)
		)
		await session.commit()

	updated = await _load_task_or_404(task_id)
	await download_queue.enqueue(task_id, priority=updated.priority)
	return _serialize_task(updated)
