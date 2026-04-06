import { useEffect, useMemo, useState } from 'react'
import { ApiError, deleteFile, getFiles, organizeFile } from '../api/client'
import type { FileRecord } from '../api/types'
import { useStore, type SearchPreset, type Task } from '../store/useStore'
import './Files.css'

type ViewMode   = 'grid' | 'list'
type FileFilter = 'all' | 'video' | 'audio' | 'document' | 'archive' | 'other'
type FileAction = 'organize' | 'delete'
type ToastState = { kind: 'success' | 'error'; message: string } | null

const FILTERS: Array<{ key: FileFilter; label: string }> = [
  { key: 'all',      label: 'All' },
  { key: 'video',    label: 'Videos' },
  { key: 'audio',    label: 'Audio' },
  { key: 'document', label: 'Docs' },
  { key: 'archive',  label: 'Archives' },
  { key: 'other',    label: 'Other' },
]

// SVG file type icons
const FileTypeIcon = ({ type }: { type: Exclude<FileFilter, 'all'> }) => {
  if (type === 'video')
    return <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.4"><rect x="2" y="4" width="12" height="12" rx="2"/><path d="M14 8l4-2v8l-4-2V8z"/></svg>
  if (type === 'audio')
    return <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.4"><circle cx="6" cy="16" r="2"/><circle cx="14" cy="14" r="2"/><path d="M8 16V6l8-2v10"/></svg>
  if (type === 'document')
    return <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.4"><path d="M5 2h7l4 4v12H5V2z"/><path d="M12 2v4h4"/><path d="M7 10h6M7 13h4"/></svg>
  if (type === 'archive')
    return <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.4"><rect x="3" y="6" width="14" height="11" rx="1.5"/><path d="M3 6l1.5-3h11L17 6"/><path d="M10 9v4M8 11h4"/></svg>
  return <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.4"><path d="M5 2h7l4 4v12H5V2z"/><path d="M12 2v4h4"/></svg>
}

const normalizeFileType = (v?: string): Exclude<FileFilter, 'all'> => {
  const n = (v ?? '').trim().toLowerCase()
  if (n === 'video') return 'video'
  if (n === 'audio') return 'audio'
  if (n === 'document' || n === 'doc' || n === 'docs' || n === 'documents') return 'document'
  if (n === 'archive' || n === 'archives') return 'archive'
  return 'other'
}

const truncate = (s: string, n: number) => s.length <= n ? s : s.slice(0, n - 1) + '…'

const fmtBytes = (bytes?: number) => {
  const v = Number(bytes ?? 0)
  if (!Number.isFinite(v) || v <= 0) return '—'
  const units = ['B', 'KB', 'MB', 'GB']
  let s = v, i = 0
  while (s >= 1024 && i < units.length - 1) { s /= 1024; i++ }
  return `${s < 10 ? s.toFixed(1) : s.toFixed(0)} ${units[i]}`
}

const fmtDate = (iso?: string) => {
  if (!iso) return '—'
  const t = Date.parse(iso)
  if (isNaN(t)) return '—'
  return new Date(t).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })
}

const errMsg = (e: unknown, fallback: string) =>
  e instanceof ApiError ? e.message : fallback

const LARGE_FILE_BYTES = 500 * 1024 * 1024

const isToday = (iso?: string) => {
  if (!iso) return false
  const parsed = Date.parse(iso)
  if (isNaN(parsed)) return false
  return new Date(parsed).toDateString() === new Date().toDateString()
}

const fileMatchesPreset = (file: FileRecord, relatedTask: Task | undefined, preset: SearchPreset) => {
  if (preset === 'none') return true

  const status = (relatedTask?.status ?? '').toLowerCase()
  const engine = (relatedTask?.engine_used ?? '').toLowerCase()

  if (preset === 'failed-today') {
    return status === 'failed' && isToday(relatedTask?.updated_at ?? relatedTask?.created_at)
  }

  if (preset === 'active-aria2') {
    return engine === 'aria2' && ['downloading', 'queued', 'paused'].includes(status)
  }

  if (preset === 'large-files') {
    return Number(file.size_bytes ?? 0) >= LARGE_FILE_BYTES
  }

  return true
}

const fileMatchesQuery = (file: FileRecord, relatedTask: Task | undefined, query: string) => {
  if (!query) return true

  const text = [
    file.filename ?? '',
    file.file_path ?? '',
    file.file_type ?? '',
    file.task_id ?? '',
    relatedTask?.url ?? '',
    relatedTask?.status ?? '',
    relatedTask?.engine_used ?? '',
  ]
    .join(' ')
    .toLowerCase()

  return text.includes(query)
}

