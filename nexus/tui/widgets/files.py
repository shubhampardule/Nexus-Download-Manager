"""FilesPane — browsable library of completed downloaded files."""
from __future__ import annotations

import asyncio

from rich.text import Text
from textual.widgets import DataTable

from nexus.tui.api import (
    fmt_bytes,
    fmt_date,
    get_api_base,
    short_session,
    truncate,
)

_PLACEHOLDER = "__files_ph__"
_COLS = ("name", "size", "type", "organized", "date")

_TYPE_STYLE: dict[str, str] = {
    "video":    "#B48EAD bold",
    "audio":    "#88C0D0 bold",
    "document": "#EBCB8B bold",
    "archive":  "#A3BE8C bold",
    "other":    "#D8DEE9",
}


def _norm_type(v: str | None) -> str:
    n = (v or "").strip().lower()
    for t in ("video", "audio", "document", "archive"):
        if t in n:
            return t
    return "other"


class FilesPane(DataTable):
    """Table of downloaded files with organize / delete support."""

    can_focus = True

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.cursor_type = "row"
        self.zebra_stripes = True
        self._rows: dict[str, dict] = {}   # file_id → record
        self._cols_ready = False

    def on_mount(self) -> None:
        self._init_cols()
        self._placeholder("Loading library…")
        asyncio.create_task(self.refresh_files(), name="files-load")

    # ── public ────────────────────────────────────────────────────────────────

    def selected_file(self) -> dict | None:
        if self.row_count == 0:
            return None
        idx = int(self.cursor_row)
        if not self.is_valid_row_index(idx):
            return None
        try:
            key = self._row_locations.get_key(idx)
        except Exception:
            return None
        fid = str(getattr(key, "value", None) or key).strip()
        if fid == _PLACEHOLDER or fid not in self._rows:
            return None
        return dict(self._rows[fid])

    async def refresh_files(self) -> None:
        base = get_api_base()
        try:
            async with short_session() as s:
                async with s.get(f"{base}/files", params={"limit": 500}) as r:
                    if r.status >= 400:
                        raise RuntimeError(f"HTTP {r.status}")
                    data = await r.json()
            if not isinstance(data, list):
                raise ValueError("bad response")
            self._replace_all(data)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self._placeholder(f"Could not load files ({e})")

    # ── data management ───────────────────────────────────────────────────────

    def _replace_all(self, records: list[dict]) -> None:
        self._rows.clear()
        self.clear(columns=False)
        for r in records:
            if isinstance(r, dict):
                fid = str(r.get("id") or "").strip()
                if not fid:
                    continue
                self._rows[fid] = r
                self._render(fid, r)
        if not self._rows:
            self._placeholder("No files in library yet.")

    def _render(self, fid: str, r: dict) -> None:
        fname   = truncate(str(r.get("filename") or "unknown"), 36)
        size    = fmt_bytes(r.get("size_bytes"))
        ftype   = _norm_type(r.get("file_type"))
        org     = Text("✓", style="#A3BE8C") if r.get("organized") else Text("✗", style="dim #4C566A")
        date    = fmt_date(r.get("created_at"))

        type_cell = Text(ftype.upper(), style=_TYPE_STYLE.get(ftype, "#D8DEE9"))
        cells = (
            Text(fname, style="#D8DEE9"),
            Text(size, style="#8FBCBB"),
            type_cell,
            org,
            Text(date, style="dim"),
        )
        try:
            for col, val in zip(_COLS, cells, strict=False):
                self.update_cell(fid, col, val)
        except Exception:
            try:
                self.add_row(*cells, key=fid)
            except Exception:
                pass

    # ── helpers ───────────────────────────────────────────────────────────────

    def _init_cols(self) -> None:
        if self._cols_ready:
            return
        self.add_column("Filename",   key="name",      width=38)
        self.add_column("Size",       key="size",      width=10)
        self.add_column("Type",       key="type",      width=10)
        self.add_column("Org",        key="organized", width=5)
        self.add_column("Date",       key="date",      width=12)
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
            key=_PLACEHOLDER,
        )
