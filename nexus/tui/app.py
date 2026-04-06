"""NexusApp — the main Textual application for Download Nexus."""
from __future__ import annotations

import asyncio
import os

import aiohttp
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.reactive import reactive
from textual.screen import ModalScreen
from textual.widgets import Button, ContentSwitcher, Footer, Input, Select, Static

from nexus.tui.api import (
    extract_error,
    get_api_base,
    read_body,
    short_session,
    truncate,
)
from nexus.tui.widgets import DownloadsPane, FilesPane, HeaderBar, SchedulesPane

# ── colour palette (Nord) ─────────────────────────────────────────────────────

_C = {
    "bg":       "#2E3440",
    "panel":    "#3B4252",
    "panel2":   "#434C5E",
    "border":   "#4C566A",
    "text":     "#D8DEE9",
    "text2":    "#ECEFF4",
    "blue":     "#5E81AC",
    "blue2":    "#81A1C1",
    "cyan":     "#88C0D0",
    "teal":     "#8FBCBB",
    "green":    "#A3BE8C",
    "yellow":   "#EBCB8B",
    "red":      "#BF616A",
    "purple":   "#B48EAD",
    "dim":      "#4C566A",
}

# ─────────────────────────────────────────────────────────────────────────────
# Shared modal base
# ─────────────────────────────────────────────────────────────────────────────

_MODAL_BASE_CSS = f"""
Screen {{
    align: center middle;
    background: rgba(46,52,64,0.72);
}}
#panel {{
    width: 74;
    padding: 1 2;
    border: round {_C['blue2']};
    background: {_C['panel']};
    color: {_C['text2']};
}}
#title {{
    margin-bottom: 1;
    color: {_C['text2']};
    text-style: bold;
}}
.label {{
    margin: 1 0 0 0;
    color: {_C['text']};
}}
#status {{
    margin-top: 1;
    color: {_C['cyan']};
    height: 1;
}}
Input, Select {{
    margin: 0;
}}
"""


# ─────────────────────────────────────────────────────────────────────────────
# Add Download dialog
# ─────────────────────────────────────────────────────────────────────────────

