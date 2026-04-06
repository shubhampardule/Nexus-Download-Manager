from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yt_dlp
from sqlalchemy import update
from yt_dlp.extractor import gen_extractors

from nexus.db.base import async_session
from nexus.db.models import DownloadTask
from nexus.engines.base import BaseEngine
from nexus.orchestrator.controls import download_controls_state


@dataclass
class _YTDLPTaskControl:
	pause_event: threading.Event
	cancel_event: threading.Event
	loop: asyncio.AbstractEventLoop
	future: asyncio.Future | None = None


class YTDLPEngine(BaseEngine):
	def __init__(self) -> None:
		self._controls: dict[str, _YTDLPTaskControl] = {}
		self._status_cache: dict[str, dict[str, Any]] = {}
		self._thread_local = threading.local()

	@staticmethod
	def _safe_int(value: Any) -> int:
		try:
			return int(value)
		except (TypeError, ValueError):
			return 0

	@staticmethod
	def _parse_percent(percent_text: str | None) -> float | None:
		if not percent_text:
			return None

		cleaned = percent_text.replace("%", "").strip()
		if not cleaned:
			return None

		try:
			return float(cleaned)
		except ValueError:
			return None

	def _update_status_cache(self, task_id: str, **values: Any) -> None:
		current = self._status_cache.get(task_id, {"task_id": task_id})
		current.update(values)
		self._status_cache[task_id] = current

	async def _update_task(self, task_id: str, **values: Any) -> None:
		if not values:
			return

		try:
			async with async_session() as session:
				await session.execute(
					update(DownloadTask).where(DownloadTask.id == task_id).values(**values)
				)
				await session.commit()
		except Exception:
			# Keep download path resilient even if DB isn't initialized or row is absent.
			pass

	def _schedule_db_update(self, task_id: str, **values: Any) -> None:
		control = self._controls.get(task_id)
		if not control:
			return

		future = asyncio.run_coroutine_threadsafe(self._update_task(task_id, **values), control.loop)

		def _consume_result(fut: Any) -> None:
			try:
				fut.result()
			except Exception:
				pass

		future.add_done_callback(_consume_result)

	def _progress_hook(self, d: dict[str, Any]) -> None:
		task_id = getattr(self._thread_local, "task_id", None)
		if not task_id:
			return

		control = self._controls.get(task_id)
		if not control:
			return

		if control.cancel_event.is_set():
			raise RuntimeError("Download cancelled")

		while not control.pause_event.is_set():
			if control.cancel_event.is_set():
				raise RuntimeError("Download cancelled")
			time.sleep(0.2)

		raw_status = str(d.get("status", ""))

		if raw_status == "downloading":
			percent = self._parse_percent(d.get("_percent_str"))
			downloaded_bytes = self._safe_int(d.get("downloaded_bytes"))
			total_bytes = self._safe_int(d.get("total_bytes") or d.get("total_bytes_estimate"))
			if percent is None and total_bytes > 0 and downloaded_bytes >= 0:
				percent = (downloaded_bytes / total_bytes) * 100

			speed_bps = self._safe_int(d.get("speed"))
			eta_seconds: int | None = None
			if d.get("eta") is not None:
				eta_seconds = self._safe_int(d.get("eta"))

			file_path = d.get("filename")

			cache_values: dict[str, Any] = {
				"status": "downloading",
				"raw_status": raw_status,
				"download_speed": speed_bps,
				"speed_bps": speed_bps,
				"eta_seconds": eta_seconds,
				"file_path": file_path,
				"downloaded_bytes": downloaded_bytes,
			}
			if total_bytes > 0:
				cache_values["file_size_bytes"] = total_bytes
			if percent is not None:
				cache_values["progress"] = round(percent, 2)

			self._update_status_cache(task_id, **cache_values)

			db_values: dict[str, Any] = {
				"status": "downloading",
				"speed_bps": speed_bps,
				"eta_seconds": eta_seconds,
				"file_path": file_path,
			}
			if total_bytes > 0:
				db_values["file_size_bytes"] = total_bytes
			if percent is not None:
				db_values["progress"] = round(percent, 2)

			self._schedule_db_update(task_id, **db_values)

		elif raw_status == "finished":
			file_path = d.get("filename")
			total_bytes = self._safe_int(d.get("total_bytes") or d.get("total_bytes_estimate"))

			self._update_status_cache(
				task_id,
				status="done",
				raw_status=raw_status,
				progress=100.0,
				download_speed=0,
				speed_bps=0,
				eta_seconds=0,
				file_path=file_path,
				file_size_bytes=total_bytes if total_bytes > 0 else None,
				downloaded_bytes=total_bytes if total_bytes > 0 else None,
			)

			self._schedule_db_update(
				task_id,
				status="done",
				progress=100.0,
				speed_bps=0,
				eta_seconds=0,
				file_path=file_path,
				file_size_bytes=total_bytes if total_bytes > 0 else None,
			)

	async def can_handle(self, url: str) -> bool:
		normalized = (url or "").strip()
		if not normalized:
			return False

		parsed = urlparse(normalized)
		if parsed.scheme and parsed.scheme.lower() not in {"http", "https"}:
			return False

		loop = asyncio.get_running_loop()

		def _check() -> bool:
			try:
				for extractor in gen_extractors():
					if extractor.suitable(normalized):
						ie_name = getattr(extractor, "IE_NAME", "")
						if ie_name and ie_name != "generic":
							return True

				ydl_opts = {
					"quiet": True,
					"no_warnings": True,
					"skip_download": True,
					"socket_timeout": 10,
				}
				with yt_dlp.YoutubeDL(ydl_opts) as ydl:
					info = ydl.extract_info(normalized, download=False)

				extractor_key = ""
				if isinstance(info, dict):
					extractor_key = str(
						info.get("extractor_key")
						or info.get("extractor")
						or ""
					).lower()

				# Generic extraction usually means this is a plain file URL and should
				# be delegated to aria2/curl rather than yt-dlp.
				if extractor_key in {"generic", "genericie"}:
					return False

				return bool(extractor_key)
			except Exception:
				return False

		return await loop.run_in_executor(None, _check)

	async def start(self, task_id: str, url: str, dest_dir: str) -> None:
		if not await self.can_handle(url):
			raise ValueError(f"YTDLPEngine cannot handle URL: {url}")

		download_dir = Path(dest_dir).expanduser().resolve()
		download_dir.mkdir(parents=True, exist_ok=True)

		loop = asyncio.get_running_loop()
		control = _YTDLPTaskControl(
			pause_event=threading.Event(),
			cancel_event=threading.Event(),
			loop=loop,
		)
		control.pause_event.set()
		self._controls[task_id] = control

		self._update_status_cache(task_id, status="downloading", progress=0.0, speed_bps=0)
		await self._update_task(task_id, engine_used="ytdlp", status="downloading", progress=0.0)

		outtmpl = f"{download_dir.as_posix()}/%(title)s.%(ext)s"
		speed_limit_kbps = download_controls_state.get_task_speed_limit(task_id)

		def _download_sync() -> None:
			self._thread_local.task_id = task_id
			ydl_opts = {
				"outtmpl": outtmpl,
				"progress_hooks": [self._progress_hook],
				"quiet": True,
				"no_warnings": True,
				"format": "bestvideo[ext=mp4][height<=1080]+bestaudio[ext=m4a]/bestvideo[height<=1080]+bestaudio/best[ext=mp4][height<=1080]/best[height<=1080]/best",
				"merge_output_format": "mp4",
				"ffmpeg_location": r"C:\Users\shubh\AppData\Local\Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-8.1-full_build\bin\ffmpeg.exe",
			}
			if speed_limit_kbps is not None:
				ydl_opts["ratelimit"] = int(speed_limit_kbps) * 1024
			with yt_dlp.YoutubeDL(ydl_opts) as ydl:
				ydl.download([url])

		control.future = loop.run_in_executor(None, _download_sync)

		try:
			await control.future
			if control.cancel_event.is_set():
				self._update_status_cache(task_id, status="failed", error_message="Cancelled by user")
				await self._update_task(task_id, status="failed", error_message="Cancelled by user")
			elif self._status_cache.get(task_id, {}).get("status") != "done":
				self._update_status_cache(task_id, status="done", progress=100.0, speed_bps=0)
				await self._update_task(task_id, status="done", progress=100.0, speed_bps=0)
		except Exception as exc:
			if control.cancel_event.is_set():
				self._update_status_cache(task_id, status="failed", error_message="Cancelled by user")
				await self._update_task(task_id, status="failed", error_message="Cancelled by user")
				return

			self._update_status_cache(task_id, status="failed", error_message=str(exc))
			await self._update_task(task_id, status="failed", error_message=str(exc))
			raise
		finally:
			self._controls.pop(task_id, None)
			if getattr(self._thread_local, "task_id", None) == task_id:
				self._thread_local.task_id = None

	async def pause(self, task_id: str) -> None:
		control = self._controls.get(task_id)
		if not control:
			raise KeyError(f"No active yt-dlp task found for task_id '{task_id}'.")

		control.pause_event.clear()
		self._update_status_cache(task_id, status="paused")
		await self._update_task(task_id, status="paused")

	async def resume(self, task_id: str) -> None:
		control = self._controls.get(task_id)
		if not control:
			raise KeyError(f"No active yt-dlp task found for task_id '{task_id}'.")

		control.pause_event.set()
		self._update_status_cache(task_id, status="downloading")
		await self._update_task(task_id, status="downloading")

	async def cancel(self, task_id: str) -> None:
		control = self._controls.get(task_id)
		if not control:
			self._update_status_cache(task_id, status="failed", error_message="Cancelled by user")
			await self._update_task(task_id, status="failed", error_message="Cancelled by user")
			return

		control.cancel_event.set()
		control.pause_event.set()
		self._update_status_cache(task_id, status="failed", error_message="Cancelled by user")
		await self._update_task(task_id, status="failed", error_message="Cancelled by user")

	async def get_status(self, task_id: str) -> dict:
		status = self._status_cache.get(task_id)
		if status:
			return dict(status)

		return {
			"task_id": task_id,
			"status": "unknown",
			"progress": 0.0,
			"speed_bps": 0,
			"eta_seconds": None,
			"error_message": None,
		}


ytdlp_engine = YTDLPEngine()
