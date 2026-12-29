import { useState } from 'react'
import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'
import { useConfirm } from '@/hooks/useConfirm'
import { TableWrap } from '@/components/ui/table'
import { apiJson, errorMessage } from '@/lib/api'
import { notify } from '@/lib/notify'
import { useAuth } from '@/store/auth'
import { StatusPill } from '@/components/StatusPill'

interface Row { name: string; state: string; note: string; deadline: string | null; state_at: string | null }

const tone = (s: string): 'ok' | 'warn' | 'bad' | 'neutral' => s === 'enrolled' ? 'ok' : s === 'revoked' || s === 'suspected_lost' ? 'bad' : 'warn'

// The routers the fleet expects, and where each is in its life: issued, in transit, delivered, enrolled (set by itself when its first status arrives), suspected
// lost, revoked. A router that never turns up before its deadline is revoked automatically. Revoked is final: the gateway then refuses it the deploy credential
// and the fleet intent. Taking it off the Router settings page list (the Zenoh ACL) and removing its certificate remain separate, explicit steps.
export function FleetRegistryCard() {
  const superadmin = useAuth(state => state.role) === 'superadmin'
  const { load, reload } = useLoad(() => apiJson<{ routers: Row[]; states: string[] }>('/api/fleet/registry'), { every: 15000, quiet: true })
  const states = load.data?.states ?? []
  const [names, setNames] = useState('')
  const [days, setDays] = useState('14')
  const [dialog, ask] = useConfirm()

  async function add(event: React.FormEvent) {
    event.preventDefault()
    try {
      await apiJson('/api/fleet/registry', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ names: names.split('\n').map(l => l.trim()).filter(Boolean), activation_days: Number(days) }) })
      setNames(''); await reload()
    } catch (error) { notify.error(errorMessage(error)) }
  }
  async function put(name: string, state: string) {
    const saved = await apiJson<{ unlist_error?: string }>(`/api/fleet/registry/${encodeURIComponent(name)}`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ state, note: '' }) })
    if (saved.unlist_error) notify.error(`${name} is revoked but still on the Edge routers list: remove it on the Router settings page. ${saved.unlist_error}`)
    await reload()
  }
  function move(name: string, state: string) {
    if (state !== 'revoked') return void put(name, state).catch(error => notify.error(errorMessage(error)))
    ask({ title: `Revoke ${name}?`, label: 'Revoke', danger: true, body: <p>This is final: it will be refused the deploy credential and the fleet intent.</p>, run: () => put(name, state) })
  }

  const field = 'mt-1 block rounded-md border border-zinc-200 bg-transparent px-3 py-2 font-mono text-sm dark:border-white/10'
  return (
    <section className="relative mb-5 overflow-hidden rounded-md border border-zinc-200 bg-white dark:border-white/10 dark:bg-hud-1">
      <div className="border-b border-zinc-200 p-4 dark:border-white/10">
        <h3 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">Router register</h3>
        <p className="mt-1 text-xs text-muted">Certificate names the fleet expects. A router that has not enrolled before its deadline is revoked automatically; revoked is final.</p>
        {superadmin && (
          <form onSubmit={add} className="mt-3 flex flex-wrap items-end gap-3">
            <label className="min-w-64 flex-1 text-xs text-muted">New routers, one certificate name per line (ending -edge or -inter)
              <textarea value={names} onChange={e => setNames(e.target.value)} rows={2} required placeholder="SITE-A-01-edge" className={`${field} w-full`} />
            </label>
            <label className="text-xs text-muted">Days to enrol<input value={days} onChange={e => setDays(e.target.value)} className={`${field} w-20`} /></label>
            <button type="submit" className="rounded-md bg-[#004990] px-4 py-2 text-sm text-white">Add</button>
          </form>
        )}
      </div>
      {dialog}
      <LoadView load={load} onRetry={reload} isEmpty={d => !d.routers.length} empty="No routers in the register.">{({ routers }) => (
        <TableWrap label="Router register">
          <div className="min-w-[36rem]">
            {routers.map(row => (
              <div key={row.name} className="grid grid-cols-[minmax(12rem,1.4fr)_9rem_1fr_9rem] items-center gap-3 border-b border-zinc-100 px-4 py-2 text-xs last:border-0 dark:border-white/5">
                <span className="truncate font-mono">{row.name}</span>
                <span><StatusPill text={row.state} tone={tone(row.state)} /></span>
                <span className="truncate text-muted">{row.note}{row.deadline && ['issued', 'in_transit', 'delivered'].includes(row.state) ? ` deadline ${new Date(row.deadline).toLocaleDateString()}` : ''}</span>
                {superadmin && row.state !== 'revoked' ? (
                  <select aria-label={`State of ${row.name}`} value={row.state} onChange={e => move(row.name, e.target.value)} className="min-h-6 rounded-md border border-zinc-200 bg-transparent px-2 py-1 text-xs dark:border-white/10">
                    {states.map(s => <option key={s} value={s}>{s}</option>)}
                  </select>
                ) : <span />}
              </div>
            ))}
          </div>
        </TableWrap>
      )}</LoadView>
    </section>
  )
}
