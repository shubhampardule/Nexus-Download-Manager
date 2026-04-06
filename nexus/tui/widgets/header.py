"""HeaderBar — compact top bar showing live stats and engine health."""
from __future__ import annotations

import asyncio

import aiohttp
from textual.reactive import reactive
from textual.widgets import Static

from nexus.tui.api import (
    fmt_speed,
    get_api_base,
    short_session,
)

_POLL = 3.0  # seconds between stats refreshes


class HeaderBar(Static):
    """Single-line bar: speed · active/queued/done · engine dots."""

    # Reactive state — watchers call _redraw
    speed_bps:   reactive[int]  = reactive(0)
    cnt_active:  reactive[int]  = reactive(0)
    cnt_queued:  reactive[int]  = reactive(0)
    cnt_done:    reactive[int]  = reactive(0)
    cnt_failed:  reactive[int]  = reactive(0)
    aria2_ok:    reactive[bool] = reactive(False)
    ytdlp_ok:    reactive[bool] = reactive(False)
    curl_ok:     reactive[bool] = reactive(False)
    ws_ok:       reactive[bool] = reactive(False)

    DEFAULT_CSS = """
    HeaderBar {
        height: 1;
        padding: 0 1;
        background: #3B4252;
        color: #D8DEE9;
        content-align: left middle;
    }
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._poll_task: asyncio.Task | None = None

    def on_mount(self) -> None:
        self._redraw()
        self._poll_task = asyncio.create_task(self._poll_loop(), name="header-poll")

    async def on_unmount(self) -> None:
        if self._poll_task:
            self._poll_task.cancel()
            await asyncio.gather(self._poll_task, return_exceptions=True)

    # ── watchers ──────────────────────────────────────────────────────────────

    def watch_speed_bps(self, _: int)  -> None: self._redraw()
    def watch_cnt_active(self, _: int) -> None: self._redraw()
    def watch_cnt_queued(self, _: int) -> None: self._redraw()
    def watch_cnt_done(self, _: int)   -> None: self._redraw()
    def watch_cnt_failed(self, _: int) -> None: self._redraw()
    def watch_aria2_ok(self, _: bool)  -> None: self._redraw()
    def watch_ytdlp_ok(self, _: bool)  -> None: self._redraw()
    def watch_curl_ok(self, _: bool)   -> None: self._redraw()
    def watch_ws_ok(self, _: bool)     -> None: self._redraw()

    # ── public setters called by DownloadsPane ────────────────────────────────

    def set_task_stats(
        self,
        *,
        active: int = 0,
        queued: int = 0,
        done: int = 0,
        failed: int = 0,
        speed_bps: int = 0,
    ) -> None:
        self.speed_bps  = max(0, speed_bps)
        self.cnt_active = max(0, active)
        self.cnt_queued = max(0, queued)
        self.cnt_done   = max(0, done)
        self.cnt_failed = max(0, failed)

    def set_ws_status(self, ok: bool) -> None:
        self.ws_ok = ok

    # ── rendering ─────────────────────────────────────────────────────────────

    def _dot(self, ok: bool) -> str:
        return f"[#A3BE8C]●[/]" if ok else f"[#BF616A]●[/]"

    def _redraw(self) -> None:
        speed = fmt_speed(self.speed_bps)

        failed_part = (
            f"  [#BF616A]Failed:[/] {self.cnt_failed}"
            if self.cnt_failed
            else ""
        )

        engines = (
            f"aria2{self._dot(self.aria2_ok)}  "
            f"ytdlp{self._dot(self.ytdlp_ok)}  "
            f"curl{self._dot(self.curl_ok)}"
        )

        self.update(
            f"[b]↓[/] {speed:>10}   "
            f"[dim]│[/]  Active: {self.cnt_active}  "
            f"Queue: {self.cnt_queued}  "
            f"Done: {self.cnt_done}"
            f"{failed_part}   "
            f"[dim]│[/]  {engines}"
        )

    # ── background engine poller ──────────────────────────────────────────────

    async def _poll_loop(self) -> None:
        base = get_api_base()
        while True:
            try:
                async with short_session() as s:
                    async with s.get(f"{base}/engines") as r:
                        if r.status < 400:
                            data = await r.json()
                            em: dict[str, bool] = {
                                "aria2": False, "ytdlp": False, "curl": False
                            }
                            for eng in (data if isinstance(data, list) else []):
                                name = str(eng.get("name") or "").lower()
                                if name in em:
                                    em[name] = (
                                        bool(eng.get("available"))
                                        and str(eng.get("status") or "").lower() == "running"
                                    )
                            self.aria2_ok = em["aria2"]
                            self.ytdlp_ok = em["ytdlp"]
                            self.curl_ok  = em["curl"]
            except asyncio.CancelledError:
                raise
            except Exception:
                self.aria2_ok = self.ytdlp_ok = self.curl_ok = False

            try:
                await asyncio.sleep(_POLL)
            except asyncio.CancelledError:
                raise
