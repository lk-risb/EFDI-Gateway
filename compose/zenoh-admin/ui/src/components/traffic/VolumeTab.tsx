import { useState } from 'react'
import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'
import type { Load } from '@/lib/load'
import { apiJson } from '@/lib/api'
import { BandwidthPanel, RequirementsPanel } from './panels'
import { Bars, Panel } from './shared'
import { HISTORY_HOURS, type BandwidthView, type History, type RequirementView } from './types'

export function VolumeTab() {
  const [histHours, setHistHours] = useState(24)
  const [histFeed, setHistFeed] = useState('')
  const [bwWindow, setBwWindow] = useState(60)
  const [reqHours, setReqHours] = useState(24)
  const bandwidth = useLoad(() => apiJson<BandwidthView>(`/api/flow/bandwidth?window=${bwWindow}`), { every: 3000, quiet: true, key: String(bwWindow) })
  const requirements = useLoad(() => apiJson<RequirementView>(`/api/flow/requirements?hours=${reqHours}`), { every: 60000, quiet: true, key: String(reqHours) })
  const hourly = useLoad(() => apiJson<History>(`/api/flow/history?hours=${histHours}`), { every: 60000, quiet: true, key: String(histHours) })
  const history = hourly.load.data
  const state = <T,>(one: { load: Load<T>; reload: () => unknown }) => <LoadView load={one.load} onRetry={() => void one.reload()}>{() => null}</LoadView>
  const histFeeds = Object.keys(history?.feeds ?? {})
  const histSeries = history ? (histFeed && history.feeds[histFeed] ? history.feeds[histFeed] : history.hours.map((_, i) => histFeeds.reduce((n, f) => n + history.feeds[f][i], 0))) : []

  return (
    <>
      <BandwidthPanel view={bandwidth.load.data} state={state(bandwidth)} windowS={bwWindow} setWindowS={setBwWindow} />
      <RequirementsPanel view={requirements.load.data} state={state(requirements)} hours={reqHours} setHours={setReqHours} />
      <Panel title="History" note={
        <span className="flex flex-wrap items-center gap-2">
          messages per hour, from the stored hourly counters
          <select aria-label="History period" value={histHours} onChange={(e) => setHistHours(Number(e.target.value))} className="min-h-6 rounded border border-zinc-200 bg-transparent px-2 py-0.5 dark:border-white/10">{HISTORY_HOURS.map((h) => <option key={h} value={h}>{h < 48 ? `last ${h} h` : `last ${h / 24} days`}</option>)}</select>
          <select aria-label="History feed" value={histFeed} onChange={(e) => setHistFeed(e.target.value)} className="min-h-6 max-w-[14rem] rounded border border-zinc-200 bg-transparent px-2 py-0.5 dark:border-white/10"><option value="">all feeds</option>{histFeeds.map((f) => <option key={f} value={f}>{f}</option>)}</select>
        </span>}>
        {state(hourly)}
        {!history ? null : histFeeds.length > 0 ? (
          <>
            <Bars values={histSeries} label="messages per hour" />
            <p className="mt-1 flex justify-between text-[11px] text-muted"><span>{history.hours[0]?.slice(0, 16).replace('T', ' ')} UTC</span><span>peak {Math.max(0, ...histSeries).toLocaleString()} / h · total {histSeries.reduce((a, b) => a + b, 0).toLocaleString()}</span><span>now</span></p>
          </>
        ) : <p className="text-sm text-muted">No hourly history yet; the gateway records it every minute.</p>}
      </Panel>
    </>
  )
}
