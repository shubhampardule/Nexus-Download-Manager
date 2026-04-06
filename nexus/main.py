from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from nexus.api.router import api_router
from nexus.api.security import is_http_auth_exempt, is_http_request_authorized
from nexus.db.base import init_db
from nexus.engines.aria2_engine import aria2_engine
from nexus.orchestrator.adaptive import adaptive_chunk_manager
from nexus.orchestrator.controls import download_controls_state
from nexus.orchestrator.events import event_bus
from nexus.orchestrator.queue import download_queue
from nexus.scheduler.jobs import scheduler_manager

logger = logging.getLogger(__name__)


def _resolve_cors_origins() -> list[str]:
	raw = os.getenv("NEXUS_CORS_ORIGINS", "*")
	origins = [part.strip() for part in raw.split(",") if part.strip()]
	return origins or ["*"]


@asynccontextmanager
async def lifespan(app: FastAPI):
	await init_db()

	try:
		await aria2_engine.ensure_daemon_running()
	except Exception as exc:
		logger.warning("aria2 daemon startup skipped/unavailable: %s", exc)

	try:
		await aria2_engine.set_global_bandwidth_cap(download_controls_state.global_bandwidth_kbps)
	except Exception as exc:
		logger.warning("Unable to apply startup global bandwidth cap: %s", exc)

	await download_queue.start_workers()
	await adaptive_chunk_manager.start()
	await scheduler_manager.start()
	await scheduler_manager.load_all_jobs()

	app.state.download_queue = download_queue
	app.state.adaptive_chunk_manager = adaptive_chunk_manager
	app.state.event_bus = event_bus
	app.state.scheduler_manager = scheduler_manager

	try:
		yield
	finally:
		await scheduler_manager.stop()
		await adaptive_chunk_manager.stop()
		await download_queue.stop()
		await event_bus.stop()


app = FastAPI(
	title="Download Nexus API",
	version="0.1.0-dev",
	lifespan=lifespan,
)

app.add_middleware(
	CORSMiddleware,
	allow_origins=_resolve_cors_origins(),
	allow_credentials=True,
	allow_methods=["*"],
	allow_headers=["*"],
)


@app.middleware("http")
async def api_key_auth_middleware(request: Request, call_next):
	if is_http_auth_exempt(request) or is_http_request_authorized(request):
		return await call_next(request)

	return JSONResponse(
		status_code=401,
		content={"detail": "Invalid or missing API key"},
	)

app.include_router(api_router)
