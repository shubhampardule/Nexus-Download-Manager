from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any

import httpx
import typer
import uvicorn
from rich.console import Console
from rich.markup import escape
from rich.table import Table

DEFAULT_API_URL = "http://localhost:8080"

console = Console()
error_console = Console(stderr=True)

app = typer.Typer(help="Download Nexus command line interface.")
schedule_app = typer.Typer(help="Manage scheduled downloads.")
controls_app = typer.Typer(help="Manage runtime download controls.")
server_app = typer.Typer(help="Run the Download Nexus API server.")

app.add_typer(schedule_app, name="schedule")
app.add_typer(controls_app, name="controls")
app.add_typer(server_app, name="server")


class EngineChoice(str, Enum):
	auto = "auto"
	aria2 = "aria2"
	ytdlp = "ytdlp"
	curl = "curl"


class APIRequestError(RuntimeError):
	def __init__(self, status_code: int, message: str):
		super().__init__(message)
		self.status_code = status_code
		self.message = message


@dataclass(slots=True)
class AppContext:
	api_url: str
	api_key: str
	timeout_seconds: float = 25.0


@app.callback()
def app_callback(
	ctx: typer.Context,
	api_url: str = typer.Option(
		DEFAULT_API_URL,
		"--api-url",
		envvar="NEXUS_API_URL",
		help="Base URL for the Download Nexus API.",
	),
	api_key: str = typer.Option(
		"",
		"--api-key",
		envvar="NEXUS_API_KEY",
		help="Optional API key for X-API-Key header.",
	),
) -> None:
	ctx.obj = AppContext(
		api_url=(api_url or DEFAULT_API_URL).strip().rstrip("/"),
		api_key=(api_key or "").strip(),
	)


def _ctx(ctx: typer.Context) -> AppContext:
	value = ctx.obj
	if isinstance(value, AppContext):
		return value

	raise typer.Exit(code=2)


def _extract_error_message(response: httpx.Response) -> str:
	try:
		payload = response.json()
	except Exception:
		text = response.text.strip()
		return text or f"HTTP {response.status_code}"

	if isinstance(payload, dict):
		detail = payload.get("detail")
		if isinstance(detail, str) and detail.strip():
			return detail.strip()
		if isinstance(detail, list):
			return "; ".join(str(item) for item in detail)
		if detail is not None:
			return str(detail)

		message = payload.get("message")
		if isinstance(message, str) and message.strip():
			return message.strip()

	return f"HTTP {response.status_code}"


def _request_json(
	ctx: AppContext,
	method: str,
	path: str,
	*,
	params: dict[str, Any] | None = None,
	json_body: dict[str, Any] | None = None,
	expect_content: bool = True,
) -> Any:
	headers: dict[str, str] = {"Accept": "application/json"}
	if ctx.api_key:
		headers["X-API-Key"] = ctx.api_key

	try:
		with httpx.Client(base_url=ctx.api_url, headers=headers, timeout=ctx.timeout_seconds) as client:
			response = client.request(method, path, params=params, json=json_body)
	except httpx.RequestError as exc:
		raise APIRequestError(0, f"Unable to reach API at {ctx.api_url}: {exc}") from exc

	if response.status_code >= 400:
		raise APIRequestError(response.status_code, _extract_error_message(response))

	if response.status_code == 204 or not expect_content:
		return None

	try:
		return response.json()
	except ValueError as exc:
		raise APIRequestError(response.status_code, "API returned invalid JSON") from exc


def _fail(message: str, status_code: int = 1) -> None:
	error_console.print(f"[red]{escape(message)}[/red]")
	raise typer.Exit(code=status_code)


def _engine_label(raw: str | None) -> str:
	name = (raw or "").strip().lower()
	if name == "ytdlp":
		return "yt-dlp"
	if name in {"aria2", "curl", "auto"}:
		return name
	return name or "unknown"


def _status_color(raw: str | None) -> str:
	status = (raw or "").strip().lower()
	if status == "downloading":
		return "cyan"
	if status == "queued":
		return "yellow"
	if status == "paused":
		return "bright_black"
	if status == "done":
		return "green"
	if status == "failed":
		return "red"
	if status == "running":
		return "green"
	if status == "stopped":
		return "red"
	return "white"


def _short(text: Any, max_len: int) -> str:
	value = str(text or "")
	if len(value) <= max_len:
		return value
	return f"{value[: max_len - 1]}…"


def _format_bytes(value: Any) -> str:
	try:
		bytes_total = float(value or 0)
	except (TypeError, ValueError):
		return "0 B"

	if bytes_total <= 0:
		return "0 B"

	units = ["B", "KB", "MB", "GB", "TB"]
	index = 0
	while bytes_total >= 1024 and index < len(units) - 1:
		bytes_total /= 1024
		index += 1

	decimals = 0 if index == 0 else (2 if bytes_total < 10 else 1)
	return f"{bytes_total:.{decimals}f} {units[index]}"


