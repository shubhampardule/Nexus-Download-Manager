from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable
from itertools import count
from pathlib import Path
from typing import Any

from sqlalchemy import select, update

from nexus.config.loader import get_config
from nexus.db.base import async_session
from nexus.db.models import DownloadTask
from nexus.file_intel.detector import detect_file_type
from nexus.file_intel.organizer import organize_file
from nexus.orchestrator.controls import download_controls_state
from nexus.orchestrator.events import event_bus
from nexus.orchestrator.selector import EngineSelector, engine_selector

logger = logging.getLogger(__name__)

FailureHandler = Callable[[DownloadTask, Exception], Awaitable[bool | None] | bool | None]
EventPublisher = Callable[[str, dict[str, Any]], Awaitable[None] | None]


class _TaskRemovedError(RuntimeError):
	"""Raised when a task row disappears while a worker is still processing it."""


class DownloadQueue:
	def __init__(
		self,
		selector: EngineSelector | None = None,
		max_concurrent: int | None = None,
		default_download_dir: str | None = None,
		status_poll_interval_seconds: float = 1.0,
		max_status_poll_errors: int = 10,
		failure_handler: FailureHandler | None = None,
		event_publisher: EventPublisher | None = event_bus.publish,
	) -> None:
		self.selector = selector or engine_selector
		self.failure_handler = failure_handler
		self.event_publisher = event_publisher

		self.max_concurrent = max(1, max_concurrent or self._resolve_max_concurrent())
		self.default_download_dir = default_download_dir or self._resolve_default_download_dir()
		self.status_poll_interval_seconds = max(0.5, float(status_poll_interval_seconds))
		self.max_status_poll_errors = max(1, int(max_status_poll_errors))

		self.queue: asyncio.PriorityQueue[tuple[int, int, str | None]] = asyncio.PriorityQueue()
		self._counter = count()
		self._workers: list[asyncio.Task[None]] = []

	def _resolve_max_concurrent(self) -> int:
		try:
			cfg = get_config()
			return int(cfg.download.max_concurrent)
		except Exception:
			return 3

	def _resolve_default_download_dir(self) -> str:
		try:
			cfg = get_config()
			return str(Path(cfg.download.default_dir).expanduser().resolve())
		except Exception:
			return str(Path("./downloads").resolve())

	async def enqueue(self, task_id: str, priority: int = 0) -> None:
		# Python PriorityQueue picks the smallest value first;
		# use negative priority so larger priority numbers run earlier.
		priority_key = -int(priority)
		await self.queue.put((priority_key, next(self._counter), task_id))
		logger.info("Task enqueued: task_id=%s priority=%s", task_id, priority)

	async def _load_task(self, task_id: str) -> DownloadTask | None:
		async with async_session() as session:
			return await session.scalar(select(DownloadTask).where(DownloadTask.id == task_id))

	async def _update_task(self, task_id: str, **values: Any) -> None:
		if not values:
			return

		async with async_session() as session:
			await session.execute(
				update(DownloadTask).where(DownloadTask.id == task_id).values(**values)
			)
			await session.commit()

	@staticmethod
	def _engine_name(engine: Any) -> str:
		name = engine.__class__.__name__.replace("Engine", "").lower()
		if name in {"ytdlp", "aria2", "curl"}:
			return name
		return "auto"

	@staticmethod
	def _normalize_status(value: Any) -> str:
		return str(value or "").strip().lower()

	@staticmethod
	def _safe_int(value: Any) -> int | None:
		try:
			parsed = int(value)
		except (TypeError, ValueError):
			return None
		if parsed < 0:
			return None
		return parsed

	@classmethod
	def _derive_downloaded_bytes(cls, progress: Any, file_size_bytes: Any) -> int | None:
		total = cls._safe_int(file_size_bytes)
		if total is None or total <= 0:
			return None

		try:
			pct = float(progress or 0.0)
		except (TypeError, ValueError):
			pct = 0.0

		pct = max(0.0, min(100.0, pct))
		return int(round((pct / 100.0) * total))

	async def _wait_for_active_window(self, task_id: str) -> None:
		while not download_controls_state.is_within_active_window():
			task = await self._load_task(task_id)
			if task is None:
				raise _TaskRemovedError(f"Task '{task_id}' no longer exists.")

			await self._update_task(task_id, status="queued", speed_bps=0, eta_seconds=None)
			wait_seconds = download_controls_state.seconds_until_active_window()
			await asyncio.sleep(min(max(wait_seconds, 15), 300))

	async def _trigger_failure_handler(self, task: DownloadTask, exc: Exception) -> bool | None:
		if not self.failure_handler:
			return None

		result = self.failure_handler(task, exc)
		if inspect.isawaitable(result):
			result = await result

		return bool(result)

	async def _publish(self, event_type: str, payload: dict[str, Any]) -> None:
		if not self.event_publisher:
			return

		result = self.event_publisher(event_type, payload)
		if inspect.isawaitable(result):
			await result

	async def _maybe_auto_organize(self, task_id: str) -> str | None:
		try:
			cfg = get_config()
			if not bool(cfg.intelligence.auto_organize):
				return None
		except Exception:
			return None

		task = await self._load_task(task_id)
		if task is None or not task.file_path:
			return None

		source = Path(task.file_path).expanduser().resolve()
		if not source.exists() or not source.is_file():
			return None

		file_type = detect_file_type(source)
		try:
			return await organize_file(str(source), file_type)
		except Exception as exc:
			logger.warning(
				"Auto-organize skipped for task_id=%s path=%s reason=%s",
				task_id,
				source,
				exc,
			)
			return None

	async def _wait_for_terminal_status(
		self,
		task_id: str,
		engine: Any,
		engine_name: str,
	) -> tuple[str, dict[str, Any]]:
		poll_errors = 0

		while True:
			status_payload: dict[str, Any] = {}
			engine_status = ""

			try:
				raw_status = await engine.get_status(task_id)
				if isinstance(raw_status, dict):
					status_payload = raw_status
					engine_status = self._normalize_status(raw_status.get("status"))
				else:
					engine_status = self._normalize_status(raw_status)
				poll_errors = 0
			except asyncio.CancelledError:
				raise
			except Exception as exc:
				poll_errors += 1
				logger.warning(
					"Status poll error task_id=%s engine=%s attempt=%s/%s error=%s",
					task_id,
					engine_name,
					poll_errors,
					self.max_status_poll_errors,
					exc,
				)

			task = await self._load_task(task_id)
			if task is None:
				raise _TaskRemovedError(f"Task '{task_id}' no longer exists.")

			db_status = self._normalize_status(task.status)
			if engine_status == "downloading" or db_status == "downloading":
				progress_value = status_payload.get("progress", task.progress)
				speed_value = status_payload.get(
					"speed_bps",
					status_payload.get("download_speed", task.speed_bps),
				)
				eta_value = status_payload.get("eta_seconds", task.eta_seconds)

				file_size_bytes = self._safe_int(status_payload.get("total_length"))
				if file_size_bytes is None:
					file_size_bytes = self._safe_int(status_payload.get("file_size_bytes"))
				if file_size_bytes is None:
					file_size_bytes = self._safe_int(task.file_size_bytes)

				downloaded_bytes = self._safe_int(status_payload.get("completed_length"))
				if downloaded_bytes is None:
					downloaded_bytes = self._safe_int(status_payload.get("downloaded_bytes"))
				if downloaded_bytes is None:
					downloaded_bytes = self._derive_downloaded_bytes(
						progress_value,
						file_size_bytes,
					)

				try:
					normalized_progress = float(progress_value or 0.0)
				except (TypeError, ValueError):
					normalized_progress = 0.0

				await self._publish(
					"task.progress",
					{
						"task_id": task_id,
						"status": "downloading",
						"progress": max(0.0, min(100.0, normalized_progress)),
						"speed_bps": self._safe_int(speed_value) or 0,
						"speed_limit_kbps": download_controls_state.get_task_speed_limit(task_id),
						"eta_seconds": eta_value,
						"engine_used": engine_name,
						"file_path": status_payload.get("file_path") or task.file_path,
						"file_size_bytes": file_size_bytes,
						"downloaded_bytes": downloaded_bytes,
					},
				)

			if engine_status in {"done", "failed"}:
				if not status_payload:
					status_payload = {
						"status": engine_status,
						"progress": float(task.progress or 0.0),
						"error_message": task.error_message,
						"file_path": task.file_path,
					}
				return engine_status, status_payload

			if db_status in {"done", "failed"}:
				if not status_payload:
					status_payload = {
						"status": db_status,
						"progress": float(task.progress or 0.0),
						"error_message": task.error_message,
						"file_path": task.file_path,
					}
				return db_status, status_payload

			if poll_errors >= self.max_status_poll_errors:
				raise RuntimeError(
					f"Unable to fetch stable status for task '{task_id}' via engine '{engine_name}'."
				)

			await asyncio.sleep(self.status_poll_interval_seconds)

	async def _process_task(self, task_id: str) -> None:
		task = await self._load_task(task_id)
		if task is None:
			logger.warning("Task not found in DB; skipping task_id=%s", task_id)
			return

		preferred = task.engine_used or "auto"
		url = task.url

		try:
			await self._wait_for_active_window(task_id)

			engine = await self.selector.select(url, preferred=preferred)
			selected_engine_name = self._engine_name(engine)
			logger.info(
				"Worker processing task_id=%s with engine=%s url=%s",
				task_id,
				engine.__class__.__name__,
				url,
			)

			await self._update_task(
				task_id,
				status="downloading",
				error_message=None,
				engine_used=selected_engine_name,
			)
			await self._publish(
				"task.started",
				{
					"task_id": task_id,
					"url": url,
					"engine": selected_engine_name,
					"speed_limit_kbps": download_controls_state.get_task_speed_limit(task_id),
				},
			)
			await engine.start(task_id, url, self.default_download_dir)

			task_speed_limit = download_controls_state.get_task_speed_limit(task_id)
			if task_speed_limit is not None:
				set_limit = getattr(engine, "set_task_speed_limit", None)
				if callable(set_limit):
					try:
						maybe_awaitable = set_limit(task_id, task_speed_limit)
						if inspect.isawaitable(maybe_awaitable):
							await maybe_awaitable
					except Exception as exc:
						logger.warning(
							"Unable to apply task speed limit task_id=%s engine=%s: %s",
							task_id,
							selected_engine_name,
							exc,
						)

			terminal_status, terminal_payload = await self._wait_for_terminal_status(
				task_id,
				engine,
				selected_engine_name,
			)

			if terminal_status != "done":
				error_message = str(
					terminal_payload.get("error_message")
					or f"Download failed in engine '{selected_engine_name}'."
				)
				raise RuntimeError(error_message)

			organized_path = await self._maybe_auto_organize(task_id)
			done_values: dict[str, Any] = {
				"status": "done",
				"progress": 100.0,
				"error_message": None,
			}
			terminal_file_path = terminal_payload.get("file_path")
			if terminal_file_path and not organized_path:
				done_values["file_path"] = terminal_file_path
			if organized_path:
				done_values["file_path"] = organized_path

			final_file_size = self._safe_int(
				terminal_payload.get("total_length")
				or terminal_payload.get("file_size_bytes")
			)
			final_downloaded = self._safe_int(
				terminal_payload.get("completed_length")
				or terminal_payload.get("downloaded_bytes")
			)
			if final_downloaded is None:
				final_downloaded = self._derive_downloaded_bytes(100.0, final_file_size)

			await self._update_task(task_id, **done_values)
			await self._publish(
				"task.done",
				{
					"task_id": task_id,
					"url": url,
					"engine": selected_engine_name,
					"progress": 100.0,
					"speed_limit_kbps": download_controls_state.get_task_speed_limit(task_id),
					"file_path": done_values.get("file_path"),
					"file_size_bytes": final_file_size,
					"downloaded_bytes": final_downloaded,
				},
			)
		except _TaskRemovedError:
			logger.info("Task removed while processing; skipping finalization task_id=%s", task_id)
			return
		except Exception as exc:
			logger.exception("Task failed task_id=%s: %s", task_id, exc)
			recovered = await self._trigger_failure_handler(task, exc)

			if recovered:
				await self._publish(
					"task.done",
					{
						"task_id": task_id,
						"url": url,
						"engine": task.engine_used,
						"recovered": True,
					},
				)
				return

			if recovered is None:
				await self._update_task(task_id, status="failed", error_message=str(exc))
				await self._publish(
					"task.failed",
					{
						"task_id": task_id,
						"url": url,
						"engine": task.engine_used,
						"error": str(exc),
					},
				)

	async def worker(self) -> None:
		while True:
			_, _, task_id = await self.queue.get()
			try:
				if task_id is None:
					return
				await self._process_task(task_id)
			finally:
				self.queue.task_done()

	async def start_workers(self) -> None:
		if self._workers:
			logger.info("Workers already running (%s workers)", len(self._workers))
			return

		for _ in range(self.max_concurrent):
			self._workers.append(asyncio.create_task(self.worker()))

		logger.info("Started %s queue workers", self.max_concurrent)

	async def wait_until_idle(self) -> None:
		await self.queue.join()

	async def stop(self) -> None:
		if not self._workers:
			return

		for _ in self._workers:
			await self.queue.put((10**9, next(self._counter), None))

		await asyncio.gather(*self._workers, return_exceptions=True)
		self._workers.clear()
		logger.info("Queue workers stopped gracefully")


from nexus.orchestrator.retry import retry_manager

download_queue = DownloadQueue(failure_handler=retry_manager)
