from __future__ import annotations

import asyncio
import ctypes
import os
import re
import signal
from ctypes import wintypes
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from sqlalchemy import update

from nexus.db.base import async_session
from nexus.db.models import DownloadTask
from nexus.engines.base import BaseEngine
from nexus.file_intel.renamer import build_download_path
from nexus.orchestrator.controls import download_controls_state


class CurlEngine(BaseEngine):
	PERCENT_RE = re.compile(r"(\d{1,3}(?:\.\d+)?)%")

	def __init__(self) -> None:
		self._processes: dict[str, asyncio.subprocess.Process] = {}
		self._status_cache: dict[str, dict[str, Any]] = {}

	@staticmethod
	async def _resolve_output_path(task_id: str, url: str, dest_dir: str) -> Path:
		target_dir = Path(dest_dir).expanduser().resolve()
		target_dir.mkdir(parents=True, exist_ok=True)

		resolved = await build_download_path(url, target_dir, engine="curl")
		if resolved is not None:
			return resolved

		parsed = urlparse(url)
		filename = unquote(Path(parsed.path).name) if parsed.path else ""
		if not filename:
			filename = f"{task_id}.bin"

		return target_dir / filename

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
			# Keep engine behavior resilient even if DB row isn't present yet.
			pass

	async def _consume_stream(self, task_id: str, stream: asyncio.StreamReader | None) -> None:
		if stream is None:
			return

		while True:
			chunk = await stream.read(256)
			if not chunk:
				return

			text = chunk.decode(errors="ignore")
			matches = self.PERCENT_RE.findall(text)
			if not matches:
				continue

			try:
				progress = round(float(matches[-1]), 2)
			except ValueError:
				continue

			self._update_status_cache(task_id, status="downloading", progress=progress)
			await self._update_task(task_id, status="downloading", progress=progress)

	@staticmethod
	def _suspend_windows_process(pid: int) -> None:
		PROCESS_SUSPEND_RESUME = 0x0800
		kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
		ntdll = ctypes.WinDLL("ntdll")

		handle = kernel32.OpenProcess(PROCESS_SUSPEND_RESUME, False, wintypes.DWORD(pid))
		if not handle:
			raise OSError("Failed to open process for suspension.")

		try:
			result = ntdll.NtSuspendProcess(handle)
			if result != 0:
				raise OSError(f"NtSuspendProcess failed with code {result}")
		finally:
			kernel32.CloseHandle(handle)

	@staticmethod
	def _resume_windows_process(pid: int) -> None:
		PROCESS_SUSPEND_RESUME = 0x0800
		kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
		ntdll = ctypes.WinDLL("ntdll")

		handle = kernel32.OpenProcess(PROCESS_SUSPEND_RESUME, False, wintypes.DWORD(pid))
		if not handle:
			raise OSError("Failed to open process for resume.")

		try:
			result = ntdll.NtResumeProcess(handle)
			if result != 0:
				raise OSError(f"NtResumeProcess failed with code {result}")
		finally:
			kernel32.CloseHandle(handle)

	async def can_handle(self, url: str) -> bool:
		# curl fallback is the last-resort engine and should attempt any URL.
		return True

	async def start(self, task_id: str, url: str, dest_dir: str) -> None:
		output_path = await self._resolve_output_path(task_id, url, dest_dir)

		await self._update_task(
			task_id,
			engine_used="curl",
			status="downloading",
			progress=0.0,
			speed_bps=0,
			file_path=str(output_path),
		)
		self._update_status_cache(
			task_id,
			status="downloading",
			progress=0.0,
			speed_bps=0,
			file_path=str(output_path),
		)

		speed_limit_kbps = download_controls_state.get_task_speed_limit(task_id)

		command = ["curl", "-L", "-C", "-", "--progress-bar", "-o", str(output_path), url]
		if speed_limit_kbps is not None:
			command[4:4] = ["--limit-rate", f"{int(speed_limit_kbps)}K"]

		try:
			proc = await asyncio.create_subprocess_exec(
				*command,
				stdout=asyncio.subprocess.PIPE,
				stderr=asyncio.subprocess.PIPE,
			)
		except FileNotFoundError as exc:
			raise RuntimeError(
				"curl executable not found. Please install curl and ensure it is available in PATH."
			) from exc

		self._processes[task_id] = proc

		stdout_reader = asyncio.create_task(self._consume_stream(task_id, proc.stdout))
		stderr_reader = asyncio.create_task(self._consume_stream(task_id, proc.stderr))

		return_code = await proc.wait()
		await asyncio.gather(stdout_reader, stderr_reader, return_exceptions=True)

		self._processes.pop(task_id, None)

		if return_code == 0:
			file_size = output_path.stat().st_size if output_path.exists() else None
			self._update_status_cache(
				task_id,
				status="done",
				progress=100.0,
				speed_bps=0,
				file_size_bytes=file_size,
				file_path=str(output_path),
			)
			await self._update_task(
				task_id,
				status="done",
				progress=100.0,
				speed_bps=0,
				file_size_bytes=file_size,
				file_path=str(output_path),
			)
			return

		error_message = f"curl exited with code {return_code}"
		self._update_status_cache(task_id, status="failed", error_message=error_message)
		await self._update_task(task_id, status="failed", error_message=error_message)
		raise RuntimeError(error_message)

	def _get_process(self, task_id: str) -> asyncio.subprocess.Process:
		proc = self._processes.get(task_id)
		if not proc:
			raise KeyError(f"No active curl process found for task_id '{task_id}'.")
		if proc.returncode is not None:
			raise RuntimeError(f"curl process for task_id '{task_id}' has already exited.")
		return proc

	async def pause(self, task_id: str) -> None:
		proc = self._get_process(task_id)

		if os.name == "nt":
			self._suspend_windows_process(proc.pid)
		else:
			os.kill(proc.pid, signal.SIGSTOP)

		self._update_status_cache(task_id, status="paused")
		await self._update_task(task_id, status="paused")

	async def resume(self, task_id: str) -> None:
		proc = self._get_process(task_id)

		if os.name == "nt":
			self._resume_windows_process(proc.pid)
		else:
			os.kill(proc.pid, signal.SIGCONT)

		self._update_status_cache(task_id, status="downloading")
		await self._update_task(task_id, status="downloading")

	async def cancel(self, task_id: str) -> None:
		proc = self._processes.get(task_id)
		if proc and proc.returncode is None:
			proc.terminate()
			try:
				await asyncio.wait_for(proc.wait(), timeout=5)
			except asyncio.TimeoutError:
				proc.kill()
				await proc.wait()

		self._processes.pop(task_id, None)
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


curl_engine = CurlEngine()
