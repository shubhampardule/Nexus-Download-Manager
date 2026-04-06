import { useEffect, useMemo, useState, type FormEvent } from 'react'
import {
  ApiError, createSchedule, deleteSchedule,
  getDownloadControls, getEngines, getSchedules,
  toggleSchedule, updateDownloadControls,
} from '../api/client'
import type { DownloadControls, EngineChoice, EngineStatus, Schedule } from '../api/types'
import { useStore, type SearchPreset } from '../store/useStore'
import './Settings.css'

type ScheduleMode = 'cron' | 'interval' | 'one-time'
type IntervalUnit  = 'seconds' | 'minutes' | 'hours'
type ScheduleAction = 'toggle' | 'delete'
type ToastState = { kind: 'success' | 'error'; message: string } | null

const ENGINE_OPTIONS: Array<{ value: EngineChoice; label: string }> = [
  { value: 'auto',  label: 'Auto' },
  { value: 'aria2', label: 'aria2' },
  { value: 'ytdlp', label: 'yt-dlp' },
  { value: 'curl',  label: 'curl' },
]

const ENGINE_ORDER: Array<Exclude<EngineChoice, 'auto'>> = ['aria2', 'ytdlp', 'curl']

const errMsg  = (e: unknown, fb: string) => e instanceof ApiError ? e.message : fb
const fmtDate = (v: string | null) => {
  if (!v) return '—'
  const t = Date.parse(v)
  return isNaN(t) ? v : new Date(t).toLocaleString()
}
const fmtInterval = (s: number) => {
  if (s <= 0) return '0s'
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60
  if (h > 0 && m > 0) return `${h}h ${m}m`
  if (h > 0) return `${h}h`
  if (m > 0 && sec > 0) return `${m}m ${sec}s`
  if (m > 0) return `${m}m`
  return `${sec}s`
}
const scheduleSummary = (item: Schedule) => {
  if (item.cron_expression)  return `Cron: ${item.cron_expression}`
  if (item.interval_seconds) return `Every ${fmtInterval(item.interval_seconds)}`
  if (item.run_at)           return `Once: ${fmtDate(item.run_at)}`
  return '—'
}
const engineLabel = (v: string) => v.toLowerCase() === 'ytdlp' ? 'yt-dlp' : v
const isRunning   = (s: string) => s.toLowerCase() === 'running'

const isToday = (iso: string | null | undefined) => {
  if (!iso) return false
  const parsed = Date.parse(iso)
  if (isNaN(parsed)) return false
  return new Date(parsed).toDateString() === new Date().toDateString()
}

const scheduleMatchesPreset = (schedule: Schedule, preset: SearchPreset) => {
  if (preset === 'none') return true

  if (preset === 'failed-today') {
    return isToday(schedule.last_run)
  }

  if (preset === 'active-aria2') {
    return schedule.active && (schedule.engine ?? '').toLowerCase() === 'aria2'
  }

  if (preset === 'large-files') {
    return true
  }

  return true
}

const scheduleMatchesQuery = (schedule: Schedule, query: string) => {
  if (!query) return true

  const text = [
    schedule.name,
    schedule.url,
    schedule.engine,
    schedule.cron_expression ?? '',
    schedule.interval_seconds ?? '',
  ]
    .join(' ')
    .toLowerCase()

  return text.includes(query)
}

const applyControlsToForm = (
  controls: DownloadControls,
  setters: {
    setDefaultDownloadDir: (value: string) => void
    setGlobalBandwidthKbps: (value: string) => void
    setWindowEnabled: (value: boolean) => void
    setWindowStart: (value: string) => void
    setWindowEnd: (value: string) => void
  },
) => {
  setters.setDefaultDownloadDir(controls.default_dir ?? '')
  setters.setGlobalBandwidthKbps(
    controls.global_bandwidth_kbps && controls.global_bandwidth_kbps > 0
      ? String(controls.global_bandwidth_kbps)
      : '',
  )
  setters.setWindowEnabled(Boolean(controls.window_enabled))
  setters.setWindowStart(controls.active_window_start ?? '22:00')
  setters.setWindowEnd(controls.active_window_end ?? '06:00')
}

