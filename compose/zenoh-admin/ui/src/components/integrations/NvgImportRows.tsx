import { useEffect, useState } from 'react'
import { Plus, Save, Trash2 } from 'lucide-react'
import { Help } from '@/components/ui/field'
import { LoadView } from '@/components/ui/load-view'
import { useConfirm } from '@/hooks/useConfirm'
import { useLoad } from '@/hooks/useLoad'
import { apiJson, errorMessage } from '@/lib/api'
import { notify } from '@/lib/notify'

// One row per SitaWare NVG 2.0 export URL EFDI reads. The URL is the only protection of that feed, so the API never
// returns it: a saved row shows the host and a blank (password) field that means "unchanged".
type NvgImportStatus = { ok?: boolean; at?: number; published?: number; points?: number; shapes?: number; echo?: number; other_shapes?: number; error?: string | null }
type NvgImportRow = {
  id: string; isNew?: boolean; saving?: boolean
  name: string; url: string; host: string; tls_verify: boolean; ca_file: string; shapes: boolean; enabled: boolean
  status?: NvgImportStatus | null
}
function newNvgImportRow(): NvgImportRow {
  return {
    id: `new-${Date.now()}-${Math.random().toString(36).slice(2)}`, isNew: true,
    name: '', url: '', host: '', tls_verify: true, ca_file: '', shapes: false, enabled: true,
  }
}

export function useNvgRows(canWrite: boolean) {
  const [dialog, ask] = useConfirm()
  const nvg = useLoad(() => apiJson<Array<{ id: string; name: string; host: string; enabled: boolean; tls_verify: boolean; ca_file: string | null; shapes: boolean; status: NvgImportStatus | null }>>('/api/sitaware-nvg-import'))
  const [nvgRows, setNvgRows] = useState<NvgImportRow[]>([])

  useEffect(() => {
    if (nvg.load.data) setNvgRows(nvg.load.data.map(t => ({
      id: t.id, name: t.name, url: '', host: t.host, tls_verify: t.tls_verify, ca_file: t.ca_file ?? '', shapes: t.shapes, enabled: t.enabled, status: t.status,
    })))
  }, [nvg.load.data])
  function setNvgField<K extends keyof NvgImportRow>(id: string, key: K, value: NvgImportRow[K]) {
    setNvgRows(rows => rows.map(r => r.id === id ? { ...r, [key]: value } : r))
  }

  async function saveNvgRow(row: NvgImportRow) {
    if (!canWrite || !row.name || (row.isNew && !row.url)) return
    setNvgRows(rows => rows.map(r => r.id === row.id ? { ...r, saving: true } : r))
    try {
      const common = { enabled: row.enabled, tls_verify: row.tls_verify, ca_file: row.ca_file || null, shapes: row.shapes }
      if (row.isNew) {
        await apiJson('/api/sitaware-nvg-import', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name: row.name, url: row.url, ...common }),
        })
        notify.success(`NVG import "${row.name}" created`)
      } else {
        await apiJson(`/api/sitaware-nvg-import/${row.id}`, {
          method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ...common, ...(row.url ? { url: row.url } : {}) }),
        })
        notify.success(`NVG import "${row.name}" saved`)
      }
      await nvg.reload()
    } catch (e) {
      notify.error(errorMessage(e))
      setNvgRows(rows => rows.map(r => r.id === row.id ? { ...r, saving: false } : r))
    }
  }

  async function removeNvgRow(row: NvgImportRow) {
    if (row.isNew) { setNvgRows(rows => rows.filter(r => r.id !== row.id)); return }
    if (!canWrite) return
    ask({
      title: `Delete NVG import "${row.name}"?`, label: 'Delete', danger: true, body: <p>Its export URL is removed from this pod.</p>,
      run: async () => {
        await apiJson(`/api/sitaware-nvg-import/${row.id}`, { method: 'DELETE' })
        notify.success(`${row.name} deleted`)
        await nvg.reload()
      },
    })
  }

  async function toggleNvgEnabled(row: NvgImportRow) {
    if (row.isNew) { setNvgField(row.id, 'enabled', !row.enabled); return }
    if (!canWrite) return
    try {
      await apiJson(`/api/sitaware-nvg-import/${row.id}`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled: !row.enabled }),
      })
      await nvg.reload()
    } catch (e) { notify.error(errorMessage(e)) }
  }

  return { dialog, nvg, nvgRows, setNvgRows, setNvgField, saveNvgRow, removeNvgRow, toggleNvgEnabled }
}

