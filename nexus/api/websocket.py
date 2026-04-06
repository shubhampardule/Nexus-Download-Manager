from __future__ import annotations

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status
from sqlalchemy import select

from nexus.api.security import is_websocket_request_authorized
from nexus.db.base import async_session
from nexus.db.models import DownloadTask
from nexus.orchestrator.controls import download_controls_state
from nexus.orchestrator.events import event_bus

router = APIRouter(tags=["websocket"])


def _derive_downloaded_bytes(task: DownloadTask) -> int | None:
	total = int(task.file_size_bytes or 0)
	if total <= 0:
		return None

	progress = max(0.0, min(100.0, float(task.progress or 0.0)))
	return int(round((progress / 100.0) * total))


def _serialize_task(task: DownloadTask) -> dict:
	return {
		"id": task.id,
		"url": task.url,
		"engine_used": task.engine_used,
		"status": task.status,
		"progress": float(task.progress or 0.0),
		"speed_bps": int(task.speed_bps or 0),
		"speed_limit_kbps": download_controls_state.get_task_speed_limit(task.id),
		"eta_seconds": task.eta_seconds,
		"file_path": task.file_path,
		"file_size_bytes": task.file_size_bytes,
		"downloaded_bytes": _derive_downloaded_bytes(task),
		"error_message": task.error_message,
		"retry_count": int(task.retry_count or 0),
		"priority": int(task.priority or 0),
	}


async def _fetch_active_tasks() -> list[dict]:
	active_statuses = {"queued", "downloading", "paused"}
	async with async_session() as session:
		rows = await session.scalars(
			select(DownloadTask)
			.where(DownloadTask.status.in_(active_statuses))
			.order_by(DownloadTask.created_at.desc())
		)
		tasks = list(rows.all())

	return [_serialize_task(task) for task in tasks]


@router.websocket("/ws")
async def websocket_events(websocket: WebSocket) -> None:
	if not is_websocket_request_authorized(websocket):
		await websocket.close(
			code=status.WS_1008_POLICY_VIOLATION,
			reason="Invalid or missing API key",
		)
		return

	await websocket.accept()
	subscriber = await event_bus.subscribe()

	try:
		initial_tasks = await _fetch_active_tasks()
		await websocket.send_json({
			"type": "initial.state",
			"payload": {"tasks": initial_tasks},
		})

		while True:
			event = await subscriber.get()
			await websocket.send_json(event)
	except WebSocketDisconnect:
		pass
	finally:
		await event_bus.unsubscribe(subscriber)