// SVG icons
const TrashIcon = () => (
  <svg viewBox="0 0 13 13" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round">
    <path d="M1.5 3.5h10M4 3.5V2.5h5v1M5.5 5.5v4M7.5 5.5v4M2.5 3.5l.5 7h7l.5-7"/>
  </svg>
)

function Settings() {
  const globalSearchQuery = useStore((state) => state.globalSearchQuery)
  const activeSearchPreset = useStore((state) => state.activeSearchPreset)

  const [schedules, setSchedules]           = useState<Schedule[]>([])
  const [engines, setEngines]               = useState<EngineStatus[]>([])
  const [isLoadingSchedules, setLoadSch]    = useState(false)
  const [isLoadingEngines, setLoadEng]      = useState(false)
  const [isLoadingControls, setLoadControls] = useState(false)
  const [pendingSchedules, setPending]      = useState<Record<string, ScheduleAction | undefined>>({})
  const [testingEngine, setTestingEngine]   = useState<string | null>(null)
  const [isCreating, setIsCreating]         = useState(false)
  const [isSavingControls, setIsSavingControls] = useState(false)
  const [toast, setToast]                   = useState<ToastState>(null)

  const [downloadControls, setDownloadControls] = useState<DownloadControls | null>(null)
  const [defaultDownloadDir, setDefaultDownloadDir] = useState('')
  const [globalBandwidthKbps, setGlobalBandwidthKbps] = useState('')
  const [windowEnabled, setWindowEnabled] = useState(false)
  const [windowStart, setWindowStart] = useState('22:00')
  const [windowEnd, setWindowEnd] = useState('06:00')

  const [url, setUrl]                       = useState('')
  const [name, setName]                     = useState('')
  const [mode, setMode]                     = useState<ScheduleMode>('cron')
  const [cronExpression, setCron]           = useState('0 3 * * *')
  const [intervalValue, setIntervalValue]   = useState(60)
  const [intervalUnit, setIntervalUnit]     = useState<IntervalUnit>('minutes')
  const [runAtLocal, setRunAtLocal]         = useState('')
  const [engine, setEngine]                 = useState<EngineChoice>('auto')

  const setPendingAction = (id: string, action?: ScheduleAction) =>
    setPending((c) => {
      if (action) return { ...c, [id]: action }
      const n = { ...c }; delete n[id]; return n
    })

  useEffect(() => {
    let active = true
    const load = async () => {
      setLoadSch(true); setLoadEng(true); setLoadControls(true)
      try {
        const [sList, eList, controls] = await Promise.all([
          getSchedules(),
          getEngines(),
          getDownloadControls(),
        ])
        if (active) {
          setSchedules(sList)
          setEngines(eList)
          setDownloadControls(controls)
          applyControlsToForm(controls, {
            setDefaultDownloadDir,
            setGlobalBandwidthKbps,
            setWindowEnabled,
            setWindowStart,
            setWindowEnd,
          })
        }
      } catch (e) {
        if (active) setToast({ kind: 'error', message: errMsg(e, 'Failed to load settings.') })
      } finally {
        if (active) { setLoadSch(false); setLoadEng(false); setLoadControls(false) }
      }
    }
    void load()
    return () => { active = false }
  }, [])

  useEffect(() => {
    if (!toast) return
    const id = setTimeout(() => setToast(null), 3000)
    return () => clearTimeout(id)
  }, [toast])

  const sortedSchedules = useMemo(
    () => {
      const query = globalSearchQuery.trim().toLowerCase()

      return [...schedules]
        .filter((schedule) => scheduleMatchesPreset(schedule, activeSearchPreset))
        .filter((schedule) => scheduleMatchesQuery(schedule, query))
        .sort((a, b) => a.name.localeCompare(b.name))
    },
    [schedules, globalSearchQuery, activeSearchPreset],
  )

  const engineCards = useMemo(
    () =>
      ENGINE_ORDER.map((n) => {
        const m = engines.find((e) => e.name.toLowerCase() === n)
        return { key: n, label: engineLabel(n), status: m?.status ?? 'stopped', version: m?.version ?? null, detail: m?.detail ?? '' }
      }),
    [engines],
  )

  const handleToggleSchedule = async (schedule: Schedule) => {
    if (pendingSchedules[schedule.id]) return
    const desired = !schedule.active
    setPendingAction(schedule.id, 'toggle')
    setSchedules((c) => c.map((s) => (s.id === schedule.id ? { ...s, active: desired } : s)))
    try {
      const updated = await toggleSchedule(schedule.id, desired)
      setSchedules((c) => c.map((s) => (s.id === schedule.id ? updated : s)))
      setToast({ kind: 'success', message: `Automation ${updated.active ? 'enabled' : 'disabled'}.` })
    } catch (e) {
      setSchedules((c) => c.map((s) => (s.id === schedule.id ? schedule : s)))
      setToast({ kind: 'error', message: errMsg(e, 'Could not toggle.') })
    } finally { setPendingAction(schedule.id) }
  }

  const handleDeleteSchedule = async (schedule: Schedule) => {
    if (pendingSchedules[schedule.id]) return
    if (!confirm(`Delete "${schedule.name}"?`)) return
    setPendingAction(schedule.id, 'delete')
    try {
      await deleteSchedule(schedule.id)
      setSchedules((c) => c.filter((s) => s.id !== schedule.id))
      setToast({ kind: 'success', message: 'Automation removed.' })
    } catch (e) {
      setToast({ kind: 'error', message: errMsg(e, 'Could not delete.') })
      setPendingAction(schedule.id)
    }
  }

  const handleCreateSchedule = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    if (isCreating) return
    const cleanUrl = url.trim()
    if (!cleanUrl) { setToast({ kind: 'error', message: 'Please enter a URL.' }); return }

    const payload: Parameters<typeof createSchedule>[0] = { url: cleanUrl, engine }
    const cleanName = name.trim()
    if (cleanName) payload.name = cleanName

    if (mode === 'cron') {
      const cron = cronExpression.trim()
      if (!cron) { setToast({ kind: 'error', message: 'Enter a cron expression.' }); return }
      payload.cron = cron
    }
    if (mode === 'interval') {
      const base = Number(intervalValue)
      if (!isFinite(base) || base < 1) { setToast({ kind: 'error', message: 'Interval must be at least 1.' }); return }
      const mult = intervalUnit === 'hours' ? 3600 : intervalUnit === 'minutes' ? 60 : 1
      payload.interval_seconds = Math.floor(base * mult)
    }
    if (mode === 'one-time') {
      if (!runAtLocal) { setToast({ kind: 'error', message: 'Choose a date and time.' }); return }
      payload.run_at = new Date(runAtLocal).toISOString()
    }

    setIsCreating(true)
    try {
      const created = await createSchedule(payload)
      setSchedules((c) => [...c, created])
      setToast({ kind: 'success', message: 'Automation saved.' })
      setUrl(''); setName(''); setRunAtLocal(''); setIntervalValue(60); setCron('0 3 * * *'); setMode('cron'); setEngine('auto')
    } catch (ex) {
      setToast({ kind: 'error', message: errMsg(ex, 'Could not create schedule.') })
    } finally { setIsCreating(false) }
  }

  const handleTestEngine = async (key: string) => {
    if (testingEngine) return
    setTestingEngine(key)
    try {
      const list = await getEngines()
      setEngines(list)
      setToast({ kind: 'success', message: `${engineLabel(key)} status refreshed.` })
    } catch (e) {
      setToast({ kind: 'error', message: errMsg(e, 'Could not reach engine.') })
    } finally { setTestingEngine(null) }
  }

  const handleSaveDownloadControls = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (isSavingControls) return

    const cleanBandwidth = globalBandwidthKbps.trim()
    let parsedBandwidth: number | null = null
    if (cleanBandwidth) {
      const numeric = Number(cleanBandwidth)
      if (!Number.isFinite(numeric) || numeric < 1) {
        setToast({ kind: 'error', message: 'Global cap must be a number greater than 0, or left empty.' })
        return
      }
      parsedBandwidth = Math.floor(numeric)
    }

    if (windowEnabled && (!windowStart || !windowEnd)) {
      setToast({ kind: 'error', message: 'Choose both start and end time for active window.' })
      return
    }

    const cleanDefaultDir = defaultDownloadDir.trim()
    if (!cleanDefaultDir) {
      setToast({ kind: 'error', message: 'Default download path cannot be empty.' })
      return
    }

    setIsSavingControls(true)
    try {
      const updated = await updateDownloadControls({
        default_dir: cleanDefaultDir,
        global_bandwidth_kbps: parsedBandwidth,
        active_window_start: windowEnabled ? windowStart : null,
        active_window_end: windowEnabled ? windowEnd : null,
      })

      setDownloadControls(updated)
      applyControlsToForm(updated, {
        setDefaultDownloadDir,
        setGlobalBandwidthKbps,
        setWindowEnabled,
        setWindowStart,
        setWindowEnd,
      })
      setToast({ kind: 'success', message: 'Advanced download controls updated.' })
    } catch (e) {
      setToast({ kind: 'error', message: errMsg(e, 'Could not save download controls.') })
    } finally {
      setIsSavingControls(false)
    }
  }

  return (
    <main className="settings-page">
      {/* ── Automations ── */}
      <div className="settings-section">
        <div className="settings-section-head">
          <h2>Automations</h2>
          <span>{isLoadingSchedules ? 'Loading…' : `${schedules.length} schedules`}</span>
        </div>

        {sortedSchedules.length > 0 && (
          <div className="settings-table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Schedule</th>
                  <th>Engine</th>
                  <th>Last run</th>
                  <th>Next run</th>
                  <th>Active</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {sortedSchedules.map((item) => {
                  const pending = pendingSchedules[item.id]
                  return (
                    <tr key={item.id}>
                      <td style={{ fontWeight: 500 }}>{item.name}</td>
                      <td style={{ fontFamily: 'var(--mono)', fontSize: 12, color: 'var(--muted-2)' }}>
                        {scheduleSummary(item)}
                      </td>
                      <td>
                        <span className={`engine-chip engine-${(item.engine ?? 'auto').toLowerCase()}`}>
                          {engineLabel(item.engine ?? 'auto')}
                        </span>
                      </td>
                      <td style={{ fontSize: 12, color: 'var(--muted-2)' }}>{fmtDate(item.last_run)}</td>
                      <td style={{ fontSize: 12, color: 'var(--muted-2)' }}>{fmtDate(item.next_run)}</td>
                      <td>
                        <label className="toggle-switch" title={item.active ? 'Disable' : 'Enable'}>
                          <input
                            type="checkbox"
                            checked={item.active}
                            disabled={!!pending}
                            onChange={() => void handleToggleSchedule(item)}
                          />
                          <span className="toggle-track">
                            <span className="toggle-thumb" />
                          </span>
                        </label>
                      </td>
                      <td>
                        <button
                          type="button"
                          className="btn-icon is-danger"
                          title="Delete"
                          disabled={!!pending}
                          onClick={() => void handleDeleteSchedule(item)}
                        >
                          <TrashIcon />
                        </button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}

        {!isLoadingSchedules && sortedSchedules.length === 0 && (
          <div className="empty-state" style={{ padding: '32px 24px' }}>
            <p>No automations yet — add one below</p>
          </div>
        )}

        {/* ── Create schedule form ── */}
        <form className="schedule-form" onSubmit={handleCreateSchedule}>
          <h3>New Automation</h3>

          <div className="form-grid">
            <div className="form-field">
              <label className="form-label" htmlFor="sch-url">URL</label>
              <input
                id="sch-url"
                className="input"
                type="url"
                value={url}
                required
                placeholder="https://example.com/file.zip"
                onChange={(e) => setUrl(e.target.value)}
              />
            </div>
            <div className="form-field">
              <label className="form-label" htmlFor="sch-name">Label (optional)</label>
              <input
                id="sch-name"
                className="input"
                type="text"
                value={name}
                placeholder="nightly-backup"
                onChange={(e) => setName(e.target.value)}
              />
            </div>
            <div className="form-field">
              <label className="form-label" htmlFor="sch-mode">Repeat mode</label>
              <select id="sch-mode" className="input" value={mode} onChange={(e) => setMode(e.target.value as ScheduleMode)}>
                <option value="cron">Cron expression</option>
                <option value="interval">Fixed interval</option>
                <option value="one-time">One-time</option>
              </select>
            </div>
            <div className="form-field">
              <label className="form-label" htmlFor="sch-engine">Engine</label>
              <select id="sch-engine" className="input" value={engine} onChange={(e) => setEngine(e.target.value as EngineChoice)}>
                {ENGINE_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
              </select>
            </div>
          </div>

          {mode === 'cron' && (
            <div className="form-field">
              <label className="form-label" htmlFor="sch-cron">Cron expression</label>
              <input
                id="sch-cron"
                className="input"
                type="text"
                value={cronExpression}
                placeholder="0 3 * * *"
                onChange={(e) => setCron(e.target.value)}
              />
              <div className="form-hint">
                Example: <code>0 3 * * *</code> runs every day at 03:00
              </div>
            </div>
          )}

          {mode === 'interval' && (
            <div className="interval-row">
              <div className="form-field">
                <label className="form-label">Every</label>
                <input
                  className="input"
                  type="number"
                  min={1}
                  step={1}
                  value={intervalValue}
                  onChange={(e) => setIntervalValue(Number(e.target.value))}
                />
              </div>
              <div className="form-field">
                <label className="form-label">Unit</label>
                <select className="input" value={intervalUnit} onChange={(e) => setIntervalUnit(e.target.value as IntervalUnit)}>
                  <option value="seconds">Seconds</option>
                  <option value="minutes">Minutes</option>
                  <option value="hours">Hours</option>
                </select>
              </div>
            </div>
          )}

          {mode === 'one-time' && (
            <div className="form-field">
              <label className="form-label" htmlFor="sch-datetime">Date & time</label>
              <input
                id="sch-datetime"
                className="input"
                type="datetime-local"
                value={runAtLocal}
                onChange={(e) => setRunAtLocal(e.target.value)}
              />
            </div>
          )}

          <div>
            <button type="submit" className="btn btn-primary" disabled={isCreating}>
              {isCreating ? 'Saving…' : 'Save Automation'}
            </button>
          </div>
        </form>
      </div>

      {/* ── Advanced download controls ── */}
      <div className="settings-section">
        <div className="settings-section-head">
          <h2>Advanced Download Controls</h2>
          <span>{isLoadingControls ? 'Loading…' : 'Path + bandwidth + active window'}</span>
        </div>

        <form className="schedule-form controls-form" onSubmit={handleSaveDownloadControls}>
          <h3>Runtime Controls</h3>

          <div className="form-grid">
            <div className="form-field">
              <label className="form-label" htmlFor="default-download-dir">
                Default download path
              </label>
              <input
                id="default-download-dir"
                className="input"
                type="text"
                value={defaultDownloadDir}
                placeholder="C:/Users/you/Downloads/IDM"
                onChange={(event) => setDefaultDownloadDir(event.target.value)}
              />
              <div className="form-hint">
                New downloads are saved here by default.
              </div>
            </div>

            <div className="form-field">
              <label className="form-label" htmlFor="global-bandwidth-kbps">
                Global bandwidth cap (KB/s)
              </label>
              <input
                id="global-bandwidth-kbps"
                className="input"
                type="number"
                min={1}
                step={1}
                value={globalBandwidthKbps}
                placeholder="Unlimited"
                onChange={(event) => setGlobalBandwidthKbps(event.target.value)}
              />
              <div className="form-hint">
                Leave empty for unlimited. Applied globally (aria2) and reflected in UI.
              </div>
            </div>

            <div className="form-field controls-toggle-field">
              <label className="form-label" htmlFor="active-window-enabled">Time-window scheduling</label>
              <label className="toggle-switch controls-toggle" title={windowEnabled ? 'Disable active window' : 'Enable active window'}>
                <input
                  id="active-window-enabled"
                  type="checkbox"
                  checked={windowEnabled}
                  onChange={(event) => setWindowEnabled(event.target.checked)}
                />
                <span className="toggle-track">
                  <span className="toggle-thumb" />
                </span>
              </label>
              <div className="form-hint">
                When enabled, new queued downloads start only inside this time window.
              </div>
            </div>
          </div>

          {windowEnabled && (
            <div className="interval-row controls-time-row">
              <div className="form-field">
                <label className="form-label" htmlFor="active-window-start">Start time</label>
                <input
                  id="active-window-start"
                  className="input"
                  type="time"
                  value={windowStart}
                  onChange={(event) => setWindowStart(event.target.value)}
                />
              </div>
              <div className="form-field">
                <label className="form-label" htmlFor="active-window-end">End time</label>
                <input
                  id="active-window-end"
                  className="input"
                  type="time"
                  value={windowEnd}
                  onChange={(event) => setWindowEnd(event.target.value)}
                />
              </div>
            </div>
          )}

          {downloadControls && (
            <div className="controls-runtime-hint">
              Current:
              {' '}
              {downloadControls.default_dir}
              {' · '}
              {downloadControls.global_bandwidth_kbps
                ? `${downloadControls.global_bandwidth_kbps} KB/s cap`
                : 'Unlimited cap'}
              {' · '}
              {downloadControls.window_enabled
                ? `Window ${downloadControls.active_window_start} → ${downloadControls.active_window_end}`
                : 'Window disabled'}
            </div>
          )}

          <div>
            <button type="submit" className="btn btn-primary" disabled={isLoadingControls || isSavingControls}>
              {isSavingControls ? 'Saving…' : 'Save Controls'}
            </button>
          </div>
        </form>
      </div>

      {/* ── Engine diagnostics ── */}
      <div className="settings-section">
        <div className="settings-section-head">
          <h2>Engine Diagnostics</h2>
          <span>{isLoadingEngines ? 'Refreshing…' : 'Tool health check'}</span>
        </div>

        <div className="engine-grid">
          {engineCards.map((card) => {
            const running = isRunning(card.status)
            return (
              <div key={card.key} className="engine-card">
                <div className="engine-card-head">
                  <span className="engine-card-name">{card.label}</span>
                  <span className={`engine-status-badge ${running ? 'running' : 'stopped'}`}>
                    <span className="edot" />
                    {running ? 'ready' : 'offline'}
                  </span>
                </div>
                {card.version && (
                  <div className="engine-version">{card.version}</div>
                )}
                {card.detail && (
                  <div className="engine-detail">{card.detail}</div>
                )}
                <button
                  type="button"
                  className="btn btn-ghost"
                  style={{ marginTop: 4, fontSize: 12, padding: '5px 10px' }}
                  disabled={testingEngine === card.key}
                  onClick={() => void handleTestEngine(card.key)}
                >
                  {testingEngine === card.key ? 'Testing…' : 'Refresh'}
                </button>
              </div>
            )
          })}
        </div>
      </div>

      {toast && <div className={`toast toast-${toast.kind}`}>{toast.message}</div>}
    </main>
  )
}

export default Settings
