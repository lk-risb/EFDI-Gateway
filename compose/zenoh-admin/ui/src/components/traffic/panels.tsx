import { TableWrap } from '@/components/ui/table'
import { Panel, Stat } from './shared'
import {
  BANDWIDTH_WINDOWS, KIND_TEXT, REQUIREMENT_HOURS, choice, kbitText, msText,
  type BandwidthView, type LatencyView, type PeersView, type RequirementView,
} from './types'

export function LatencyPanel({ view, state }: { view: LatencyView | null; state: React.ReactNode }) {
  const budget = view?.budget_ms ?? 2000
  const rows = view?.stages ?? []
  return (
    <Panel title="Latency per stage, last 5 min" note={`doctrine: target identification to command execution about ${msText(budget)}`}>
      {state}
      {!view ? null : rows.length === 0 ? <p className="text-sm text-muted">No stage has reported yet. Stages appear as data moves (a router that stamps its samples, a decoder, a C2 layer).</p> : (
        <TableWrap label="Latency stages">
          <table className="w-full min-w-[34rem] text-xs">
            <thead><tr className="text-left text-[10px] uppercase text-muted"><th className="py-1 pr-3">stage</th><th className="pr-3 text-right">median</th><th className="pr-3 text-right">95th</th><th className="pr-3 text-right">worst</th><th className="pr-3 text-right">samples</th><th>against the budget (95th)</th></tr></thead>
            <tbody>
              {rows.map((r) => {
                const share = Math.min(100, (r.p95_ms / budget) * 100)
                const tone = r.kind === 'outside' ? 'bg-zinc-400' : r.p95_ms > budget ? 'bg-red-600' : r.p95_ms > budget / 4 ? 'bg-amber-500' : 'bg-[#004990]'
                return (
                  <tr key={r.stage} className="border-t border-zinc-100 dark:border-white/5" title={KIND_TEXT[r.kind] ?? ''}>
                    <td className="max-w-[26rem] truncate py-1 pr-3 font-mono text-zinc-600 dark:text-zinc-300">{r.stage}</td>
                    <td className="pr-3 text-right tabular-nums">{msText(r.p50_ms)}</td>
                    <td className="pr-3 text-right tabular-nums font-semibold">{msText(r.p95_ms)}</td>
                    <td className="pr-3 text-right tabular-nums text-muted">{msText(r.max_ms)}</td>
                    <td className="pr-3 text-right tabular-nums text-muted">{r.n.toLocaleString()}</td>
                    <td className="w-[22%]"><div className="h-2 rounded bg-zinc-100 dark:bg-white/10"><div className={`h-2 rounded ${tone}`} style={{ width: `${Math.max(share, 1)}%` }} /></div></td>
                  </tr>
                )
              })}
            </tbody>
          </table>
          <ul className="mt-3 space-y-0.5 text-[11px] text-muted">
            {Object.entries(KIND_TEXT).filter(([k]) => rows.some((r) => r.kind === k)).map(([k, t]) => <li key={k}><span className="font-mono">{k}:</span> {t}</li>)}
            <li>A stage that is fast says nothing about waits outside it: SitaWare fetches our feed on its own interval (see <span className="font-mono">layer:sitaware_layer/fetch-interval</span>); TAK is pushed at once.</li>
          </ul>
        </TableWrap>
      )}
    </Panel>
  )
}

export function PeersPanel({ view, state }: { view: PeersView | null; state: React.ReactNode }) {
  const rows = view?.peers ?? []
  const refused = Object.entries(view?.refused ?? {})
  return (
    <Panel title="Peer feeds" note={!view ? undefined : view.report_age_s == null ? 'no report yet' : `report ${Math.round(view.report_age_s)} s old · limit ${view.max_peers}`}>
      {state}
      {!view ? null : rows.length === 0 ? <p className="text-sm text-muted">No peer has sent anything yet. A peer appears here the first time data under its own key reaches this gateway (relay-bridge).</p> : (
        <TableWrap label="Peer feeds">
          <table className="w-full min-w-[34rem] text-xs">
            <thead><tr className="text-left text-[10px] uppercase text-muted"><th className="py-1 pr-3">peer</th><th className="pr-3 text-right">samples</th><th className="pr-3 text-right">MB</th><th className="pr-3 text-right">undecoded</th><th className="pr-3">kinds</th><th className="text-right">last</th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.name} className="border-t border-zinc-100 dark:border-white/5">
                  <td className="py-1 pr-3 font-mono text-zinc-600 dark:text-zinc-300">{r.name}</td>
                  <td className="pr-3 text-right tabular-nums">{r.samples.toLocaleString()}</td>
                  <td className="pr-3 text-right tabular-nums">{(r.bytes / 1e6).toFixed(1)}</td>
                  <td className={`pr-3 text-right tabular-nums ${r.undecoded > 0 ? 'font-semibold text-warning' : 'text-muted'}`}>{r.undecoded.toLocaleString()}</td>
                  <td className="pr-3 font-mono text-muted">{Object.entries(r.kinds).map(([k, n]) => `${k} ${n}`).join(' · ')}</td>
                  <td className="text-right tabular-nums text-muted">{r.seen_s_ago == null ? '' : `${Math.round(r.seen_s_ago)} s`}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-2 text-[11px] text-muted">Undecoded data is kept on the router (<span className="font-mono">raw/other</span> or an ASTERIX category with no decoder), never dropped: a peer that sends a format nobody reads yet shows up here.</p>
        </TableWrap>
      )}
      {refused.length > 0 && <p className="mt-2 text-xs font-semibold text-critical">Over the peer limit, not relayed: {refused.map(([n, c]) => `${n} (${c})`).join(', ')}</p>}
    </Panel>
  )
}

