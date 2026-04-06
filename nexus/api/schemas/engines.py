from __future__ import annotations

from enum import Enum

from pydantic import BaseModel


class EngineRuntimeStatus(str, Enum):
	running = "running"
	stopped = "stopped"


class EngineStatusResponse(BaseModel):
	name: str
	status: EngineRuntimeStatus
	available: bool
	version: str | None = None
	detail: str | None = None


class EngineRecommendationResponse(BaseModel):
	url: str
	recommended_engine: str
	reason: str
