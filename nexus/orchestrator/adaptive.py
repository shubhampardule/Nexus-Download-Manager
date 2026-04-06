from __future__ import annotations

import asyncio
import logging
from collections import defaultdict, deque
from collections.abc import Sequence
from dataclasses import dataclass
from time import monotonic

from sqlalchemy import select

from nexus.db.base import async_session
from nexus.db.models import DownloadTask
from nexus.engines.aria2_engine import aria2_engine

logger = logging.getLogger(__name__)


@dataclass
class _AdaptiveDecision:
	action: str
	new_split: int
	reason: str


class AdaptiveChunkManager:
	def __init__(
		self,
		*,
		poll_interval_seconds: int = 10,
		speed_window_seconds: int = 30,
		drop_threshold: float = 0.30,
		min_split: int = 1,
		max_split: int = 16,
		default_split: int = 4,
		fast_speed_bps: int = 5_000_000,
	) -> None:
		self.poll_interval_seconds = max(1, poll_interval_seconds)
		self.speed_window_seconds = max(self.poll_interval_seconds, speed_window_seconds)
		self.drop_threshold = max(0.0, min(1.0, drop_threshold))
		self.min_split = max(1, min_split)
		self.max_split = max(self.min_split, max_split)
		self.default_split = min(max(default_split, self.min_split), self.max_split)
		self.fast_speed_bps = max(1, fast_speed_bps)

		self._speed_history: dict[str, deque[tuple[float, int]]] = defaultdict(deque)
		self._split_by_task: dict[str, int] = {}

		self._runner_task: asyncio.Task[None] | None = None
		self._stop_event = asyncio.Event()

	async def start(self) -> None:
		if self._runner_task and not self._runner_task.done():
			return

		self._stop_event.clear()
		self._runner_task = asyncio.create_task(self.run(), name="adaptive-chunk-manager")
		logger.info("AdaptiveChunkManager started")

	async def stop(self) -> None:
		self._stop_event.set()
		if self._runner_task:
			self._runner_task.cancel()
			await asyncio.gather(self._runner_task, return_exceptions=True)
			self._runner_task = None
		logger.info("AdaptiveChunkManager stopped")

	async def run(self) -> None:
		while not self._stop_event.is_set():
			try:
				await self.run_once()
			except asyncio.CancelledError:
				raise
			except Exception as exc:
				logger.exception("Adaptive manager loop error: %s", exc)

			try:
				await asyncio.wait_for(self._stop_event.wait(), timeout=self.poll_interval_seconds)
			except asyncio.TimeoutError:
				pass

	def _prune_history(self, task_id: str, now_ts: float) -> None:
		history = self._speed_history[task_id]
		cutoff = now_ts - self.speed_window_seconds
		while history and history[0][0] < cutoff:
			history.popleft()

	def _remove_stale_state(self, active_task_ids: set[str]) -> None:
		for task_id in list(self._speed_history.keys()):
			if task_id not in active_task_ids:
				self._speed_history.pop(task_id, None)
				self._split_by_task.pop(task_id, None)

	def _decide(self, task_id: str, speeds: Sequence[int], current_split: int) -> _AdaptiveDecision:
		if len(speeds) < 2:
			return _AdaptiveDecision(
				action="hold",
				new_split=current_split,
				reason="insufficient_speed_samples",
			)

		current_speed = speeds[-1]
		peak_speed = max(speeds)

		if peak_speed > 0 and current_speed <= int(peak_speed * (1 - self.drop_threshold)):
			next_split = min(self.max_split, current_split + 1)
			if next_split != current_split:
				return _AdaptiveDecision(
					action="increase",
					new_split=next_split,
					reason=(
						f"speed_drop_detected current={current_speed} peak={peak_speed} "
						f"drop_threshold={self.drop_threshold:.2f}"
					),
				)

		last_three = list(speeds[-3:])
		if len(last_three) >= 3 and min(last_three) >= self.fast_speed_bps and current_split > self.min_split:
			next_split = max(self.min_split, current_split - 1)
			return _AdaptiveDecision(
				action="decrease",
				new_split=next_split,
				reason=(
					f"consistently_fast speeds={last_three} fast_threshold={self.fast_speed_bps}"
				),
			)

		return _AdaptiveDecision(action="hold", new_split=current_split, reason="no_adjustment_needed")

	async def _fetch_active_aria2_tasks(self) -> list[DownloadTask]:
		async with async_session() as session:
			rows = await session.scalars(
				select(DownloadTask).where(
					DownloadTask.status == "downloading",
					DownloadTask.engine_used == "aria2",
				)
			)
			return list(rows.all())

	async def _apply_split(self, task_id: str, new_split: int, reason: str) -> bool:
		gid = aria2_engine.task_to_gid.get(task_id)
		if not gid:
			logger.info(
				"Adaptive decision task_id=%s split=%s action=skip reason=no_gid_mapping",
				task_id,
				new_split,
			)
			return False

		try:
			await aria2_engine.aria2_rpc("changeOption", [gid, {"split": str(new_split)}])
			self._split_by_task[task_id] = new_split
			logger.info(
				"Adaptive decision task_id=%s gid=%s action=apply split=%s reason=%s",
				task_id,
				gid,
				new_split,
				reason,
			)
			return True
		except Exception as exc:
			logger.warning(
				"Adaptive changeOption failed task_id=%s gid=%s split=%s reason=%s error=%s",
				task_id,
				gid,
				new_split,
				reason,
				exc,
			)
			return False

	async def run_once(self) -> None:
		active_tasks = await self._fetch_active_aria2_tasks()
		active_ids = {t.id for t in active_tasks}
		self._remove_stale_state(active_ids)

		if not active_tasks:
			logger.debug("Adaptive manager: no active aria2 tasks")
			return

		now_ts = monotonic()

		for task in active_tasks:
			history = self._speed_history[task.id]
			history.append((now_ts, int(task.speed_bps or 0)))
			self._prune_history(task.id, now_ts)

			speeds = [speed for _, speed in history]
			current_split = self._split_by_task.get(task.id, self.default_split)
			decision = self._decide(task.id, speeds, current_split)

			if decision.action == "hold":
				logger.info(
					"Adaptive decision task_id=%s action=hold split=%s reason=%s",
					task.id,
					current_split,
					decision.reason,
				)
				continue

			if decision.new_split == current_split:
				logger.info(
					"Adaptive decision task_id=%s action=%s split_unchanged=%s reason=%s",
					task.id,
					decision.action,
					current_split,
					decision.reason,
				)
				continue

			await self._apply_split(task.id, decision.new_split, decision.reason)


adaptive_chunk_manager = AdaptiveChunkManager()
