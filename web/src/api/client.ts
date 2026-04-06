import type {
  DownloadControls,
  DownloadControlsUpdate,
  EngineRecommendation,
  EngineStatus,
  FileRecord,
  Schedule,
  ScheduleCreate,
  Task,
  TaskSpeedLimitResponse,
} from './types'

const BASE = import.meta.env.VITE_API_URL ?? 'http://localhost:8080'
const API_KEY = (import.meta.env.VITE_API_KEY as string | undefined)?.trim() ?? ''

type QueryValue = string | number | boolean | null | undefined

interface RequestOptions {
  method?: 'GET' | 'POST' | 'PATCH' | 'PUT' | 'DELETE'
  query?: Record<string, QueryValue>
  headers?: HeadersInit
  body?: unknown
  expectJson?: boolean
}

export class ApiError extends Error {
  readonly status: number
  readonly detail: unknown

  constructor(status: number, message: string, detail: unknown) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
  }
}

const buildUrl = (path: string, query?: Record<string, QueryValue>): string => {
  const base = BASE.endsWith('/') ? BASE : `${BASE}/`
  const normalizedPath = path.startsWith('/') ? path.slice(1) : path
  const url = new URL(normalizedPath, base)

  if (query) {
    for (const [key, value] of Object.entries(query)) {
      if (value === null || value === undefined) {
        continue
      }
      url.searchParams.set(key, String(value))
    }
  }

  return url.toString()
}

const isBodyInit = (value: unknown): value is BodyInit => {
  return (
    typeof value === 'string' ||
    value instanceof Blob ||
    value instanceof FormData ||
    value instanceof URLSearchParams ||
    value instanceof ArrayBuffer ||
    ArrayBuffer.isView(value)
  )
}

const parseResponseBody = async (response: Response): Promise<unknown> => {
  const text = await response.text()
  if (!text) {
    return undefined
  }

  try {
    return JSON.parse(text) as unknown
  } catch {
    return text
  }
}

const extractDetail = (parsed: unknown): unknown => {
  if (!parsed || typeof parsed !== 'object') {
    return parsed
  }

  const candidate = parsed as { detail?: unknown }
  return candidate.detail ?? parsed
}

const detailToMessage = (status: number, detail: unknown): string => {
  if (typeof detail === 'string' && detail.trim()) {
    return detail
  }

  if (Array.isArray(detail) && detail.length > 0) {
    return detail.map((item) => String(item)).join(', ')
  }

  if (detail && typeof detail === 'object') {
    const maybeMessage = (detail as { message?: unknown }).message
    if (typeof maybeMessage === 'string' && maybeMessage.trim()) {
      return maybeMessage
    }
  }

  return `Request failed with status ${status}`
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = 'GET', query, headers, body, expectJson = true } = options

  const finalHeaders = new Headers(headers)
  if (API_KEY) {
    finalHeaders.set('X-API-Key', API_KEY)
  }

  let finalBody: BodyInit | undefined
  if (body !== undefined) {
    if (isBodyInit(body)) {
      finalBody = body
    } else {
      finalBody = JSON.stringify(body)
      if (!finalHeaders.has('Content-Type')) {
        finalHeaders.set('Content-Type', 'application/json')
      }
    }
  }

  const response = await fetch(buildUrl(path, query), {
    method,
    headers: finalHeaders,
    body: finalBody,
  })

  if (!response.ok) {
    const parsed = await parseResponseBody(response)
    const detail = extractDetail(parsed)
    throw new ApiError(response.status, detailToMessage(response.status, detail), detail)
  }

  if (!expectJson || response.status === 204) {
    return undefined as T
  }

  const parsed = await parseResponseBody(response)
  return parsed as T
}

const encodeId = (value: string): string => encodeURIComponent(value)

export async function getTasks(status?: string): Promise<Task[]> {
  return request<Task[]>('/tasks', {
    query: status ? { status } : undefined,
  })
}

export async function addTask(url: string, engine?: string, priority?: number): Promise<Task> {
  return request<Task>('/tasks', {
    method: 'POST',
    body: {
      url,
      ...(engine ? { engine } : {}),
      ...(priority !== undefined ? { priority } : {}),
    },
  })
}

export async function pauseTask(id: string): Promise<Task> {
  return request<Task>(`/tasks/${encodeId(id)}/pause`, { method: 'PATCH' })
}

export async function resumeTask(id: string): Promise<Task> {
  return request<Task>(`/tasks/${encodeId(id)}/resume`, { method: 'PATCH' })
}

export async function deleteTask(id: string): Promise<void> {
  await request<void>(`/tasks/${encodeId(id)}`, {
    method: 'DELETE',
    expectJson: false,
  })
}

export async function retryTask(id: string): Promise<Task> {
  return request<Task>(`/tasks/${encodeId(id)}/retry`, {
    method: 'POST',
  })
}

export async function getEngines(): Promise<EngineStatus[]> {
  return request<EngineStatus[]>('/engines')
}

export async function recommendEngine(url: string): Promise<EngineRecommendation> {
  return request<EngineRecommendation>('/engines/recommend', {
    query: { url },
  })
}

export async function getFiles(type?: string): Promise<FileRecord[]> {
  return request<FileRecord[]>('/files', {
    query: type ? { type } : undefined,
  })
}

export async function deleteFile(id: string): Promise<void> {
  await request<void>(`/files/${encodeId(id)}`, {
    method: 'DELETE',
    expectJson: false,
  })
}

export async function organizeFile(id: string): Promise<FileRecord> {
  return request<FileRecord>(`/files/${encodeId(id)}/organize`, {
    method: 'POST',
  })
}

export async function getSchedules(): Promise<Schedule[]> {
  return request<Schedule[]>('/schedules')
}

export async function createSchedule(data: ScheduleCreate): Promise<Schedule> {
  const runAt = data.run_at
  const payload: ScheduleCreate = {
    ...data,
    ...(runAt !== undefined ? { run_at: runAt } : {}),
  }

  return request<Schedule>('/schedules', {
    method: 'POST',
    body: payload,
  })
}

export async function deleteSchedule(id: string): Promise<void> {
  await request<void>(`/schedules/${encodeId(id)}`, {
    method: 'DELETE',
    expectJson: false,
  })
}

export async function toggleSchedule(id: string, active?: boolean): Promise<Schedule> {
  return request<Schedule>(`/schedules/${encodeId(id)}/toggle`, {
    method: 'PATCH',
    ...(active === undefined ? {} : { body: { active } }),
  })
}

export async function getDownloadControls(): Promise<DownloadControls> {
  return request<DownloadControls>('/controls/download')
}

export async function updateDownloadControls(data: DownloadControlsUpdate): Promise<DownloadControls> {
  return request<DownloadControls>('/controls/download', {
    method: 'PATCH',
    body: data,
  })
}

export async function getTaskSpeedLimit(id: string): Promise<TaskSpeedLimitResponse> {
  return request<TaskSpeedLimitResponse>(`/controls/tasks/${encodeId(id)}/speed`)
}

export async function updateTaskSpeedLimit(
  id: string,
  speedLimitKbps: number | null,
): Promise<TaskSpeedLimitResponse> {
  return request<TaskSpeedLimitResponse>(`/controls/tasks/${encodeId(id)}/speed`, {
    method: 'PATCH',
    body: { speed_limit_kbps: speedLimitKbps },
  })
}
