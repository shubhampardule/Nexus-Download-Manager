from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, field_validator


class DownloadControlsUpdateRequest(BaseModel):
	global_bandwidth_kbps: int | None = None
	active_window_start: str | None = None
	active_window_end: str | None = None
	default_dir: str | None = None

	@field_validator("global_bandwidth_kbps")
	@classmethod
	def normalize_global_bandwidth(cls, value: int | None) -> int | None:
		if value is None:
			return None

		normalized = int(value)
		if normalized < 1:
			return None
		return normalized

	@field_validator("default_dir")
	@classmethod
	def normalize_default_dir(cls, value: str | None) -> str | None:
		if value is None:
			return None

		cleaned = value.strip()
		if not cleaned:
			raise ValueError("default_dir cannot be empty")

		return str(Path(cleaned).expanduser().resolve())


class DownloadControlsResponse(BaseModel):
	global_bandwidth_kbps: int | None
	active_window_start: str | None
	active_window_end: str | None
	default_dir: str
	window_enabled: bool


class TaskSpeedLimitUpdateRequest(BaseModel):
	speed_limit_kbps: int | None = None

	@field_validator("speed_limit_kbps")
	@classmethod
	def normalize_speed_limit(cls, value: int | None) -> int | None:
		if value is None:
			return None

		normalized = int(value)
		if normalized < 1:
			return None
		return normalized


class TaskSpeedLimitResponse(BaseModel):
	task_id: str
	speed_limit_kbps: int | None
	applied_immediately: bool = False
	note: str | None = None
