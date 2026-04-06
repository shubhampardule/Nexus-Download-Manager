"""SchedulesPane — table of scheduled download jobs."""
from __future__ import annotations

import asyncio

from rich.text import Text
from textual.widgets import DataTable

from nexus.tui.api import (
    get_api_base,
    short_session,
    truncate,
)

_PLACEHOLDER = "__sched_ph__"
_COLS = ("name", "schedule", "engine", "active", "last_run", "next_run")


def _fmt_schedule(rec: dict) -> str:
    if rec.get("cron_expression"):
        return f"cron: {rec['cron_expression']}"
    iv = rec.get("interval_seconds")
    if iv:
        iv = int(iv)
        if iv % 86400 == 0:
            return f"every {iv // 86400}d"
        if iv % 3600 == 0:
            return f"every {iv // 3600}h"
        if iv % 60 == 0:
            return f"every {iv // 60}m"
        return f"every {iv}s"
    if rec.get("run_at"):
        return f"once @ {str(rec['run_at'])[:16]}"
    return "—"


def _fmt_dt(iso: str | None) -> str:
    if not iso:
        return "—"
    return str(iso)[:16].replace("T", " ")


class SchedulesPane(DataTable):
    """Table of scheduled download jobs."""

    can_focus = True

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.cursor_type = "row"
        self.zebra_stripes = True
        self._rows: dict[str, dict] = {}
        self._cols_ready = False

    def on_mount(self) -> None:
        self._init_cols()
        self._placeholder("Loading schedules…")
        asyncio.create_task(self.refresh_schedules(), name="sched-load")

    # ── public ────────────────────────────────────────────────────────────────

    def selected_schedule(self) -> dict | None:
        if self.row_count == 0:
            return None
        idx = int(self.cursor_row)
        if not self.is_valid_row_index(idx):
            return None
        try:
            key = self._row_locations.get_key(idx)
        except Exception:
            return None
        sid = str(getattr(key, "value", None) or key).strip()
        if sid == _PLACEHOLDER or sid not in self._rows:
            return None
        return dict(self._rows[sid])

    async def refresh_schedules(self) -> None:
        base = get_api_base()
        try:
            async with short_session() as s:
                async with s.get(f"{base}/schedules", params={"limit": 500}) as r:
                    if r.status >= 400:
                        raise RuntimeError(f"HTTP {r.status}")
                    data = await r.json()
            if not isinstance(data, list):
                raise ValueError("bad response")
            self._replace_all(data)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self._placeholder(f"Could not load schedules ({e})")

    # ── data management ───────────────────────────────────────────────────────

    def _replace_all(self, records: list[dict]) -> None:
        self._rows.clear()
        self.clear(columns=False)
        for r in records:
            if isinstance(r, dict):
                sid = str(r.get("id") or "").strip()
                if not sid:
                    continue
                self._rows[sid] = r
                self._render(sid, r)
        if not self._rows:
            self._placeholder("No schedules yet.  Press A to create one.")

    def upsert_schedule(self, rec: dict) -> None:
        sid = str(rec.get("id") or "").strip()
        if not sid:
            return
        try:
            self.remove_row(_PLACEHOLDER)
        except Exception:
            pass
        self._rows[sid] = rec
        self._render(sid, rec)

    def remove_schedule(self, sid: str) -> None:
        self._rows.pop(sid, None)
        try:
            self.remove_row(sid)
        except Exception:
            pass
        if not self._rows:
            self._placeholder("No schedules yet.  Press A to create one.")

    def _render(self, sid: str, r: dict) -> None:
        name      = r.get("name") or ""
        url       = str(r.get("url") or "")
        display   = truncate(name or url, 28)
        schedule  = _fmt_schedule(r)
        engine    = str(r.get("engine") or "auto").upper()
        active    = r.get("active", True)
        last_run  = _fmt_dt(r.get("last_run"))
        next_run  = _fmt_dt(r.get("next_run"))

        active_cell = Text("✓ on", style="#A3BE8C bold") if active else Text("✗ off", style="dim")

        cells = (
            Text(display, style="#D8DEE9"),
            Text(schedule, style="#8FBCBB"),
            Text(engine, style="#81A1C1"),
            active_cell,
            Text(last_run, style="dim"),
            Text(next_run, style="#ECEFF4" if next_run != "—" else "dim"),
        )
        try:
            for col, val in zip(_COLS, cells, strict=False):
                self.update_cell(sid, col, val)
        except Exception:
            try:
                self.add_row(*cells, key=sid)
            except Exception:
                pass

    # ── helpers ───────────────────────────────────────────────────────────────

    def _init_cols(self) -> None:
        if self._cols_ready:
            return
        self.add_column("Name / URL",  key="name",     width=30)
        self.add_column("Schedule",    key="schedule", width=18)
        self.add_column("Engine",      key="engine",   width=8)
        self.add_column("Active",      key="active",   width=7)
        self.add_column("Last Run",    key="last_run", width=17)
        self.add_column("Next Run",    key="next_run", width=17)
        self._cols_ready = True

    def _placeholder(self, msg: str) -> None:
        try:
            self.remove_row(_PLACEHOLDER)
        except Exception:
            pass
        self.add_row(
            Text(msg, style="dim"),
            Text("—", style="dim"),
            Text("—", style="dim"),
            Text("—", style="dim"),
            Text("—", style="dim"),
            Text("—", style="dim"),
            key=_PLACEHOLDER,
        )
