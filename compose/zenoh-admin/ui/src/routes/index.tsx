import { createFileRoute, Link, redirect, useNavigate } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import { Activity, CheckCircle2, Clock, Cpu, HardDrive, MemoryStick, Network, OctagonAlert, TriangleAlert } from 'lucide-react'
import { Layout } from '@/components/Layout'
import { PageHeader } from '@/components/PageHeader'
import { TopologyMap } from '@/components/TopologyMap'
import { DataVolumePanel } from '@/components/dashboard/DataVolumePanel'
import { DataVolumeTable, PeerList, TopicTree, type DataStatsSnapshot, type PeerInfo } from '@/components/dashboard/details'
import { formatBytes, StatStrip } from '@/components/dashboard/figures'
import { VulnPanel, type VulnReport } from '@/components/dashboard/VulnPanel'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'
import { apiJson, errorMessage } from '@/lib/api'
import { attention, type AttentionInput, type Item } from '@/lib/attention'
import type { Load } from '@/lib/load'
import { notify } from '@/lib/notify'
import { fetchTopology } from '@/lib/topology'
import { useAuth } from '@/store/auth'

export const Route = createFileRoute('/')({
  beforeLoad: () => {
    const { token } = useAuth.getState()
    if (!token) throw redirect({ to: '/login' })
  },
  component: DashboardPage,
})

interface StatusData {
  connected: boolean
  router_zid: string | null
  endpoint: string
  admin_space_reachable: boolean
  subscriber_count: number
  subscribers: string[]
  queryable_count: number
  queryables: string[]
  storages: string[]
  peer_count: number
  peers: PeerInfo[]
}
interface Health {
  services: { name: string; status: string; health: string }[]
  system: {
    cpu_percent: number | null; mem_used_mb: number; mem_total_mb: number; disk_used_gb: number; disk_total_gb: number; uptime_seconds: number
    load_avg: [number, number, number]; net_rx_bytes_per_sec: number | null; net_tx_bytes_per_sec: number | null
    certs: { name: string; expires_at: string; days_remaining: number }[]
  }
}
interface DataStats {
  ingress: Record<string, DataStatsSnapshot>
  egress: Record<string, DataStatsSnapshot>
  ingress_bytes_total: number
  ingress_frames_total: number
  egress_bytes_total: number
  egress_frames_total: number
  missed?: AttentionInput['missed']
}

function formatUptime(seconds: number): string {
  const days = Math.floor(seconds / 86400)
  const hours = Math.floor((seconds % 86400) / 3600)
  const mins = Math.floor((seconds % 3600) / 60)
  if (days > 0) return `${days}d ${hours}h`
  if (hours > 0) return `${hours}h ${mins}m`
  return `${mins}m`
}

