from __future__ import annotations

import logging

from nexus.engines.aria2_engine import Aria2Engine, aria2_engine
from nexus.engines.base import BaseEngine
from nexus.engines.curl_engine import CurlEngine, curl_engine
from nexus.engines.ytdlp_engine import YTDLPEngine, ytdlp_engine

logger = logging.getLogger(__name__)


class EngineSelector:
	def __init__(
		self,
		ytdlp: YTDLPEngine = ytdlp_engine,
		aria2: Aria2Engine = aria2_engine,
		curl: CurlEngine = curl_engine,
	) -> None:
		self.ytdlp_engine = ytdlp
		self.aria2_engine = aria2
		self.curl_engine = curl
		self._engine_map: dict[str, BaseEngine] = {
			"ytdlp": self.ytdlp_engine,
			"aria2": self.aria2_engine,
			"curl": self.curl_engine,
		}

	def _get_engine_by_name(self, name: str) -> BaseEngine:
		key = (name or "").strip().lower()
		engine = self._engine_map.get(key)
		if not engine:
			raise ValueError(f"Unsupported engine '{name}'. Use one of: auto, ytdlp, aria2, curl.")
		return engine

	def _engine_name(self, engine: BaseEngine) -> str:
		for name, mapped_engine in self._engine_map.items():
			if mapped_engine is engine:
				return name
		return engine.__class__.__name__

	async def select(self, url: str, preferred: str = "auto") -> BaseEngine:
		preferred_normalized = (preferred or "auto").strip().lower()

		if preferred_normalized != "auto":
			selected = self._get_engine_by_name(preferred_normalized)
			logger.info(
				"Engine selected by explicit preference '%s': %s",
				preferred_normalized,
				self._engine_name(selected),
			)
			return selected

		try:
			if await self.ytdlp_engine.can_handle(url):
				logger.info("Engine selected: ytdlp (reason: yt-dlp reports URL is supported)")
				return self.ytdlp_engine
		except Exception as exc:
			logger.warning("yt-dlp can_handle check failed; falling through: %s", exc)

		try:
			if await self.aria2_engine.can_handle(url):
				logger.info("Engine selected: aria2 (reason: aria2 supports this URL/scheme)")
				return self.aria2_engine
		except Exception as exc:
			logger.warning("aria2 can_handle check failed; falling through: %s", exc)

		logger.info("Engine selected: curl (reason: fallback engine)")
		return self.curl_engine


engine_selector = EngineSelector()
