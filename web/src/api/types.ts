export type EngineChoice = 'auto' | 'aria2' | 'ytdlp' | 'curl'

export type TaskStatus = 'queued' | 'downloading' | 'paused' | 'done' | 'failed'

export type EngineRuntimeStatus = 'running' | 'stopped'

export interface Task {
  id: string
  url: string
  engine_used: string
  status: string
  progress: number
  speed_bps: number
  speed_limit_kbps: number | null
  eta_seconds: number | null
  file_path: string | null
  file_size_bytes: number | null
  downloaded_bytes: number | null
  error_message: string | null
  created_at: string
  updated_at: string
  retry_count: number
  priority: number
  tags: string[]
}

export interface EngineStatus {
  name: string
  status: EngineRuntimeStatus | string
  available: boolean
  version: string | null
  detail: string | null
}

export interface EngineRecommendation {
  url: string
  recommended_engine: string
  reason: string
}

export interface FileRecord {
  id: string
  task_id: string
  filename: string
  file_path: string
  file_type: string
  size_bytes: number
  organized: boolean
  created_at: string
}

export interface Schedule {
  id: string
  name: string
  url: string
  cron_expression: string | null
  interval_seconds: number | null
  run_at: string | null
  engine: string
  last_run: string | null
  next_run: string | null
  active: boolean
}

export interface ScheduleCreate {
  url: string
  name?: string
  cron?: string
  interval_seconds?: number
  run_at?: string
  engine?: EngineChoice
}

export interface DownloadControls {
  global_bandwidth_kbps: number | null
  active_window_start: string | null
  active_window_end: string | null
  default_dir: string
  window_enabled: boolean
}

export interface DownloadControlsUpdate {
  global_bandwidth_kbps?: number | null
  active_window_start?: string | null
  active_window_end?: string | null
  default_dir?: string
}

export interface TaskSpeedLimitResponse {
  task_id: string
  speed_limit_kbps: number | null
  applied_immediately: boolean
  note: string | null
}

export interface WsEvent {
  type: string
  payload?: Record<string, unknown>
}
