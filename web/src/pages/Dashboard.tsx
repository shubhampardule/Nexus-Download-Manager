import { useEffect, useMemo, useState, type FormEvent } from 'react'
import { ApiError, addTask, getEngines } from '../api/client'
import { useStore } from '../store/useStore'
import './Dashboard.css'

type ToastState = { kind: 'success' | 'error'; message: string } | null

const ENGINE_ORDER = ['aria2', 'ytdlp', 'curl'] as const

const fmtSpeed = (bps: number | undefined): string => {
  const b = Number(bps ?? 0)
  if (b <= 0) return '0 B/s'
  if (b >= 1048576) return `${(b / 1048576).toFixed(1)} MB/s`
  if (b >= 1024) return `${(b / 1024).toFixed(0)} KB/s`
  return `${b} B/s`
}

const fmtEta = (s: number | null | undefined): string => {
  const eta = Number(s ?? 0)
  if (eta <= 0) return '—'
  const h = Math.floor(eta / 3600)
  const m = Math.floor((eta % 3600) / 60)
  const sec = eta % 60
  if (h > 0) return `${h}h ${m}m`
  if (m > 0) return `${m}m ${sec}s`
  return `${sec}s`
}

const fmtBytes = (bytes: number | null | undefined): string => {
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

const deriveDownloadedBytes = (task: {
  progress?: number
  file_size_bytes?: number | null
  downloaded_bytes?: number | null
}): number | null => {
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

  const progress = Math.max(0, Math.min(100, Number(task.progress ?? 0)))
  return Math.round((progress / 100) * total)
}

const transferLabel = (task: {
  progress?: number
  file_size_bytes?: number | null
  downloaded_bytes?: number | null
}): string => {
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

const taskName = (url?: string, filePath?: string | null): string => {
  if (filePath) {
    const parts = filePath.split(/[\\/]/).filter(Boolean)
    if (parts.length) return parts[parts.length - 1]
  }
  if (!url) return 'Untitled'
  try {
    const u = new URL(url)
    return u.pathname.split('/').filter(Boolean).pop() || u.hostname
  } catch {
    return url
  }
}

const truncate = (s: string, n: number) => s.length <= n ? s : s.slice(0, n - 1) + '…'
const clamp    = (v: number | undefined) => Math.max(0, Math.min(100, Number(v ?? 0)))

const engineLabel = (e?: string) => {
  const n = (e ?? 'auto').toLowerCase()
  if (n === 'ytdlp') return 'yt-dlp'
  return n
}

function Dashboard() {
  const tasks      = useStore((s) => s.tasks)
  const engines    = useStore((s) => s.engines)
  const connected  = useStore((s) => s.connected)
  const setEngines = useStore((s) => s.setEngines)

  const [newUrl, setNewUrl]           = useState('')
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [toast, setToast]             = useState<ToastState>(null)

  const activeTasks = useMemo(
    () => tasks.filter((t) => (t.status ?? '').toLowerCase() === 'downloading'),
    [tasks],
  )
  const combinedSpeed = useMemo(
    () => activeTasks.reduce((sum, t) => sum + Number(t.speed_bps ?? 0), 0),
    [activeTasks],
  )
  const queuedCount = useMemo(
    () => tasks.filter((t) => (t.status ?? '').toLowerCase() === 'queued').length,
    [tasks],
  )
  const doneToday = useMemo(() => {
    const today = new Date().toISOString().slice(0, 10)
    return tasks.filter(
      (t) => (t.status ?? '').toLowerCase() === 'done' && (t.created_at ?? '').slice(0, 10) === today,
    ).length
  }, [tasks])

  const engineCards = useMemo(
    () =>
      ENGINE_ORDER.map((name) => {
        const match = engines.find((e) => (e.name ?? '').toLowerCase() === name)
        return { name, label: engineLabel(name), running: match?.status === 'running' }
      }),
    [engines],
  )

  useEffect(() => {
    let active = true
    const load = async () => {
      try {
        const list = await getEngines()
        if (active) setEngines(list)
      } catch (err) {
        if (!active) return
        const msg = err instanceof ApiError ? err.message : 'Failed to load engine status.'
        setToast({ kind: 'error', message: msg })
      }
    }
    void load()
    const id = window.setInterval(() => void load(), 30_000)
    return () => { active = false; window.clearInterval(id) }
  }, [setEngines])

  useEffect(() => {
    if (!toast) return
    const id = window.setTimeout(() => setToast(null), 3000)
    return () => window.clearTimeout(id)
  }, [toast])

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    const url = newUrl.trim()
    if (!url) return
    setIsSubmitting(true)
    try {
      await addTask(url)
      setNewUrl('')
      setToast({ kind: 'success', message: 'Download added!' })
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : 'Failed to add download.'
      setToast({ kind: 'error', message: msg })
    } finally {
      setIsSubmitting(false)
    }
  }

  return (
    <div>
      {/* ── URL input ── */}
      <div className="dash-hero">
        <div className="dash-hero-label">Add Download</div>
        <form className="dash-url-row" onSubmit={handleSubmit}>
          <input
            className="input"
            type="url"
            value={newUrl}
            onChange={(e) => setNewUrl(e.target.value)}
            placeholder="Paste a URL or magnet link…"
            required
          />
          <button type="submit" className="btn btn-primary" disabled={isSubmitting}>
            {isSubmitting ? 'Adding…' : 'Download'}
          </button>
        </form>
      </div>

      {/* ── Stats ── */}
      <div className="dash-stats">
        <div className="stat-card">
          <div className="stat-card-label">Active</div>
          <div className="stat-card-value">{activeTasks.length}</div>
          <div className="stat-card-sub">downloading now</div>
        </div>
        <div className="stat-card">
          <div className="stat-card-label">Speed</div>
          <div className="stat-card-value" style={{ fontSize: combinedSpeed > 0 ? '17px' : undefined }}>
            {fmtSpeed(combinedSpeed)}
          </div>
          <div className="stat-card-sub">combined</div>
        </div>
        <div className="stat-card">
          <div className="stat-card-label">Queued</div>
          <div className="stat-card-value">{queuedCount}</div>
          <div className="stat-card-sub">waiting</div>
        </div>
        <div className="stat-card">
          <div className="stat-card-label">Done today</div>
          <div className="stat-card-value">{doneToday}</div>
          <div className="stat-card-sub">completed</div>
        </div>
      </div>

      {/* ── Engine status ── */}
      {engineCards.length > 0 && (
        <div style={{ marginBottom: 20 }}>
          <div className="section-title" style={{ marginBottom: 10 }}>Engines</div>
          <div className="dash-engines">
            {engineCards.map((e) => (
              <div key={e.name} className={`engine-status-pill ${e.running ? 'is-running' : 'is-stopped'}`}>
                <span className="engine-dot" />
                <span className="engine-name-mono">{e.label}</span>
                <span style={{ color: e.running ? '#4ade80' : 'var(--muted)', fontSize: 11 }}>
                  {e.running ? 'running' : 'stopped'}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* ── Active downloads ── */}
      <div>
        <div className="section-head">
          <div className="section-title">Active Downloads</div>
          {!connected && (
            <span style={{ fontSize: 11, color: 'var(--warn)' }}>● Reconnecting…</span>
          )}
        </div>

        {activeTasks.length === 0 ? (
          <div className="empty-state">
            <svg viewBox="0 0 32 32" fill="none" stroke="currentColor" strokeWidth="1.5">
              <path d="M16 6v14M10 14l6 6 6-6" strokeLinecap="round" strokeLinejoin="round"/>
              <path d="M6 26h20" strokeLinecap="round"/>
            </svg>
            <p>No active downloads</p>
          </div>
        ) : (
          <div className="dash-active-grid">
            {activeTasks.map((task) => {
              const progress = clamp(task.progress)
              const name = taskName(task.url, task.file_path)
              const transfer = transferLabel(task)
              return (
                <div key={task.id} className="dash-download-card">
                  <div className="dash-card-top">
                    <div className="dash-card-name" title={name}>{truncate(name, 48)}</div>
                    <span className={`engine-chip engine-${(task.engine_used ?? 'auto').toLowerCase()}`}>
                      {engineLabel(task.engine_used)}
                    </span>
                  </div>

                  <div className="progress-bar">
                    <div className="progress-fill" style={{ width: `${progress}%` }} />
                  </div>

                  <div className="dash-card-meta">
                    <span>{progress.toFixed(1)}%</span>
                    <span className="dash-card-transfer">{transfer}</span>
                    <span className="dash-card-speed">{fmtSpeed(task.speed_bps)}</span>
                    <span>ETA {fmtEta(task.eta_seconds)}</span>
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </div>

      {/* ── Toast ── */}
      {toast && (
        <div className={`toast toast-${toast.kind}`}>{toast.message}</div>
      )}
    </div>
  )
}

export default Dashboard