class AddDownloadScreen(ModalScreen[bool]):
    """Modal: add a new download task."""

    CSS = _MODAL_BASE_CSS + f"""
    #row-engine {{
        layout: horizontal;
        height: auto;
        margin: 0;
    }}
    #row-engine > * {{
        width: 1fr;
    }}
    #recommend-btn {{
        width: auto;
        min-width: 14;
        margin: 0 0 0 1;
        background: {_C['panel2']};
        border: tall {_C['border']};
        color: {_C['text']};
    }}
    #recommend-btn:hover {{
        background: {_C['blue']};
    }}
    #add-priority {{
        width: 12;
    }}
    #row-priority {{
        layout: horizontal;
        height: auto;
    }}
    #priority-label {{
        width: 1fr;
        content-align: left middle;
        color: {_C['text']};
        margin: 1 0 0 0;
    }}
    #tags-label {{
        color: {_C['text']};
        margin: 1 0 0 0;
    }}
    """

    BINDINGS = [
        Binding("escape", "cancel", show=False),
        Binding("ctrl+r", "recommend", show=False),
    ]

    def compose(self) -> ComposeResult:
        with Vertical(id="panel"):
            yield Static("Add Download", id="title")

            yield Static("URL", classes="label")
            yield Input(placeholder="https://  or  magnet:?xt=…", id="url")

            yield Static("Engine", classes="label")
            with Horizontal(id="row-engine"):
                yield Select[str](
                    [("auto — let Nexus decide", "auto"),
                     ("aria2 — fast multi-connection", "aria2"),
                     ("yt-dlp — video/audio sites", "ytdlp"),
                     ("curl — simple HTTP", "curl")],
                    value="auto",
                    allow_blank=False,
                    id="engine",
                )
                yield Button("⚡ Recommend", id="recommend-btn")

            with Horizontal(id="row-priority"):
                yield Static("Priority (higher = sooner)", id="priority-label")
                yield Input(value="0", id="add-priority")

            yield Static("Tags  (comma-separated, optional)", id="tags-label")
            yield Input(placeholder="work, video, urgent", id="tags")

            yield Static("Enter = submit   Esc = cancel   Ctrl+R = engine suggest", id="status")

    def on_mount(self) -> None:
        self.query_one("#url", Input).focus()
        self._submitting = False

    async def on_input_submitted(self, e: Input.Submitted) -> None:
        if e.input.id in ("url", "add-priority", "tags"):
            await self._submit()

    async def on_button_pressed(self, e: Button.Pressed) -> None:
        if e.button.id == "recommend-btn":
            await self.action_recommend()

    async def action_recommend(self) -> None:
        url = self.query_one("#url", Input).value.strip()
        if not url:
            self._status("Enter a URL first", "warn")
            return
        self._status("Checking engine recommendation…", "info")
        try:
            async with short_session() as s:
                async with s.get(
                    f"{get_api_base()}/engines/recommend",
                    params={"url": url},
                ) as r:
                    data = await r.json()
            rec = str(data.get("recommended_engine") or "auto").lower()
            reason = str(data.get("reason") or "")
            sel = self.query_one("#engine", Select)
            sel.value = rec
            self._status(f"Suggested: {rec}  — {truncate(reason, 50)}", "info")
        except Exception as ex:
            self._status(f"Recommend failed: {ex}", "error")

    def action_cancel(self) -> None:
        if not self._submitting:
            self.dismiss(False)

    async def _submit(self) -> None:
        if self._submitting:
            return
        url = self.query_one("#url", Input).value.strip()
        if not url:
            self._status("URL is required", "error")
            self.query_one("#url", Input).focus()
            return

        prio_raw = self.query_one("#add-priority", Input).value.strip() or "0"
        try:
            priority = int(prio_raw)
        except ValueError:
            self._status("Priority must be a whole number", "error")
            return

        engine_val = str(
            self.query_one("#engine", Select).value or "auto"
        ).strip().lower()
        if engine_val not in {"auto", "aria2", "ytdlp", "curl"}:
            engine_val = "auto"

        raw_tags = self.query_one("#tags", Input).value.strip()
        tags = [t.strip() for t in raw_tags.split(",") if t.strip()] if raw_tags else []

        payload: dict = {"url": url, "engine": engine_val, "priority": priority}
        if tags:
            payload["tags"] = tags

        self._submitting = True
        self._status("Submitting…", "info")
        try:
            async with short_session() as s:
                async with s.post(f"{get_api_base()}/tasks", json=payload) as r:
                    body = await read_body(r)
                    if r.status >= 400:
                        raise RuntimeError(extract_error(body))
            self.dismiss(True)
        except Exception as ex:
            self._status(f"Failed: {ex}", "error")
        finally:
            self._submitting = False

    def _status(self, msg: str, level: str = "info") -> None:
        colours = {"info": _C["cyan"], "warn": _C["yellow"],
                   "error": _C["red"], "ok": _C["green"]}
        c = colours.get(level, _C["text"])
        self.query_one("#status", Static).update(f"[{c}]{msg}[/]")


# ─────────────────────────────────────────────────────────────────────────────
# Add Schedule dialog
# ─────────────────────────────────────────────────────────────────────────────

