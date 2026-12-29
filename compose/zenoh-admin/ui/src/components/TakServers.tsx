import { ConfirmDialog } from '@/components/ui/dialog'
import {useEffect, useState} from 'react'
import {apiFetch, apiJson, errorDetail, errorMessage} from '@/lib/api'
import {notify} from '@/lib/notify'
import {Plus, Save, Send, Trash2, Upload} from 'lucide-react'
import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'

// One row per TAK server, each run by the control agent as its own processes (api/tak_servers.py, admin_control._reconcile_endpoints).
// Same row style as the SitaWare targets above it.

type RoleStatus = { running: boolean; pid: number | null }
type Status = { error?: string } & Record<string, RoleStatus | string | undefined>
type Row = {
  key: string; isNew?: boolean; saving?: boolean
  name: string; host: string; port: string; enabled: boolean
  host_fallback: string; tls: boolean; server_name: string; receive: boolean; alerts: boolean; has_certificate?: boolean
  status?: Status | null
}

const API = '/api/tak-servers'
const input = 'rounded-md border border-zinc-300 bg-zinc-100 px-2 py-1.5 font-mono text-xs disabled:opacity-60 dark:border-white/10 dark:bg-hud-2'
const small = 'flex min-h-6 items-center gap-1 text-[10px] text-muted'

function fresh(): Row {
  return {
    key: `new-${Date.now()}-${Math.random().toString(36).slice(2)}`, isNew: true, name: '', host: '', port: '8089', enabled: true,
    host_fallback: '', tls: true, server_name: '', receive: false, alerts: true,
  }
}

function fromApi(r: Record<string, unknown>): Row {
  return {
    key: String(r.name), name: String(r.name), host: String(r.host ?? ''), port: String(r.port ?? ''), enabled: r.enabled !== false,
    host_fallback: (r.host_fallback as string) ?? '', tls: r.tls !== false, server_name: (r.server_name as string) ?? '',
    receive: !!r.receive, alerts: r.alerts !== false, has_certificate: !!r.has_certificate,
    status: (r.status as Status) ?? null,
  }
}

function body(row: Row): Record<string, unknown> {
  return {
    ...(row.isNew ? { name: row.name } : {}), host: row.host, port: Number(row.port), enabled: row.enabled,
    host_fallback: row.host_fallback || null, tls: row.tls, server_name: row.server_name || null, receive: row.receive, alerts: row.alerts,
  }
}

function dot(row: Row): [string, string] {
  if (row.isNew) return ['bg-zinc-400', 'not yet saved']
  if (!row.enabled) return ['bg-zinc-400 dark:bg-zinc-700', 'off']
  const st = row.status
  if (!st) return ['bg-amber-400', 'no status from the control agent']
  if (st.error) return ['bg-red-400', st.error]
  const roles = Object.entries(st).filter(([, v]) => typeof v === 'object') as [string, RoleStatus][]
  const down = roles.filter(([, v]) => !v.running).map(([k]) => k)
  if (roles.length && !down.length) return ['bg-emerald-400', 'running: ' + roles.map(([k]) => k).join(', ')]
  return ['bg-amber-400', `not running: ${down.join(', ')} (restarted within a minute; check its log)`]
}

