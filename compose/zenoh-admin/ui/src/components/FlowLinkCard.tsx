import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'
import {useAuth} from '@/store/auth'
import {apiJson} from '@/lib/api'
import {layerOf} from '@/components/TopologyMap'
import { bytesText, rateText } from '@/lib/linkFlow'
import type {TopologyNode} from '@/lib/topology'

interface EdgeFlow { edge: string; events: number; bytes: number; last_seen: number | null; events_per_5s_300: number[] }
interface FeedCounters { frames_in?: number; bytes_in?: number; frames_out?: number; bytes_out?: number }
interface FleetRow { target: string; age_s: number | null; traffic: Record<string, FeedCounters> }
interface FlowSummary { now: number; events_5m: number; bytes_5m: number; events_per_s_60: number[]; edges: EdgeFlow[] }

/** Live data on the link: for an edge router, what it has sent up through this gateway; for the gateway, everything its router carries.
 *  Counted from the keys on the gateway's own router (edge routers are send-only, so everything under an edge's namespace came from it); links the gateway
 *  does not terminate (upstream) are not attributed. Admin-only endpoints. */
export function FlowLinkCard({ node }: { node: TopologyNode }) {
  const layer = layerOf(node)
  const role = useAuth((s) => s.role)
  const admin = role === 'admin' || role === 'superadmin'
  const mine = layer === 'edge' || layer === 'gateway'
  const summary = useLoad(async () => (admin && mine ? apiJson<FlowSummary>('/api/flow/summary') : null), { every: 5000, quiet: true, key: `${layer} ${node.namespace}` })
  const routers = useLoad(async () => (admin && layer === 'edge' ? apiJson<{ routers: FleetRow[] }>('/api/fleet/routers') : null), { every: 30000, quiet: true, key: `${layer} ${node.namespace}` })
  const flow = summary.load.data ?? null
  const row = routers.load.data?.routers.find((x) => x.target.toLowerCase() === node.namespace.toLowerCase()) ?? null
  const link = node.link && (layer === 'edge' || layer === 'upstream') ? (
    <Row title="Transport link (this gateway's socket, TLS included)" value={`↑ ${rateText(node.link.sent_per_s)} · ↓ ${rateText(node.link.received_per_s)}`} sub={`${bytesText(node.link.sent)} sent to it · ${bytesText(node.link.received)} received from it, since the connection was made`} />
  ) : null
  if (layer === 'upstream') return link
  if (!flow) {
    if (!mine) return link
    if (!admin) return <>{link}<p className="text-sm text-muted">Live traffic needs an admin account.</p></>
    return <>{link}<LoadView load={summary.load} onRetry={() => void summary.reload()}>{() => null}</LoadView></>
  }
  if (layer === 'gateway') {
    const now = flow.events_per_s_60.slice(-5).reduce((a, b) => a + b, 0) / 5
    return <Row title="Live data through this gateway" value={`${now.toFixed(1)} events/s`} sub={`${flow.events_5m.toLocaleString()} events · ${bytesText(flow.bytes_5m)} in the last 5 minutes`} />
  }
  const edge = flow.edges.find((e) => e.edge.toLowerCase() === node.namespace.toLowerCase())
  if (!edge) return <>{link}<Row title="Live data from this edge router" value="not listed" sub="This router is not on the Router settings page's Edge routers list, so its traffic is not attributed to it." /></>
  const ago = edge.last_seen ? Math.round(flow.now - edge.last_seen) : null
  const top = Math.max(1, ...edge.events_per_5s_300)
  const own = Object.entries(row?.traffic ?? {})
  const received = own.reduce((n, [, c]) => n + (c.frames_in ?? 0), 0)
  const published = own.reduce((n, [, c]) => n + (c.frames_out ?? 0), 0)
  return (
    <div className="space-y-2">
    {link}
    {routers.load.error && <LoadView load={routers.load} onRetry={() => void routers.reload()}>{() => null}</LoadView>}
    <div className="rounded-md border border-zinc-200 p-3 dark:border-white/10">
      <p className="text-[11px] uppercase tracking-wider text-muted">Live data from this edge router (up through this gateway)</p>
      <p className="mt-1 font-mono text-lg text-zinc-900 dark:text-zinc-100">{ago === null ? 'nothing heard' : ago > 300 ? `silent for ${Math.round(ago / 60)} min` : `last data ${ago} s ago`}</p>
      <div className="mt-2 flex h-8 items-end gap-px" role="img" aria-label="events per five seconds, last five minutes">
        {edge.events_per_5s_300.map((v, i) => <div key={i} title={String(v)} className="flex-1 rounded-sm bg-[#004990]" style={{ height: `${Math.max(v > 0 ? 8 : 0, (v / top) * 100)}%` }} />)}
      </div>
      <p className="mt-1 text-[11px] text-muted">{edge.events.toLocaleString()} events · {bytesText(edge.bytes)} in the last 5 minutes</p>
    </div>
    {row && own.length > 0 && (
      <div className="rounded-md border border-zinc-200 p-3 dark:border-white/10">
        <p className="text-[11px] uppercase tracking-wider text-muted">The edge router's own counters (from its status{row.age_s !== null ? `, ${Math.round(row.age_s / 60)} min old` : ''}, since its services started)</p>
        <p className="mt-1 font-mono text-lg text-zinc-900 dark:text-zinc-100">{received.toLocaleString()} received · {published.toLocaleString()} published</p>
        <p className="mt-1 text-[11px] text-muted">{received >= published ? `${(received - published).toLocaleString()} received but not published (filtered or dropped on the router)` : 'published more than it received (translation fans one message out to several)'}. It counts the router's own ingest, even while its link to the gateway is down.</p>
        <ul className="mt-2 space-y-0.5 text-[11px] text-muted">
          {own.slice(0, 6).map(([name, c]) => <li key={name} className="flex justify-between gap-2"><span className="truncate font-mono">{name}</span><span>{(c.frames_in ?? 0).toLocaleString()} in · {(c.frames_out ?? 0).toLocaleString()} out</span></li>)}
        </ul>
      </div>
    )}
    </div>
  )
}

function Row({ title, value, sub }: { title: string; value: string; sub: string }) {
  return (
    <div className="rounded-md border border-zinc-200 p-3 dark:border-white/10">
      <p className="text-[11px] uppercase tracking-wider text-muted">{title}</p>
      <p className="mt-1 font-mono text-lg text-zinc-900 dark:text-zinc-100">{value}</p>
      <p className="mt-1 text-[11px] text-muted">{sub}</p>
    </div>
  )
}
