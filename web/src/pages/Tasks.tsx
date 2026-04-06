import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import {
  ApiError, addTask, deleteTask, getTasks,
  getTaskSpeedLimit, pauseTask, recommendEngine,
  resumeTask, retryTask, updateTaskSpeedLimit,
} from '../api/client'
import type { EngineChoice } from '../api/types'
import { useStore, type SearchPreset, type Task as StoreTask } from '../store/useStore'
import './Tasks.css'

type FilterKey = 'all' | 'downloading' | 'queued' | 'paused' | 'done' | 'failed'
type TaskAction = 'pause' | 'resume' | 'retry' | 'delete'
type ToastState = { kind: 'success' | 'error'; message: string } | null

const FILTERS: Array<{ key: FilterKey; label: string }> = [
  { key: 'all',         label: 'All' },
  { key: 'downloading', label: 'In Progress' },
  { key: 'queued',      label: 'Waiting' },
  { key: 'paused',      label: 'Paused' },
  { key: 'done',        label: 'Done' },
  { key: 'failed',      label: 'Failed' },
]

const ENGINE_OPTIONS: Array<{ value: EngineChoice; label: string }> = [
  { value: 'auto',  label: 'Auto' },
  { value: 'aria2', label: 'aria2' },
  { value: 'ytdlp', label: 'yt-dlp' },
  { value: 'curl',  label: 'curl' },
]

const norm = (s?: string) => (s ?? '').trim().toLowerCase()

const toEngineChoice = (v?: string): EngineChoice => {
  const n = norm(v)
  if (n === 'aria2' || n === 'ytdlp' || n === 'curl') return n
  return 'auto'
}

const engineLabel = (v?: string) => {
  const e = toEngineChoice(v)
  return e === 'ytdlp' ? 'yt-dlp' : e
}

const statusLabel = (s?: string) => {
  const n = norm(s)
  if (!n || n === 'queued')      return 'Waiting'
  if (n === 'downloading')       return 'In Progress'
  if (n === 'done')              return 'Done'
  if (n === 'failed')            return 'Failed'
  return n.charAt(0).toUpperCase() + n.slice(1)
}

const badgeClass = (s?: string) => {
  const n = norm(s) || 'queued'
  if (n === 'downloading') return 'badge badge-downloading'
  if (n === 'queued')      return 'badge badge-queued'
  if (n === 'done')        return 'badge badge-done'
  if (n === 'failed')      return 'badge badge-failed'
  if (n === 'paused')      return 'badge badge-paused'
  return 'badge'
}

const fmtSpeed = (s?: string, bps?: number) => {
  if (norm(s) !== 'downloading') return '—'
  const b = Number(bps ?? 0)
  if (b <= 0) return '—'
  if (b >= 1048576) return `${(b / 1048576).toFixed(1)} MB/s`
  if (b >= 1024)    return `${(b / 1024).toFixed(0)} KB/s`
  return `${b} B/s`
}

const fmtEta = (s?: string, sec?: number | null) => {
  if (norm(s) !== 'downloading') return '—'
  const e = Number(sec ?? 0)
  if (e <= 0) return '—'
  const h = Math.floor(e / 3600)
  const m = Math.floor((e % 3600) / 60)
  const ss = e % 60
  if (h > 0) return `${h}h ${m}m`
  if (m > 0) return `${m}m ${ss}s`
  return `${ss}s`
}

const fmtBytes = (bytes: number | null | undefined) => {
  const value = Number(bytes ?? 0)
  if (!Number.isFinite(value)) return '—'
  if (value === 0) return '0 B'
  if (value < 0) return '—'

  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let size = value
  let index = 0
  while (size >= 1024 && index < units.length - 1) {
    size /= 1024
    index += 1
  }

  return `${size.toFixed(size >= 100 || index === 0 ? 0 : 1)} ${units[index]}`
}

const deriveDownloadedBytes = (task: StoreTask): number | null => {
  if (task.downloaded_bytes !== null && task.downloaded_bytes !== undefined) {
    const explicit = Number(task.downloaded_bytes)
    if (Number.isFinite(explicit) && explicit >= 0) {
      return explicit
    }
  }

  const total = Number(task.file_size_bytes ?? 0)
  if (!Number.isFinite(total) || total <= 0) {
    return null
  }

  const progress = clamp(task.progress)
  return Math.round((progress / 100) * total)
}

const transferLabel = (task: StoreTask): string => {
  const downloaded = deriveDownloadedBytes(task)
  const total = Number(task.file_size_bytes ?? 0)

  if (downloaded !== null && total > 0) {
    return `${fmtBytes(downloaded)} / ${fmtBytes(total)}`
  }

  if (downloaded !== null) {
    return fmtBytes(downloaded)
  }

  if (total > 0) {
    return fmtBytes(total)
  }

  return '—'
}

