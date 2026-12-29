import { useEffect, useState } from 'react'
import { Plus, Save, Trash2 } from 'lucide-react'
import { LoadView } from '@/components/ui/load-view'
import { useConfirm } from '@/hooks/useConfirm'
import { useLoad } from '@/hooks/useLoad'
import { apiJson, errorMessage } from '@/lib/api'
import { notify } from '@/lib/notify'

// One row per independent SitaWare HQ endpoint — unlike the flat .env fields
// above, these are individually create/update/delete REST resources (each
// enabled row gets its own live host process via admin_control.py), so rows
// are saved one at a time rather than batched into the page-level "Save
// settings" button. Inputs stay always-editable (like the Router settings page's
// fabric-endpoint picker) so a row reads as "type it, then hit save," not a
// separate edit mode.
type EgressRow = {
  id: string; isNew?: boolean; saving?: boolean
  name: string; bind: string; port: string; path: string
  username: string; password: string; enabled: boolean
  has_credentials?: boolean; running?: boolean | null
}

function newEgressRow(): EgressRow {
  return {
    id: `new-${Date.now()}-${Math.random().toString(36).slice(2)}`, isNew: true,
    name: '', bind: '0.0.0.0', port: '', path: '/nvg', username: '', password: '', enabled: true,
  }
}

export function useEgressRows(canWrite: boolean) {
  const [dialog, ask] = useConfirm()
  const egress = useLoad(() => apiJson<Array<{ id: string; name: string; bind: string; port: number; path: string; enabled: boolean; has_credentials: boolean; running: boolean | null }>>('/api/sitaware-targets/egress'))
  const [egressRows, setEgressRows] = useState<EgressRow[]>([])

  useEffect(() => {
    if (egress.load.data) setEgressRows(egress.load.data.map(t => ({
      id: t.id, name: t.name, bind: t.bind, port: String(t.port), path: t.path,
      username: '', password: '', enabled: t.enabled, has_credentials: t.has_credentials, running: t.running,
    })))
  }, [egress.load.data])

  function addEgressRow() { setEgressRows(rows => [...rows, newEgressRow()]) }
  function setEgressField<K extends keyof EgressRow>(id: string, key: K, value: EgressRow[K]) {
    setEgressRows(rows => rows.map(r => r.id === id ? { ...r, [key]: value } : r))
  }

  async function saveEgressRow(row: EgressRow) {
    const port = Number(row.port)
    if (!canWrite || !row.name || !port) return
    setEgressRows(rows => rows.map(r => r.id === row.id ? { ...r, saving: true } : r))
    try {
      const creds = row.username && row.password ? { username: row.username, password: row.password } : {}
      if (row.isNew) {
        await apiJson('/api/sitaware-targets/egress', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name: row.name, bind: row.bind, port, path: row.path, enabled: row.enabled, ...creds }),
        })
        notify.success(`SitaWare server "${row.name}" created`)
      } else {
        await apiJson(`/api/sitaware-targets/egress/${row.id}`, {
          method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ bind: row.bind, port, path: row.path, enabled: row.enabled, ...creds }),
        })
        notify.success(`SitaWare server "${row.name}" saved`)
      }
      await egress.reload()
    } catch (e) {
      notify.error(errorMessage(e))
      setEgressRows(rows => rows.map(r => r.id === row.id ? { ...r, saving: false } : r))
    }
  }

  async function removeEgressRow(row: EgressRow) {
    if (row.isNew) { setEgressRows(rows => rows.filter(r => r.id !== row.id)); return }
    if (!canWrite) return
    ask({
      title: `Delete SitaWare server "${row.name}"?`, label: 'Delete', danger: true, body: <p>Its feed process will be stopped and credentials removed.</p>,
      run: async () => {
        await apiJson(`/api/sitaware-targets/egress/${row.id}`, { method: 'DELETE' })
        notify.success(`${row.name} deleted`)
        await egress.reload()
      },
    })
  }

  async function toggleEgressEnabled(row: EgressRow) {
    if (row.isNew) { setEgressField(row.id, 'enabled', !row.enabled); return }
    if (!canWrite) return
    try {
      await apiJson(`/api/sitaware-targets/egress/${row.id}`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled: !row.enabled }),
      })
      await egress.reload()
    } catch (e) { notify.error(errorMessage(e)) }
  }

  return { dialog, egress, egressRows, addEgressRow, setEgressField, saveEgressRow, removeEgressRow, toggleEgressEnabled }
}