export function NvgImportRows({ canWrite, state }: { canWrite: boolean; state: ReturnType<typeof useNvgRows> }) {
  const { dialog, nvg, nvgRows, setNvgRows, setNvgField, saveNvgRow, removeNvgRow, toggleNvgEnabled } = state
  return (
    <div className="rounded-md border border-zinc-200 p-3 dark:border-white/10">
      {dialog}
      <p className="mb-1 text-[11px] font-medium text-zinc-600 dark:text-zinc-300">
        NVG import — EFDI reads these SitaWare NVG 2.0 export URLs (sitaware-nvg-bridge)
      </p>
      <div className="mb-2"><Help text="Paste the export address that a SitaWare shows for a layer." more="The address works like a password. It is saved on this gateway only and never shown again; leave the field empty to keep it. Objects that EFDI sent to that SitaWare (urn:efdi:) are skipped, so nothing loops back. Start the service under Services if it does not run." /></div>
      <div className="space-y-1.5">
        <LoadView load={nvg.load} onRetry={nvg.reload}>{() => null}</LoadView>
        {nvg.load.updatedAt !== null && nvgRows.length === 0 && <p className="text-xs text-muted">No NVG import.</p>}
        {nvgRows.map(row => {
          const st = row.status
          const fresh = !!st?.at && Date.now() / 1000 - st.at < 90
          const dot = row.isNew ? 'bg-zinc-400' : st?.error ? 'bg-red-400' : st?.ok && fresh && row.enabled ? 'bg-emerald-400' : row.enabled ? 'bg-amber-400' : 'bg-zinc-400 dark:bg-zinc-700'
          return (
            <div key={row.id} className="rounded-md border border-zinc-200 p-2 dark:border-white/10">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className={`h-2 w-2 shrink-0 rounded-full ${dot}`} title={row.isNew ? 'not yet saved' : st?.error ? st.error : st?.ok && fresh ? 'reading' : 'no recent poll'} />
                <input value={row.name} disabled={!row.isNew || !canWrite} onChange={e => setNvgField(row.id, 'name', e.target.value)}
                  aria-label="Name" placeholder="name" className="w-28 rounded-md border border-zinc-300 bg-zinc-100 px-2 py-1.5 font-mono text-xs disabled:opacity-60 dark:border-white/10 dark:bg-hud-2" />
                <input type="password" autoComplete="off" value={row.url} disabled={!canWrite} onChange={e => setNvgField(row.id, 'url', e.target.value)}
                  aria-label="Export address" placeholder={row.isNew ? 'https://<sitaware>/track-server/rest/v1/nvg/export2.0/<id>' : `saved (${row.host}) — paste a new address to replace`}
                  className="min-w-48 flex-1 rounded-md border border-zinc-300 bg-zinc-100 px-2 py-1.5 font-mono text-xs dark:border-white/10 dark:bg-hud-2" />
                <label className="flex min-h-6 shrink-0 items-center gap-1 text-[10px] text-muted">
                  <input type="checkbox" checked={row.enabled} disabled={!canWrite} onChange={() => toggleNvgEnabled(row)} className="h-3.5 w-3.5 accent-accent-fill" /> on
                </label>
                <button title="Save" disabled={!canWrite || row.saving || !row.name || (row.isNew && !row.url)} onClick={() => saveNvgRow(row)} className={`flex min-h-6 shrink-0 items-center gap-1 rounded-md border px-2 py-1 text-[11px] disabled:opacity-30 ${row.isNew ? 'border-accent-ring/60 text-link' : 'border-zinc-300 text-muted dark:border-white/10'}`}><Save size={12} /> {row.isNew ? 'Save (not saved yet)' : 'Save'}</button>
                <button title="Delete" aria-label={`Delete NVG import ${row.name}`} disabled={!canWrite} onClick={() => removeNvgRow(row)} className="flex size-7 shrink-0 items-center justify-center rounded-md text-muted hover:bg-red-500/10 hover:text-critical disabled:opacity-30"><Trash2 size={12} /></button>
              </div>
              <div className="mt-1.5 flex flex-wrap items-center gap-1.5 pl-3.5">
                <label className="flex min-h-6 items-center gap-1 text-[10px] text-muted">
                  <input type="checkbox" checked={row.tls_verify} disabled={!canWrite} onChange={e => setNvgField(row.id, 'tls_verify', e.target.checked)} className="h-3.5 w-3.5 accent-accent-fill" /> verify certificate
                </label>
                <label className="flex min-h-6 items-center gap-1 text-[10px] text-muted" title="Also draw the partner's areas, boundaries and routes (NVG polygons and lines) in their own colours">
                  <input type="checkbox" checked={row.shapes} disabled={!canWrite} onChange={e => setNvgField(row.id, 'shapes', e.target.checked)} className="h-3.5 w-3.5 accent-accent-fill" /> also areas and lines
                </label>
                <input value={row.ca_file} disabled={!canWrite} onChange={e => setNvgField(row.id, 'ca_file', e.target.value)}
                  aria-label="CA file on this host" placeholder="CA file on this host (optional)" className="w-56 rounded-md border border-zinc-300 bg-zinc-100 px-1.5 py-1 font-mono text-[10.5px] dark:border-white/10 dark:bg-hud-2" />
                {!row.tls_verify && <span className="text-[10px] text-warning">certificate check is off: isolated lab only</span>}
              </div>
              {!row.isNew && st && (
                <p className="mt-1 pl-3.5 text-[10.5px] text-muted">
                  {st.error ? `Last poll failed: ${st.error}` : `${st.points ?? 0} points${row.shapes ? `, ${st.shapes ?? 0} areas/lines` : `, ${st.other_shapes ?? 0} areas/lines not imported`} read, ${st.published ?? 0} sent, ${st.echo ?? 0} of our own skipped`}
                </p>
              )}
            </div>
          )
        })}
      </div>
      <button type="button" disabled={!canWrite || nvg.load.updatedAt === null} onClick={() => setNvgRows(rows => [...rows, newNvgImportRow()])} className="mt-2 flex min-h-6 items-center gap-1.5 text-xs text-link hover:underline disabled:opacity-50">
        <Plus size={13} /> Add NVG import
      </button>
    </div>
  )
}