const fileLabel = (task: StoreTask) => {
  if (task.file_path) {
    const parts = task.file_path.split(/[\\/]/).filter(Boolean)
    if (parts.length) return parts[parts.length - 1]
  }
  if (!task.url) return 'Unknown'
  try {
    const u = new URL(task.url)
    return u.pathname.split('/').filter(Boolean).pop() || u.hostname
  } catch { return task.url }
}

const truncate = (s: string, n: number) => s.length <= n ? s : s.slice(0, n - 1) + '…'
const clamp    = (v?: number) => Math.max(0, Math.min(100, Number(v ?? 0)))

const fmtDateTime = (iso?: string | null) => {
  if (!iso) return '—'
  const value = new Date(iso)
  if (isNaN(value.getTime())) return iso
  return value.toLocaleString()
}

type TimelineState = 'done' | 'active' | 'pending'
type TimelineStep = { label: string; state: TimelineState; note?: string }

const buildTaskTimeline = (task: StoreTask): TimelineStep[] => {
  const status = norm(task.status)
  const retryCount = Number(task.retry_count ?? 0)
  const hasRetries = retryCount > 0

  const downloadingState: TimelineState =
    status === 'queued'
      ? (hasRetries ? 'active' : 'pending')
      : status === 'downloading'
        ? 'active'
        : 'done'

  const pausedRetryingState: TimelineState =
    status === 'paused' || (hasRetries && status === 'queued')
      ? 'active'
      : ['done', 'failed'].includes(status)
        ? (hasRetries ? 'done' : 'pending')
        : 'pending'

  return [
    { label: 'Queued', state: 'done' },
    { label: 'Downloading', state: downloadingState },
    {
      label: 'Paused / Retrying',
      state: pausedRetryingState,
      note: hasRetries ? `Retry attempts: ${retryCount}` : undefined,
    },
    { label: 'Done', state: status === 'done' ? 'active' : 'pending' },
    { label: 'Failed', state: status === 'failed' ? 'active' : 'pending' },
  ]
}

const LARGE_FILE_BYTES = 500 * 1024 * 1024

const isToday = (iso?: string) => {
  if (!iso) return false
  const parsed = Date.parse(iso)
  if (isNaN(parsed)) return false
  return new Date(parsed).toDateString() === new Date().toDateString()
}

const taskMatchesPreset = (task: StoreTask, preset: SearchPreset) => {
  if (preset === 'none') return true

  const status = norm(task.status)
  const engine = norm(task.engine_used)

  if (preset === 'failed-today') {
    return status === 'failed' && isToday(task.updated_at ?? task.created_at)
  }

  if (preset === 'active-aria2') {
    return engine === 'aria2' && ['downloading', 'queued', 'paused'].includes(status)
  }

  if (preset === 'large-files') {
    return Number(task.file_size_bytes ?? 0) >= LARGE_FILE_BYTES
  }

  return true
}

const taskMatchesQuery = (task: StoreTask, query: string) => {
  if (!query) return true

  const text = [
    fileLabel(task),
    task.url ?? '',
    task.status ?? '',
    statusLabel(task.status),
    task.engine_used ?? '',
    task.id,
  ]
    .join(' ')
    .toLowerCase()

  return text.includes(query)
}

const canPauseTask = (task: StoreTask) => norm(task.status) === 'downloading'
const canResumeTask = (task: StoreTask) => norm(task.status) === 'paused'
const canRetryTask = (task: StoreTask) => norm(task.status) === 'failed'

// SVG icons
const PauseIcon  = () => <svg viewBox="0 0 12 12" fill="currentColor"><rect x="2" y="1" width="3" height="10" rx="1"/><rect x="7" y="1" width="3" height="10" rx="1"/></svg>
const PlayIcon   = () => <svg viewBox="0 0 12 12" fill="currentColor"><path d="M2 1.5l9 4.5-9 4.5V1.5z"/></svg>
const RetryIcon  = () => <svg viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round"><path d="M10 2a5.5 5.5 0 10.8 3.5"/><path d="M10 .5V3.5H7"/></svg>
const TrashIcon  = () => <svg viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"><path d="M1.5 3h9M4 3V2h4v1M5 5.5v3M7 5.5v3M2.5 3l.5 7h6l.5-7"/></svg>
const CloseIcon  = () => <svg viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round"><path d="M2.5 2.5l7 7M9.5 2.5l-7 7"/></svg>