function formatBytesPerSec(bytes: number | null): string {
  if (bytes === null) return 'n/a'
  if (bytes < 1024) return `${bytes.toFixed(0)}\u00a0B/s`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)}\u00a0KB/s`
  return `${(bytes / (1024 * 1024)).toFixed(1)}\u00a0MB/s`
}

const spaced = (value: string) => value.replace(/_/g, ' ')

function NeedsAttention({ items, checking, onDetails }: { items: Item[]; checking: boolean; onDetails: () => void }) {
  const row = 'flex min-h-6 items-start gap-2 px-4 py-2.5 text-sm'
  return (
    <section aria-label="Needs attention" className="hud-glass mb-4 border border-zinc-200 dark:border-white/10">
      <h2 className="border-b border-zinc-200 px-4 py-2.5 text-sm font-semibold dark:border-white/10">Needs attention</h2>
      {items.length === 0 ? (
        <p className={row}>
          {checking ? <span className="text-muted">Checking…</span> : <><CheckCircle2 size={16} className="mt-0.5 shrink-0 text-nominal" aria-hidden="true" /> All good</>}
        </p>
      ) : (
        <ul className="divide-y divide-zinc-200 dark:divide-white/10">
          {items.map((item) => {
            const Icon = item.level === 'bad' ? OctagonAlert : TriangleAlert
            const body = <><Icon size={16} className={`mt-0.5 shrink-0 ${item.level === 'bad' ? 'text-critical' : 'text-warning'}`} aria-hidden="true" /><span className="min-w-0 break-words underline-offset-2 group-hover:underline">{item.text}</span></>
            const link = `group ${row} hover:bg-zinc-100 dark:hover:bg-white/5`
            return (
              <li key={item.text}>
                {item.to.startsWith('#')
                  ? <a href={item.to} className={link} onClick={item.to === '#details' ? onDetails : undefined}>{body}</a>
                  : <Link to={item.to} className={link}>{body}</Link>}
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}

function DashboardPage() {
  const navigate = useNavigate()
  const role = useAuth((s) => s.role) ?? 'readonly'
  const admin = role === 'admin' || role === 'superadmin'
  const poll = { every: 5000, quiet: true }
  const status = useLoad(() => apiJson<StatusData>('/api/status'), poll)
  const health = useLoad(() => apiJson<Health>('/api/health'), poll)
  const runtime = useLoad(() => apiJson<NonNullable<AttentionInput['runtime']>>('/api/runtime'), poll)
  const topology = useLoad(fetchTopology, poll)
  const stats = useLoad(() => apiJson<DataStats>('/api/data-stats'), poll)
  const vulns = useLoad(() => apiJson<VulnReport>('/api/vulns'), poll)
  const pki = useLoad(() => apiJson<{ policy_signer?: { days_left: number | null } }>('/api/pki/status'), poll)
  // The fleet is for admins: a readonly account would only collect refusals.
  const pending = useLoad(async () => (admin ? apiJson<NonNullable<AttentionInput['pending']>>('/api/fleet/pending') : undefined), { ...poll, key: role })
  const routers = useLoad(async () => (admin ? (await apiJson<{ routers: NonNullable<AttentionInput['routers']> }>('/api/fleet/routers')).routers : undefined), { ...poll, key: role })
  const [details, setDetails] = useState(false)

  const sources: [string, Load<unknown>][] = [
    ['service states', health.load], ['router topology', topology.load], ['router status', status.load], ['service list', runtime.load],
    ['data statistics', stats.load], ['vulnerability report', vulns.load], ['certificate status', pki.load],
    ['waiting edge routers', pending.load], ['edge router states', routers.load],
  ]
  const failures = sources.filter(([, l]) => l.error).map(([what, l]) => ({ what, since: l.updatedAt === null ? null : l.updatedAt / 1000 }))
  const failing = failures.length > 0
  useEffect(() => {
    if (failing) notify.error('Some dashboard checks fail. See the list under Needs attention.')
  }, [failing])

  const system = health.load.data?.system
  const disk = system ? (system.disk_used_gb / system.disk_total_gb) * 100 : 0
  const items = attention({
    status: status.load.data ?? undefined, disk,
    role, failures, now: Date.now() / 1000,
    services: health.load.data?.services, certs: health.load.data?.system.certs, runtime: runtime.load.data ?? undefined,
    signerDays: pki.load.data?.policy_signer?.days_left, pending: pending.load.data ?? undefined, routers: routers.load.data ?? undefined,
    vulns: vulns.load.data ?? undefined, missed: stats.load.data?.missed,
  })

  async function scanNow() {
    try {
      await apiJson('/api/vulns/scan', { method: 'POST' })
      notify.success('Scan started')
      void vulns.reload()
    } catch (e) { notify.error(errorMessage(e)) }
  }

  const zenoh = status.load.data
  const data = stats.load.data

  return (
    <Layout>
      <div className="p-4 md:p-5">
        <PageHeader />

        <NeedsAttention items={items} checking={sources.some(([, l]) => l.updatedAt === null && !l.error)} onDetails={() => setDetails(true)} />

        {(system || !health.load.error) && (
          <StatStrip
            loading={system ? 0 : 6}
            stats={system ? [
              { icon: Cpu, label: 'CPU', value: system.cpu_percent !== null ? `${system.cpu_percent}%` : 'n/a' },
              { icon: MemoryStick, label: 'RAM', value: `${(system.mem_used_mb / 1024).toFixed(1)} / ${(system.mem_total_mb / 1024).toFixed(1)} GB` },
              { icon: HardDrive, label: 'Disk', value: `${system.disk_used_gb.toFixed(1)} / ${system.disk_total_gb.toFixed(1)} GB`, tone: disk >= 95 ? 'critical' : disk >= 85 ? 'warn' : 'ok' },
              { icon: Clock, label: 'Uptime', value: formatUptime(system.uptime_seconds) },
              { icon: Activity, label: 'Load avg', value: system.load_avg.map((n) => n.toFixed(2)).join(' / ') },
              { icon: Network, label: 'Network', value: `↓${formatBytesPerSec(system.net_rx_bytes_per_sec)} ↑${formatBytesPerSec(system.net_tx_bytes_per_sec)}` },
            ] : undefined}
          />
        )}

        <div className="mb-4 grid gap-4 lg:grid-cols-3">
          <Card id="services" title="Services" flush>
            <LoadView load={health.load} onRetry={() => void health.reload()} isEmpty={(h) => h.services.length === 0} empty="No services reported.">
              {(h) => (
                <ul className="max-h-72 divide-y divide-zinc-200 overflow-auto dark:divide-white/10">
                  {h.services.map((service) => {
                    const bad = service.status !== 'running' || service.health === 'unhealthy'
                    const waiting = !bad && service.health === 'starting'
                    const word = service.status !== 'running' ? spaced(service.status) : service.health === 'unhealthy' || waiting ? service.health : 'running'
                    return (
                      <li key={service.name} className="flex items-center gap-2.5 px-4 py-2 text-sm">
                        <span className={`size-2 shrink-0 rounded-full ${bad ? 'bg-red-500' : waiting ? 'bg-amber-500' : 'bg-green-500'}`} />
                        <span className="min-w-0 flex-1 break-words">{service.name}</span>
                        <span className={`text-xs ${bad ? 'text-critical' : waiting ? 'text-warning' : 'text-nominal'}`}>{word}</span>
                      </li>
                    )
                  })}
                </ul>
              )}
            </LoadView>
          </Card>
          <Card title="Router topology" className="lg:col-span-2"
            action={<Button variant="link" size="sm" onClick={() => navigate({ to: '/topology' })}>Open topology</Button>}>
            <LoadView load={topology.load} onRetry={() => void topology.reload()}>
              {(t) => <TopologyMap nodes={t.nodes} transportEdges={t.transport_edges} compact onSelect={() => navigate({ to: '/topology' })} />}
            </LoadView>
          </Card>
        </div>

        <div className="mb-4">
          {vulns.load.data ? <VulnPanel report={vulns.load.data} canScan={admin} onScan={scanNow} /> : (
            <Card id="vulnerabilities" title="Vulnerabilities" flush>
              <LoadView load={vulns.load} onRetry={() => void vulns.reload()}>{() => null}</LoadView>
            </Card>
          )}
        </div>

        <details id="details" open={details} onToggle={(e) => setDetails(e.currentTarget.open)} className="hud-glass border border-zinc-200 dark:border-white/10">
          <summary className="min-h-6 cursor-pointer px-4 py-2.5 text-sm font-semibold">Details: router, subscriptions, data volume</summary>
          <div className="space-y-4 border-t border-zinc-200 p-4 dark:border-white/10">
            <LoadView load={status.load} onRetry={() => void status.reload()}>
              {(s) => (
                <StatStrip stats={[
                  { label: 'Zenoh router', value: s.connected ? 'connected' : 'disconnected', tone: s.connected ? 'ok' : 'critical' },
                  { label: 'Router ID', value: s.router_zid ?? 'not known' },
                  { label: 'Endpoint', value: s.endpoint },
                  { label: 'Router admin data', value: s.admin_space_reachable ? 'reachable' : 'unreachable', tone: s.admin_space_reachable ? 'ok' : 'warn' },
                  { label: 'Subscriptions', value: String(s.subscriber_count) },
                  { label: 'Query handlers', value: String(s.queryable_count) },
                  { label: 'Storages', value: String(s.storages.length) },
                  { label: 'Connected routers', value: String(s.peer_count) },
                ]} />
              )}
            </LoadView>
            {zenoh && (
              <div className="grid gap-4 lg:grid-cols-3">
                <TopicTree label="Subscribing to" items={zenoh.subscribers} />
                <TopicTree label="Answering queries for" items={zenoh.queryables} />
                <PeerList peers={zenoh.peers} />
              </div>
            )}
            <DataVolumePanel />
            {data && (Object.keys(data.ingress).length > 0 || Object.keys(data.egress).length > 0) && (
              <>
                <StatStrip stats={[
                  { label: 'Ingress (ASTERIX etc.)', value: formatBytes(data.ingress_bytes_total) },
                  { label: 'Ingress frames', value: data.ingress_frames_total.toLocaleString() },
                  { label: 'Egress (translated)', value: formatBytes(data.egress_bytes_total) },
                  { label: 'Egress messages', value: data.egress_frames_total.toLocaleString() },
                ]} />
                <div className="grid gap-4 lg:grid-cols-2">
                  <DataVolumeTable label="By protocol (received)" snapshots={data.ingress} />
                  <DataVolumeTable label="By view (translated and published)" snapshots={data.egress} />
                </div>
              </>
            )}
          </div>
        </details>
      </div>
    </Layout>
  )
}