class AddScheduleScreen(ModalScreen[bool]):
    """Modal: create a new scheduled download."""

    CSS = _MODAL_BASE_CSS + f"""
    #mode-row {{
        layout: horizontal;
        height: auto;
        margin: 0 0 0 0;
    }}
    .mode-btn {{
        width: 1fr;
        margin: 0 0 0 0;
        background: {_C['panel2']};
        border: tall {_C['border']};
        color: {_C['text']};
    }}
    .mode-btn.-active {{
        background: {_C['blue']};
        border: tall {_C['cyan']};
    }}
    """

    BINDINGS = [Binding("escape", "cancel", show=False)]

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._mode = "cron"   # cron | interval | once
        self._submitting = False

    def compose(self) -> ComposeResult:
        with Vertical(id="panel"):
            yield Static("Add Schedule", id="title")

            yield Static("URL", classes="label")
            yield Input(placeholder="https://example.com/file.zip", id="s-url")

            yield Static("Name  (optional)", classes="label")
            yield Input(placeholder="my-backup", id="s-name")

            yield Static("Schedule type", classes="label")
            with Horizontal(id="mode-row"):
                yield Button("Cron",     id="btn-cron",     classes="mode-btn -active")
                yield Button("Interval", id="btn-interval", classes="mode-btn")
                yield Button("One-time", id="btn-once",     classes="mode-btn")

            yield Static("Cron expression  (e.g. 0 */6 * * *)", classes="label", id="schedule-label")
            yield Input(placeholder="0 8 * * *", id="s-schedule")

            yield Static("Engine", classes="label")
            yield Select[str](
                [("auto", "auto"), ("aria2", "aria2"),
                 ("yt-dlp", "ytdlp"), ("curl", "curl")],
                value="auto", allow_blank=False, id="s-engine",
            )

            yield Static("Enter = submit   Esc = cancel", id="status")

    def on_mount(self) -> None:
        self.query_one("#s-url", Input).focus()

    def on_button_pressed(self, e: Button.Pressed) -> None:
        if e.button.id == "btn-cron":
            self._set_mode("cron")
        elif e.button.id == "btn-interval":
            self._set_mode("interval")
        elif e.button.id == "btn-once":
            self._set_mode("once")

    def _set_mode(self, mode: str) -> None:
        self._mode = mode
        labels = {
            "cron":     "Cron expression  (e.g. 0 8 * * *)",
            "interval": "Interval in seconds  (e.g. 3600 for 1 h)",
            "once":     "Run at  (ISO datetime: 2025-06-01T08:00:00)",
        }
        placeholders = {
            "cron":     "0 8 * * *",
            "interval": "3600",
            "once":     "2025-06-01T08:00:00",
        }
        self.query_one("#schedule-label", Static).update(labels[mode])
        self.query_one("#s-schedule", Input).placeholder = placeholders[mode]
        self.query_one("#s-schedule", Input).value = ""
        for btn_id, btn_mode in (
            ("btn-cron", "cron"), ("btn-interval", "interval"), ("btn-once", "once")
        ):
            btn = self.query_one(f"#{btn_id}", Button)
            if btn_mode == mode:
                btn.add_class("-active")
            else:
                btn.remove_class("-active")

    async def on_input_submitted(self, e: Input.Submitted) -> None:
        await self._submit()

    def action_cancel(self) -> None:
        if not self._submitting:
            self.dismiss(False)

    async def _submit(self) -> None:
        if self._submitting:
            return
        url = self.query_one("#s-url", Input).value.strip()
        if not url:
            self._status("URL is required", "error")
            return

        schedule_val = self.query_one("#s-schedule", Input).value.strip()
        if not schedule_val:
            self._status("Schedule value is required", "error")
            return

        name = self.query_one("#s-name", Input).value.strip() or None
        engine = str(self.query_one("#s-engine", Select).value or "auto").lower()

        payload: dict = {"url": url, "engine": engine}
        if name:
            payload["name"] = name

        if self._mode == "cron":
            payload["cron"] = schedule_val
        elif self._mode == "interval":
            try:
                payload["interval_seconds"] = int(schedule_val)
            except ValueError:
                self._status("Interval must be a number of seconds", "error")
                return
        else:
            payload["run_at"] = schedule_val

        self._submitting = True
        self._status("Creating schedule…", "info")
        try:
            async with short_session() as s:
                async with s.post(f"{get_api_base()}/schedules", json=payload) as r:
                    body = await read_body(r)
                    if r.status >= 400:
                        raise RuntimeError(extract_error(body))
            self.dismiss(True)
        except Exception as ex:
            self._status(f"Failed: {ex}", "error")
        finally:
            self._submitting = False

    def _status(self, msg: str, level: str = "info") -> None:
        colours = {"info": _C["cyan"], "warn": _C["yellow"],
                   "error": _C["red"]}
        c = colours.get(level, _C["text"])
        self.query_one("#status", Static).update(f"[{c}]{msg}[/]")


# ─────────────────────────────────────────────────────────────────────────────
# Set Download Path dialog
# ─────────────────────────────────────────────────────────────────────────────