function Tasks() {
  const tasks    = useStore((s) => s.tasks)
  const setTasks = useStore((s) => s.setTasks)
  const updateTask = useStore((s) => s.updateTask)
  const removeTask = useStore((s) => s.removeTask)
  const globalSearchQuery = useStore((s) => s.globalSearchQuery)
  const activeSearchPreset = useStore((s) => s.activeSearchPreset)

  const [filter, setFilter]         = useState<FilterKey>('all')
  const [busyById, setBusyById]     = useState<Record<string, TaskAction | undefined>>({})
  const [isLoading, setIsLoading]   = useState(false)
  const [isModalOpen, setIsModalOpen] = useState(false)
  const [newUrl, setNewUrl]           = useState('')
  const [selectedEngine, setSelectedEngine] = useState<EngineChoice>('auto')
  const [priority, setPriority]       = useState(0)
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [isRecommending, setIsRecommending] = useState(false)
  const [recommendationReason, setRecommendationReason] = useState('')
  const [recommendationError, setRecommendationError]   = useState('')
  const [toast, setToast]             = useState<ToastState>(null)
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [bulkAction, setBulkAction] = useState<TaskAction | null>(null)
  const [pendingDeleteIds, setPendingDeleteIds] = useState<string[] | null>(null)
  const [detailsTaskId, setDetailsTaskId] = useState<string | null>(null)
  const [speedLimitDraft, setSpeedLimitDraft] = useState('')
  const [speedLimitNote, setSpeedLimitNote] = useState('')
  const [isLoadingSpeedLimit, setIsLoadingSpeedLimit] = useState(false)
  const [isSavingSpeedLimit, setIsSavingSpeedLimit] = useState(false)
  const selectAllRef = useRef<HTMLInputElement | null>(null)

  const setBusy  = (id: string, action?: TaskAction) =>
    setBusyById((c) => action ? { ...c, [id]: action } : (() => { const n = { ...c }; delete n[id]; return n })())

  useEffect(() => {
    let active = true
    const load = async () => {
      setIsLoading(true)
      try {
        const list = await getTasks()
        if (active) setTasks(list)
      } catch (_) {
        // silent
      } finally {
        if (active) setIsLoading(false)
      }
    }
    void load()
    return () => { active = false }
  }, [setTasks])

  useEffect(() => {
    if (!toast) return
    const id = setTimeout(() => setToast(null), 3000)
    return () => clearTimeout(id)
  }, [toast])

  // URL recommendation
  useEffect(() => {
    if (!newUrl.trim()) {
      setRecommendationReason(''); setRecommendationError(''); return
    }
    const timer = setTimeout(async () => {
      setIsRecommending(true)
      try {
        const rec = await recommendEngine(newUrl.trim())
        setSelectedEngine(toEngineChoice(rec.recommended_engine))
        setRecommendationReason(rec.reason)
        setRecommendationError('')
      } catch (_) {
        setRecommendationError('Could not auto-detect engine.')
      } finally {
        setIsRecommending(false)
      }
    }, 500)
    return () => clearTimeout(timer)
  }, [newUrl])

  const filtered = useMemo(() => {
    const query = globalSearchQuery.trim().toLowerCase()

    return tasks.filter((task) => {
      if (filter !== 'all' && norm(task.status) !== filter) {
        return false
      }

      if (!taskMatchesPreset(task, activeSearchPreset)) {
        return false
      }

      if (!taskMatchesQuery(task, query)) {
        return false
      }

      return true
    })
  }, [tasks, filter, globalSearchQuery, activeSearchPreset])

  const detailsTask = useMemo(() => {
    if (!detailsTaskId) return null
    return tasks.find((task) => task.id === detailsTaskId) ?? null
  }, [tasks, detailsTaskId])

  const detailsTimeline = useMemo(
    () => (detailsTask ? buildTaskTimeline(detailsTask) : []),
    [detailsTask],
  )

  const filteredTaskIdSet = useMemo(() => new Set(filtered.map((task) => task.id)), [filtered])

  const selectedVisibleIds = useMemo(
    () => selectedIds.filter((taskId) => filteredTaskIdSet.has(taskId)),
    [selectedIds, filteredTaskIdSet],
  )

  const selectedVisibleSet = useMemo(() => new Set(selectedVisibleIds), [selectedVisibleIds])

  const selectedTasks = useMemo(
    () => filtered.filter((task) => selectedVisibleSet.has(task.id)),
    [filtered, selectedVisibleSet],
  )

  const allFilteredSelected = filtered.length > 0 && selectedVisibleIds.length === filtered.length
  const someFilteredSelected = selectedVisibleIds.length > 0 && !allFilteredSelected

  const bulkPauseTargets = useMemo(
    () => selectedTasks.filter((task) => canPauseTask(task) && !busyById[task.id]),
    [selectedTasks, busyById],
  )

  const bulkResumeTargets = useMemo(
    () => selectedTasks.filter((task) => canResumeTask(task) && !busyById[task.id]),
    [selectedTasks, busyById],
  )

  const bulkRetryTargets = useMemo(
    () => selectedTasks.filter((task) => canRetryTask(task) && !busyById[task.id]),
    [selectedTasks, busyById],
  )

  const bulkDeleteTargets = useMemo(
    () => selectedTasks.filter((task) => !busyById[task.id]),
    [selectedTasks, busyById],
  )

  useEffect(() => {
    setSelectedIds((current) => {
      const existingIds = new Set(tasks.map((task) => task.id))
      const next = current.filter((taskId) => existingIds.has(taskId))
      return next.length === current.length ? current : next
    })
  }, [tasks])

  useEffect(() => {
    if (!selectAllRef.current) return
    selectAllRef.current.indeterminate = someFilteredSelected
  }, [someFilteredSelected])

  useEffect(() => {
    if (detailsTaskId && !detailsTask) {
      setDetailsTaskId(null)
    }
  }, [detailsTaskId, detailsTask])

  useEffect(() => {
    let active = true

    const loadSpeedLimit = async () => {
      if (!detailsTaskId) {
        setSpeedLimitDraft('')
        setSpeedLimitNote('')
        return
      }

      setIsLoadingSpeedLimit(true)
      try {
        const response = await getTaskSpeedLimit(detailsTaskId)
        if (!active) return

        setSpeedLimitDraft(
          response.speed_limit_kbps && response.speed_limit_kbps > 0
            ? String(response.speed_limit_kbps)
            : '',
        )
        setSpeedLimitNote(response.note ?? '')
      } catch {
        if (!active) return
        setSpeedLimitDraft('')
        setSpeedLimitNote('')
      } finally {
        if (active) {
          setIsLoadingSpeedLimit(false)
        }
      }
    }

    void loadSpeedLimit()
    return () => {
      active = false
    }
  }, [detailsTaskId])

  const openModal  = () => { setIsModalOpen(true); setNewUrl(''); setSelectedEngine('auto'); setPriority(0); setRecommendationReason(''); setRecommendationError('') }
  const closeModal = () => setIsModalOpen(false)

  const handleAddDownload = async (e: FormEvent) => {
    e.preventDefault()
    const url = newUrl.trim()
    if (!url) return
    setIsSubmitting(true)
    try {
      const task = await addTask(url, selectedEngine === 'auto' ? undefined : selectedEngine, priority)
      updateTask(task)
      setToast({ kind: 'success', message: 'Download started.' })
      closeModal()
    } catch (err) {
      setToast({ kind: 'error', message: err instanceof ApiError ? err.message : 'Failed to start download.' })
    } finally {
      setIsSubmitting(false)
    }
  }

  const handlePause = async (task: StoreTask) => {
    setBusy(task.id, 'pause')
    try {
      const updated = await pauseTask(task.id)
      updateTask(updated)
    } catch (err) {
      setToast({ kind: 'error', message: err instanceof ApiError ? err.message : 'Could not pause.' })
    } finally { setBusy(task.id) }
  }

  const handleResume = async (task: StoreTask) => {
    setBusy(task.id, 'resume')
    try {
      const updated = await resumeTask(task.id)
      updateTask(updated)
    } catch (err) {
      setToast({ kind: 'error', message: err instanceof ApiError ? err.message : 'Could not resume.' })
    } finally { setBusy(task.id) }
  }

  const handleRetry = async (task: StoreTask) => {
    setBusy(task.id, 'retry')
    try {
      const updated = await retryTask(task.id)
      updateTask(updated)
    } catch (err) {
      setToast({ kind: 'error', message: err instanceof ApiError ? err.message : 'Could not retry.' })
    } finally { setBusy(task.id) }
  }

  const runBulkTransitionAction = async (
    action: Exclude<TaskAction, 'delete'>,
    targets: StoreTask[],
  ) => {
    if (targets.length === 0) return

    setBulkAction(action)
    targets.forEach((task) => setBusy(task.id, action))

    try {
      const results = await Promise.allSettled(
        targets.map(async (task) => {
          if (action === 'pause') {
            const updated = await pauseTask(task.id)
            updateTask(updated)
            return
          }

          if (action === 'resume') {
            const updated = await resumeTask(task.id)
            updateTask(updated)
            return
          }

          const updated = await retryTask(task.id)
          updateTask(updated)
        }),
      )

      const failedCount = results.filter((result) => result.status === 'rejected').length
      const successCount = targets.length - failedCount

      if (failedCount === 0) {
        setToast({ kind: 'success', message: `${successCount} task${successCount === 1 ? '' : 's'} updated.` })
      } else {
        setToast({
          kind: 'error',
          message: `${failedCount} of ${targets.length} task${targets.length === 1 ? '' : 's'} failed to ${action}.`,
        })
      }
    } finally {
      targets.forEach((task) => setBusy(task.id))
      setBulkAction(null)
    }
  }

  const toggleTaskSelection = (taskId: string) => {
    setSelectedIds((current) => {
      if (current.includes(taskId)) {
        return current.filter((id) => id !== taskId)
      }
      return [...current, taskId]
    })
  }

  const toggleSelectAllVisible = () => {
    const visibleIds = filtered.map((task) => task.id)
    if (visibleIds.length === 0) return

    setSelectedIds((current) => {
      const next = new Set(current)
      if (allFilteredSelected) {
        visibleIds.forEach((id) => next.delete(id))
      } else {
        visibleIds.forEach((id) => next.add(id))
      }
      return [...next]
    })
  }

  const clearSelection = () => setSelectedIds([])
  const closeTaskDetails = () => setDetailsTaskId(null)

  const handleSaveTaskSpeedLimit = async () => {
    if (!detailsTask || isSavingSpeedLimit) return

    const clean = speedLimitDraft.trim()
    let parsedLimit: number | null = null
    if (clean) {
      const numeric = Number(clean)
      if (!Number.isFinite(numeric) || numeric < 1) {
        setToast({ kind: 'error', message: 'Speed limit must be a number greater than 0.' })
        return
      }
      parsedLimit = Math.floor(numeric)
    }

    setIsSavingSpeedLimit(true)
    try {
      const response = await updateTaskSpeedLimit(detailsTask.id, parsedLimit)
      updateTask({ id: detailsTask.id, speed_limit_kbps: response.speed_limit_kbps })
      setSpeedLimitDraft(
        response.speed_limit_kbps && response.speed_limit_kbps > 0
          ? String(response.speed_limit_kbps)
          : '',
      )
      setSpeedLimitNote(response.note ?? '')
      setToast({ kind: 'success', message: 'Task speed limit saved.' })
    } catch (err) {
      setToast({ kind: 'error', message: err instanceof ApiError ? err.message : 'Could not save speed limit.' })
    } finally {
      setIsSavingSpeedLimit(false)
    }
  }

  const handleClearTaskSpeedLimit = async () => {
    if (!detailsTask || isSavingSpeedLimit) return

    setIsSavingSpeedLimit(true)
    try {
      const response = await updateTaskSpeedLimit(detailsTask.id, null)
      updateTask({ id: detailsTask.id, speed_limit_kbps: null })
      setSpeedLimitDraft('')
      setSpeedLimitNote(response.note ?? '')
      setToast({ kind: 'success', message: 'Task speed limit cleared.' })
    } catch (err) {
      setToast({ kind: 'error', message: err instanceof ApiError ? err.message : 'Could not clear speed limit.' })
    } finally {
      setIsSavingSpeedLimit(false)
    }
  }

  const openDeleteConfirm = (taskIds: string[]) => {
    const ids = [...new Set(taskIds)]
    if (ids.length === 0) return
    setPendingDeleteIds(ids)
  }

  const closeDeleteConfirm = () => setPendingDeleteIds(null)

  const confirmDelete = async () => {
    const ids = pendingDeleteIds ?? []
    if (ids.length === 0) return

    setBulkAction('delete')
    ids.forEach((id) => setBusy(id, 'delete'))

    try {
      const results = await Promise.allSettled(
        ids.map(async (id) => {
          await deleteTask(id)
          removeTask(id)
        }),
      )

      const failedIds = new Set<string>()
      results.forEach((result, index) => {
        if (result.status === 'rejected') {
          failedIds.add(ids[index])
        }
      })

      const deletedCount = ids.length - failedIds.size
      if (failedIds.size === 0) {
        setToast({ kind: 'success', message: `${deletedCount} task${deletedCount === 1 ? '' : 's'} deleted.` })
      } else {
        setToast({
          kind: 'error',
          message: `${failedIds.size} of ${ids.length} task${ids.length === 1 ? '' : 's'} failed to delete.`,
        })
      }

      setSelectedIds((current) => current.filter((id) => !ids.includes(id) || failedIds.has(id)))
    } finally {
      ids.forEach((id) => setBusy(id))
      setBulkAction(null)
      closeDeleteConfirm()
    }
  }

  return (
    <main className="tasks-page">
      {/* Toolbar */}
      <div className="tasks-toolbar">
        <div className="filter-tabs">
          {FILTERS.map((f) => (
            <button
              key={f.key}
              type="button"
              className={`filter-tab ${filter === f.key ? 'active' : ''}`}
              onClick={() => setFilter(f.key)}
            >
              {f.label}
            </button>
          ))}
        </div>
        <button type="button" className="btn btn-primary" onClick={openModal}>
          + New Download
        </button>
      </div>

      {selectedVisibleIds.length > 0 && (
        <div className="tasks-bulk-toolbar card" role="region" aria-label="Bulk task actions">
          <div className="tasks-bulk-summary">
            <strong>{selectedVisibleIds.length}</strong> selected
          </div>

          <div className="tasks-bulk-actions">
            <button
              type="button"
              className="btn btn-ghost"
              disabled={bulkAction !== null || bulkPauseTargets.length === 0}
              onClick={() => void runBulkTransitionAction('pause', bulkPauseTargets)}
            >
              Pause ({bulkPauseTargets.length})
            </button>

            <button
              type="button"
              className="btn btn-ghost"
              disabled={bulkAction !== null || bulkResumeTargets.length === 0}
              onClick={() => void runBulkTransitionAction('resume', bulkResumeTargets)}
            >
              Resume ({bulkResumeTargets.length})
            </button>

            <button
              type="button"
              className="btn btn-ghost"
              disabled={bulkAction !== null || bulkRetryTargets.length === 0}
              onClick={() => void runBulkTransitionAction('retry', bulkRetryTargets)}
            >
              Retry ({bulkRetryTargets.length})
            </button>

            <button
              type="button"
              className="btn btn-danger"
              disabled={bulkAction !== null || bulkDeleteTargets.length === 0}
              onClick={() => openDeleteConfirm(bulkDeleteTargets.map((task) => task.id))}
            >
              Delete ({bulkDeleteTargets.length})
            </button>

            <button
              type="button"
              className="btn btn-ghost"
              disabled={bulkAction !== null}
              onClick={clearSelection}
            >
              Clear
            </button>
          </div>
        </div>
      )}

      {/* Table */}
      <div className="card">
        {isLoading ? (
          <div className="empty-state"><p>Loading…</p></div>
        ) : filtered.length === 0 ? (
          <div className="empty-state">
            <svg viewBox="0 0 32 32" fill="none" stroke="currentColor" strokeWidth="1.5">
              <path d="M16 6v14M10 14l6 6 6-6" strokeLinecap="round" strokeLinejoin="round"/>
              <path d="M6 26h20" strokeLinecap="round"/>
            </svg>
            <p>{filter === 'all' ? 'No downloads yet' : `No ${filter} downloads`}</p>
          </div>
        ) : (
          <div className="data-table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th className="tasks-select-col">
                    <input
                      ref={selectAllRef}
                      type="checkbox"
                      className="tasks-checkbox"
                      checked={allFilteredSelected}
                      onChange={toggleSelectAllVisible}
                      aria-label="Select all visible tasks"
                    />
                  </th>
                  <th>Status</th>
                  <th>File</th>
                  <th>Engine</th>
                  <th>Progress</th>
                  <th>Speed</th>
                  <th>ETA</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((task) => {
                  const isBusy    = !!busyById[task.id]
                  const canPause  = canPauseTask(task)
                  const canResume = canResumeTask(task)
                  const canRetry  = canRetryTask(task)
                  const isSelected = selectedVisibleSet.has(task.id)
                  const progress  = clamp(task.progress)
                  const transfer = transferLabel(task)
                  const label     = fileLabel(task)

                  return (
                    <tr
                      key={task.id}
                      className={`tasks-row ${isSelected ? 'is-selected' : ''}`}
                      onClick={() => setDetailsTaskId(task.id)}
                    >
                      <td className="tasks-select-col">
                        <input
                          type="checkbox"
                          className="tasks-checkbox"
                          checked={isSelected}
                          onClick={(event) => event.stopPropagation()}
                          onChange={() => toggleTaskSelection(task.id)}
                          aria-label={`Select ${label}`}
                        />
                      </td>
                      <td>
                        <span className={badgeClass(task.status)}>
                          <span className="badge-dot" />
                          {statusLabel(task.status)}
                        </span>
                      </td>
                      <td>
                        <div className="tasks-file-cell" title={task.url ?? ''}>
                          {truncate(label, 45)}
                        </div>
                        {task.error_message && (
                          <div className="tasks-hint" style={{ color: 'var(--error)' }}>
                            {truncate(task.error_message, 60)}
                          </div>
                        )}
                      </td>
                      <td>
                        <span className={`engine-chip engine-${toEngineChoice(task.engine_used)}`}>
                          {engineLabel(task.engine_used)}
                        </span>
                      </td>
                      <td style={{ minWidth: 170 }}>
                        <div style={{ display: 'grid', gap: 4 }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                            <div className="progress-bar" style={{ flex: 1 }}>
                              <div className="progress-fill" style={{ width: `${progress}%` }} />
                            </div>
                            <span style={{ fontSize: 11, color: 'var(--muted-2)', width: 36, textAlign: 'right' }}>
                              {progress.toFixed(0)}%
                            </span>
                          </div>
                          <span style={{ fontSize: 11, color: 'var(--muted)', fontFamily: 'var(--mono)' }}>
                            {transfer}
                          </span>
                        </div>
                      </td>
                      <td style={{ fontFamily: 'var(--mono)', fontSize: 12, color: 'var(--muted-2)' }}>
                        {fmtSpeed(task.status, task.speed_bps)}
                      </td>
                      <td style={{ color: 'var(--muted-2)', fontSize: 12 }}>
                        {fmtEta(task.status, task.eta_seconds)}
                      </td>
                      <td>
                        <div className="row-actions">
                          <button
                            type="button"
                            className="btn-icon"
                            title="Pause"
                            disabled={isBusy || bulkAction !== null || !canPause}
                            onClick={(event) => {
                              event.stopPropagation()
                              void handlePause(task)
                            }}
                          >
                            <PauseIcon />
                          </button>
                          <button
                            type="button"
                            className="btn-icon"
                            title="Resume"
                            disabled={isBusy || bulkAction !== null || !canResume}
                            onClick={(event) => {
                              event.stopPropagation()
                              void handleResume(task)
                            }}
                          >
                            <PlayIcon />
                          </button>
                          <button
                            type="button"
                            className="btn-icon"
                            title="Retry"
                            disabled={isBusy || bulkAction !== null || !canRetry}
                            onClick={(event) => {
                              event.stopPropagation()
                              void handleRetry(task)
                            }}
                          >
                            <RetryIcon />
                          </button>
                          <button
                            type="button"
                            className="btn-icon is-danger"
                            title="Delete"
                            disabled={isBusy || bulkAction !== null}
                            onClick={(event) => {
                              event.stopPropagation()
                              openDeleteConfirm([task.id])
                            }}
                          >
                            <TrashIcon />
                          </button>
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {detailsTask && (
        <div
          className="tasks-details-backdrop"
          onClick={closeTaskDetails}
          role="presentation"
        >
          <aside
            className="tasks-details-drawer"
            role="dialog"
            aria-modal="true"
            aria-labelledby="task-details-title"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="tasks-details-head">
              <div>
                <h2 id="task-details-title">Task Details</h2>
                <p>{truncate(fileLabel(detailsTask), 54)}</p>
              </div>
              <button
                type="button"
                className="tasks-details-close"
                onClick={closeTaskDetails}
                aria-label="Close details"
              >
                <CloseIcon />
              </button>
            </div>

            <div className="tasks-details-body">
              <section className="tasks-details-section">
                <h3>Overview</h3>
                <div className="tasks-details-grid">
                  <div className="tasks-details-stat">
                    <span>Status</span>
                    <strong>{statusLabel(detailsTask.status)}</strong>
                  </div>
                  <div className="tasks-details-stat">
                    <span>Engine</span>
                    <strong>{engineLabel(detailsTask.engine_used)}</strong>
                  </div>
                  <div className="tasks-details-stat">
                    <span>Progress</span>
                    <strong>{clamp(detailsTask.progress).toFixed(0)}%</strong>
                  </div>
                  <div className="tasks-details-stat">
                    <span>Downloaded</span>
                    <strong>{transferLabel(detailsTask)}</strong>
                  </div>
                  <div className="tasks-details-stat">
                    <span>Total size</span>
                    <strong>{Number(detailsTask.file_size_bytes ?? 0) > 0 ? fmtBytes(detailsTask.file_size_bytes) : '—'}</strong>
                  </div>
                  <div className="tasks-details-stat">
                    <span>Speed</span>
                    <strong>{fmtSpeed(detailsTask.status, detailsTask.speed_bps)}</strong>
                  </div>
                  <div className="tasks-details-stat">
                    <span>Speed limit</span>
                    <strong>
                      {detailsTask.speed_limit_kbps && detailsTask.speed_limit_kbps > 0
                        ? `${detailsTask.speed_limit_kbps} KB/s`
                        : 'Unlimited'}
                    </strong>
                  </div>
                  <div className="tasks-details-stat">
                    <span>ETA</span>
                    <strong>{fmtEta(detailsTask.status, detailsTask.eta_seconds)}</strong>
                  </div>
                  <div className="tasks-details-stat">
                    <span>Retries</span>
                    <strong>{Number(detailsTask.retry_count ?? 0)}</strong>
                  </div>
                </div>
              </section>

              <section className="tasks-details-section">
                <h3>Source & Output</h3>
                <div className="tasks-detail-item">
                  <label>Task ID</label>
                  <code className="tasks-detail-code">{detailsTask.id}</code>
                </div>
                <div className="tasks-detail-item">
                  <label>URL</label>
                  <code className="tasks-detail-code">{detailsTask.url ?? '—'}</code>
                </div>
                <div className="tasks-detail-item">
                  <label>Output path</label>
                  <code className="tasks-detail-code">{detailsTask.file_path ?? 'Not written yet'}</code>
                </div>
                {detailsTask.error_message && (
                  <div className="tasks-detail-item tasks-detail-error">
                    <label>Error details</label>
                    <code className="tasks-detail-code">{detailsTask.error_message}</code>
                  </div>
                )}
              </section>

              <section className="tasks-details-section">
                <h3>Advanced Controls</h3>
                <div className="tasks-detail-item">
                  <label htmlFor="task-speed-limit">Per-task speed limit (KB/s)</label>
                  <input
                    id="task-speed-limit"
                    className="input"
                    type="number"
                    min={1}
                    step={1}
                    value={speedLimitDraft}
                    placeholder="Unlimited"
                    onChange={(event) => setSpeedLimitDraft(event.target.value)}
                    disabled={isLoadingSpeedLimit || isSavingSpeedLimit}
                  />
                  <small className="tasks-detail-hint">
                    Leave empty for unlimited. Applies immediately to active aria2 tasks; other engines apply on next start/retry.
                  </small>
                </div>
                <div className="tasks-speed-actions">
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={isLoadingSpeedLimit || isSavingSpeedLimit}
                    onClick={() => void handleSaveTaskSpeedLimit()}
                  >
                    {isSavingSpeedLimit ? 'Saving…' : 'Save limit'}
                  </button>
                  <button
                    type="button"
                    className="btn btn-ghost"
                    disabled={isLoadingSpeedLimit || isSavingSpeedLimit}
                    onClick={() => void handleClearTaskSpeedLimit()}
                  >
                    Clear
                  </button>
                </div>
                {speedLimitNote && (
                  <p className="tasks-detail-note">{speedLimitNote}</p>
                )}
              </section>

              <section className="tasks-details-section">
                <h3>Timestamps</h3>
                <div className="tasks-details-grid">
                  <div className="tasks-details-stat">
                    <span>Created</span>
                    <strong>{fmtDateTime(detailsTask.created_at)}</strong>
                  </div>
                  <div className="tasks-details-stat">
                    <span>Last updated</span>
                    <strong>{fmtDateTime(detailsTask.updated_at)}</strong>
                  </div>
                </div>
              </section>

              <section className="tasks-details-section">
                <h3>Event Timeline</h3>
                <ol className="task-timeline">
                  {detailsTimeline.map((step, index) => (
                    <li key={`${step.label}-${index}`} className={`task-timeline-step is-${step.state}`}>
                      <span className="task-timeline-dot" />
                      <div className="task-timeline-content">
                        <strong>{step.label}</strong>
                        {step.note && <small>{step.note}</small>}
                      </div>
                    </li>
                  ))}
                </ol>
              </section>
            </div>
          </aside>
        </div>
      )}

      {/* Modal */}
      {isModalOpen && (
        <div
          className="modal-backdrop"
          onClick={closeModal}
          role="presentation"
        >
          <section
            className="modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="modal-add-title"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="modal-head">
              <h2 id="modal-add-title">New Download</h2>
              <button type="button" className="modal-close" onClick={closeModal} aria-label="Close">
                <CloseIcon />
              </button>
            </div>

            <form className="modal-form" onSubmit={handleAddDownload}>
              <div className="form-field">
                <label className="form-label" htmlFor="new-url">URL or magnet link</label>
                <input
                  id="new-url"
                  className="input"
                  type="url"
                  value={newUrl}
                  onChange={(e) => setNewUrl(e.target.value)}
                  placeholder="https://example.com/file.zip"
                  required
                  autoFocus
                />
                <div className="recommendation-text">
                  {isRecommending
                    ? 'Picking the best engine…'
                    : recommendationError
                      ? recommendationError
                      : recommendationReason
                        ? `Recommended: ${engineLabel(selectedEngine)} — ${recommendationReason}`
                        : 'Paste a link and we will auto-select the best engine.'}
                </div>
              </div>

              <div className="form-field">
                <label className="form-label" htmlFor="engine-select">Engine</label>
                <select
                  id="engine-select"
                  className="input"
                  value={selectedEngine}
                  onChange={(e) => setSelectedEngine(toEngineChoice(e.target.value))}
                >
                  {ENGINE_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>{o.label}</option>
                  ))}
                </select>
              </div>

              <div className="form-field">
                <div className="priority-row">
                  <label className="form-label" htmlFor="priority-range">Priority</label>
                  <span style={{ fontSize: 12, color: 'var(--muted-2)' }}>{priority}</span>
                </div>
                <input
                  id="priority-range"
                  type="range" min={0} max={10} step={1}
                  value={priority}
                  onChange={(e) => setPriority(Number(e.target.value))}
                />
              </div>

              <div className="modal-actions">
                <button type="button" className="btn btn-ghost" onClick={closeModal}>Cancel</button>
                <button type="submit" className="btn btn-primary" disabled={isSubmitting}>
                  {isSubmitting ? 'Starting…' : 'Start Download'}
                </button>
              </div>
            </form>
          </section>
        </div>
      )}

      {pendingDeleteIds && (
        <div
          className="modal-backdrop"
          onClick={closeDeleteConfirm}
          role="presentation"
        >
          <section
            className="modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="modal-delete-title"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="modal-head">
              <h2 id="modal-delete-title">Confirm Delete</h2>
              <button type="button" className="modal-close" onClick={closeDeleteConfirm} aria-label="Close">
                <CloseIcon />
              </button>
            </div>

            <div className="modal-form">
              <p style={{ color: 'var(--muted-2)', fontSize: 13 }}>
                {pendingDeleteIds.length === 1
                  ? 'Delete this task? This action cannot be undone.'
                  : `Delete ${pendingDeleteIds.length} selected tasks? This action cannot be undone.`}
              </p>

              <div className="modal-actions">
                <button type="button" className="btn btn-ghost" onClick={closeDeleteConfirm}>
                  Cancel
                </button>
                <button type="button" className="btn btn-danger" onClick={() => void confirmDelete()}>
                  Delete
                </button>
              </div>
            </div>
          </section>
        </div>
      )}

      {toast && (
        <div className={`toast toast-${toast.kind}`}>{toast.message}</div>
      )}
    </main>
  )
}

export default Tasks