def _format_speed(value: Any) -> str:
	try:
		speed = float(value or 0)
	except (TypeError, ValueError):
		return "—"

	if speed <= 0:
		return "—"

	return f"{speed / (1024 * 1024):.2f} MB/s"


def _format_eta(value: Any) -> str:
	try:
		seconds = int(value)
	except (TypeError, ValueError):
		return "—"

	if seconds <= 0:
		return "—"

	hours = seconds // 3600
	minutes = (seconds % 3600) // 60
	remaining = seconds % 60

	if hours > 0:
		return f"{hours}h {minutes}m"
	if minutes > 0:
		return f"{minutes}m {remaining}s"
	return f"{remaining}s"


def _schedule_summary(row: dict[str, Any]) -> str:
	cron_expr = row.get("cron_expression")
	if cron_expr:
		return f"cron: {cron_expr}"

	interval = row.get("interval_seconds")
	if interval:
		return f"interval: {interval}s"

	run_at = row.get("run_at")
	if run_at:
		return f"one-time: {run_at}"

	return "—"


def _validate_iso_datetime(raw: str) -> str:
	value = raw.strip()
	if not value:
		_fail("--run-at requires a datetime value")

	normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
	try:
		parsed = datetime.fromisoformat(normalized)
	except ValueError:
		_fail(f"Invalid datetime '{value}'. Use ISO format, e.g. 2026-04-01T09:30:00")

	return parsed.isoformat()


@app.command("add")
def add_command(
	ctx: typer.Context,
	url: str = typer.Argument(..., help="Download URL."),
	engine: EngineChoice = typer.Option(EngineChoice.auto, "--engine", help="Engine to use."),
	priority: int = typer.Option(0, "--priority", help="Queue priority (higher runs sooner)."),
) -> None:
	"""Add a new download task and print its task ID."""

	context = _ctx(ctx)
	payload = {"url": url, "engine": engine.value, "priority": int(priority)}

	try:
		created = _request_json(context, "POST", "/tasks", json_body=payload)
	except APIRequestError as exc:
		_fail(f"Add failed ({exc.status_code}): {exc.message}")

	task_id = str((created or {}).get("id", "")).strip()
	if not task_id:
		_fail("Add succeeded but API response did not include a task ID")

	typer.echo(task_id)


@app.command("list")
def list_tasks_command(
	ctx: typer.Context,
	status: str = typer.Option(
		"all",
		"--status",
		help="Filter: all|queued|downloading|paused|done|failed",
	),
) -> None:
	"""List download tasks."""

	context = _ctx(ctx)
	status_value = status.strip().lower()
	allowed = {"all", "queued", "downloading", "paused", "done", "failed"}
	if status_value not in allowed:
		_fail("Invalid --status value. Use one of: all, queued, downloading, paused, done, failed")

	params = None if status_value == "all" else {"status": status_value}

	try:
		rows = _request_json(context, "GET", "/tasks", params=params)
	except APIRequestError as exc:
		_fail(f"List failed ({exc.status_code}): {exc.message}")

	tasks = rows if isinstance(rows, list) else []
	if not tasks:
		console.print("No tasks found.")
		return

	table = Table(title="Download Tasks")
	table.add_column("ID", overflow="fold")
	table.add_column("Status")
	table.add_column("Engine")
	table.add_column("Progress", justify="right")
	table.add_column("Speed", justify="right")
	table.add_column("ETA", justify="right")
	table.add_column("URL")

	for row in tasks:
		if not isinstance(row, dict):
			continue

		status_text = str(row.get("status", "unknown"))
		status_cell = f"[{_status_color(status_text)}]{escape(status_text)}[/]"
		table.add_row(
			str(row.get("id", "")),
			status_cell,
			escape(_engine_label(str(row.get("engine_used", "")))),
			f"{float(row.get('progress') or 0.0):.1f}%",
			escape(_format_speed(row.get("speed_bps"))),
			escape(_format_eta(row.get("eta_seconds"))),
			escape(_short(row.get("url", ""), 80)),
		)

	console.print(table)


@app.command("pause")
def pause_command(ctx: typer.Context, task_id: str = typer.Argument(..., help="Task ID.")) -> None:
	"""Pause a downloading task."""

	context = _ctx(ctx)
	try:
		updated = _request_json(context, "PATCH", f"/tasks/{task_id}/pause")
	except APIRequestError as exc:
		_fail(f"Pause failed ({exc.status_code}): {exc.message}")

	console.print(f"Paused task [bold]{escape(str(updated.get('id', task_id)))}[/].")


