# Download Nexus 🚀

<div align="center">

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-Web_UI-61DAFB?style=for-the-badge&logo=react&logoColor=black)
![Textual](https://img.shields.io/badge/Textual-TUI-5A3FC0?style=for-the-badge)
![yt-dlp](https://img.shields.io/badge/yt--dlp-Enabled-FF0000?style=for-the-badge)

**A modern multi-engine download manager with Web UI + Terminal UI, real-time progress streaming, scheduling, and file organization.**

</div>

---

## Overview

Download Nexus is built for users who want one place to manage every type of download:

- direct file URLs,
- YouTube/media links via `yt-dlp`,
- high-speed segmented downloads via `aria2`,
- and a reliable `curl` fallback.

It includes:

- a **FastAPI backend**,
- a **React + Vite web interface**,
- a **Textual terminal interface (TUI)**,
- a **CLI** for scripting,
- and a scheduler for recurring downloads.

---

## Core Features

- **Smart engine selection (`auto`)**
  - Picks `yt-dlp` for supported media URLs.
  - Falls back to `aria2` for supported direct-download schemes.
  - Uses `curl` as a final fallback.

- **YouTube/media support with 1080p target**
  - `yt-dlp` is configured to download up to 1080p and merge audio/video into MP4.
  - Requires **FFmpeg** installed and discoverable.

- **Real-time progress everywhere**
  - Progress %, speed, ETA, and transferred size (`downloaded / total`) are streamed over WebSocket.
  - Web and TUI both reflect live updates.

- **Three user interfaces**
  - **Web dashboard** (`web/`) for modern browser-based management.
  - **TUI** (`python -m nexus.tui`) for terminal power users.
  - **CLI** (`nexus ...`) for automation and scripts.

- **Scheduling**
  - Cron schedules
  - Fixed-interval schedules
  - One-time schedules

- **Library + organization**
  - Tracks downloaded files in SQLite.
  - Can auto-organize files into media/docs/archive/other folders.

---

## Architecture

<details>
<summary><strong>Click to expand system architecture</strong></summary>

### Runtime flow

```mermaid
graph LR
  A[Web UI / TUI / CLI] --> B[FastAPI API]
  B --> C[Download Queue]
  C --> D{Engine Selector}
  D --> E[yt-dlp Engine]
  D --> F[aria2 Engine]
  D --> G[curl Engine]
  E --> H[(SQLite)]
  F --> H
  G --> H
  C --> I[EventBus]
  I --> J[WebSocket /ws]
  J --> A
```

### Main backend components

- **`nexus/main.py`**: FastAPI app startup, CORS, queue/scheduler lifecycle.
- **`nexus/orchestrator/queue.py`**: worker queue, task processing, event publishing.
- **`nexus/orchestrator/events.py`**: periodic progress broadcasts (`task.progress`).
- **`nexus/orchestrator/selector.py`**: chooses `ytdlp` / `aria2` / `curl`.
- **`nexus/engines/*.py`**: engine-specific start/pause/resume/cancel/status behavior.
- **`nexus/scheduler/jobs.py`**: APScheduler integration and schedule execution.
- **`nexus/db/models.py`**: `DownloadTask`, `ScheduledJob`, `FileRecord` tables.

### Frontend and client components

- **Web UI (`web/src`)**
  - API client: `web/src/api/client.ts`
  - WebSocket manager: `web/src/api/websocket.ts`
  - State store (Zustand): `web/src/store/useStore.ts`
  - Pages: Dashboard, Downloads, Library, Settings

- **TUI (`nexus/tui`)**
  - Main app: `nexus/tui/app.py`
  - Panes/widgets: `nexus/tui/widgets/*`
  - API helpers: `nexus/tui/api.py`

</details>

---

## Project Structure

<details>
<summary><strong>📂 Click to expand repository tree</strong></summary>

```text
IDM/
├── nexus/
│   ├── api/
│   │   ├── routes/              # tasks, files, schedules, engines
│   │   ├── schemas/             # request/response models
│   │   ├── router.py            # API router registration
│   │   └── websocket.py         # /ws endpoint
│   ├── config/                  # config loader + schema
│   ├── db/                      # SQLAlchemy models + engine/session
│   ├── engines/                 # aria2 / ytdlp / curl engine implementations
│   ├── file_intel/              # file-type detection and organization
│   ├── orchestrator/            # queue, selector, events, retries
│   ├── scheduler/               # APScheduler management
│   ├── tui/                     # Textual app and widgets
│   ├── cli.py                   # Typer CLI entrypoint (nexus)
│   └── main.py                  # FastAPI app object
├── web/
│   ├── src/
│   │   ├── api/
│   │   ├── pages/
│   │   └── store/
│   └── package.json
├── .env.example
├── config.toml.example
├── pyproject.toml
└── README.md
```

</details>

---

## Tech Stack

| Layer | Technology | Purpose |
|:--|:--|:--|
| Backend API | FastAPI + Uvicorn | REST API + app lifecycle |
| DB | SQLAlchemy (async) + SQLite (`aiosqlite`) | task/file/schedule persistence |
| Queue/Orchestration | asyncio workers + internal EventBus | task execution + live events |
| Download engines | `yt-dlp`, `aria2`, `curl` | media/direct/fallback downloading |
| Scheduler | APScheduler | cron/interval/one-time jobs |
| Web UI | React 19 + Vite + TypeScript + Zustand | browser management dashboard |
| Terminal UI | Textual | keyboard-driven management UI |
| CLI | Typer + Rich | command-line automation |

---

## Prerequisites

### Required software

1. **Python 3.11+**
2. **Node.js 18+ and npm** (for the web app)
3. **FFmpeg** (required for high-quality merged `yt-dlp` outputs)
4. **aria2** (`aria2c` executable in PATH)
5. **curl** (usually preinstalled on most systems)

### Install dependencies by platform

#### Windows (PowerShell)

```powershell
winget install -e --id Gyan.FFmpeg
winget install -e --id aria2.aria2
```

#### Ubuntu / Debian

```bash
sudo apt update
sudo apt install -y ffmpeg aria2 curl
```

#### macOS (Homebrew)

```bash
brew install ffmpeg aria2 curl
```

---

## Installation

### 1) Clone repository

```bash
git clone https://github.com/<your-username>/<your-main-repo>.git
cd IDM
```

### 2) Create Python virtual environment and install backend package

#### Windows (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e .
```

#### macOS / Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e .
```

### 3) Create runtime config files

```bash
# from repo root
cp config.toml.example config.toml
cp .env.example .env
```

> On Windows PowerShell, use:
>
> `Copy-Item config.toml.example config.toml`
>
> `Copy-Item .env.example .env`

> Note: this project does **not** auto-load `.env` by itself.
> Environment variables must be exported by your shell/terminal session (or configured in your IDE/run profile).

### 4) Install web dependencies

```bash
cd web
npm install
cd ..
```

---

## Configuration

### Environment variables

#### Backend / common

| Variable | Default | Description |
|:--|:--|:--|
| `NEXUS_CONFIG_PATH` | `./config.toml` | path to TOML runtime config |
| `NEXUS_DB_PATH` | `./nexus.db` | SQLite file path |
| `NEXUS_CORS_ORIGINS` | `*` | comma-separated CORS origins |
| `ARIA2_HOST` | `localhost` | fallback aria2 RPC host (if config unavailable) |
| `ARIA2_PORT` | `6800` | fallback aria2 RPC port |
| `ARIA2_RPC_SECRET` | empty | fallback aria2 RPC token |

#### TUI / CLI client connection

| Variable | Default | Description |
|:--|:--|:--|
| `NEXUS_API_URL` | `http://localhost:8080` | API base URL |
| `NEXUS_WS_URL` | derived from API URL | optional WS override for TUI |
| `NEXUS_API_KEY` | empty | API key used by CLI/TUI (`X-API-Key` + WS `api_key` query) |

#### Web app (`web/`)

| Variable | Default | Description |
|:--|:--|:--|
| `VITE_API_URL` | `http://localhost:8080` | REST API base URL |
| `VITE_WS_URL` | derived from `VITE_API_URL` | WebSocket endpoint override |
| `VITE_API_KEY` | empty | API key used for REST header + WebSocket `api_key` query |

### `config.toml` sections

`config.toml.example` contains:

- `[server]` → API host/port and optional API key protection
- `[aria2]` → RPC host/port/secret
- `[download]` → default directory + max concurrent workers
- `[scheduler]` → timezone
- `[intelligence]` → auto-organize destinations (media/docs/archive/other)

If `server.api_key` is non-empty, the backend requires authentication for all API routes and WebSocket connections.

---

## Running the Project

> Keep the backend running first, then start Web UI or TUI in separate terminals.

### 1) Start backend API server

#### Option A: via CLI (recommended)

```bash
nexus server start --host 0.0.0.0 --port 8080 --reload
```

#### Option B: via uvicorn

```bash
uvicorn nexus.main:app --host 0.0.0.0 --port 8080 --reload
```

API docs will be available at:

- `http://localhost:8080/docs`
- `http://localhost:8080/redoc`

### 2) Start Web UI

```bash
cd web
npm run dev
```

Open the URL shown by Vite (usually `http://localhost:5173`).

### 3) Start Terminal UI (TUI)

```bash
python -m nexus.tui
```

### 4) Optional: use CLI commands

```bash
nexus add "https://example.com/file.zip" --engine auto --priority 2
nexus list --status downloading
nexus pause <task-id>
nexus resume <task-id>
nexus cancel <task-id>
nexus files --type all
nexus engines
nexus controls show
nexus controls set-path "C:/Users/you/Downloads/IDM"
```

---

## TUI Keyboard Shortcuts

| Action | Key |
|:--|:--|
| Switch tabs | `1`, `2`, `3`, `Tab` |
| Add download / schedule | `a` |
| Pause / Resume / Retry task | `p` / `r` / `Shift+R` |
| Delete selected item | `d` |
| Organize selected file | `o` |
| Toggle selected schedule | `t` |
| Set default download path | `Shift+P` |
| Help | `?` |
| Quit | `q` |

---

## API and WebSocket Reference

### REST endpoints

| Method | Path | Purpose |
|:--|:--|:--|
| `GET` | `/health` | service health check |
| `POST` | `/tasks` | create task |
| `GET` | `/tasks` | list tasks |
| `GET` | `/tasks/{id}` | task details |
| `PATCH` | `/tasks/{id}/pause` | pause task |
| `PATCH` | `/tasks/{id}/resume` | resume task |
| `POST` | `/tasks/{id}/retry` | retry task |
| `DELETE` | `/tasks/{id}` | cancel/delete task |
| `GET` | `/engines` | engine status |
| `GET` | `/engines/recommend?url=...` | engine recommendation |
| `GET` | `/controls/download` | get runtime download controls (path/bandwidth/window) |
| `PATCH` | `/controls/download` | update runtime download controls |
| `GET` | `/controls/tasks/{id}/speed` | get per-task speed limit |
| `PATCH` | `/controls/tasks/{id}/speed` | set/clear per-task speed limit |
| `GET` | `/files` | list file records |
| `POST` | `/files/{id}/organize` | move file to organized destination |
| `DELETE` | `/files/{id}` | delete file record and file |
| `POST` | `/schedules` | create schedule |
| `GET` | `/schedules` | list schedules |
| `PATCH` | `/schedules/{id}/toggle` | enable/disable schedule |
| `DELETE` | `/schedules/{id}` | delete schedule |

### WebSocket

- Endpoint: **`/ws`**
- Sends `initial.state` followed by live events like:
  - `task.started`
  - `task.progress`
  - `task.paused`
  - `task.done`
  - `task.failed`

### Authentication

When `[server].api_key` is set in `config.toml`:

- Every HTTP API request must include `X-API-Key: <your-key>`.
- Every WebSocket connection must include `?api_key=<your-key>` in the `/ws` URL.
- Invalid or missing keys return `401` for HTTP requests and reject WebSocket access.

### Cross-machine quick test

1. Set a non-empty value for `[server].api_key` in `config.toml` on the server machine.
2. Start backend with host `0.0.0.0`.
3. From another machine on the same network, set:
  - `NEXUS_API_URL=http://<server-lan-ip>:8080`
  - `NEXUS_API_KEY=<your-key>`
4. Verify behavior:
  - without key: request should return `401`
  - with key: `/health`, `/tasks`, and `/ws` should succeed

---

## Media Quality Notes (`yt-dlp`)

- Nexus requests up to **1080p** for supported media URLs.
- For separate video/audio streams, FFmpeg is required to merge into final MP4.
- If FFmpeg is not installed or not resolvable, `yt-dlp` downloads can fail with merge errors.

---

## Troubleshooting

| Issue | Cause | Fix |
|:--|:--|:--|
| `yt_dlp.utils.DownloadError` mentioning FFmpeg | FFmpeg not installed or not discoverable | Install FFmpeg and restart terminal/session |
| `aria2 RPC unreachable` | `aria2c` missing or RPC not reachable | Install aria2, verify `aria2c --version`, check config host/port/secret |
| Web UI cannot load tasks | API URL mismatch | Set `VITE_API_URL` to correct backend URL |
| TUI says cannot connect | `NEXUS_API_URL` incorrect | Export `NEXUS_API_URL=http://localhost:8080` (or your server URL) |
| CORS errors in browser | strict origin policy | Set `NEXUS_CORS_ORIGINS` with allowed frontend origin(s) |
| Backend fails at startup with config error | missing `config.toml` | Copy `config.toml.example` to `config.toml` and edit as needed |

---

## FAQ

<details>
<summary><strong>Can I use Nexus without the web app?</strong></summary>

Yes. You can run only backend + TUI, or backend + CLI.

</details>

<details>
<summary><strong>Does auto mode always choose yt-dlp for YouTube links?</strong></summary>

Yes, when `yt-dlp` confirms the URL is supported by a non-generic extractor.

</details>

<details>
<summary><strong>Can I schedule recurring downloads?</strong></summary>

Yes. Schedules support cron, fixed interval, and one-time execution.

</details>

<details>
<summary><strong>Where are downloaded files stored?</strong></summary>

By default in the folder configured under `[download].default_dir` in `config.toml`.

</details>

---

## Contributing

Contributions are welcome.

1. Fork the repository.
2. Create a feature branch.
3. Make your changes.
4. Run checks locally.
5. Open a pull request with a clear description.

---

## License

No license file is currently included in this repository.

If you plan a public release, add a `LICENSE` file (for example MIT, Apache-2.0, or GPL) so usage terms are explicit.
