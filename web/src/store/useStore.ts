import { create } from 'zustand'

import type { WsEvent } from '../api/websocket'

export type SearchPreset = 'none' | 'failed-today' | 'active-aria2' | 'large-files'

export const SEARCH_PRESET_OPTIONS: Array<{ value: SearchPreset; label: string }> = [
  { value: 'none', label: 'All Results' },
  { value: 'failed-today', label: 'Failed Today' },
  { value: 'active-aria2', label: 'Active aria2' },
  { value: 'large-files', label: 'Large Files' },
]

export interface Task {
  id: string
  url?: string
  engine_used?: string
  status?: string
  progress?: number
  speed_bps?: number
  speed_limit_kbps?: number | null
  eta_seconds?: number | null
  file_path?: string | null
  file_size_bytes?: number | null
  downloaded_bytes?: number | null
  error_message?: string | null
  retry_count?: number
  priority?: number
  created_at?: string
  updated_at?: string
  tags?: string[]
}

export interface EngineStatus {
  name: string
  status: string
  available?: boolean
  version?: string | null
  detail?: string | null
}

export interface FileRecord {
  id: string
  task_id?: string
  filename?: string
  file_path?: string
  file_type?: string
  size_bytes?: number
  organized?: boolean
  created_at?: string
}

interface StoreState {
  tasks: Task[]
  engines: EngineStatus[]
  files: FileRecord[]
  connected: boolean
  globalSearchQuery: string
  activeSearchPreset: SearchPreset
  setTasks: (tasks: Task[]) => void
  updateTask: (task: Task) => void
  removeTask: (id: string) => void
  setEngines: (engines: EngineStatus[]) => void
  setFiles: (files: FileRecord[]) => void
  setConnected: (value: boolean) => void
  setGlobalSearchQuery: (query: string) => void
  setActiveSearchPreset: (preset: SearchPreset) => void
  clearGlobalSearch: () => void
  handleWsEvent: (event: WsEvent) => void
}

const normalizeTask = (task: Task): Task => ({
  progress: 0,
  speed_bps: 0,
  status: 'queued',
  ...task,
})

export const useStore = create<StoreState>((set, get) => ({
  tasks: [],
  engines: [],
  files: [],
  connected: false,
  globalSearchQuery: '',
  activeSearchPreset: 'none',

  setTasks: (tasks) => {
    set({ tasks: tasks.map(normalizeTask) })
  },

  updateTask: (task) => {
    const incoming = normalizeTask(task)
    set((state) => {
      const index = state.tasks.findIndex((item) => item.id === incoming.id)
      if (index === -1) {
        return { tasks: [incoming, ...state.tasks] }
      }

      const updated = [...state.tasks]
      updated[index] = normalizeTask({ ...updated[index], ...incoming })
      return { tasks: updated }
    })
  },

  removeTask: (id) => {
    set((state) => ({ tasks: state.tasks.filter((task) => task.id !== id) }))
  },

  setEngines: (engines) => {
    set({ engines })
  },

  setFiles: (files) => {
    set({ files })
  },

  setConnected: (value) => {
    set({ connected: value })
  },

  setGlobalSearchQuery: (query) => {
    set({ globalSearchQuery: query })
  },

  setActiveSearchPreset: (preset) => {
    set({ activeSearchPreset: preset })
  },

  clearGlobalSearch: () => {
    set({ globalSearchQuery: '', activeSearchPreset: 'none' })
  },

  handleWsEvent: (event) => {
    const payload = event.payload ?? {}

    if (event.type === 'initial.state') {
      const tasks = payload.tasks
      if (Array.isArray(tasks)) {
        get().setTasks(tasks as Task[])
      }
      return
    }

    const taskIdRaw = payload.id ?? payload.task_id
    if (typeof taskIdRaw !== 'string' || !taskIdRaw.trim()) {
      return
    }

    const taskId = taskIdRaw.trim()
    const current = get().tasks.find((task) => task.id === taskId)

    const patch: Task = normalizeTask({
      id: taskId,
      ...(current ?? {}),
      ...(payload as Partial<Task>),
    })

    if (event.type === 'task.started') {
      patch.status = 'downloading'
    }

    if (event.type === 'task.progress') {
      patch.status = patch.status ?? 'downloading'
    }

    if (event.type === 'task.done') {
      patch.status = 'done'
      patch.progress = 100
      patch.speed_bps = 0
      patch.eta_seconds = null
    }

    if (event.type === 'task.failed') {
      patch.status = 'failed'
      patch.speed_bps = 0
      patch.eta_seconds = null
    }

    if (event.type === 'task.paused') {
      patch.status = 'paused'
      patch.speed_bps = 0
    }

    get().updateTask(patch)
  },
}))