export function TakServers({ canWrite, values }: { canWrite: boolean; values: Record<string, string> }) {
  const envNote = values.TAK_HOST ? `Also running from the settings file: ${values.TAK_HOST}:${values.TAK_PORT || '8089'} (services tak_layer, tak_alert_layer, tak-bridge). Do not add the same server here as well; to move it, add it here and stop those services.` : null
  const [rows, setRows] = useState<Row[]>([])
  const [removing, setRemoving] = useState<Row | null>(null)

  const list = useLoad(() => apiJson<Record<string, unknown>[]>(API))
  const loaded = list.load.updatedAt !== null
  const load = list.reload
  useEffect(() => {
    const data = list.load.data
    if (data) setRows(current => [...data.map(r => fromApi(r)), ...current.filter(r => r.isNew)])
  }, [list.load.data])

  const set = (key: string, patch: Partial<Row>) => setRows(rs => rs.map(r => r.key === key ? { ...r, ...patch } : r))

  async function save(row: Row) {
    set(row.key, { saving: true })
    try {
      await apiJson(row.isNew ? API : `${API}/${row.name}`, {
        method: row.isNew ? 'POST' : 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body(row)),
      })
      notify.success(`${row.name} saved`)
      setRows(rs => rs.filter(r => r.key !== row.key))
      await load()
    } catch (e) { notify.error(errorMessage(e)); set(row.key, { saving: false }) }
  }

  function remove(row: Row) {
    if (row.isNew) { setRows(rs => rs.filter(r => r.key !== row.key)); return }
    setRemoving(row)
  }

  async function destroy(row: Row) {
    await apiJson(`${API}/${row.name}`, { method: 'DELETE' })
    await load()
  }

  async function upload(row: Row, file: File) {
    const form = new FormData()
    form.append(file.name.toLowerCase().endsWith('.zip') ? 'service_package' : 'certificate', file)
    try {
      const res = await apiFetch(`${API}/${row.name}/certificate`, { method: 'POST', body: form })
      if (!res.ok) throw new Error(errorDetail(await res.json().catch(() => null), res))
      notify.success(`${row.name}: certificate saved`)
      await load()
    } catch (e) { notify.error(errorMessage(e)) }
  }

  return (
    <div className="mt-5 rounded-md border border-zinc-200 p-3 dark:border-white/10">
      <p className="mb-1 flex items-center gap-1.5 text-[11px] font-medium text-zinc-600 dark:text-zinc-300">
        <Send size={13} /> TAK servers: one row per server EFDI feeds
      </p>
      <p className="mb-2 text-[10.5px] leading-snug text-muted">
        Each server gets its own connection, so one that is down never holds up the others. Without its own certificate a row uses the gateway’s TAK package (above). Tracks always go out; alerts and receiving are per row.
      </p>
      {envNote && <p className="mb-2 text-[10.5px] text-warning">{envNote}</p>}
      <div className="space-y-1.5">
        <LoadView load={list.load} onRetry={list.reload}>{() => null}</LoadView>
        {loaded && rows.length === 0 && <p className="text-xs text-muted">No TAK server rows.</p>}
        {rows.map(row => {
          const [colour, title] = dot(row)
          return (
            <div key={row.key} className="rounded-md border border-zinc-200 p-2 dark:border-white/10">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className={`h-2 w-2 shrink-0 rounded-full ${colour}`} title={title} />
                <input value={row.name} disabled={!row.isNew || !canWrite} onChange={e => set(row.key, { name: e.target.value })} placeholder="name" aria-label="Name" className={`w-28 ${input}`} />
                <input value={row.host} disabled={!canWrite} onChange={e => set(row.key, { host: e.target.value })} placeholder="tak.example.org" aria-label="Address" className={`min-w-48 flex-1 ${input}`} />
                <input value={row.port} disabled={!canWrite} onChange={e => set(row.key, { port: e.target.value })} placeholder="port" aria-label="Port" className={`w-20 ${input}`} />
                <label className={small}><input type="checkbox" checked={row.enabled} disabled={!canWrite} onChange={e => set(row.key, { enabled: e.target.checked })} className="h-3.5 w-3.5 accent-accent-fill" /> on</label>
                <button disabled={!canWrite || row.saving || !row.name || !row.host || !row.port} onClick={() => save(row)} className={`flex min-h-6 shrink-0 items-center gap-1 rounded-md border px-2 py-1 text-[11px] disabled:opacity-30 ${row.isNew ? 'border-accent-ring/60 text-link' : 'border-zinc-300 text-muted dark:border-white/10'}`}><Save size={12} /> {row.isNew ? 'Save (not saved yet)' : 'Save'}</button>
                <button title="Delete" aria-label={`Delete ${row.name || 'this row'}`} disabled={!canWrite} onClick={() => remove(row)} className="flex size-7 shrink-0 items-center justify-center rounded-md text-muted hover:bg-red-500/10 hover:text-critical disabled:opacity-30"><Trash2 size={12} /></button>
              </div>
              <div className="mt-1.5 flex flex-wrap items-center gap-2 pl-3.5">
                <input value={row.host_fallback} disabled={!canWrite} onChange={e => set(row.key, { host_fallback: e.target.value })} placeholder="fallback address (optional)" aria-label="Fallback address" className="w-44 rounded-md border border-zinc-300 bg-zinc-100 px-1.5 py-1 font-mono text-[10.5px] dark:border-white/10 dark:bg-hud-2" />
                <label className={small}><input type="checkbox" checked={row.tls} disabled={!canWrite} onChange={e => set(row.key, { tls: e.target.checked })} className="h-3.5 w-3.5 accent-accent-fill" /> TLS</label>
                <label className={small}><input type="checkbox" checked={row.alerts} disabled={!canWrite} onChange={e => set(row.key, { alerts: e.target.checked })} className="h-3.5 w-3.5 accent-accent-fill" /> alerts</label>
                <label className={small}><input type="checkbox" checked={row.receive} disabled={!canWrite} onChange={e => set(row.key, { receive: e.target.checked })} className="h-3.5 w-3.5 accent-accent-fill" /> receive</label>
                {!row.isNew && <label className={`${small} cursor-pointer focus-within:ring-2 focus-within:ring-accent-ring`} title="The zip from TAK make add-service, or its cert.pem">
                  <Upload size={11} /> {row.has_certificate ? 'own certificate (replace)' : 'upload its certificate (zip)'}
                  <input type="file" accept=".zip,.pem" disabled={!canWrite} className="sr-only" onChange={e => { const f = e.target.files?.[0]; if (f) upload(row, f); e.target.value = '' }} />
                </label>}
              </div>
            </div>
          )
        })}
      </div>
      <button type="button" disabled={!canWrite || !loaded} onClick={() => setRows(rs => [...rs, fresh()])} className="mt-2 flex min-h-6 items-center gap-1.5 text-xs text-link hover:underline disabled:opacity-50">
        <Plus size={13} /> Add TAK server
      </button>
      {removing && <ConfirmDialog title={`Delete ${removing.name}?`} confirmLabel="Delete" danger onClose={() => setRemoving(null)} onConfirm={() => destroy(removing)}><p>Its process is stopped.</p></ConfirmDialog>}
    </div>
  )
}
