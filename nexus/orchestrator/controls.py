from __future__ import annotations

from datetime import datetime
from pathlib import Path

from nexus.config.loader import get_config


class DownloadControlsState:
	def __init__(self) -> None:
		self._task_speed_limits: dict[str, int] = {}
		self._global_bandwidth_kbps: int | None = None
		self._active_window_start: str | None = None
		self._active_window_end: str | None = None
		self._default_dir: str = str(Path("./downloads").resolve())
		self._load_defaults()

	def _load_defaults(self) -> None:
		try:
			cfg = get_config()
			download = cfg.download
			self._global_bandwidth_kbps = self._normalize_speed(
				getattr(download, "global_bandwidth_kbps", None)
			)
			self._active_window_start = self._normalize_window_time(
				getattr(download, "active_window_start", None)
			)
			self._active_window_end = self._normalize_window_time(
				getattr(download, "active_window_end", None)
			)
			self._default_dir = self._normalize_download_dir(
				getattr(download, "default_dir", None)
			)
		except Exception:
			# Keep controls usable with sensible runtime defaults.
			self._global_bandwidth_kbps = None
			self._active_window_start = None
			self._active_window_end = None
			self._default_dir = str(Path("./downloads").resolve())

	@staticmethod
	def _normalize_speed(value: int | None) -> int | None:
		if value is None:
			return None
		normalized = int(value)
		if normalized < 1:
			return None
		return normalized

	@staticmethod
	def _normalize_window_time(value: str | None) -> str | None:
		if value is None:
			return None

		cleaned = value.strip()
		if not cleaned:
			return None

		parts = cleaned.split(":")
		if len(parts) != 2:
			raise ValueError("Time window values must use HH:MM format")

		try:
			hour = int(parts[0])
			minute = int(parts[1])
		except ValueError as exc:
			raise ValueError("Time window values must use numeric HH:MM format") from exc

		if hour < 0 or hour > 23 or minute < 0 or minute > 59:
			raise ValueError("Time window values must be valid 24-hour HH:MM")

		return f"{hour:02d}:{minute:02d}"

	@staticmethod
	def _normalize_download_dir(value: str | None) -> str:
		if value is None:
			return str(Path("./downloads").resolve())

		cleaned = value.strip()
		if not cleaned:
			raise ValueError("default_dir cannot be empty")

		return str(Path(cleaned).expanduser().resolve())

	@staticmethod
	def _minutes(value: str) -> int:
		hour, minute = value.split(":")
		return int(hour) * 60 + int(minute)

	@property
	def global_bandwidth_kbps(self) -> int | None:
		return self._global_bandwidth_kbps

	@property
	def active_window_start(self) -> str | None:
		return self._active_window_start

	@property
	def active_window_end(self) -> str | None:
		return self._active_window_end

	@property
	def default_dir(self) -> str:
		return self._default_dir

	def get_download_controls(self) -> dict[str, int | str | bool | None]:
		window_enabled = bool(self._active_window_start and self._active_window_end)
		return {
			"global_bandwidth_kbps": self._global_bandwidth_kbps,
			"active_window_start": self._active_window_start,
			"active_window_end": self._active_window_end,
			"default_dir": self._default_dir,
			"window_enabled": window_enabled,
		}

	def update_download_controls(self, **updates: int | str | None) -> dict[str, int | str | bool | None]:
		if "global_bandwidth_kbps" in updates:
			self._global_bandwidth_kbps = self._normalize_speed(
				updates.get("global_bandwidth_kbps")  # type: ignore[arg-type]
			)

		if "active_window_start" in updates:
			self._active_window_start = self._normalize_window_time(
				updates.get("active_window_start")  # type: ignore[arg-type]
			)

		if "active_window_end" in updates:
			self._active_window_end = self._normalize_window_time(
				updates.get("active_window_end")  # type: ignore[arg-type]
			)

		if "default_dir" in updates:
			self._default_dir = self._normalize_download_dir(
				updates.get("default_dir")  # type: ignore[arg-type]
			)

		return self.get_download_controls()

	def get_task_speed_limit(self, task_id: str) -> int | None:
		return self._task_speed_limits.get(task_id)

	def set_task_speed_limit(self, task_id: str, speed_limit_kbps: int | None) -> None:
		if speed_limit_kbps is None:
			self._task_speed_limits.pop(task_id, None)
			return

		normalized = int(speed_limit_kbps)
		if normalized < 1:
			raise ValueError("speed_limit_kbps must be >= 1 when provided")
		self._task_speed_limits[task_id] = normalized

	def clear_task_speed_limit(self, task_id: str) -> None:
		self._task_speed_limits.pop(task_id, None)

	def is_within_active_window(self, now_local: datetime | None = None) -> bool:
		if not self._active_window_start or not self._active_window_end:
			return True

		now = now_local or datetime.now()
		start_minutes = self._minutes(self._active_window_start)
		end_minutes = self._minutes(self._active_window_end)
		current_minutes = now.hour * 60 + now.minute

		# Same start/end means unrestricted 24h window.
		if start_minutes == end_minutes:
			return True

		if start_minutes < end_minutes:
			return start_minutes <= current_minutes < end_minutes

		# Overnight window, e.g. 22:00 -> 06:00
		return current_minutes >= start_minutes or current_minutes < end_minutes

	def seconds_until_active_window(self, now_local: datetime | None = None) -> int:
		if not self._active_window_start or not self._active_window_end:
			return 0

		now = now_local or datetime.now()
		if self.is_within_active_window(now):
			return 0

		start_minutes = self._minutes(self._active_window_start)
		current_seconds = now.hour * 3600 + now.minute * 60 + now.second
		start_seconds = start_minutes * 60

		if current_seconds <= start_seconds:
			return max(1, start_seconds - current_seconds)

		return max(1, (24 * 3600 - current_seconds) + start_seconds)


download_controls_state = DownloadControlsState()
