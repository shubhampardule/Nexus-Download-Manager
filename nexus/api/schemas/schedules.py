from __future__ import annotations

from datetime import datetime
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, model_validator

from nexus.api.schemas.tasks import EngineChoice


class ScheduleCreateRequest(BaseModel):
	url: str = Field(..., min_length=3, max_length=2048)
	name: str | None = Field(default=None, max_length=255)
	cron: str | None = Field(default=None, max_length=255)
	interval_seconds: int | None = Field(default=None, ge=1)
	run_at: datetime | None = None
	engine: EngineChoice = EngineChoice.auto

	@model_validator(mode="after")
	def validate_schedule_mode(self) -> "ScheduleCreateRequest":
		normalized = self.url.strip()
		if not normalized:
			raise ValueError("url cannot be empty")

		if not normalized.lower().startswith("magnet:?"):
			parsed = urlparse(normalized)
			scheme = (parsed.scheme or "").lower()
			if scheme not in {"http", "https", "ftp"} or not parsed.netloc:
				raise ValueError("url must be a valid http/https/ftp or magnet URI")

		self.url = normalized

		modes = [
			bool(self.cron and self.cron.strip()),
			self.interval_seconds is not None,
			self.run_at is not None,
		]
		if sum(1 for m in modes if m) != 1:
			raise ValueError(
				"Exactly one schedule mode must be provided: cron, interval_seconds, or run_at"
			)

		if self.name is not None:
			name = self.name.strip()
			self.name = name or None

		if self.cron is not None:
			cron = self.cron.strip()
			self.cron = cron or None

		return self


class ScheduleToggleRequest(BaseModel):
	active: bool | None = None


class ScheduleResponse(BaseModel):
	id: str
	name: str
	url: str
	cron_expression: str | None
	interval_seconds: int | None
	run_at: datetime | None
	engine: str
	last_run: datetime | None
	next_run: datetime | None
	active: bool

	model_config = ConfigDict(from_attributes=True)
