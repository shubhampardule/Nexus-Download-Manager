from __future__ import annotations

import asyncio
import base64
import os
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import aiohttp
from sqlalchemy import update

from nexus.config.loader import get_config
from nexus.db.base import async_session
from nexus.db.models import DownloadTask
from nexus.engines.base import BaseEngine
from nexus.file_intel.renamer import build_download_path
from nexus.orchestrator.controls import download_controls_state


class Aria2Engine(BaseEngine):
	SUPPORTED_SCHEMES = {"http", "https", "ftp", "magnet"}
	TERMINAL_STATUSES = {"complete", "error", "removed"}

	def __init__(self) -> None:
		self.task_to_gid: dict[str, str] = {}
		self.gid_to_task: dict[str, str] = {}
		self._rpc_id = 0

		self.rpc_host = "localhost"
		self.rpc_port = 6800
		self.rpc_secret = ""
		self._load_runtime_config()

	def _load_runtime_config(self) -> None:
		try:
			cfg = get_config()
			self.rpc_host = cfg.aria2.host
			self.rpc_port = cfg.aria2.port
			self.rpc_secret = cfg.aria2.rpc_secret
		except Exception:
			self.rpc_host = os.getenv("ARIA2_HOST", "localhost")
			self.rpc_port = int(os.getenv("ARIA2_PORT", "6800"))
			self.rpc_secret = os.getenv("ARIA2_RPC_SECRET", "")

	@property
	def rpc_url(self) -> str:
		return f"http://{self.rpc_host}:{self.rpc_port}/jsonrpc"

	def _next_rpc_id(self) -> int:
		self._rpc_id += 1
		return self._rpc_id

	def _tokenized_params(self, params: list[Any]) -> list[Any]:
		if self.rpc_secret:
			return [f"token:{self.rpc_secret}", *params]
		return params

	async def _is_rpc_alive(self) -> bool:
		try:
			await self.aria2_rpc("getVersion", [], ensure_daemon=False)
			return True
		except Exception:
			return False

	async def ensure_daemon_running(self) -> None:
		if await self._is_rpc_alive():
			return

		command = [
			"aria2c",
			"--enable-rpc",
			"--rpc-listen-all",
			f"--rpc-listen-port={self.rpc_port}",
		]
		if os.name != "nt":
			command.append("--daemon")
		if self.rpc_secret:
			command.append(f"--rpc-secret={self.rpc_secret}")

		spawn_kwargs: dict[str, Any] = {
			"stdout": asyncio.subprocess.DEVNULL,
			"stderr": asyncio.subprocess.DEVNULL,
		}
		if os.name == "nt":
			# On Windows we detach and do not rely on --daemon behavior.
			spawn_kwargs["creationflags"] = (
				subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
			)

		try:
			proc = await asyncio.create_subprocess_exec(*command, **spawn_kwargs)
		except FileNotFoundError as exc:
			raise RuntimeError(
				"aria2c executable not found. Please install aria2 and ensure it is available in PATH."
			) from exc

		if os.name != "nt":
			await proc.wait()
			if proc.returncode != 0 and not await self._is_rpc_alive():
				raise RuntimeError(f"Failed to start aria2 daemon (exit code {proc.returncode}).")
		else:
			# Detached process may keep running; do not block indefinitely waiting for exit.
			try:
				await asyncio.wait_for(proc.wait(), timeout=0.75)
			except asyncio.TimeoutError:
				pass

		for _ in range(20):
			if await self._is_rpc_alive():
				return
			await asyncio.sleep(0.25)

		raise RuntimeError("aria2 RPC did not become ready after daemon startup.")

	async def aria2_rpc(
		self, method: str, params: list[Any] | None = None, *, ensure_daemon: bool = True
	) -> Any:
		if ensure_daemon:
			await self.ensure_daemon_running()

		rpc_params = self._tokenized_params(params or [])
		payload = {
			"jsonrpc": "2.0",
			"id": str(self._next_rpc_id()),
			"method": f"aria2.{method}",
			"params": rpc_params,
		}

		timeout = aiohttp.ClientTimeout(total=20)
		async with aiohttp.ClientSession(timeout=timeout) as session:
			async with session.post(self.rpc_url, json=payload) as response:
				if response.status != 200:
					body = await response.text()
					raise RuntimeError(
						f"aria2 RPC HTTP {response.status} for method '{method}': {body}"
					)
				data = await response.json(content_type=None)

		if "error" in data:
			error = data["error"]
			raise RuntimeError(
				f"aria2 RPC '{method}' failed: {error.get('message', 'unknown error')}"
			)

		return data.get("result")

	def _resolve_download_dir(self, dest_dir: str) -> Path:
		path = Path(dest_dir).expanduser().resolve()
		path.mkdir(parents=True, exist_ok=True)
		return path

	@staticmethod
	def _safe_int(value: Any) -> int:
		try:
			return int(value)
		except (TypeError, ValueError):
			return 0

	@staticmethod
	def _format_kbps_limit(value: int | None) -> str:
		if value is None:
			return "0"

		normalized = int(value)
		if normalized < 1:
			return "0"
		return f"{normalized}K"

	@staticmethod
	def _map_aria2_status(status: str) -> str:
		mapping = {
			"active": "downloading",
			"waiting": "queued",
			"paused": "paused",
			"complete": "done",
			"error": "failed",
			"removed": "failed",
		}
		return mapping.get(status, "queued")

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
			# Swallow DB update errors for now to keep engine operations resilient.
			pass

	def _get_gid_or_raise(self, task_id: str) -> str:
		gid = self.task_to_gid.get(task_id)
		if not gid:
			raise KeyError(f"No aria2 GID mapping found for task_id '{task_id}'.")
		return gid

	def _set_mapping(self, task_id: str, gid: str) -> None:
		self.task_to_gid[task_id] = gid
		self.gid_to_task[gid] = task_id

	def _remove_mapping(self, task_id: str) -> None:
		gid = self.task_to_gid.pop(task_id, None)
		if gid:
			self.gid_to_task.pop(gid, None)

	async def set_global_bandwidth_cap(self, bandwidth_kbps: int | None) -> None:
		limit = self._format_kbps_limit(bandwidth_kbps)
		await self.aria2_rpc(
			"changeGlobalOption",
			[{"max-overall-download-limit": limit}],
		)

	async def set_task_speed_limit(self, task_id: str, speed_limit_kbps: int | None) -> None:
		gid = self._get_gid_or_raise(task_id)
		limit = self._format_kbps_limit(speed_limit_kbps)
		await self.aria2_rpc(
			"changeOption",
			[gid, {"max-download-limit": limit}],
		)

	async def can_handle(self, url: str) -> bool:
		if not url:
			return False

		normalized = url.strip()
		if not normalized:
			return False

		if normalized.lower().startswith("magnet:"):
			return True

		parsed = urlparse(normalized)
		if parsed.scheme.lower() in self.SUPPORTED_SCHEMES:
			return True

		if normalized.lower().endswith(".torrent"):
			return True

		return False

	async def start(self, task_id: str, url: str, dest_dir: str) -> None:
		if not await self.can_handle(url):
			raise ValueError(f"Aria2Engine cannot handle URL: {url}")

		download_dir = self._resolve_download_dir(dest_dir)
		normalized_url = (url or "").strip()
		is_magnet = normalized_url.lower().startswith("magnet:")
		options: dict[str, str] = {
			"dir": str(download_dir),
			"continue": "true",
		}

		speed_limit_kbps = download_controls_state.get_task_speed_limit(task_id)
		if speed_limit_kbps is not None:
			options["max-download-limit"] = self._format_kbps_limit(speed_limit_kbps)

		torrent_path = Path(url).expanduser()
		if torrent_path.exists() and torrent_path.suffix.lower() == ".torrent":
			torrent_b64 = base64.b64encode(torrent_path.read_bytes()).decode("ascii")
			gid = await self.aria2_rpc("addTorrent", [torrent_b64, [], options])
		else:
			if not is_magnet:
				try:
					proposed = await build_download_path(normalized_url, download_dir, engine="aria2")
					if proposed is not None:
						options["out"] = proposed.name
				except Exception:
					pass

			gid = await self.aria2_rpc("addUri", [[url], options])

		if not isinstance(gid, str):
			raise RuntimeError("aria2 did not return a valid GID.")

		self._set_mapping(task_id, gid)
		await self._update_task(task_id, engine_used="aria2", status="downloading")

	async def pause(self, task_id: str) -> None:
		gid = self._get_gid_or_raise(task_id)
		await self.aria2_rpc("pause", [gid])
		await self._update_task(task_id, status="paused")

	async def resume(self, task_id: str) -> None:
		gid = self._get_gid_or_raise(task_id)
		await self.aria2_rpc("unpause", [gid])
		await self._update_task(task_id, status="downloading")

	async def cancel(self, task_id: str) -> None:
		gid = self._get_gid_or_raise(task_id)
		await self.aria2_rpc("remove", [gid])
		self._remove_mapping(task_id)
		await self._update_task(
			task_id,
			status="failed",
			error_message="Cancelled by user",
		)

	async def get_status(self, task_id: str) -> dict:
		gid = self._get_gid_or_raise(task_id)
		raw = await self.aria2_rpc(
			"tellStatus",
			[
				gid,
				[
					"status",
					"completedLength",
					"totalLength",
					"downloadSpeed",
					"errorMessage",
					"files",
				],
			],
		)

		if not isinstance(raw, dict):
			raise RuntimeError("Unexpected aria2 tellStatus response format.")

		completed_length = self._safe_int(raw.get("completedLength"))
		total_length = self._safe_int(raw.get("totalLength"))
		download_speed = self._safe_int(raw.get("downloadSpeed"))
		raw_status = str(raw.get("status", "waiting"))
		mapped_status = self._map_aria2_status(raw_status)

		progress = 0.0
		if total_length > 0:
			progress = round((completed_length / total_length) * 100, 2)

		eta_seconds: int | None = None
		remaining = max(total_length - completed_length, 0)
		if download_speed > 0 and remaining > 0:
			eta_seconds = remaining // download_speed

		files = raw.get("files")
		file_path: str | None = None
		if isinstance(files, list) and files and isinstance(files[0], dict):
			file_path = files[0].get("path")

		error_message = raw.get("errorMessage")
		if error_message is not None:
			error_message = str(error_message)

		status_payload = {
			"task_id": task_id,
			"gid": gid,
			"status": mapped_status,
			"raw_status": raw_status,
			"completed_length": completed_length,
			"total_length": total_length,
			"download_speed": download_speed,
			"speed_bps": download_speed,
			"progress": progress,
			"eta_seconds": eta_seconds,
			"error_message": error_message,
			"file_path": file_path,
			"file_size_bytes": total_length if total_length > 0 else None,
			"downloaded_bytes": completed_length,
		}

		await self._update_task(
			task_id,
			status=mapped_status,
			progress=progress,
			speed_bps=download_speed,
			eta_seconds=eta_seconds,
			file_path=file_path,
			file_size_bytes=total_length if total_length > 0 else None,
			error_message=error_message,
		)

		return status_payload


aria2_engine = Aria2Engine()
