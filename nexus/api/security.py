from __future__ import annotations

import hmac
import logging

from fastapi import Request, WebSocket

from nexus.config.loader import get_config

logger = logging.getLogger(__name__)

_DOCS_PATHS = {"/docs", "/redoc", "/openapi.json", "/favicon.ico"}
_warned_config_error = False


def _required_api_key() -> str:
	global _warned_config_error

	try:
		config = get_config()
		return str(config.server.api_key or "").strip()
	except Exception as exc:
		if not _warned_config_error:
			logger.warning("API key auth disabled because config could not be loaded: %s", exc)
			_warned_config_error = True
		return ""


def is_api_key_auth_enabled() -> bool:
	return bool(_required_api_key())


def is_http_auth_exempt(request: Request) -> bool:
	if request.method.upper() == "OPTIONS":
		return True
	return request.url.path in _DOCS_PATHS


def is_http_request_authorized(request: Request) -> bool:
	required_key = _required_api_key()
	if not required_key:
		return True

	provided_key = (request.headers.get("X-API-Key") or "").strip()
	return bool(provided_key) and hmac.compare_digest(provided_key, required_key)


def is_websocket_request_authorized(websocket: WebSocket) -> bool:
	required_key = _required_api_key()
	if not required_key:
		return True

	provided_key = (
		websocket.query_params.get("api_key")
		or websocket.headers.get("X-API-Key")
		or ""
	).strip()
	return bool(provided_key) and hmac.compare_digest(provided_key, required_key)