class SetDownloadPathScreen(ModalScreen[str | None]):
    """Modal: set default download path used for new downloads."""

    CSS = _MODAL_BASE_CSS + f"""
    #path-actions {{
        layout: horizontal;
        height: auto;
        margin-top: 1;
        align: right middle;
    }}
    #path-save {{
        background: {_C['blue']};
        border: tall {_C['blue2']};
        color: {_C['text2']};
        margin-right: 1;
    }}
    #path-cancel {{
        background: {_C['panel2']};
        border: tall {_C['border']};
        color: {_C['text']};
    }}
    """

    BINDINGS = [
        Binding("escape", "cancel", show=False),
        Binding("enter", "submit", show=False),
    ]

    def __init__(self, current_path: str, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._current_path = current_path

    def compose(self) -> ComposeResult:
        with Vertical(id="panel"):
            yield Static("Set Default Download Path", id="title")
            yield Static("Download path", classes="label")
            yield Input(value=self._current_path, placeholder="C:/Users/you/Downloads/IDM", id="download-path")
            yield Static("Used for new downloads only. Existing files are not moved.", id="status")
            with Horizontal(id="path-actions"):
                yield Button("Save", id="path-save")
                yield Button("Cancel", id="path-cancel")

    def on_mount(self) -> None:
        self.query_one("#download-path", Input).focus()

    async def on_input_submitted(self, e: Input.Submitted) -> None:
        if e.input.id == "download-path":
            await self.action_submit()

    async def on_button_pressed(self, e: Button.Pressed) -> None:
        if e.button.id == "path-save":
            await self.action_submit()
        elif e.button.id == "path-cancel":
            self.action_cancel()

    async def action_submit(self) -> None:
        raw = self.query_one("#download-path", Input).value.strip()
        if not raw:
            self.query_one("#status", Static).update(f"[{_C['red']}]Path cannot be empty[/]")
            return
        self.dismiss(raw)

    def action_cancel(self) -> None:
        self.dismiss(None)


# ─────────────────────────────────────────────────────────────────────────────
# Confirm dialog
# ─────────────────────────────────────────────────────────────────────────────

class ConfirmScreen(ModalScreen[bool]):
    """Generic yes/no confirmation modal."""

    DEFAULT_CSS = f"""
    ConfirmScreen {{
        align: center middle;
        background: rgba(46,52,64,0.72);
    }}
    #cpanel {{
        width: 60;
        padding: 1 2;
        border: round {_C['red']};
        background: {_C['panel']};
        color: {_C['text2']};
    }}
    #cmsg {{
        margin-bottom: 1;
    }}
    #cbtn-row {{
        layout: horizontal;
        height: auto;
        margin-top: 1;
        align: right middle;
    }}
    #btn-yes {{
        background: {_C['red']};
        border: tall {_C['red']};
        color: white;
        margin-right: 1;
    }}
    #btn-no {{
        background: {_C['panel2']};
        border: tall {_C['border']};
        color: {_C['text']};
    }}
    """

    BINDINGS = [
        Binding("escape", "no", show=False),
        Binding("enter", "yes", show=False),
    ]

    def __init__(self, message: str, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._message = message

    def compose(self) -> ComposeResult:
        with Vertical(id="cpanel"):
            yield Static(self._message, id="cmsg")
            with Horizontal(id="cbtn-row"):
                yield Button("Delete", id="btn-yes", variant="error")
                yield Button("Cancel", id="btn-no")

    def on_button_pressed(self, e: Button.Pressed) -> None:
        self.dismiss(e.button.id == "btn-yes")

    def action_yes(self) -> None: self.dismiss(True)
    def action_no(self)  -> None: self.dismiss(False)


# ─────────────────────────────────────────────────────────────────────────────
# Help screen
# ─────────────────────────────────────────────────────────────────────────────

class HelpScreen(ModalScreen[None]):

    DEFAULT_CSS = f"""
    HelpScreen {{
        align: center middle;
        background: rgba(46,52,64,0.72);
    }}
    #hpanel {{
        width: 68;
        padding: 1 2;
        border: round {_C['cyan']};
        background: {_C['panel']};
        color: {_C['text']};
    }}
    """

    BINDINGS = [Binding("escape", "dismiss", show=False),
                Binding("question_mark", "dismiss", show=False)]

    def compose(self) -> ComposeResult:
        yield Static(
            f"[b {_C['cyan']}]Download Nexus — Keyboard Reference[/]\n\n"
            f"[b {_C['blue2']}]Navigation[/]\n"
            "  1 / 2 / 3    Switch to Downloads / Library / Schedules tab\n"
            "  Tab          Cycle forward through tabs\n"
            "  ↑ / ↓        Move cursor in table\n\n"

            f"[b {_C['blue2']}]Downloads tab[/]\n"
            "  a            Add new download\n"
            "  p            Pause selected  (must be in progress)\n"
            "  r            Resume selected  (must be paused)\n"
            "  shift+R      Retry selected  (failed or done)\n"
            "  d            Delete selected task\n\n"

            f"[b {_C['blue2']}]Library tab[/]\n"
            "  o            Organize selected file into destination tree\n"
            "  d            Delete selected file from disk + library\n"
            "  ctrl+R       Refresh library list\n\n"

            f"[b {_C['blue2']}]Schedules tab[/]\n"
            "  a            Add new schedule  (cron / interval / one-time)\n"
            "  t            Toggle selected schedule on/off\n"
            "  d            Delete selected schedule\n\n"

            f"[b {_C['blue2']}]Global[/]\n"
            "  shift+P      Set default download path\n"
            "  ?            This help screen\n"
            "  q            Quit\n\n"
            f"[dim]Press Esc or ? to close[/]",
            id="hpanel",
        )

    def action_dismiss(self) -> None:
        self.dismiss()


# ─────────────────────────────────────────────────────────────────────────────
# Tab bar
# ─────────────────────────────────────────────────────────────────────────────

_TABS = [
    ("downloads", "1 Downloads"),
    ("library",   "2 Library"),
    ("schedules", "3 Schedules"),
]


class TabBar(Horizontal):
    """Minimal tab switcher row above the ContentSwitcher."""

    DEFAULT_CSS = f"""
    TabBar {{
        height: 3;
        min-height: 3;
        background: {_C['panel2']};
        padding: 0 1;
        content-align: left middle;
    }}
    TabBar Button {{
        background: {_C['panel2']};
        border: none;
        height: 3;
        min-height: 3;
        padding: 0 1;
        width: auto;
        min-width: 12;
        color: {_C['text']};
        text-style: bold;
        content-align: center middle;
    }}
    TabBar Button:focus {{
        background: {_C['panel']};
        color: {_C['text2']};
    }}
    TabBar Button.-active {{
        background: {_C['panel']};
        color: {_C['cyan']};
        border-bottom: solid {_C['cyan']};
        text-style: bold;
    }}
    TabBar Button:hover {{
        background: {_C['blue']};
        color: {_C['text2']};
    }}
    """

    def compose(self) -> ComposeResult:
        for tab_id, label in _TABS:
            active = "-active" if tab_id == "downloads" else ""
            yield Button(label, id=f"tab-{tab_id}", classes=f"tab-btn {active}")

    def set_active(self, tab_id: str) -> None:
        for tid, _ in _TABS:
            btn = self.query_one(f"#tab-{tid}", Button)
            if tid == tab_id:
                btn.add_class("-active")
            else:
                btn.remove_class("-active")


# ─────────────────────────────────────────────────────────────────────────────
# Notification bar
# ─────────────────────────────────────────────────────────────────────────────

class NotifBar(Static):
    """Single-line status / notification bar above the footer."""

    DEFAULT_CSS = f"""
    NotifBar {{
        height: 1;
        padding: 0 1;
        background: {_C['bg']};
        color: {_C['dim']};
        content-align: left middle;
    }}
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__("", *args, **kwargs)
        self._timer: asyncio.Task | None = None

    def notify(self, msg: str, level: str = "info") -> None:
        colours = {
            "info":    _C["cyan"],
            "ok":      _C["green"],
            "warn":    _C["yellow"],
            "error":   _C["red"],
        }
        c = colours.get(level, _C["text"])
        self.update(f"[{c}]{msg}[/]")
        if self._timer:
            self._timer.cancel()
        self._timer = asyncio.create_task(self._clear_after(4))

    async def _clear_after(self, secs: int) -> None:
        try:
            await asyncio.sleep(secs)
            self.update("")
        except asyncio.CancelledError:
            pass


# ─────────────────────────────────────────────────────────────────────────────
# Main Application
# ─────────────────────────────────────────────────────────────────────────────

class NexusApp(App[None]):
    TITLE = "Download Nexus"
    SUB_TITLE = ""

    CSS = f"""
    Screen {{
        background: {_C['bg']};
        color: {_C['text']};
    }}

    HeaderBar {{
        height: 1;
        padding: 0 1;
        background: {_C['panel']};
        color: {_C['text']};
    }}

    #body {{
        height: 1fr;
        border: round {_C['border']};
        background: {_C['bg']};
        margin: 0 1 0 1;
    }}

    DownloadsPane, FilesPane, SchedulesPane {{
        height: 1fr;
        background: {_C['bg']};
        scrollbar-color: {_C['border']};
        scrollbar-background: {_C['bg']};
    }}

    DownloadsPane > .datatable--cursor {{
        background: {_C['blue']};
        color: {_C['text2']};
    }}
    FilesPane > .datatable--cursor {{
        background: {_C['blue']};
        color: {_C['text2']};
    }}
    SchedulesPane > .datatable--cursor {{
        background: {_C['blue']};
        color: {_C['text2']};
    }}

    Footer {{
        background: {_C['panel']};
        color: {_C['dim']};
    }}
    Footer > .footer--key {{
        background: {_C['panel2']};
        color: {_C['cyan']};
    }}
    """

    BINDINGS = [
        Binding("1",             "tab_downloads", "Downloads",  show=False),
        Binding("2",             "tab_library",   "Library",    show=False),
        Binding("3",             "tab_schedules", "Schedules",  show=False),
        Binding("tab",           "tab_next",      "Next tab",   show=False),
        Binding("P",             "set_download_path", "Set path", show=False),
        Binding("a",             "add",           "Add",        show=True),
        Binding("p",             "pause",         "Pause",      show=True),
        Binding("r",             "resume",        "Resume",     show=True),
        Binding("R",             "retry",         "Retry",      show=True),
        Binding("o",             "organize",      "Organize",   show=False),
        Binding("t",             "toggle_sched",  "Toggle",     show=False),
        Binding("d",             "delete",        "Delete",     show=True),
        Binding("question_mark", "help",          "Help",       show=True),
        Binding("q",             "quit",          "Quit",       show=True),
    ]

    _active_tab: reactive[str] = reactive("downloads")

    # ── layout ────────────────────────────────────────────────────────────────

    def compose(self) -> ComposeResult:
        yield HeaderBar(id="header")
        yield TabBar(id="tabbar")
        with ContentSwitcher(initial="downloads", id="body"):
            yield DownloadsPane(id="downloads")
            yield FilesPane(id="library")
            yield SchedulesPane(id="schedules")
        yield NotifBar(id="notif")
        yield Footer()

    def on_mount(self) -> None:
        self._set_tab("downloads")
        # Focus the first table
        self.query_one(DownloadsPane).focus()

    # ── tab switching ─────────────────────────────────────────────────────────

    def action_tab_downloads(self) -> None: self._set_tab("downloads")
    def action_tab_library(self)   -> None: self._set_tab("library")
    def action_tab_schedules(self) -> None: self._set_tab("schedules")

    def action_tab_next(self) -> None:
        order = ["downloads", "library", "schedules"]
        idx = (order.index(self._active_tab) + 1) % len(order)
        self._set_tab(order[idx])

    def _set_tab(self, tab_id: str) -> None:
        self._active_tab = tab_id
        self.query_one(ContentSwitcher).current = tab_id
        self.query_one(TabBar).set_active(tab_id)
        # Focus the visible table
        targets = {
            "downloads": DownloadsPane,
            "library":   FilesPane,
            "schedules": SchedulesPane,
        }
        self.query_one(targets[tab_id]).focus()

    def on_button_pressed(self, e: Button.Pressed) -> None:
        bid = str(e.button.id or "")
        if bid.startswith("tab-"):
            self._set_tab(bid.removeprefix("tab-"))

    # ── global actions ────────────────────────────────────────────────────────

    def action_help(self) -> None:
        self.push_screen(HelpScreen())

    async def action_set_download_path(self) -> None:
        current_path = ""
        try:
            async with short_session() as s:
                async with s.get(f"{get_api_base()}/controls/download") as r:
                    body = await read_body(r)
                    if r.status >= 400:
                        raise RuntimeError(extract_error(body))
                    if isinstance(body, dict):
                        current_path = str(body.get("default_dir") or "")
        except Exception as ex:
            self._notify(f"Could not load current path: {ex}", "error")
            return

        self.push_screen(SetDownloadPathScreen(current_path), self._on_download_path_set)

    def _on_download_path_set(self, value: str | None) -> None:
        if not value:
            return
        self.call_later(self._save_download_path, value)

    async def _save_download_path(self, new_path: str) -> None:
        try:
            async with short_session() as s:
                async with s.patch(
                    f"{get_api_base()}/controls/download",
                    json={"default_dir": new_path},
                ) as r:
                    body = await read_body(r)
                    if r.status >= 400:
                        raise RuntimeError(extract_error(body))
                    resolved = str((body or {}).get("default_dir") or new_path)
            self._notify(f"Default path updated: {truncate(resolved, 70)}", "ok")
        except Exception as ex:
            self._notify(f"Set path failed: {ex}", "error")

    # ── add (context-aware) ───────────────────────────────────────────────────

    def action_add(self) -> None:
        if self._active_tab == "schedules":
            self.push_screen(AddScheduleScreen(), self._on_schedule_added)
        else:
            self.push_screen(AddDownloadScreen(), self._on_download_added)

    def _on_download_added(self, added: bool) -> None:
        if added:
            self._notify("Download queued!", "ok")
            self.call_later(self._refresh_downloads)

    def _on_schedule_added(self, added: bool) -> None:
        if added:
            self._notify("Schedule created!", "ok")
            self.call_later(self._refresh_schedules)

    # ── Downloads actions ─────────────────────────────────────────────────────

    async def action_pause(self) -> None:
        if self._active_tab != "downloads":
            return
        task = self.query_one(DownloadsPane).selected_task()
        if task is None:
            self._notify("No task selected", "warn")
            return
        if task.get("status") != "downloading":
            self._notify("Can only pause a task that is in progress", "warn")
            return
        await self._task_action(task["id"], "PATCH", "/pause", "Paused")

    async def action_resume(self) -> None:
        if self._active_tab != "downloads":
            return
        task = self.query_one(DownloadsPane).selected_task()
        if task is None:
            self._notify("No task selected", "warn")
            return
        if task.get("status") != "paused":
            self._notify("Can only resume a paused task", "warn")
            return
        await self._task_action(task["id"], "PATCH", "/resume", "Resumed")

    async def action_retry(self) -> None:
        if self._active_tab != "downloads":
            return
        task = self.query_one(DownloadsPane).selected_task()
        if task is None:
            self._notify("No task selected", "warn")
            return
        if task.get("status") in ("queued", "downloading"):
            self._notify("Task is already active", "warn")
            return
        await self._task_action(task["id"], "POST", "/retry", "Retrying")

    async def _task_action(
        self, tid: str, method: str, suffix: str, verb: str
    ) -> None:
        url = f"{get_api_base()}/tasks/{tid}{suffix}"
        try:
            async with short_session() as s:
                fn = {"PATCH": s.patch, "POST": s.post, "DELETE": s.delete}[method]
                async with fn(url) as r:
                    body = await read_body(r)
                    if r.status >= 400:
                        raise RuntimeError(extract_error(body))
            self._notify(f"{verb}!", "ok")
            await self.query_one(DownloadsPane).refresh_tasks()
        except Exception as ex:
            self._notify(f"{verb} failed: {ex}", "error")

    # ── delete (context-aware) ────────────────────────────────────────────────

    def action_delete(self) -> None:
        tab = self._active_tab

        if tab == "downloads":
            task = self.query_one(DownloadsPane).selected_task()
            if task is None:
                self._notify("No task selected", "warn")
                return
            name = self._short_name(task.get("url") or task.get("id", ""))
            self.push_screen(
                ConfirmScreen(f"Delete task?\n\n{name}"),
                lambda ok: self.call_later(self._delete_task, task["id"]) if ok else None,
            )

        elif tab == "library":
            f = self.query_one(FilesPane).selected_file()
            if f is None:
                self._notify("No file selected", "warn")
                return
            self.push_screen(
                ConfirmScreen(f"Delete file from disk?\n\n{f.get('filename','')}"),
                lambda ok: self.call_later(self._delete_file, f["id"]) if ok else None,
            )

        elif tab == "schedules":
            s = self.query_one(SchedulesPane).selected_schedule()
            if s is None:
                self._notify("No schedule selected", "warn")
                return
            label = s.get("name") or self._short_name(s.get("url", ""))
            self.push_screen(
                ConfirmScreen(f"Delete schedule?\n\n{label}"),
                lambda ok: self.call_later(self._delete_schedule, s["id"]) if ok else None,
            )

    async def _delete_task(self, tid: str) -> None:
        try:
            async with short_session() as s:
                async with s.delete(f"{get_api_base()}/tasks/{tid}") as r:
                    if r.status not in (200, 204, 404):
                        body = await read_body(r)
                        raise RuntimeError(extract_error(body))
            self._notify("Task deleted", "ok")
            await self.query_one(DownloadsPane).refresh_tasks()
        except Exception as ex:
            self._notify(f"Delete failed: {ex}", "error")

    async def _delete_file(self, fid: str) -> None:
        try:
            async with short_session() as s:
                async with s.delete(f"{get_api_base()}/files/{fid}") as r:
                    if r.status not in (200, 204, 404):
                        body = await read_body(r)
                        raise RuntimeError(extract_error(body))
            self._notify("File deleted", "ok")
            await self.query_one(FilesPane).refresh_files()
        except Exception as ex:
            self._notify(f"Delete failed: {ex}", "error")

    async def _delete_schedule(self, sid: str) -> None:
        try:
            async with short_session() as s:
                async with s.delete(f"{get_api_base()}/schedules/{sid}") as r:
                    if r.status not in (200, 204, 404):
                        body = await read_body(r)
                        raise RuntimeError(extract_error(body))
            self._notify("Schedule deleted", "ok")
            self.query_one(SchedulesPane).remove_schedule(sid)
        except Exception as ex:
            self._notify(f"Delete failed: {ex}", "error")

    # ── organize file ─────────────────────────────────────────────────────────

    async def action_organize(self) -> None:
        if self._active_tab != "library":
            return
        f = self.query_one(FilesPane).selected_file()
        if f is None:
            self._notify("No file selected", "warn")
            return
        if f.get("organized"):
            self._notify("File is already organized", "warn")
            return
        try:
            async with short_session() as s:
                async with s.post(f"{get_api_base()}/files/{f['id']}/organize") as r:
                    body = await read_body(r)
                    if r.status >= 400:
                        raise RuntimeError(extract_error(body))
            self._notify("File organized ✓", "ok")
            await self.query_one(FilesPane).refresh_files()
        except Exception as ex:
            self._notify(f"Organize failed: {ex}", "error")

    # ── toggle schedule ───────────────────────────────────────────────────────

    async def action_toggle_sched(self) -> None:
        if self._active_tab != "schedules":
            return
        s = self.query_one(SchedulesPane).selected_schedule()
        if s is None:
            self._notify("No schedule selected", "warn")
            return
        try:
            async with short_session() as sess:
                async with sess.patch(
                    f"{get_api_base()}/schedules/{s['id']}/toggle"
                ) as r:
                    body = await read_body(r)
                    if r.status >= 400:
                        raise RuntimeError(extract_error(body))
                    if isinstance(body, dict):
                        self.query_one(SchedulesPane).upsert_schedule(body)
            new_state = "enabled" if not s.get("active") else "disabled"
            self._notify(f"Schedule {new_state}", "ok")
        except Exception as ex:
            self._notify(f"Toggle failed: {ex}", "error")

    # ── refresh helpers ───────────────────────────────────────────────────────

    async def _refresh_downloads(self) -> None:
        await self.query_one(DownloadsPane).refresh_tasks()

    async def _refresh_schedules(self) -> None:
        await self.query_one(SchedulesPane).refresh_schedules()

    # ── utility ───────────────────────────────────────────────────────────────

    def _notify(self, msg: str, level: str = "info") -> None:
        self.query_one(NotifBar).notify(msg, level)

    @staticmethod
    def _short_name(url_or_id: str) -> str:
        try:
            from urllib.parse import urlparse
            from pathlib import PurePath
            p = PurePath(urlparse(url_or_id).path).name
            return truncate(p or url_or_id, 60)
        except Exception:
            return truncate(url_or_id, 60)


# ─────────────────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────────────────

def run_tui() -> None:
    NexusApp().run()
