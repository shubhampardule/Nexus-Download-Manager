from __future__ import annotations

import asyncio
import importlib
import shutil
import subprocess

from fastapi import APIRouter, HTTPException, Query
from pydantic import ValidationError

from nexus.api.schemas import (
	EngineRecommendationResponse,
	EngineRuntimeStatus,
	EngineStatusResponse,
	TaskCreateRequest,
)
from nexus.engines.aria2_engine import aria2_engine
from nexus.orchestrator.selector import engine_selector

router = APIRouter(prefix="/engines", tags=["engines"])


def _engine_name_from_instance(engine: object) -> str:
	name = engine.__class__.__name__.replace("Engine", "").lower()
	if name in {"aria2", "ytdlp", "curl"}:
		return name
	return "curl"


async def _aria2_status() -> EngineStatusResponse:
	try:
		result = await aria2_engine.aria2_rpc("getVersion", [], ensure_daemon=False)
		version: str | None = None
		if isinstance(result, dict):
			version = result.get("version")

		return EngineStatusResponse(
			name="aria2",
			status=EngineRuntimeStatus.running,
			available=True,
			version=version,
			detail="aria2 RPC reachable",
		)
	except Exception as exc:
		return EngineStatusResponse(
			name="aria2",
			status=EngineRuntimeStatus.stopped,
			available=False,
			detail=f"aria2 RPC unreachable: {exc}",
		)


def _ytdlp_status_sync() -> EngineStatusResponse:
	try:
		module = importlib.import_module("yt_dlp")
		version = str(getattr(module, "__version__", "")) or None
		return EngineStatusResponse(
			name="ytdlp",
			status=EngineRuntimeStatus.running,
			available=True,
			version=version,
			detail="yt-dlp import succeeded",
		)
	except Exception as exc:
		return EngineStatusResponse(
			name="ytdlp",
			status=EngineRuntimeStatus.stopped,
			available=False,
			detail=f"yt-dlp unavailable: {exc}",
		)


def _curl_status_sync() -> EngineStatusResponse:
	path = shutil.which("curl")
	if not path:
		return EngineStatusResponse(
			name="curl",
			status=EngineRuntimeStatus.stopped,
			available=False,
			detail="curl executable not found in PATH",
		)

	version: str | None = None
	try:
		result = subprocess.run(
			[path, "--version"],
			capture_output=True,
			text=True,
			timeout=5,
			check=False,
		)
		first_line = ""
		if result.stdout:
			first_line = result.stdout.splitlines()[0] if result.stdout.splitlines() else ""
		elif result.stderr:
			first_line = result.stderr.splitlines()[0] if result.stderr.splitlines() else ""
		version = first_line.strip() or None
	except Exception:
		version = None

	return EngineStatusResponse(
		name="curl",
		status=EngineRuntimeStatus.running,
		available=True,
		version=version,
		detail=f"curl executable found at {path}",
	)


@router.get("", response_model=list[EngineStatusResponse])
async def list_engines_status() -> list[EngineStatusResponse]:
	aria2 = await _aria2_status()
	ytdlp, curl = await asyncio.gather(
		asyncio.to_thread(_ytdlp_status_sync),
		asyncio.to_thread(_curl_status_sync),
	)
	return [aria2, ytdlp, curl]


@router.get("/recommend", response_model=EngineRecommendationResponse)
async def recommend_engine(url: str = Query(..., min_length=3, max_length=2048)) -> EngineRecommendationResponse:
	try:
		normalized_url = TaskCreateRequest(url=url).url
	except ValidationError as exc:
		first_error = exc.errors()[0] if exc.errors() else {"msg": "Invalid URL"}
		message = str(first_error.get("msg", "Invalid URL"))
		raise HTTPException(status_code=400, detail=message) from exc

	selected = await engine_selector.select(normalized_url, preferred="auto")
	selected_name = _engine_name_from_instance(selected)

	reason_map = {
		"ytdlp": "yt-dlp extractor can handle this URL",
		"aria2": "aria2 supports this URL scheme/resource",
		"curl": "fallback engine for unsupported/special URLs",
	}

	return EngineRecommendationResponse(
		url=normalized_url,
		recommended_engine=selected_name,
		reason=reason_map.get(selected_name, "engine selector decision"),
	)