export function EgressRows({ canWrite, state }: { canWrite: boolean; state: ReturnType<typeof useEgressRows> }) {
  const { dialog, egress, egressRows, addEgressRow, setEgressField, saveEgressRow, removeEgressRow, toggleEgressEnabled } = state
  return (
    <div className="rounded-md border border-zinc-200 p-3 dark:border-white/10">
      {dialog}
      <p className="mb-2 text-[11px] font-medium text-zinc-600 dark:text-zinc-300">
        SitaWare servers: each one reads the EFDI picture (NVG) from the address and port set here
      </p>
      <div className="space-y-1.5">
        <LoadView load={egress.load} onRetry={egress.reload}>{() => null}</LoadView>
        {egress.load.updatedAt !== null && egressRows.length === 0 && <p className="text-xs text-muted">No SitaWare server.</p>}
        {egressRows.map(row => (
          <div key={row.id} className="rounded-md border border-zinc-200 p-2 dark:border-white/10">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className={`h-2 w-2 shrink-0 rounded-full ${row.isNew ? 'bg-zinc-400' : row.running ? 'bg-emerald-400' : row.enabled ? 'bg-amber-400' : 'bg-zinc-400 dark:bg-zinc-700'}`} title={row.isNew ? 'not yet saved' : row.running ? 'running' : row.enabled ? 'not running' : 'disabled'} />
              <input value={row.name} disabled={!row.isNew || !canWrite} onChange={e => setEgressField(row.id, 'name', e.target.value)}
                aria-label="Name" placeholder="name" className="w-24 rounded-md border border-zinc-300 bg-zinc-100 px-2 py-1.5 font-mono text-xs disabled:opacity-60 dark:border-white/10 dark:bg-hud-2" />
              <input value={row.bind} disabled={!canWrite} onChange={e => setEgressField(row.id, 'bind', e.target.value)}
                aria-label="Listen address" placeholder="0.0.0.0" className="w-24 rounded-md border border-zinc-300 bg-zinc-100 px-2 py-1.5 font-mono text-xs dark:border-white/10 dark:bg-hud-2" />
              <input value={row.port} disabled={!canWrite} onChange={e => setEgressField(row.id, 'port', e.target.value)}
                aria-label="Port" placeholder="8088" className="w-16 rounded-md border border-zinc-300 bg-zinc-100 px-2 py-1.5 font-mono text-xs dark:border-white/10 dark:bg-hud-2" />
              <input value={row.path} disabled={!canWrite} onChange={e => setEgressField(row.id, 'path', e.target.value)}
                aria-label="Path" placeholder="/nvg" className="w-20 rounded-md border border-zinc-300 bg-zinc-100 px-2 py-1.5 font-mono text-xs dark:border-white/10 dark:bg-hud-2" />
              <label className="flex min-h-6 shrink-0 items-center gap-1 text-[10px] text-muted">
                <input type="checkbox" checked={row.enabled} disabled={!canWrite} onChange={() => toggleEgressEnabled(row)} className="h-3.5 w-3.5 accent-accent-fill" /> on
              </label>
              <button title="Save" aria-label={`Save SitaWare server ${row.name}`} disabled={!canWrite || row.saving || !row.name || !row.port} onClick={() => saveEgressRow(row)} className="flex size-7 shrink-0 items-center justify-center rounded-md text-muted hover:bg-emerald-500/10 hover:text-nominal disabled:opacity-30"><Save size={12} /></button>
              <button title="Delete" aria-label={`Delete SitaWare server ${row.name}`} disabled={!canWrite} onClick={() => removeEgressRow(row)} className="flex size-7 shrink-0 items-center justify-center rounded-md text-muted hover:bg-red-500/10 hover:text-critical disabled:opacity-30"><Trash2 size={12} /></button>
            </div>
            <div className="mt-1.5 flex flex-wrap items-center gap-1.5 pl-3.5">
              <input value={row.username} disabled={!canWrite} onChange={e => setEgressField(row.id, 'username', e.target.value)}
                aria-label="Username" placeholder="username" className="w-24 rounded-md border border-zinc-300 bg-zinc-100 px-1.5 py-1 text-[10.5px] dark:border-white/10 dark:bg-hud-2" />
              <input type="password" value={row.password} disabled={!canWrite} onChange={e => setEgressField(row.id, 'password', e.target.value)}
                aria-label="Password" placeholder={row.has_credentials ? 'unchanged' : 'password'} className="w-24 rounded-md border border-zinc-300 bg-zinc-100 px-1.5 py-1 text-[10.5px] dark:border-white/10 dark:bg-hud-2" />
            </div>
          </div>
        ))}
      </div>
      <button type="button" disabled={!canWrite || egress.load.updatedAt === null} onClick={addEgressRow} className="mt-2 flex min-h-6 items-center gap-1.5 text-xs text-link hover:underline disabled:opacity-50">
        <Plus size={13} /> Add SitaWare server
      </button>
    </div>
  )
}
