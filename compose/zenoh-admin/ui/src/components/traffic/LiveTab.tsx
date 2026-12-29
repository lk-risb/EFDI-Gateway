import { useEffect, useRef, useState } from 'react'
import { Pause, Play, Trash2 } from 'lucide-react'
import { StatusPill } from '@/components/StatusPill'
import { TableWrap } from '@/components/ui/table'
import { apiJson } from '@/lib/api'
import { Bars, Panel, Stat } from './shared'
import { bytesText } from '@/lib/linkFlow'
import { smallButton, type EventDetail, type FlowEvent, type Summary } from './types'

/** What the router carries this second: rates, feeds, edge routers and the newest events. */
export function LiveTab() {
  const [summary, setSummary] = useState<Summary | null>(null)
  const [events, setEvents] = useState<FlowEvent[]>([])
  const [paused, setPaused] = useState(false)
  const [open, setOpen] = useState<EventDetail | null>(null)
  const [error, setError] = useState('')
  const [registrations, setRegistrations] = useState(0)
  const [retry, setRetry] = useState(0)
  const after = useRef(0)
  const pausedRef = useRef(false)
  pausedRef.current = paused

  useEffect(() => {
    let alive = true
    let busy = false                      // a slow answer must not let the next tick ask for the same events again
    const tick = async () => {
      if (busy) return
      busy = true
      try {
        const s = await apiJson<Summary>('/api/flow/summary')
        if (alive) { setSummary(s); setError('') }
        if (!pausedRef.current) {
          const e = await apiJson<{ events: FlowEvent[]; registrations: number }>(`/api/flow/events?after=${after.current}&limit=100`)
          if (alive) setRegistrations(e.registrations)
          if (alive && e.events.length) {
            after.current = e.events[e.events.length - 1].seq
            setEvents((old) => [...e.events.slice().reverse(), ...old].slice(0, 150))
          }
        }
      } catch (err) {
        if (alive) setError(err instanceof Error ? err.message : 'request failed')
      } finally {
        busy = false
      }
    }
    void tick()
    const timer = setInterval(tick, 2000)
    return () => { alive = false; clearInterval(timer) }
  }, [retry])

  const inspect = async (e: FlowEvent) => {
    try { setOpen(await apiJson<EventDetail>(`/api/flow/events/${e.seq}`)) } catch { setOpen(null) }
  }
  const rate = summary ? summary.events_per_s_60.slice(-5).reduce((a, b) => a + b, 0) / 5 : 0
  const unregistered = registrations === 0 ? null : events.filter((e) => !e.registered && e.inspectable).length

  return (
    <>
      <p className="mb-5 max-w-3xl text-sm text-muted">What the local router of this gateway carries right now. Payloads show only for published data, never for raw, control or admin keys.</p>
      {error && (
        <p role="alert" className="mb-3 flex flex-wrap items-center gap-2 text-sm text-critical">
          Could not read the live view: {error} <button onClick={() => setRetry((n) => n + 1)} className={smallButton}>Retry</button>
        </p>
      )}
      {!summary && !error && <p className="mb-3 text-sm text-muted">Loading…</p>}
      {summary && <>
      <div className="relative mb-5 flex flex-wrap overflow-hidden rounded-md border border-zinc-200 bg-white dark:border-white/10 dark:bg-hud-1">
        <Stat label="Events / s (last 5 s)" value={rate.toFixed(1)} />
        <Stat label="Events, last 5 min" value={(summary?.events_5m ?? 0).toLocaleString()} sub={bytesText(summary?.bytes_5m ?? 0)} />
        <Stat label="Distinct keys, 24 h" value={(summary?.distinct_keys_24h ?? 0).toLocaleString()} sub={`${summary?.new_keys_last_hour ?? 0} new in the last hour${summary?.keys_capped ? ' (capped)' : ''}`} />
        <Stat label="Feeds, last 5 min" value={String(summary?.groups.length ?? 0)} />
        <Stat label="Not in the topic catalog" value={unregistered === null ? '–' : String(unregistered)} sub={unregistered === null ? 'no topics registered here yet' : 'of the rows below'} />
      </div>
      <div className="grid gap-5 lg:grid-cols-2">
        <Panel title="Events per second, last 60 s" note={`peak ${Math.max(0, ...(summary?.events_per_s_60 ?? []))}`}><Bars values={summary?.events_per_s_60 ?? []} label="events per second over the last minute" /></Panel>
        <Panel title="Events per 5 s, last 5 min" note={`peak ${Math.max(0, ...(summary?.events_per_5s_300 ?? []))}`}><Bars values={summary?.events_per_5s_300 ?? []} label="events per five seconds over the last five minutes" /></Panel>
      </div>
      </>}
      {summary && <>
      <Panel title="Busiest feeds, last 5 min" note="a feed is the key up to <slot>/efdi/<domain>/<source>/<modality>">
        {summary && summary.groups.length === 0 ? <p className="text-sm text-muted">Nothing has moved yet.</p> : (
          <ul className="space-y-1 text-xs">
            {(summary?.groups ?? []).map((g) => {
              const top = summary!.groups[0].events || 1
              return (
                <li key={g.group} className="flex items-center gap-2">
                  <span className="w-[40%] shrink-0 truncate font-mono text-zinc-600 dark:text-zinc-300" title={g.group}>{g.group}</span>
                  <span className="h-2 rounded bg-[#004990]" style={{ width: `${(g.events / top) * 45}%`, minWidth: 2 }} />
                  <span className="shrink-0 text-muted">{g.events.toLocaleString()} events · {bytesText(g.bytes)}</span>
                </li>
              )
            })}
          </ul>
        )}
      </Panel>
      <Panel title="Edge routers, last 5 min" note="what each listed edge router sent up through this gateway; a listed edge that sent nothing is the signal">
        {!summary || summary.edges.length === 0 ? <p className="text-sm text-muted">No edge routers are listed on the Router settings page.</p> : (
          <ul className="space-y-2 text-xs">
            {summary.edges.map((e) => {
              const ago = e.last_seen ? Math.max(0, Math.round(summary.now - e.last_seen)) : null
              return (
                <li key={e.edge} className="grid items-center gap-x-3 gap-y-1 sm:grid-cols-[minmax(10rem,1.2fr)_1fr_9rem_9rem]">
                  <span className="truncate font-mono" title={e.edge}>{e.edge}</span>
                  <Bars values={e.events_per_5s_300} label={`events per five seconds from ${e.edge}`} small />
                  <span className="text-muted">{e.events.toLocaleString()} events · {bytesText(e.bytes)}</span>
                  <span>{ago === null ? <StatusPill text="nothing heard" tone="warn" /> : ago > 300 ? <StatusPill text={`last ${Math.round(ago / 60)} min ago`} tone="warn" /> : <StatusPill text={`last ${ago} s ago`} tone="ok" />}</span>
                </li>
              )
            })}
          </ul>
        )}
      </Panel>
      </>}
      {open && (
        <Panel title={`Payload · seq ${open.seq}`} note={<button onClick={() => setOpen(null)} className="min-h-6 underline">close</button>}>
          <p className="mb-2 break-all font-mono text-xs">{open.key} · {open.bytes} B · {open.fmt}</p>
          {open.inspectable ? (
            <>
              <pre className="mb-2 max-h-48 overflow-auto whitespace-pre-wrap break-all rounded bg-zinc-50 p-2 font-mono text-xs dark:bg-black/30">{open.text}</pre>
              <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-all rounded bg-zinc-50 p-2 font-mono text-[11px] text-muted dark:bg-black/30">{(open.hex ?? '').replace(/(..)/g, '$1 ')}</pre>
              {open.truncated && <p className="mt-1 text-xs text-muted">Cut at 4 kB.</p>}
            </>
          ) : <p className="text-sm text-muted">This key carries raw, control or admin data: it is counted but its payload is never kept.</p>}
        </Panel>
      )}
      <Panel title="Events" note={
        <span className="flex items-center gap-2">
          showing {events.length} of the latest
          <button onClick={() => setPaused(!paused)} className={smallButton}>{paused ? <Play size={12} /> : <Pause size={12} />}{paused ? 'resume' : 'pause'}</button>
          <button onClick={() => setEvents([])} className={smallButton}><Trash2 size={12} />clear</button>
        </span>}>
        <TableWrap label="Events" className="max-h-[28rem] overflow-auto text-xs">
          <div className="min-w-[36rem]">
          <div className="sticky top-0 grid grid-cols-[6rem_1fr_5rem_5rem_9rem] gap-3 bg-white py-1 text-[10px] uppercase text-muted dark:bg-hud-1"><span>Time (UTC)</span><span>Key</span><span>Format</span><span>Bytes</span><span>Catalog</span></div>
          {events.map((e) => (
            <button key={e.seq} onClick={() => inspect(e)} className="grid min-h-6 w-full grid-cols-[6rem_1fr_5rem_5rem_9rem] gap-3 border-t border-zinc-100 py-1 text-left hover:bg-zinc-50 dark:border-white/5 dark:hover:bg-white/[0.04]">
              <span className="font-mono text-muted">{new Date(e.ts * 1000).toISOString().slice(11, 19)}</span>
              <span className="truncate font-mono" title={e.key}>{e.key}</span>
              <span className="text-muted">{e.fmt}</span>
              <span className="tabular-nums text-muted">{e.bytes}</span>
              <span>{!e.inspectable ? <span className="text-muted">hidden</span> : registrations === 0 ? <span className="text-muted">catalog empty</span> : <StatusPill text={e.registered ? 'registered' : 'not registered'} tone={e.registered ? 'ok' : 'warn'} />}</span>
            </button>
          ))}
          {events.length === 0 && <p className="py-3 text-muted">{error ? 'No events: the live view could not be read.' : 'Waiting for traffic…'}</p>}
          </div>
        </TableWrap>
      </Panel>
    </>
  )
}
