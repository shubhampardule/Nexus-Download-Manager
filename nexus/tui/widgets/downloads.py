"""DownloadsPane — live task table driven by WebSocket + REST bootstrap."""
from __future__ import annotations

import asyncio
import json
from pathlib import PurePath
from urllib.parse import urlparse

import aiohttp
from rich.text import Text
from textual.widgets import DataTable

from nexus.tui.api import (
    extract_error,
    fmt_eta,
    fmt_bytes,
    fmt_speed,
    get_api_base,
    get_ws_url,
    progress_bar,
    read_body,
    short_session,
    stream_session,
    truncate,
)

_COLS = ("name", "progress", "size", "speed", "eta", "engine", "status")

_STATUS_STYLE: dict[str, str] = {
    "queued":      "black on #81A1C1",
    "downloading": "black on #88C0D0",
    "paused":      "black on #EBCB8B",
    "done":        "black on #A3BE8C",
    "failed":      "white on #BF616A",
}
_ENGINE_STYLE: dict[str, str] = {
    "aria2": "#88C0D0 bold",
    "ytdlp": "#B48EAD bold",
    "curl":  "#EBCB8B bold",
    "auto":  "#81A1C1",
}

_PLACEHOLDER = "__ph__"


class DownloadsPane(DataTable):
    """Full-height DataTable that syncs with the backend via WS + REST."""

    can_focus = True

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.cursor_type = "row"
        self.zebra_stripes = True
        self._rows: dict[str, dict] = {}
        self._cols_ready = False
        self._sync: asyncio.Task | None = None

    # ── lifecycle ─────────────────────────────────────────────────────────────

    def on_mount(self) -> None:
        self._init_cols()
        self._placeholder("Connecting to API…")
        self._sync = asyncio.create_task(self._run(), name="dl-sync")

    async def on_unmount(self) -> None:
        if self._sync:
            self._sync.cancel()
            await asyncio.gather(self._sync, return_exceptions=True)

    # ── public API ────────────────────────────────────────────────────────────

    def selected_task(self) -> dict | None:
        if self.row_count == 0:
            return None
        idx = int(self.cursor_row)
        if not self.is_valid_row_index(idx):
            return None
        try:
            key = self._row_locations.get_key(idx)
        except Exception:
            return None
        task_id = str(getattr(key, "value", None) or key).strip()
        if task_id in (_PLACEHOLDER, "") or task_id not in self._rows:
            return None
        return dict(self._rows[task_id])

    async def refresh_tasks(self) -> None:
        await self._load_snapshot()

    # ── background sync loop ──────────────────────────────────────────────────

    async def _run(self) -> None:
        await self._load_snapshot()
        delay = 1.0
        while True:
            try:
                async with stream_session() as s:
                    async with s.ws_connect(get_ws_url(), heartbeat=20) as ws:
                        delay = 1.0
                        self._set_ws(True)
                        async for msg in ws:
                            if msg.type == aiohttp.WSMsgType.TEXT:
                                self._on_ws_msg(msg.data)
                            elif msg.type == aiohttp.WSMsgType.ERROR:
                                raise RuntimeError("ws error")
                            elif msg.type in (
                                aiohttp.WSMsgType.CLOSED,
                                aiohttp.WSMsgType.CLOSING,
                            ):
                                break
            except asyncio.CancelledError:
                raise
            except Exception:
                pass

            self._set_ws(False)
            try:
                await asyncio.sleep(delay)
                delay = min(delay * 2, 15.0)
            except asyncio.CancelledError:
                raise

    async def _load_snapshot(self) -> None:
        base = get_api_base()
        try:
            async with short_session() as s:
                async with s.get(f"{base}/tasks", params={"limit": 500}) as r:
                    if r.status >= 400:
                        raise RuntimeError(f"HTTP {r.status}")
                    data = await r.json()
            if not isinstance(data, list):
                raise ValueError("bad response")
            self._replace_all(data)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self._placeholder(f"API unavailable ({e})")

    # ── WS message handling ───────────────────────────────────────────────────

    def _on_ws_msg(self, raw: str) -> None:
        try:
            event = json.loads(raw)
        except json.JSONDecodeError:
            return
        if not isinstance(event, dict):
            return

        etype   = str(event.get("type") or "")
        payload = event.get("payload") or {}
        if not isinstance(payload, dict):
            payload = {}

        if etype == "initial.state":
            tasks = payload.get("tasks") or []
            if isinstance(tasks, list):
                if not self._rows:
                    self._replace_all(tasks)
                else:
                    for t in tasks:
                        if isinstance(t, dict):
                            self._upsert(self._patch(etype, t))
            return

        patch = self._patch(etype, payload)
        if patch:
            self._upsert(patch)
            self._push_stats()

    def _patch(self, etype: str, p: dict) -> dict | None:
        tid = str(p.get("id") or p.get("task_id") or "").strip()
        if not tid:
            return None

        patch: dict = {"id": tid}

        for field in ("url", "file_path", "error_message", "priority", "tags"):
            if field in p:
                patch[field] = p[field]

        if "engine_used" in p:
            patch["engine_used"] = str(p["engine_used"] or "auto")
        elif "engine" in p:
            patch["engine_used"] = str(p["engine"] or "auto")
        elif "to_engine" in p:
            patch["engine_used"] = str(p["to_engine"] or "auto")

        if "progress"   in p: patch["progress"]   = float(p["progress"] or 0)
        if "speed_bps"  in p: patch["speed_bps"]  = int(p["speed_bps"] or 0)
        if "eta_seconds" in p: patch["eta_seconds"] = p["eta_seconds"]
        if "status"      in p: patch["status"]      = str(p["status"] or "queued")
        if "file_size_bytes" in p:
            patch["file_size_bytes"] = int(p["file_size_bytes"] or 0) if p["file_size_bytes"] is not None else None
        if "downloaded_bytes" in p:
            patch["downloaded_bytes"] = int(p["downloaded_bytes"] or 0) if p["downloaded_bytes"] is not None else None

        # Event-driven status overrides
        overrides = {
            "task.started":   {"status": "downloading"},
            "task.paused":    {"status": "paused", "speed_bps": 0},
            "task.retrying":  {"status": "queued", "speed_bps": 0, "eta_seconds": None},
            "engine.switched":{"status": "queued", "speed_bps": 0, "eta_seconds": None},
            "task.done":      {"status": "done", "progress": 100.0, "speed_bps": 0, "eta_seconds": None},
            "task.failed":    {"status": "failed", "speed_bps": 0, "eta_seconds": None},
        }
        if etype in overrides:
            patch.update(overrides[etype])

        return patch

    # ── row management ────────────────────────────────────────────────────────

    def _replace_all(self, tasks: list[dict]) -> None:
        self._rows.clear()
        self.clear(columns=False)
        for t in tasks:
            if isinstance(t, dict):
                self._upsert(self._patch("initial.state", t) or t)
        if not self._rows:
            self._placeholder("No downloads yet.  Press A to add one.")
        self._push_stats()

    def _upsert(self, patch: dict | None) -> None:
        if not patch:
            return
        tid = str(patch.get("id") or "").strip()
        if not tid:
            return

        cur = self._rows.get(tid) or {
            "id": tid, "url": "", "engine_used": "auto",
            "status": "queued", "progress": 0.0,
            "speed_bps": 0, "eta_seconds": None,
            "file_path": None, "error_message": None,
            "file_size_bytes": None, "downloaded_bytes": None,
            "tags": [],
        }
        cur.update(patch)
        self._rows[tid] = cur
        self._drop_placeholder()
        self._render_row(tid, cur)

    def _render_row(self, tid: str, t: dict) -> None:
        name     = self._cell_name(t)
        prog     = self._cell_progress(t.get("progress"))
        size     = self._cell_size(t)
        speed    = self._cell_speed(t.get("speed_bps"), t.get("status"))
        eta      = self._cell_eta(t.get("eta_seconds"), t.get("status"))
        engine   = self._cell_engine(t.get("engine_used"))
        status   = self._cell_status(t.get("status"))

        cells = (name, prog, size, speed, eta, engine, status)
        try:
            for col, val in zip(_COLS, cells, strict=False):
                self.update_cell(tid, col, val)
        except Exception:
            try:
                self.add_row(*cells, key=tid)
            except Exception:
                pass

    # ── cell formatters ───────────────────────────────────────────────────────

    def _cell_name(self, t: dict) -> Text:
        from nexus.tui.api import filename_from
        name = filename_from(str(t.get("url") or ""), t.get("file_path"))
        tags = t.get("tags") or []
        tag_suffix = f" [{','.join(tags[:2])}]" if tags else ""
        return Text(truncate(name + tag_suffix, 38), style="#D8DEE9")

    def _cell_progress(self, val) -> Text:
        p = max(0.0, min(100.0, float(val or 0)))
        bar = progress_bar(p, width=10)
        return Text(f"{bar} {p:5.1f}%", style="#A3BE8C")

    def _cell_size(self, t: dict) -> Text:
        total = int(t.get("file_size_bytes") or 0)
        downloaded = t.get("downloaded_bytes")
        if downloaded is not None:
            downloaded = max(0, int(downloaded))

        if downloaded is None and total > 0:
            progress = max(0.0, min(100.0, float(t.get("progress") or 0.0)))
            downloaded = int(round((progress / 100.0) * total))

        if total > 0:
            left = "0 B" if downloaded is not None and downloaded <= 0 else fmt_bytes(downloaded)
            right = fmt_bytes(total)
            return Text(f"{left} / {right}", style="#ECEFF4")

        if downloaded is not None:
            return Text("0 B" if downloaded <= 0 else fmt_bytes(downloaded), style="#ECEFF4")

        return Text("—", style="dim")

    def _cell_speed(self, bps, status) -> Text:
        if str(status or "").lower() != "downloading":
            return Text("—", style="dim")
        return Text(fmt_speed(bps), style="#8FBCBB")

    def _cell_eta(self, secs, status) -> Text:
        if str(status or "").lower() != "downloading":
            return Text("—", style="dim")
        return Text(fmt_eta(secs), style="#ECEFF4")

    def _cell_engine(self, val) -> Text:
        e = (val or "auto").lower()
        label = "YT-DL" if e == "ytdlp" else e.upper()
        return Text(label, style=_ENGINE_STYLE.get(e, "#D8DEE9"))

    def _cell_status(self, val) -> Text:
        s = (val or "queued").lower()
        label = {
            "downloading": "IN PROGRESS",
            "queued":      "WAITING",
        }.get(s, s.upper())
        return Text(f" {label} ", style=_STATUS_STYLE.get(s, "#D8DEE9"))

    # ── placeholder ───────────────────────────────────────────────────────────

    def _placeholder(self, msg: str) -> None:
        self._drop_placeholder()
        self.add_row(
            Text(msg, style="dim"),
            Text("—", style="dim"),
            Text("—", style="dim"),
            Text("—", style="dim"),
            Text("—", style="dim"),
            Text("—", style="dim"),
            Text("IDLE", style="dim"),
            key=_PLACEHOLDER,
        )

    def _drop_placeholder(self) -> None:
        try:
            self.remove_row(_PLACEHOLDER)
        except Exception:
            pass

    # ── helpers ───────────────────────────────────────────────────────────────

    def _init_cols(self) -> None:
        if self._cols_ready:
            return
        self.add_column("Name",       key="name",     width=40)
        self.add_column("Progress",   key="progress", width=20)
        self.add_column("Size",       key="size",     width=19)
        self.add_column("Speed",      key="speed",    width=12)
        self.add_column("ETA",        key="eta",      width=9)
        self.add_column("Engine",     key="engine",   width=7)
        self.add_column("Status",     key="status",   width=13)
        self._cols_ready = True

    def _set_ws(self, ok: bool) -> None:
        try:
            from nexus.tui.widgets.header import HeaderBar
            bar = self.app.query_one(HeaderBar)
            bar.set_ws_status(ok)
        except Exception:
            pass

    def _push_stats(self) -> None:
        active = queued = done = failed = speed = 0
        for t in self._rows.values():
            s = str(t.get("status") or "").lower()
            if s == "downloading":
                active += 1
                speed  += int(t.get("speed_bps") or 0)
            elif s == "queued":
                queued += 1
            elif s == "done":
                done += 1
            elif s == "failed":
                failed += 1
        try:
            from nexus.tui.widgets.header import HeaderBar
            self.app.query_one(HeaderBar).set_task_stats(
                active=active, queued=queued, done=done,
                failed=failed, speed_bps=speed,
            )
        except Exception:
            pass