export function BandwidthPanel({ view, state, windowS, setWindowS }: { view: BandwidthView | null; state: React.ReactNode; windowS: number; setWindowS: (n: number) => void }) {
  return (
    <Panel title="Bandwidth per feed" note={
      <span>payload sizes (framing adds 10-20 %) · window{' '}
        {BANDWIDTH_WINDOWS.map((w) => <button key={w} aria-pressed={w === windowS} onClick={() => setWindowS(w)} className={`${choice} ${w === windowS ? 'font-semibold' : ''}`}>{w < 60 ? `${w} s` : `${w / 60} min`}</button>)}
      </span>}>
      {state}
      {!view ? null : view.feeds.length === 0 ? <p className="text-sm text-muted">Nothing has moved yet.</p> : (
        <TableWrap label="Feeds">
          <table className="w-full min-w-[34rem] text-xs">
            <thead><tr className="text-left text-[10px] uppercase text-muted"><th className="py-1 pr-3">feed</th><th className="pr-3 text-right">msgs/s</th><th className="pr-3 text-right">average</th><th className="pr-3 text-right">busiest second</th><th>busiest topics</th></tr></thead>
            <tbody>
              <tr className="border-t border-zinc-100 font-semibold dark:border-white/5"><td className="py-1 pr-3">all feeds</td><td className="pr-3 text-right tabular-nums">{view.total.msgs_s}</td><td className="pr-3 text-right tabular-nums">{kbitText(view.total.kbit_s)}</td><td className="pr-3 text-right tabular-nums">{kbitText(view.total.peak_kbit_s)}</td><td /></tr>
              {view.feeds.slice(0, 40).map((f) => (
                <tr key={f.feed} className="border-t border-zinc-100 align-top dark:border-white/5">
                  <td className="max-w-[24rem] truncate py-1 pr-3 font-mono text-zinc-600 dark:text-zinc-300" title={f.feed}>{f.feed}</td>
                  <td className="pr-3 text-right tabular-nums">{f.msgs_s}</td>
                  <td className="pr-3 text-right tabular-nums">{kbitText(f.kbit_s)}</td>
                  <td className="pr-3 text-right tabular-nums text-muted">{kbitText(f.peak_kbit_s)}</td>
                  <td className="text-muted">{f.topics.slice(0, 3).map((t) => <div key={t.key} className="truncate font-mono" title={t.key}>{kbitText(t.kbit_s)} · {t.key.slice(f.feed.length + 1)}</div>)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </TableWrap>
      )}
    </Panel>
  )
}

export function RequirementsPanel({ view, state, hours, setHours }: { view: RequirementView | null; state: React.ReactNode; hours: number; setHours: (n: number) => void }) {
  return (
    <Panel title="Network requirement" note={
      <span>from the stored hours, payload only · look-back{' '}
        {REQUIREMENT_HOURS.map((h) => <button key={h} aria-pressed={h === hours} onClick={() => setHours(h)} className={`${choice} ${h === hours ? 'font-semibold' : ''}`}>{h < 48 ? `${h} h` : `${h / 24} d`}</button>)}
      </span>}>
      {state}
      {!view ? null : view.feeds.length === 0 ? <p className="text-sm text-muted">No hours stored yet: the first figures appear a minute after the first traffic.</p> : (
        <>
          <div className="mb-3 flex flex-wrap border border-zinc-200 dark:border-white/10">
            <Stat label="average" value={kbitText(view.total.avg_kbit_s)} sub={`${view.total.gb_per_day} GB per day`} />
            <Stat label="sum of busiest hours" value={kbitText(view.total.busiest_hour_kbit_s)} sub="plan the link for this + 20 %" />
            <Stat label="sum of busiest seconds" value={kbitText(view.total.sum_of_peaks_kbit_s)} sub="worst case, never all at once" />
          </div>
          <TableWrap label="Network requirement by feed">
            <table className="w-full min-w-[34rem] text-xs">
              <thead><tr className="text-left text-[10px] uppercase text-muted"><th className="py-1 pr-3">feed</th><th className="pr-3 text-right">msgs/s</th><th className="pr-3 text-right">average</th><th className="pr-3 text-right">busiest hour</th><th className="pr-3 text-right">busiest second</th><th className="text-right">GB/day</th></tr></thead>
              <tbody>
                {view.feeds.slice(0, 40).map((f) => (
                  <tr key={f.feed} className="border-t border-zinc-100 dark:border-white/5">
                    <td className="max-w-[24rem] truncate py-1 pr-3 font-mono text-zinc-600 dark:text-zinc-300" title={f.feed}>{f.feed}</td>
                    <td className="pr-3 text-right tabular-nums">{f.msgs_s}</td>
                    <td className="pr-3 text-right tabular-nums">{kbitText(f.avg_kbit_s)}</td>
                    <td className="pr-3 text-right tabular-nums">{kbitText(f.busiest_hour_kbit_s)}</td>
                    <td className="pr-3 text-right tabular-nums text-muted">{kbitText(f.peak_kbit_s)}</td>
                    <td className="text-right tabular-nums">{f.gb_per_day}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableWrap>
        </>
      )}
    </Panel>
  )
}
