from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select, update

from nexus.config.loader import get_config
from nexus.db.base import async_session
from nexus.db.models import DownloadTask
from nexus.engines.base import BaseEngine
from nexus.orchestrator.events import event_bus
from nexus.orchestrator.selector import EngineSelector, engine_selector

logger = logging.getLogger(__name__)

EventPublisher = Callable[[str, dict[str, Any]], Awaitable[None] | None]


@dataclass
class RetryPolicy:
	MAX_RETRIES: int = 3
	RETRY_DELAYS: Sequence[int] = (5, 30, 120)

	@property
	def max_retries(self) -> int:
		return int(self.MAX_RETRIES)

	@property
	def retry_delays(self) -> Sequence[int]:
		if not self.RETRY_DELAYS:
			return (0,)
		return self.RETRY_DELAYS


class RetryManager:
	ENGINE_PRIORITY = ("ytdlp", "aria2", "curl")

	def __init__(
		self,
		selector: EngineSelector | None = None,
		policy: RetryPolicy | None = None,
		event_publisher: EventPublisher | None = None,
		sleep_func: Callable[[float], Awaitable[None]] = asyncio.sleep,
		default_download_dir: str | None = None,
		status_poll_interval_seconds: float = 1.0,
		max_status_poll_errors: int = 10,
	) -> None:
		self.selector = selector or engine_selector
		self.policy = policy or RetryPolicy()
		self.event_publisher = event_publisher
		self.sleep_func = sleep_func
		self.default_download_dir = default_download_dir or self._resolve_default_download_dir()
		self.status_poll_interval_seconds = max(0.5, float(status_poll_interval_seconds))
		self.max_status_poll_errors = max(1, int(max_status_poll_errors))

	def _resolve_default_download_dir(self) -> str:
		try:
			cfg = get_config()
			return str(Path(cfg.download.default_dir).expanduser().resolve())
		except Exception:
			return str(Path("./downloads").resolve())

	async def _publish(self, event_type: str, payload: dict[str, Any]) -> None:
		if not self.event_publisher:
			return

		result = self.event_publisher(event_type, payload)
		if asyncio.iscoroutine(result):
			await result

	async def _update_task(self, task_id: str, **values: Any) -> None:
		if not values:
			return

		async with async_session() as session:
			await session.execute(
				update(DownloadTask).where(DownloadTask.id == task_id).values(**values)
			)
			await session.commit()

	async def _load_task(self, task_id: str) -> DownloadTask | None:
		async with async_session() as session:
			return await session.scalar(select(DownloadTask).where(DownloadTask.id == task_id))

	@staticmethod
	def _engine_name_from_instance(engine: BaseEngine) -> str:
		name = engine.__class__.__name__.replace("Engine", "").lower()
		if name in {"ytdlp", "aria2", "curl"}:
			return name
		return "curl"

	@staticmethod
	def _normalize_status(value: Any) -> str:
		return str(value or "").strip().lower()

	def _next_engine_names(self, current_engine_name: str) -> list[str]:
		current = (current_engine_name or "").strip().lower()
		ordered = list(self.ENGINE_PRIORITY)

		if current not in ordered:
			return ordered

		idx = ordered.index(current)
		return ordered[idx + 1 :]

	async def _sleep_before_retry(self, delay_seconds: float) -> None:
		if delay_seconds <= 0:
			return
		await self.sleep_func(delay_seconds)

	async def _wait_for_terminal_status(
		self,
		task_id: str,
		engine: BaseEngine,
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
					"Retry status poll error task_id=%s engine=%s attempt=%s/%s error=%s",
					task_id,
					engine_name,
					poll_errors,
					self.max_status_poll_errors,
					exc,
				)

			task = await self._load_task(task_id)
			if task is None:
				raise RuntimeError(f"Task '{task_id}' disappeared during retry processing.")

			db_status = self._normalize_status(task.status)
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
					f"Unable to fetch stable status for task '{task_id}' via engine '{engine_name}' during retry."
				)

			await self.sleep_func(self.status_poll_interval_seconds)

	async def _attempt_start(self, engine_name: str, task_id: str, url: str) -> None:
		engine = self.selector._get_engine_by_name(engine_name)
		await self._update_task(task_id, engine_used=engine_name, status="downloading")
		await engine.start(task_id, url, self.default_download_dir)

		terminal_status, terminal_payload = await self._wait_for_terminal_status(
			task_id,
			engine,
			engine_name,
		)
		if terminal_status == "done":
			return

		error_message = str(
			terminal_payload.get("error_message")
			or f"Download failed in engine '{engine_name}'."
		)
		raise RuntimeError(error_message)

	async def handle_failure(self, task: DownloadTask, initial_error: Exception) -> bool:
		task_id = task.id
		url = task.url
		retry_count = int(task.retry_count or 0)

		current_engine_name = (task.engine_used or "").strip().lower()
		if current_engine_name not in self.ENGINE_PRIORITY:
			selected = await self.selector.select(url)
			current_engine_name = self._engine_name_from_instance(selected)

		error_log: list[str] = [
			f"initial failure on {current_engine_name or 'unknown'}: {initial_error}"
		]

		# 1) Retry with same engine up to policy max retries.
		while retry_count < self.policy.max_retries:
			delay_index = min(retry_count, len(self.policy.retry_delays) - 1)
			delay_seconds = self.policy.retry_delays[delay_index]
			retry_count += 1

			await self._update_task(
				task_id,
				retry_count=retry_count,
				status="queued",
				error_message=f"retrying with {current_engine_name} in {delay_seconds}s",
			)

			await self._publish(
				"task.retrying",
				{
					"task_id": task_id,
					"engine": current_engine_name,
					"attempt": retry_count,
					"max_retries": self.policy.max_retries,
					"delay_seconds": delay_seconds,
				},
			)

			logger.info(
				"Retrying task_id=%s with engine=%s attempt=%s/%s after %ss",
				task_id,
				current_engine_name,
				retry_count,
				self.policy.max_retries,
				delay_seconds,
			)

			await self._sleep_before_retry(delay_seconds)

			try:
				await self._attempt_start(current_engine_name, task_id, url)
				await self._update_task(task_id, status="done", progress=100.0, error_message=None)
				return True
			except Exception as exc:
				error_log.append(
					f"{current_engine_name} retry {retry_count}/{self.policy.max_retries} failed: {exc}"
				)

		# 2) Retries exhausted on same engine -> try next engines in priority order.
		for fallback_engine_name in self._next_engine_names(current_engine_name):
			await self._publish(
				"engine.switched",
				{
					"task_id": task_id,
					"from_engine": current_engine_name,
					"to_engine": fallback_engine_name,
				},
			)

			logger.info(
				"Switching task_id=%s from engine=%s to fallback engine=%s",
				task_id,
				current_engine_name,
				fallback_engine_name,
			)

			retry_count += 1
			await self._update_task(
				task_id,
				retry_count=retry_count,
				engine_used=fallback_engine_name,
				status="queued",
			)

			try:
				await self._attempt_start(fallback_engine_name, task_id, url)
				await self._update_task(task_id, status="done", progress=100.0, error_message=None)
				return True
			except Exception as exc:
				error_log.append(f"fallback {fallback_engine_name} failed: {exc}")

		# 3) All retries/fallbacks failed -> final failure + event.
		full_error = "\n".join(error_log)
		await self._update_task(
			task_id,
			status="failed",
			retry_count=retry_count,
			error_message=full_error,
		)

		await self._publish(
			"task.failed",
			{
				"task_id": task_id,
				"error": full_error,
				"retry_count": retry_count,
			},
		)

		logger.error("Task failed permanently task_id=%s after retries.\n%s", task_id, full_error)
		return False

	async def __call__(self, task: DownloadTask, initial_error: Exception) -> bool:
		# Callable adapter so RetryManager can be wired directly as queue failure_handler.
		fresh_task = await self._load_task(task.id)
		if fresh_task is None:
			return False
		return await self.handle_failure(fresh_task, initial_error)


retry_manager = RetryManager(event_publisher=event_bus.publish)
