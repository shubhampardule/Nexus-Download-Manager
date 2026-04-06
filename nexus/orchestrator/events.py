from __future__ import annotations

import asyncio
import logging
from typing import Any

from sqlalchemy import select

from nexus.db.base import async_session
from nexus.db.models import DownloadTask
from nexus.orchestrator.controls import download_controls_state

logger = logging.getLogger(__name__)

EventPayload = dict[str, Any]
EventMessage = dict[str, Any]


class EventBus:
	SUPPORTED_EVENT_TYPES = {
		"task.started",
		"task.progress",
		"task.paused",
		"task.done",
		"task.failed",
		"task.retrying",
		"engine.switched",
	}

	def __init__(self, progress_interval_seconds: float = 0.5) -> None:
		self.progress_interval_seconds = max(0.5, float(progress_interval_seconds))

		self._subscribers: set[asyncio.Queue[EventMessage]] = set()
		self._lock = asyncio.Lock()

		self._runner_task: asyncio.Task[None] | None = None
		self._stop_event = asyncio.Event()

	async def start(self) -> None:
		if self._runner_task and not self._runner_task.done():
			return

		self._stop_event.clear()
		self._runner_task = asyncio.create_task(
			self._progress_publisher_loop(),
			name="event-bus-progress-publisher",
		)
		logger.info("EventBus progress publisher started")

	async def stop(self) -> None:
		self._stop_event.set()
		if self._runner_task:
			self._runner_task.cancel()
			await asyncio.gather(self._runner_task, return_exceptions=True)
			self._runner_task = None
		logger.info("EventBus progress publisher stopped")

	async def subscribe(self, max_queue_size: int = 0) -> asyncio.Queue[EventMessage]:
		queue: asyncio.Queue[EventMessage] = asyncio.Queue(maxsize=max_queue_size)
		async with self._lock:
			self._subscribers.add(queue)

		await self.start()
		return queue

	async def unsubscribe(self, queue: asyncio.Queue[EventMessage]) -> None:
		async with self._lock:
			self._subscribers.discard(queue)
			no_subscribers = not self._subscribers

		if no_subscribers:
			await self.stop()

	async def publish(self, event_type: str, payload: EventPayload) -> None:
		if event_type not in self.SUPPORTED_EVENT_TYPES:
			logger.warning("Publishing unsupported event type '%s'", event_type)

		event: EventMessage = {
			"type": event_type,
			"payload": payload,
		}

		async with self._lock:
			subscribers = list(self._subscribers)

		for queue in subscribers:
			try:
				queue.put_nowait(event)
			except asyncio.QueueFull:
				logger.warning(
					"Dropping event '%s' for subscriber due to full queue",
					event_type,
				)

	async def _fetch_active_tasks(self) -> list[DownloadTask]:
		async with async_session() as session:
			result = await session.scalars(
				select(DownloadTask).where(DownloadTask.status == "downloading")
			)
			return list(result.all())

	@staticmethod
	def _derive_downloaded_bytes(task: DownloadTask) -> int | None:
		total = int(task.file_size_bytes or 0)
		if total <= 0:
			return None

		progress = max(0.0, min(100.0, float(task.progress or 0.0)))
		return int(round((progress / 100.0) * total))

	async def _progress_publisher_loop(self) -> None:
		while not self._stop_event.is_set():
			try:
				active_tasks = await self._fetch_active_tasks()
				for task in active_tasks:
					await self.publish(
						"task.progress",
						{
							"task_id": task.id,
							"status": task.status,
							"progress": task.progress,
							"speed_bps": task.speed_bps,
							"speed_limit_kbps": download_controls_state.get_task_speed_limit(task.id),
							"eta_seconds": task.eta_seconds,
							"engine_used": task.engine_used,
							"file_path": task.file_path,
							"file_size_bytes": task.file_size_bytes,
							"downloaded_bytes": self._derive_downloaded_bytes(task),
						},
					)
			except asyncio.CancelledError:
				raise
			except Exception as exc:
				logger.exception("EventBus progress publisher loop error: %s", exc)

			try:
				await asyncio.wait_for(
					self._stop_event.wait(), timeout=self.progress_interval_seconds
				)
			except asyncio.TimeoutError:
				pass


event_bus = EventBus()
