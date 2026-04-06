from __future__ import annotations

import json
from datetime import datetime
from enum import Enum
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator


class EngineChoice(str, Enum):
	auto = "auto"
	aria2 = "aria2"
	ytdlp = "ytdlp"
	curl = "curl"


class TaskStatusChoice(str, Enum):
	queued = "queued"
	downloading = "downloading"
	paused = "paused"
	done = "done"
	failed = "failed"


class TaskCreateRequest(BaseModel):
	url: str = Field(..., min_length=3, max_length=2048)
	engine: EngineChoice = EngineChoice.auto
	priority: int = 0
	tags: list[str] | None = None

	@field_validator("url")
	@classmethod
	def validate_url(cls, value: str) -> str:
		normalized = value.strip()
		if not normalized:
			raise ValueError("url cannot be empty")

		if normalized.lower().startswith("magnet:?"):
			return normalized

		parsed = urlparse(normalized)
		scheme = (parsed.scheme or "").lower()
		if scheme in {"http", "https", "ftp"} and parsed.netloc:
			return normalized

		raise ValueError("url must be a valid http/https/ftp or magnet URI")


class TaskResponse(BaseModel):
	id: str
	url: str
	engine_used: str
	status: str
	progress: float
	speed_bps: int
	speed_limit_kbps: int | None = None
	eta_seconds: int | None
	file_path: str | None
	file_size_bytes: int | None
	downloaded_bytes: int | None
	error_message: str | None
	created_at: datetime
	updated_at: datetime
	retry_count: int
	priority: int
	tags: list[str] = Field(default_factory=list)


def parse_tags(raw_tags: str | None) -> list[str]:
	if not raw_tags:
		return []

	try:
		decoded = json.loads(raw_tags)
	except json.JSONDecodeError:
		return [raw_tags]

	if decoded is None:
		return []

	if isinstance(decoded, list):
		return [str(item) for item in decoded]

	return [str(decoded)]
