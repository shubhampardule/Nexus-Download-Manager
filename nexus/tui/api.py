"""Shared HTTP / WebSocket helpers for the Nexus TUI."""
from __future__ import annotations

import os
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import aiohttp


def get_api_base() -> str:
    raw = os.getenv("NEXUS_API_URL", "http://localhost:8080").strip()
    return (raw or "http://localhost:8080").rstrip("/")


def get_api_key() -> str:
    return os.getenv("NEXUS_API_KEY", "").strip()


def _auth_headers() -> dict[str, str]:
    api_key = get_api_key()
    if not api_key:
        return {}
    return {"X-API-Key": api_key}


def _append_ws_api_key(url: str) -> str:
    api_key = get_api_key()
    if not api_key:
        return url

    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["api_key"] = api_key
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def get_ws_url() -> str:
    override = os.getenv("NEXUS_WS_URL", "").strip()
    if override:
        return _append_ws_api_key(override)
    base = get_api_base()
    if base.startswith("https://"):
        return _append_ws_api_key(f"wss://{base.removeprefix('https://')}/ws")
    return _append_ws_api_key(f"ws://{base.removeprefix('http://')}/ws")


def short_session(total: float = 10, connect: float = 4) -> aiohttp.ClientSession:
    return aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=total, connect=connect),
        headers=_auth_headers(),
    )


def stream_session() -> aiohttp.ClientSession:
    return aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=None, connect=6),
        headers=_auth_headers(),
    )


async def read_body(resp: aiohttp.ClientResponse) -> Any:
    ct = (resp.headers.get("Content-Type") or "").lower()
    if "application/json" in ct:
        try:
            return await resp.json()
        except Exception:
            return {}
    text = (await resp.text()).strip()
    return {"detail": text} if text else {}


def extract_error(body: Any) -> str:
    if isinstance(body, dict):
        detail = body.get("detail")
        if isinstance(detail, str) and detail:
            return detail
        if isinstance(detail, list) and detail:
            first = detail[0]
            if isinstance(first, dict):
                return str(first.get("msg") or first)
            return str(first)
    return "Request failed"


# ── formatting helpers used across widgets ────────────────────────────────────

def fmt_speed(bps: int | float | None) -> str:
    v = max(0, int(bps or 0))
    if v == 0:
        return "—"
    for unit in ("B/s", "KB/s", "MB/s", "GB/s"):
        if v < 1024 or unit == "GB/s":
            return f"{v:.1f} {unit}" if unit != "B/s" else f"{v} {unit}"
        v /= 1024  # type: ignore[assignment]
    return "—"


def fmt_eta(seconds: int | float | None) -> str:
    s = int(seconds or 0)
    if s <= 0:
        return "—"
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{sec:02d}"
    return f"{m:02d}:{sec:02d}"


def fmt_bytes(n: int | float | None) -> str:
    v = float(n or 0)
    if v <= 0:
        return "—"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if v < 1024 or unit == "TB":
            return f"{v:.1f} {unit}"
        v /= 1024
    return "—"


def fmt_date(iso: str | None) -> str:
    if not iso:
        return "—"
    try:
        # Keep it simple: just take the date portion
        return iso[:10]
    except Exception:
        return "—"


def filename_from(url: str, file_path: str | None) -> str:
    if file_path:
        parts = file_path.replace("\\", "/").split("/")
        name = next((p for p in reversed(parts) if p), None)
        if name:
            return name
    if not url:
        return "unknown"
    try:
        from urllib.parse import urlparse
        from pathlib import PurePath
        parsed = urlparse(url)
        name = PurePath(parsed.path).name
        return name or parsed.hostname or url
    except Exception:
        return url


def truncate(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


def progress_bar(pct: float | None, width: int = 12) -> str:
    p = max(0.0, min(100.0, float(pct or 0)))
    filled = round(p / 100 * width)
    return "█" * filled + "░" * (width - filled)
