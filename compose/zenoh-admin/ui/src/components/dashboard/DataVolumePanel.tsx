import {Card} from '@/components/ui/card'
import {useState} from 'react'
import {LoadView} from '@/components/ui/load-view'
import {useLoad} from '@/hooks/useLoad'
import {apiJson} from '@/lib/api'
import {StatStrip} from './figures'

interface VolumeSeries { at: string; payload_in: number; payload_out: number; nic_rx: number; nic_tx: number; disk_written: number }
interface VolumeResponse {
  days: number
  series: VolumeSeries[]
  totals_gb: Record<string, number>
  avg_per_day_gb: Record<string, number>
  covered_hours: number
  peak_hour: { at: string; mbit_s: number; rx_mbit_s: number; tx_mbit_s: number } | null
  latest_hour: { at: string; network_mb_per_min: number; payload_mb_per_min: number; disk_mb_per_min: number } | null
  feeds: { feed: string; state: 'learning' | 'idle' | 'ok' | 'low' | 'high' | 'silent'; usual_per_hour: number; last_hour: number | null; this_hour: number; hours_seen: number }[]
}

// Learned, not declared: each feed is judged against its own median hour. LOW and SILENT are faults too, not only HIGH.
const FEED_STATE_NOTE: Record<string, string> = { learning: 'learning (needs 24 h)', idle: 'idle (usually nothing)', ok: 'ok', low: 'LOW', high: 'HIGH', silent: 'SILENT' }
function FeedBands({ feeds }: { feeds: VolumeResponse['feeds'] }) {
  const rows = [...feeds].sort((a, b) => Number(['silent', 'low', 'high'].includes(b.state)) - Number(['silent', 'low', 'high'].includes(a.state)) || a.feed.localeCompare(b.feed))
  if (rows.length === 0) return null
  return (
    <ul className="mt-3 max-h-48 divide-y divide-zinc-200 overflow-auto text-xs dark:divide-white/10">
      {rows.map(f => {
        const bad = ['silent', 'low', 'high'].includes(f.state)
        return (
          <li key={f.feed} className="flex items-center justify-between gap-3 py-1">
            <span className="truncate font-mono text-zinc-700 dark:text-zinc-300">{f.feed}</span>
            <span className={bad ? 'shrink-0 font-semibold text-critical' : 'shrink-0 text-muted'}>
              {FEED_STATE_NOTE[f.state]} · usual {f.usual_per_hour.toLocaleString()}/h · last hour {f.last_hour?.toLocaleString() ?? 'n/a'} · now {f.this_hour.toLocaleString()}
            </span>
          </li>
        )
      })}
    </ul>
  )
}

const VOLUME_DAYS = [1, 7, 30, 90]

// Gigabytes per timeframe: what the ISP link carries (network cards) and what the disks absorb, so both can be sized from measurements.
export function DataVolumePanel() {
  const [days, setDays] = useState(7)
  const { load, reload } = useLoad(() => apiJson<VolumeResponse>(`/api/data-volume?days=${days}`), { key: String(days) })
  const gb = (n?: number) => `${(n ?? 0).toLocaleString(undefined, { maximumFractionDigits: 2 })} GB`
  const net = (r: VolumeSeries) => r.nic_rx + r.nic_tx
  const picker = (
    <select aria-label="Time range" value={days} onChange={e => setDays(Number(e.target.value))} className="rounded border border-zinc-200 bg-transparent px-2 py-0.5 text-xs dark:border-white/10">
      {VOLUME_DAYS.map(d => <option key={d} value={d}>{d === 1 ? 'last 24 h' : `last ${d} days`}</option>)}
    </select>
  )
  return (
    <Card title="Data volume and storage writes" action={picker}>
      <LoadView load={load} onRetry={() => void reload()} isEmpty={d => d.covered_hours === 0} empty="No samples yet. The gateway records one every minute.">{data => {
      const top = Math.max(1, ...data.series.map(net))
      return (
        <>
          <StatStrip stats={[
            { label: 'Network in', value: gb(data.totals_gb.nic_rx) },
            { label: 'Network out', value: gb(data.totals_gb.nic_tx) },
            { label: 'Network now (per minute)', value: data.latest_hour ? `${data.latest_hour.network_mb_per_min} MB/min` : 'n/a' },
            { label: data.covered_hours < 24 ? `Network per day (from ${Math.round(data.covered_hours)} h only)` : 'Network per day (avg)', value: gb((data.avg_per_day_gb.nic_rx ?? 0) + (data.avg_per_day_gb.nic_tx ?? 0)) },
            { label: 'Busiest hour', value: data.peak_hour ? `${data.peak_hour.mbit_s} Mbit/s` : 'n/a' },
            { label: 'Disk writes (per minute)', value: data.latest_hour ? `${data.latest_hour.disk_mb_per_min} MB/min` : 'n/a' },
            { label: data.covered_hours < 24 ? `Disk writes per day (from ${Math.round(data.covered_hours)} h only)` : 'Disk writes per day (avg)', value: gb(data.avg_per_day_gb.disk_written) },
            { label: 'EFDI payload in / out', value: `${gb(data.totals_gb.payload_in)} / ${gb(data.totals_gb.payload_out)}` },
            { label: 'EFDI payload (per minute)', value: data.latest_hour ? `${data.latest_hour.payload_mb_per_min} MB/min` : 'n/a' },
          ]} />
          <ul className="max-h-48 space-y-1 overflow-auto text-xs">
            {data.series.map(r => (
              <li key={r.at} className="flex items-center gap-2">
                <span className="w-28 shrink-0 font-mono text-muted">{r.at}</span>
                <span className="h-2 rounded bg-[#004990]" style={{ width: `${(net(r) / top) * 100}%`, minWidth: 2 }} />
                <span className="shrink-0 text-muted">{gb(net(r) / 1e9)}</span>
              </li>
            ))}
          </ul>
          <FeedBands feeds={data.feeds ?? []} />
          <p className="mt-2 text-xs text-muted">
            Averages cover the {Math.round(data.covered_hours)} hours recorded so far. Network figures are what the cards carried (all traffic on this host, including the VPN overhead); payload is what EFDI itself received and published.
          </p>
        </>
      )
      }}</LoadView>
    </Card>
  )
}

