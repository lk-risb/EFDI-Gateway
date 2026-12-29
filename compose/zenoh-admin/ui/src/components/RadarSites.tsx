import {useState} from 'react'
import {LoadView} from '@/components/ui/load-view'
import {useLoad} from '@/hooks/useLoad'
import {Radar, Trash2} from 'lucide-react'
import {apiFetch, apiJson, errorMessage} from '@/lib/api'
import {notify} from '@/lib/notify'
import {useAuth} from '@/store/auth'
import {Card, CardHeader} from '@/components/ui/card'

// Which radars are drawn on C2 maps. A radar's own position, and the range/azimuth of its tracks from it, never leave the gateway
// unless the radar is switched on here (api/radar_sites.py). Off is the default: a radar that is not in the list is hidden.
type Sensor = { sac: number; sic: number; show_on_c2: boolean }
type Source = { source: string; show_on_c2: boolean }

export function RadarSites() {
  const role = useAuth(s => s.role)
  const canWrite = role === 'superadmin'
  const [sac, setSac] = useState('')
  const [sic, setSic] = useState('')
  const [source, setSource] = useState('')

  const radars = useLoad(async () => (await apiJson<{ sensors: Sensor[] }>('/api/radar-sites')).sensors)
  const json = useLoad(async () => (await apiJson<{ sources: Source[] }>('/api/radar-sites/sources')).sources)
  const sensors = radars.load.data ?? []
  const sources = json.load.data ?? []
  const load = radars.reload, loadSources = json.reload
  const saveSource = async (name: string, show: boolean) => {
    try {
      await apiJson(`/api/radar-sites/sources/${encodeURIComponent(name)}`, {
        method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({show_on_c2: show}),
      })
      await loadSources()
    } catch (e) { notify.error(errorMessage(e)) }
  }

  const save = async (s: number, i: number, show: boolean) => {
    try {
      await apiJson(`/api/radar-sites/${s}/${i}`, {
        method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({show_on_c2: show}),
      })
      await load()
    } catch (e) { notify.error(errorMessage(e)) }
  }
  const forget = async (s: number, i: number) => {
    const res = await apiFetch(`/api/radar-sites/${s}/${i}`, {method: 'DELETE'})
    if (!res.ok) notify.error('Could not remove the radar')
    await load()
  }
  const valid = /^\d{1,3}$/.test(sac) && /^\d{1,3}$/.test(sic) && +sac <= 255 && +sic <= 255

  return (
    <Card className="p-5">
      <CardHeader title={<><Radar size={16} className="text-link" /> Radars shown on C2</>} />
      <p className="mt-2 text-xs text-muted">
        By default a radar&apos;s position, its coverage and the range and azimuth of its tracks stay in the gateway: C2 systems get the
        tracks and the radar&apos;s health, but no radar marker, ring or beam. Switch a radar (by SAC/SIC) on only for a trusted C2 network
        or for testing; it then also publishes those fields. The choice is written to the audit log.
      </p>
      <p className="mt-2 text-xs text-muted">A change on this tab is saved at once.</p>
      <LoadView load={radars.load} onRetry={() => void load()}>{() => (<>
      <ul className="mt-3 space-y-2">
        {sensors.length === 0 && <li className="text-xs text-muted">No radar is switched on. All radars are hidden.</li>}
        {sensors.map(s => (
          <li key={`${s.sac}-${s.sic}`} className="flex items-center gap-3 rounded-md border border-zinc-200 p-2 text-xs dark:border-white/10">
            <span className="font-mono">SAC {s.sac} / SIC {s.sic}</span>
            <label className="ml-auto flex items-center gap-2">
              <input type="checkbox" disabled={!canWrite} checked={s.show_on_c2} onChange={e => save(s.sac, s.sic, e.target.checked)} />
              {s.show_on_c2 ? 'Shown on C2' : 'Hidden'}
            </label>
            {canWrite && <button className="flex size-7 items-center justify-center" title="Remove (hidden)" aria-label={`Remove radar ${s.sac}/${s.sic}`} onClick={() => forget(s.sac, s.sic)}><Trash2 size={14} /></button>}
          </li>
        ))}
      </ul>
      {canWrite && (
        <div className="mt-3 flex flex-wrap items-end gap-2 text-xs">
          <label className="space-y-1"><span>SAC</span>
            <input value={sac} onChange={e => setSac(e.target.value)} inputMode="numeric" className="block w-20 rounded-md border border-zinc-300 bg-zinc-100 px-2 py-1.5 font-mono dark:border-white/10 dark:bg-white/5" />
          </label>
          <label className="space-y-1"><span>SIC</span>
            <input value={sic} onChange={e => setSic(e.target.value)} inputMode="numeric" className="block w-20 rounded-md border border-zinc-300 bg-zinc-100 px-2 py-1.5 font-mono dark:border-white/10 dark:bg-white/5" />
          </label>
          <button disabled={!valid} onClick={() => { void save(+sac, +sic, true); setSac(''); setSic('') }}
            className="rounded-md border border-zinc-300 px-3 py-1.5 disabled:opacity-40 dark:border-white/10">Show this radar on C2</button>
        </div>
      )}
      </>)}</LoadView>
      <p className="mt-5 text-xs text-muted">
        JSON sensors (an acoustic network, a radar that publishes JSON): a record that only says where the sensor stands is withheld unless its
        source name is switched on here. The targets the sensor reports are always shown, and the sensor&apos;s position is used only for the calculation.
      </p>
      <LoadView load={json.load} onRetry={() => void loadSources()}>{() => (<>
      <ul className="mt-3 space-y-2">
        {sources.length === 0 && <li className="text-xs text-muted">No JSON sensor is switched on. All JSON sensor positions are hidden.</li>}
        {sources.map(s => (
          <li key={s.source} className="flex items-center gap-3 rounded-md border border-zinc-200 p-2 text-xs dark:border-white/10">
            <span className="font-mono">{s.source}</span>
            <label className="ml-auto flex items-center gap-2">
              <input type="checkbox" disabled={!canWrite} checked={s.show_on_c2} onChange={e => saveSource(s.source, e.target.checked)} />
              {s.show_on_c2 ? 'Shown on C2' : 'Hidden'}
            </label>
          </li>
        ))}
      </ul>
      {canWrite && (
        <div className="mt-3 flex flex-wrap items-end gap-2 text-xs">
          <label className="space-y-1"><span>Source name (the key segment under raw/ingest, or mqtt / mqtt:&lt;first topic segment&gt;)</span>
            <input value={source} onChange={e => setSource(e.target.value)} className="block w-64 max-w-full rounded-md border border-zinc-300 bg-zinc-100 px-2 py-1.5 dark:border-white/10 dark:bg-white/5" />
          </label>
          <button disabled={!/^[A-Za-z0-9._:-]{1,80}$/.test(source)} onClick={() => { void saveSource(source, true); setSource('') }}
            className="rounded-md border border-zinc-300 px-3 py-1.5 disabled:opacity-40 dark:border-white/10">Show this sensor on C2</button>
        </div>
      )}
      </>)}</LoadView>
    </Card>
  )
}