@app.command("resume")
def resume_command(ctx: typer.Context, task_id: str = typer.Argument(..., help="Task ID.")) -> None:
	"""Resume a paused task."""

	context = _ctx(ctx)
	try:
		updated = _request_json(context, "PATCH", f"/tasks/{task_id}/resume")
	except APIRequestError as exc:
		_fail(f"Resume failed ({exc.status_code}): {exc.message}")

	console.print(f"Resumed task [bold]{escape(str(updated.get('id', task_id)))}[/].")


@app.command("cancel")
def cancel_command(ctx: typer.Context, task_id: str = typer.Argument(..., help="Task ID.")) -> None:
	"""Cancel and delete a task."""

	context = _ctx(ctx)
	try:
		_request_json(context, "DELETE", f"/tasks/{task_id}", expect_content=False)
	except APIRequestError as exc:
		_fail(f"Cancel failed ({exc.status_code}): {exc.message}")

	console.print(f"Cancelled task [bold]{escape(task_id)}[/].")


@app.command("files")
def files_command(
	ctx: typer.Context,
	file_type: str = typer.Option("all", "--type", help="Filter by type: all|video|audio|document|archive|other"),
) -> None:
	"""List downloaded files."""

	context = _ctx(ctx)
	type_value = file_type.strip().lower()
	params = None if type_value == "all" else {"type": type_value}

	try:
		rows = _request_json(context, "GET", "/files", params=params)
	except APIRequestError as exc:
		_fail(f"Files failed ({exc.status_code}): {exc.message}")

	files = rows if isinstance(rows, list) else []
	if not files:
		console.print("No files found.")
		return

	table = Table(title="Downloaded Files")
	table.add_column("ID", overflow="fold")
	table.add_column("Name")
	table.add_column("Type")
	table.add_column("Size", justify="right")
	table.add_column("Organized")
	table.add_column("Created")

	for row in files:
		if not isinstance(row, dict):
			continue

		organized = "yes" if bool(row.get("organized")) else "no"
		table.add_row(
			str(row.get("id", "")),
			escape(_short(row.get("filename", ""), 50)),
			escape(str(row.get("file_type", "other"))),
			escape(_format_bytes(row.get("size_bytes"))),
			escape(organized),
			escape(str(row.get("created_at", "—"))),
		)

	console.print(table)


@app.command("engines")
def engines_command(ctx: typer.Context) -> None:
	"""Show engine health and availability."""

	context = _ctx(ctx)
	try:
		rows = _request_json(context, "GET", "/engines")
	except APIRequestError as exc:
		_fail(f"Engines failed ({exc.status_code}): {exc.message}")

	engines = rows if isinstance(rows, list) else []
	if not engines:
		console.print("No engines returned by API.")
		return

	table = Table(title="Engine Health")
	table.add_column("Engine")
	table.add_column("Status")
	table.add_column("Available")
	table.add_column("Version")
	table.add_column("Detail")

	for row in engines:
		if not isinstance(row, dict):
			continue

		status_text = str(row.get("status", "unknown"))
		status_cell = f"[{_status_color(status_text)}]{escape(status_text)}[/]"
		available = "yes" if bool(row.get("available")) else "no"
		table.add_row(
			escape(_engine_label(row.get("name"))),
			status_cell,
			escape(available),
			escape(str(row.get("version") or "—")),
			escape(str(row.get("detail") or "—")),
		)

	console.print(table)


@controls_app.command("show")
def controls_show_command(ctx: typer.Context) -> None:
	"""Show current runtime download controls, including default path."""

	context = _ctx(ctx)
	try:
		controls = _request_json(context, "GET", "/controls/download")
	except APIRequestError as exc:
		_fail(f"Controls fetch failed ({exc.status_code}): {exc.message}")

	if not isinstance(controls, dict):
		_fail("Controls response is invalid")

	default_dir = str(controls.get("default_dir") or "—")
	global_cap = controls.get("global_bandwidth_kbps")
	window_enabled = bool(controls.get("window_enabled"))
	window_start = controls.get("active_window_start")
	window_end = controls.get("active_window_end")

	table = Table(title="Download Controls")
	table.add_column("Setting")
	table.add_column("Value")
	table.add_row("Default path", escape(default_dir))
	table.add_row(
		"Global bandwidth cap",
		escape(f"{int(global_cap)} KB/s" if isinstance(global_cap, int) and global_cap > 0 else "Unlimited"),
	)
	table.add_row(
		"Active window",
		escape(f"{window_start} → {window_end}" if window_enabled and window_start and window_end else "Disabled"),
	)

	console.print(table)