// Inline SVG action icons
const OrganizeIcon = () => (
  <svg viewBox="0 0 13 13" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round">
    <path d="M1 10h11M3 7h7M5 4h3"/>
  </svg>
)
const TrashIcon = () => (
  <svg viewBox="0 0 13 13" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round">
    <path d="M1.5 3.5h10M4 3.5V2.5h5v1M5.5 5.5v4M7.5 5.5v4M2.5 3.5l.5 7h7l.5-7"/>
  </svg>
)
const GridIcon = () => (
  <svg viewBox="0 0 13 13" fill="none" stroke="currentColor" strokeWidth="1.3">
    <rect x="1" y="1" width="4.5" height="4.5" rx="1"/><rect x="7.5" y="1" width="4.5" height="4.5" rx="1"/>
    <rect x="1" y="7.5" width="4.5" height="4.5" rx="1"/><rect x="7.5" y="7.5" width="4.5" height="4.5" rx="1"/>
  </svg>
)
const ListIcon = () => (
  <svg viewBox="0 0 13 13" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round">
    <path d="M1 3h11M1 6.5h11M1 10h11"/>
  </svg>
)

function Files() {
  const tasks = useStore((state) => state.tasks)
  const globalSearchQuery = useStore((state) => state.globalSearchQuery)
  const activeSearchPreset = useStore((state) => state.activeSearchPreset)

  const [files, setFiles]             = useState<FileRecord[]>([])
  const [activeFilter, setFilter]     = useState<FileFilter>('all')
  const [viewMode, setViewMode]       = useState<ViewMode>('grid')
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [pendingById, setPendingById] = useState<Record<string, FileAction | undefined>>({})
  const [isBulkBusy, setIsBulkBusy]  = useState(false)
  const [isLoading, setIsLoading]     = useState(false)
  const [toast, setToast]             = useState<ToastState>(null)

  const setPending = (id: string, action?: FileAction) =>
    setPendingById((c) => {
      if (action) return { ...c, [id]: action }
      const n = { ...c }; delete n[id]; return n
    })

  const isSelected   = (id: string) => selectedIds.includes(id)
  const toggleSelect = (id: string) =>
    setSelectedIds((c) =>
      c.includes(id) ? c.filter((x) => x !== id) : [...c, id]
    )

  useEffect(() => {
    let active = true
    const load = async () => {
      setIsLoading(true)
      try {
        const list = await getFiles()
        if (active) setFiles(list)
      } catch (e) {
        if (active) setToast({ kind: 'error', message: errMsg(e, 'Failed to load files.') })
      } finally {
        if (active) setIsLoading(false)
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

  const filterCounts = useMemo(() => {
    const c: Record<FileFilter, number> = { all: files.length, video: 0, audio: 0, document: 0, archive: 0, other: 0 }
    for (const f of files) c[normalizeFileType(f.file_type)]++
    return c
  }, [files])

  const visibleFiles = useMemo(() => {
    const tasksById = new Map(tasks.map((task) => [task.id, task]))
    const query = globalSearchQuery.trim().toLowerCase()

    const sorted = [...files].sort((a, b) => Date.parse(b.created_at ?? '') - Date.parse(a.created_at ?? ''))

    return sorted.filter((file) => {
      if (activeFilter !== 'all' && normalizeFileType(file.file_type) !== activeFilter) {
        return false
      }

      const relatedTask = file.task_id ? tasksById.get(file.task_id) : undefined

      if (!fileMatchesPreset(file, relatedTask, activeSearchPreset)) {
        return false
      }

      if (!fileMatchesQuery(file, relatedTask, query)) {
        return false
      }

      return true
    })
  }, [activeFilter, files, tasks, globalSearchQuery, activeSearchPreset])

  const visibleIds         = useMemo(() => visibleFiles.map((f) => f.id), [visibleFiles])
  const allVisibleSelected = useMemo(
    () => visibleIds.length > 0 && visibleIds.every((id) => selectedIds.includes(id)),
    [selectedIds, visibleIds],
  )

  const toggleSelectAll = () =>
    setSelectedIds((c) =>
      allVisibleSelected
        ? c.filter((id) => !visibleIds.includes(id))
        : Array.from(new Set([...c, ...visibleIds]))
    )

  const handleOrganizeOne = async (file: FileRecord) => {
    if (isBulkBusy || pendingById[file.id]) return
    setPending(file.id, 'organize')
    try {
      const updated = await organizeFile(file.id)
      setFiles((c) => c.map((f) => (f.id === file.id ? updated : f)))
      setToast({ kind: 'success', message: `${updated.filename} organized.` })
    } catch (e) {
      setToast({ kind: 'error', message: errMsg(e, 'Could not organize.') })
    } finally { setPending(file.id) }
  }

  const handleDeleteOne = async (file: FileRecord) => {
    if (isBulkBusy || pendingById[file.id]) return
    if (!confirm(`Delete "${file.filename}"? This removes it from disk.`)) return
    setPending(file.id, 'delete')
    try {
      await deleteFile(file.id)
      setFiles((c) => c.filter((f) => f.id !== file.id))
      setSelectedIds((c) => c.filter((id) => id !== file.id))
      setToast({ kind: 'success', message: 'File deleted.' })
    } catch (e) {
      setToast({ kind: 'error', message: errMsg(e, 'Could not delete.') })
      setPending(file.id)
    }
  }

  const handleBulkOrganize = async () => {
    if (!selectedIds.length || isBulkBusy) return
    setIsBulkBusy(true)
    try {
      const results = await Promise.all(selectedIds.map(async (id) => {
        try { return { ok: true as const, updated: await organizeFile(id) } }
        catch (e) { return { ok: false as const, error: e } }
      }))
      const byId = new Map(results.filter((r) => r.ok).map((r) => [r.updated!.id, r.updated!]))
      if (byId.size) setFiles((c) => c.map((f) => byId.get(f.id) ?? f))
      const failed = results.filter((r) => !r.ok).length
      setToast({ kind: failed ? 'error' : 'success', message: failed ? `${byId.size} organized, ${failed} failed.` : `${byId.size} files organized.` })
    } finally { setIsBulkBusy(false) }
  }

  const handleBulkDelete = async () => {
    if (!selectedIds.length || isBulkBusy) return
    if (!confirm(`Delete ${selectedIds.length} file(s)? This removes them from disk.`)) return
    setIsBulkBusy(true)
    try {
      const results = await Promise.all(selectedIds.map(async (id) => {
        try { await deleteFile(id); return { ok: true as const, id } }
        catch (e) { return { ok: false as const, id, error: e } }
      }))
      const deleted = new Set(results.filter((r) => r.ok).map((r) => r.id))
      if (deleted.size) {
        setFiles((c) => c.filter((f) => !deleted.has(f.id)))
        setSelectedIds((c) => c.filter((id) => !deleted.has(id)))
      }
      const failed = results.filter((r) => !r.ok).length
      setToast({ kind: failed ? 'error' : 'success', message: failed ? `${deleted.size} deleted, ${failed} failed.` : `${deleted.size} files deleted.` })
    } finally { setIsBulkBusy(false) }
  }

  return (
    <main className="files-page">
      {/* Toolbar */}
      <div className="files-toolbar">
        <div className="filter-tabs">
          {FILTERS.map((f) => (
            <button
              key={f.key}
              type="button"
              className={`filter-tab ${activeFilter === f.key ? 'active' : ''}`}
              onClick={() => setFilter(f.key)}
            >
              {f.label}
              {filterCounts[f.key] > 0 && (
                <span style={{ marginLeft: 4, opacity: 0.6, fontSize: 11 }}>{filterCounts[f.key]}</span>
              )}
            </button>
          ))}
        </div>
        <div className="files-toolbar-right">
          <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, color: 'var(--muted-2)', cursor: 'pointer' }}>
            <input type="checkbox" checked={allVisibleSelected} onChange={toggleSelectAll} />
            All
          </label>
          <button
            type="button"
            className={`btn-icon ${viewMode === 'grid' ? 'active' : ''}`}
            title="Grid view"
            onClick={() => setViewMode('grid')}
            style={viewMode === 'grid' ? { background: 'var(--accent-dim)', borderColor: 'rgba(79,111,255,0.3)', color: 'var(--text)' } : {}}
          >
            <GridIcon />
          </button>
          <button
            type="button"
            className={`btn-icon ${viewMode === 'list' ? 'active' : ''}`}
            title="List view"
            onClick={() => setViewMode('list')}
            style={viewMode === 'list' ? { background: 'var(--accent-dim)', borderColor: 'rgba(79,111,255,0.3)', color: 'var(--text)' } : {}}
          >
            <ListIcon />
          </button>
        </div>
      </div>

      {/* Bulk bar */}
      {selectedIds.length > 0 && (
        <div className="bulk-bar">
          <span style={{ fontWeight: 500 }}>{selectedIds.length} selected</span>
          <span className="bulk-bar-spacer" />
          <button
            type="button"
            className="btn btn-ghost"
            disabled={isBulkBusy}
            onClick={() => void handleBulkOrganize()}
          >
            {isBulkBusy ? 'Working…' : 'Organize'}
          </button>
          <button
            type="button"
            className="btn btn-danger"
            disabled={isBulkBusy}
            onClick={() => void handleBulkDelete()}
          >
            {isBulkBusy ? 'Working…' : 'Delete'}
          </button>
        </div>
      )}

      {/* Content */}
      {isLoading ? (
        <div className="empty-state"><p>Loading…</p></div>
      ) : visibleFiles.length === 0 ? (
        <div className="empty-state">
          <svg viewBox="0 0 32 32" fill="none" stroke="currentColor" strokeWidth="1.4">
            <path d="M5 6a2 2 0 012-2h9l6 6v16a2 2 0 01-2 2H7a2 2 0 01-2-2V6z"/>
            <path d="M16 4v6h6"/>
          </svg>
          <p>{files.length === 0 ? 'No files yet' : 'Nothing matches this filter'}</p>
        </div>
      ) : viewMode === 'grid' ? (
        <div className="files-grid">
          {visibleFiles.map((file) => {
            const ftype   = normalizeFileType(file.file_type)
            const pending = pendingById[file.id]
            const sel     = isSelected(file.id)

            return (
              <article key={file.id} className={`file-card ${sel ? 'is-selected' : ''}`}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                  <div className="file-card-icon" style={{ color: 'var(--muted-2)', display: 'flex' }}>
                    <svg width="22" height="22" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.4">
                      <FileTypeIcon type={ftype} />
                    </svg>
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    {file.organized && (
                      <span className="organized-badge">✓ sorted</span>
                    )}
                    <label style={{ cursor: 'pointer' }}>
                      <input
                        type="checkbox"
                        checked={sel}
                        onChange={() => toggleSelect(file.id)}
                        style={{ cursor: 'pointer' }}
                      />
                    </label>
                  </div>
                </div>

                <div className="file-card-name" title={file.filename}>{truncate(file.filename ?? '—', 32)}</div>

                <div className="file-card-meta">
                  <span>{fmtBytes(file.size_bytes)}</span>
                  <span>{fmtDate(file.created_at)}</span>
                </div>

                <div className="file-card-actions">
                  <button
                    type="button"
                    className="btn-icon"
                    title="Organize"
                    disabled={Boolean(pending) || isBulkBusy}
                    onClick={() => void handleOrganizeOne(file)}
                  >
                    <OrganizeIcon />
                  </button>
                  <button
                    type="button"
                    className="btn-icon is-danger"
                    title="Delete"
                    disabled={Boolean(pending) || isBulkBusy}
                    onClick={() => void handleDeleteOne(file)}
                  >
                    <TrashIcon />
                  </button>
                </div>
              </article>
            )
          })}
        </div>
      ) : (
        <div className="card">
          <div className="data-table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th style={{ width: 32 }}></th>
                  <th>Name</th>
                  <th>Type</th>
                  <th>Size</th>
                  <th>Added</th>
                  <th>Status</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {visibleFiles.map((file) => {
                  const ftype   = normalizeFileType(file.file_type)
                  const pending = pendingById[file.id]
                  const sel     = isSelected(file.id)

                  return (
                    <tr key={file.id}>
                      <td>
                        <input type="checkbox" checked={sel} onChange={() => toggleSelect(file.id)} />
                      </td>
                      <td>
                        <span style={{ fontSize: 13 }} title={file.filename}>{truncate(file.filename ?? '—', 52)}</span>
                      </td>
                      <td>
                        <span style={{ color: 'var(--muted-2)', fontSize: 12, textTransform: 'capitalize' }}>{ftype}</span>
                      </td>
                      <td style={{ fontFamily: 'var(--mono)', fontSize: 12, color: 'var(--muted-2)' }}>
                        {fmtBytes(file.size_bytes)}
                      </td>
                      <td style={{ fontSize: 12, color: 'var(--muted-2)' }}>{fmtDate(file.created_at)}</td>
                      <td>
                        {file.organized ? (
                          <span className="organized-badge">✓ sorted</span>
                        ) : (
                          <span style={{ fontSize: 11, color: 'var(--muted)' }}>unsorted</span>
                        )}
                      </td>
                      <td>
                        <div className="row-actions">
                          <button
                            type="button"
                            className="btn-icon"
                            title="Organize"
                            disabled={Boolean(pending) || isBulkBusy}
                            onClick={() => void handleOrganizeOne(file)}
                          >
                            <OrganizeIcon />
                          </button>
                          <button
                            type="button"
                            className="btn-icon is-danger"
                            title="Delete"
                            disabled={Boolean(pending) || isBulkBusy}
                            onClick={() => void handleDeleteOne(file)}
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
        </div>
      )}

      {toast && <div className={`toast toast-${toast.kind}`}>{toast.message}</div>}
    </main>
  )
}

export default Files
