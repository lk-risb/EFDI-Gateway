import { useState } from 'react'
import { Link } from '@tanstack/react-router'
import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'
import { Button } from '@/components/ui/button'
import { TableWrap } from '@/components/ui/table'
import { RefreshCw } from 'lucide-react'
import { apiJson, errorMessage } from '@/lib/api'
import { notify } from '@/lib/notify'
import { useAuth } from '@/store/auth'
import { StatusPill } from '@/components/StatusPill'

interface RouterRow {
  target: string; state: string; coverage: string; sync: string; health: string; why: string; version: string | null; declared: string | null; age_s: number | null
  uptime_s: number | null; services: number; last_update: { state?: string; rc?: number; to?: string } | null
  intent_version: number | null; intent_error: string | null; intent_at: number | null
  deploy_history: Array<{ ts: number; state: string; ref: string; prior_ref?: string; rc?: number }>
}

function tone(state: string): 'ok' | 'warn' | 'bad' | 'neutral' {
  if (state === 'ok') return 'ok'
  if (state === 'behind' || state === 'updating' || state === 'clock-skew' || state === 'clock-behind') return 'warn'
  if (state === 'update-failed' || state === 'silent') return 'bad'
  return 'neutral'
}

const age = (s: number | null) => s === null ? 'never' : s < 90 ? `${s} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${Math.round(s / 3600)} h`

// What each edge router last reported (the gateway asks every few minutes) next to the release the fleet is meant to be on. A router that does not
// report becomes "silent"; one on another version is "behind"; one whose last update failed is flagged with the reason. The declared release is a
// tag such as v1.2.0; leaving it empty turns the "behind" check off.
export function FleetRoutersCard() {
  const superadmin = useAuth(state => state.role) === 'superadmin'
  const { load, reload } = useLoad(() => apiJson<{ declared: string | null; mock?: boolean; routers: RouterRow[] }>('/api/fleet/routers'), { every: 10000, quiet: true })
  const rows = load.data?.routers ?? null
  const declared = load.data?.declared ?? null
  const mock = Boolean(load.data?.mock)
  const [draft, setDraft] = useState('')

  async function saveDeclared(event: React.FormEvent) {
    event.preventDefault()
    try {
      await apiJson('/api/fleet/declared', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ release: draft.trim() || null }) })
      setDraft(''); await reload()
    } catch (error) { notify.error(errorMessage(error)) }
  }
  async function refresh() {
    try { await apiJson('/api/fleet/routers/refresh', { method: 'POST' }); setTimeout(() => void reload(), 4000) } catch (error) { notify.error(errorMessage(error)) }
  }

  // A compliance statement with its three clauses: how many routers match the newest intent, how old the oldest applied intent is, how many have not been heard.
  const watched = (rows ?? []).filter(r => r.coverage === 'observed')
  const newest = Math.max(0, ...watched.map(r => r.intent_version ?? 0))
  const onNewest = watched.filter(r => newest > 0 && r.intent_version === newest).length
  const oldestAt = Math.min(...watched.filter(r => r.intent_at).map(r => r.intent_at as number))
  const unheard = (rows ?? []).length - watched.length
  const compliance = newest === 0 ? null : `${onNewest} of ${(rows ?? []).length} routers are on intent v${newest}${Number.isFinite(oldestAt) ? `; the oldest applied intent is ${Math.max(0, Math.round((Date.now() / 1000 - oldestAt) / 86400))} d old` : ''}; ${unheard} not heard from`
  const counts = (rows ?? []).reduce<Record<string, number>>((acc, r) => ({ ...acc, [r.state]: (acc[r.state] ?? 0) + 1 }), {})
  return (
    <section className="relative mb-5 overflow-hidden rounded-md border border-zinc-200 bg-white dark:border-white/10 dark:bg-hud-1">
      <div className="flex flex-wrap items-end justify-between gap-3 border-b border-zinc-200 p-4 dark:border-white/10">
        <div>
          <h3 className="flex items-center gap-2 text-sm font-semibold text-zinc-900 dark:text-zinc-100">Routers: reported and declared{mock && <StatusPill text="rehearsal: simulated routers" tone="warn" />}</h3>
          {load.data && <p className="mt-1 text-xs text-muted">
            Declared release: <b>{declared ?? 'none'}</b>. {Object.entries(counts).map(([k, v]) => `${v} ${k}`).join(' · ')}
            {compliance && <><br />{compliance}</>}
          </p>}
        </div>
        <div className="flex flex-wrap items-end gap-2">
          {superadmin && (
            <form onSubmit={saveDeclared} className="flex items-end gap-2">
              <label className="text-xs text-muted">Declare release
                <input value={draft} onChange={e => setDraft(e.target.value)} placeholder={declared ?? 'v1.0.0'} className="mt-1 block w-32 rounded-md border border-zinc-200 bg-transparent px-3 py-2 font-mono text-sm dark:border-white/10" />
              </label>
              <Button variant="primary" type="submit" aria-label="Save declared release" disabled={!load.updatedAt}>Save</Button>
            </form>
          )}
          {superadmin && <button onClick={refresh} className="flex items-center gap-2 rounded-md border border-zinc-300 px-3 py-2 text-sm text-zinc-600 dark:border-white/10 dark:text-zinc-300"><RefreshCw size={14} /> Ask now</button>}
        </div>
      </div>
      <LoadView load={load} onRetry={reload} isEmpty={d => !d.routers.length} empty={<>No edge routers are listed. Add them in <Link to="/router-settings" className="text-link underline">Router settings</Link>.</>}>{({ routers }) => (
        <TableWrap label="Edge routers: reported and declared">
          <div className="min-w-[52rem]">
          <div className="grid grid-cols-[minmax(12rem,1.4fr)_10rem_7rem_6rem_6rem_2fr] gap-3 border-b border-zinc-200 px-4 py-2 text-[10px] uppercase text-muted dark:border-white/10">
            <span>Router</span><span>State</span><span>Version</span><span>Reported</span><span>Intent</span><span>Detail</span>
          </div>
            {routers.map(r => (
            <div key={r.target} className="grid grid-cols-[minmax(12rem,1.4fr)_10rem_7rem_6rem_6rem_2fr] items-center gap-3 border-b border-zinc-100 px-4 py-2 text-xs last:border-0 dark:border-white/5">
              <span className="truncate font-mono" title={r.target}>{r.target}</span>
              <span title={`watched: ${r.coverage} · sync: ${r.sync} · health: ${r.health}`}><StatusPill text={r.coverage === 'observed' ? r.state : `not observed (${r.coverage})`} tone={tone(r.state)} /></span>
              <span className="font-mono">{r.version ?? '-'}</span>
              <span className="text-muted">{age(r.age_s)}</span>
              <span className="text-muted" title={r.intent_error ?? undefined}>{r.intent_error ? 'error' : r.intent_version ?? '-'}</span>
              <span className="truncate text-muted" title={r.deploy_history.map(h => `${new Date(h.ts * 1000).toLocaleString()} ${h.state} ${h.ref}`).join('\n')}>
                {r.why || (r.deploy_history.length ? `last deploy: ${r.deploy_history[r.deploy_history.length - 1].state} ${r.deploy_history[r.deploy_history.length - 1].ref}` : '')}
              </span>
            </div>
            ))}
          </div>
        </TableWrap>
      )}</LoadView>
    </section>
  )
}