@controls_app.command("set-path")
def controls_set_path_command(
	ctx: typer.Context,
	path: str = typer.Argument(..., help="Default download directory path."),
) -> None:
	"""Set default download directory for future downloads."""

	context = _ctx(ctx)
	clean_path = path.strip()
	if not clean_path:
		_fail("Path cannot be empty")

	try:
		updated = _request_json(
			context,
			"PATCH",
			"/controls/download",
			json_body={"default_dir": clean_path},
		)
	except APIRequestError as exc:
		_fail(f"Set path failed ({exc.status_code}): {exc.message}")

	resolved = str((updated or {}).get("default_dir") or clean_path)
	console.print(f"Default download path set to [bold]{escape(resolved)}[/].")


@schedule_app.command("add")
def schedule_add_command(
	ctx: typer.Context,
	url: str = typer.Argument(..., help="Download URL to schedule."),
	name: str | None = typer.Option(None, "--name", help="Optional schedule name."),
	cron: str | None = typer.Option(None, "--cron", help="Cron expression."),
	interval: int | None = typer.Option(None, "--interval", min=1, help="Interval in seconds."),
	run_at: str | None = typer.Option(None, "--run-at", help="One-time run datetime in ISO format."),
	engine: EngineChoice = typer.Option(EngineChoice.auto, "--engine", help="Engine choice."),
) -> None:
	"""Create a schedule using cron, interval, or one-time mode."""

	context = _ctx(ctx)
	modes_selected = sum(
		[
			1 if cron and cron.strip() else 0,
			1 if interval is not None else 0,
			1 if run_at and run_at.strip() else 0,
		]
	)
	if modes_selected != 1:
		_fail("Provide exactly one schedule mode: --cron, --interval, or --run-at")

	payload: dict[str, Any] = {
		"url": url,
		"engine": engine.value,
	}

	if name and name.strip():
		payload["name"] = name.strip()

	if cron and cron.strip():
		payload["cron"] = cron.strip()

	if interval is not None:
		payload["interval_seconds"] = int(interval)

	if run_at and run_at.strip():
		payload["run_at"] = _validate_iso_datetime(run_at)

	try:
		created = _request_json(context, "POST", "/schedules", json_body=payload)
	except APIRequestError as exc:
		_fail(f"Schedule add failed ({exc.status_code}): {exc.message}")

	console.print(f"Created schedule [bold]{escape(str(created.get('id', 'unknown')))}[/].")


@schedule_app.command("list")
def schedule_list_command(ctx: typer.Context) -> None:
	"""List all schedules."""

	context = _ctx(ctx)
	try:
		rows = _request_json(context, "GET", "/schedules")
	except APIRequestError as exc:
		_fail(f"Schedule list failed ({exc.status_code}): {exc.message}")

	schedules = rows if isinstance(rows, list) else []
	if not schedules:
		console.print("No schedules found.")
		return

	table = Table(title="Schedules")
	table.add_column("ID", overflow="fold")
	table.add_column("Name")
	table.add_column("Engine")
	table.add_column("When")
	table.add_column("Next Run")
	table.add_column("Active")

	for row in schedules:
		if not isinstance(row, dict):
			continue

		active = bool(row.get("active"))
		active_text = "yes" if active else "no"
		table.add_row(
			str(row.get("id", "")),
			escape(_short(row.get("name", ""), 30)),
			escape(_engine_label(row.get("engine"))),
			escape(_schedule_summary(row)),
			escape(str(row.get("next_run") or "—")),
			escape(active_text),
		)

	console.print(table)


@schedule_app.command("delete")
def schedule_delete_command(
	ctx: typer.Context,
	schedule_id: str = typer.Argument(..., help="Schedule ID."),
) -> None:
	"""Delete a schedule."""

	context = _ctx(ctx)
	try:
		_request_json(context, "DELETE", f"/schedules/{schedule_id}", expect_content=False)
	except APIRequestError as exc:
		_fail(f"Schedule delete failed ({exc.status_code}): {exc.message}")

	console.print(f"Deleted schedule [bold]{escape(schedule_id)}[/].")


@server_app.command("start")
def server_start_command(
	host: str = typer.Option("0.0.0.0", "--host", help="Bind host."),
	port: int = typer.Option(8080, "--port", min=1, max=65535, help="Bind port."),
	log_level: str = typer.Option("info", "--log-level", help="Uvicorn log level."),
	reload: bool = typer.Option(False, "--reload", help="Enable auto-reload (development only)."),
) -> None:
	"""Start the Download Nexus API server."""

	uvicorn.run(
		"nexus.main:app",
		host=host,
		port=port,
		log_level=log_level,
		reload=reload,
	)


def main() -> None:
	app()


if __name__ == "__main__":
	main()
