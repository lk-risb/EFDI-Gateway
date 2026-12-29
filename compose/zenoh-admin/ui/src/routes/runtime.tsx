import { LoadView } from '@/components/ui/load-view'
import { Button } from '@/components/ui/button'
import { useLoad } from '@/hooks/useLoad'
import {Card} from '@/components/ui/card'
import {createFileRoute, redirect} from '@tanstack/react-router'
import {useMemo, useState} from 'react'
import {Layout} from '@/components/Layout'
import {PageHeader} from '@/components/PageHeader'
import {IntegrationSettings} from '@/components/IntegrationSettings'
import { Tabs } from '@/components/ui/tabs'
import {apiJson, errorMessage} from '@/lib/api'
import {notify} from '@/lib/notify'
import {useAuth} from '@/store/auth'
import {useUiSettings} from '@/store/ui'
import {Activity, FileText, Play, RefreshCw, Search, Square,} from 'lucide-react'

export const Route = createFileRoute('/runtime')({
  beforeLoad: () => {
    const { token, role } = useAuth.getState()
    if (!token) throw redirect({ to: '/login' })
    if (role !== 'admin' && role !== 'superadmin') throw redirect({ to: '/' })
  },
  component: RuntimePage,
})

type ConfigValue = string | { configured: boolean }
type RuntimeData = {
  services: ServiceState[]
  selected_services: string[]
  config: Record<string, ConfigValue>
  editable_keys: string[]
  env_file: string
  control_port: number
}
type ServiceDetails = {
  tracks?: number
  successful_requests?: number
  unauthorized_requests?: number
  last_successful_request?: string | null
  last_unauthorized_request?: string | null
  seconds_since_last_success?: number | null
  reason?: string
}
type ServiceState = {
  name: string
  running: boolean
  status: string
  pid: number | null
  details?: ServiceDetails
}
type CatalogItem = {
  name: string
  group: string
  description: string
  // Which file backs the service, and its role derived from that path. A name
  // alone cannot say whether an entry owns an external connection (bridge),
  // decodes an already-published format (protocol), or writes out to a C2
  // system (layer) — and some names share one script with different arguments.
  source?: string
  kind?: 'bridge' | 'protocol' | 'layer' | 'infrastructure'
}

const KIND_STYLE: Record<string, string> = {
  bridge: 'text-sky-800 dark:text-sky-400 border-sky-500/40',
  protocol: 'text-violet-800 dark:text-violet-400 border-violet-500/40',
  layer: 'text-warning border-amber-500/40',
  infrastructure: 'text-muted border-zinc-500/40',
}

// Runtime list reads outward along the data path: layers (what reaches C2)
// first, then the protocols that decode, then the bridges that ingest, and the
// router/control agent last — they are the substrate, not integrations you toggle.
const KIND_RANK: Record<string, number> = { layer: 0, protocol: 1, bridge: 2, infrastructure: 3 }

function servicePresentation(state: ServiceState | undefined, selected: boolean) {
  if (state?.status === 'auth-failed') return { label: 'HQ auth failed', text: 'text-critical', dot: 'bg-red-500' }
  if (state?.status === 'client-stale') return { label: 'HQ pull stale', text: 'text-critical', dot: 'bg-red-500' }
  if (state?.status === 'waiting-for-client') return { label: 'no HQ pulls', text: 'text-warning', dot: 'bg-amber-400' }
  if (state?.status === 'health-unavailable') return { label: 'health unavailable', text: 'text-warning', dot: 'bg-amber-400' }
  if (state?.status === 'client-connected') return { label: 'HQ connected', text: 'text-nominal', dot: 'bg-emerald-400' }
  if (state?.running) return { label: 'running', text: 'text-nominal', dot: 'bg-emerald-400' }
  if (state?.status === 'needs-config') return { label: 'needs config', text: 'text-warning', dot: 'bg-amber-400' }
  if (state?.status === 'crashed') return { label: 'crashed', text: 'text-critical', dot: 'bg-red-500' }
  if (selected) return { label: 'stopped', text: 'text-warning', dot: 'bg-amber-400' }
  return { label: 'not selected', text: 'text-muted', dot: 'bg-zinc-400 dark:bg-zinc-700' }
}

function serviceTelemetry(state: ServiceState | undefined) {
  const details = state?.details
  if (!details) return ''
  const parts: string[] = []
  // Name the missing setting instead of leaving a service that cannot start
  // looking like one that merely happens to be down.
  if (state?.status === 'needs-config' && details.reason) parts.push(details.reason)
  if (details.tracks !== undefined) parts.push(`${details.tracks} tracks`)
  if (state?.status === 'waiting-for-client') parts.push('no successful HQ pulls')
  if (state?.status === 'auth-failed') parts.push(`${details.unauthorized_requests ?? 0} rejected pulls`)
  if ((state?.status === 'client-connected' || state?.status === 'client-stale') && details.seconds_since_last_success != null) {
    parts.push(`last HQ pull ${Math.round(details.seconds_since_last_success)}s ago`)
  }
  return parts.length ? ` · ${parts.join(' · ')}` : ''
}


function RuntimePage() {
  const { role } = useAuth()
  const canWrite = role === 'superadmin'
  const [filter, setFilter] = useState('')
  const [group, setGroup] = useState('All')
  const [kind, setKind] = useState('All')
  const [openLogs, setOpenLogs] = useState<string | null>(null)
  const [logLines, setLogLines] = useState<string[]>([])
  const [busy, setBusy] = useState<string | null>(null)
  const [selectionBusy, setSelectionBusy] = useState<string | null>(null)
  const rowAnimations = useUiSettings((s) => s.rowAnimations)
  const denseRows = useUiSettings((s) => s.denseRows)
  const refreshIntervalMs = useUiSettings((s) => s.refreshIntervalMs)

  const { load: polled, reload } = useLoad(async () => {
    const [runtime, catalog] = await Promise.all([
      apiJson<RuntimeData>('/api/runtime'),
      apiJson<{ services: CatalogItem[] }>('/api/runtime/catalog'),
    ])
    return { runtime, catalog: catalog.services }
  }, { every: refreshIntervalMs })
  const runtime = polled.data?.runtime ?? null
  const catalog = useMemo(() => polled.data?.catalog ?? [], [polled.data])

  // Runtime Control lists only integrations an operator manages. The router,
  // the control agent and the cert-renewer are the substrate the pod runs ON —
  // you never toggle them from here, and stopping one severs your own control —
  // so they are dropped entirely rather than shown as inert rows.
  const managed = useMemo(() => catalog.filter(item => item.kind !== 'infrastructure'), [catalog])
  const groups = useMemo(() => ['All', ...Array.from(new Set(managed.map(item => item.group)))], [managed])
  // Architectural role, independent of the business grouping above: a C2
  // integration cares whether a service ingests (bridge), decodes (protocol),
  // or writes out to a C2 system (layer).
  const kinds = useMemo(() => {
    const present = new Set(managed.map(item => item.kind).filter(Boolean) as string[])
    return ['All', 'bridge', 'protocol', 'layer'].filter(k => k === 'All' || present.has(k))
  }, [managed])
  const filtered = managed.filter(item =>
    (group === 'All' || item.group === group) &&
    (kind === 'All' || item.kind === kind) &&
    (!filter || `${item.name} ${item.description} ${item.source ?? ''}`.toLowerCase().includes(filter.toLowerCase()))
  ).sort((a, b) => {
    const ra = KIND_RANK[a.kind ?? 'bridge'] ?? 2
    const rb = KIND_RANK[b.kind ?? 'bridge'] ?? 2
    return ra - rb || a.name.localeCompare(b.name)
  })
  const runningCount = runtime?.services.filter(service => service.running).length ?? 0
  const configuredCount = Object.keys(runtime?.config ?? {}).length
  const selectedServices = useMemo(() => new Set(runtime?.selected_services ?? []), [runtime?.selected_services])
  const selectedList = runtime?.selected_services ?? []


  async function serviceAction(name: string, action: 'start' | 'stop' | 'restart') {
    if (!canWrite) return
    setBusy(`${name}:${action}`)
    try {
      await apiJson(`/api/runtime/services/${name}/${action}`, { method: 'POST' })
      notify.success(`${name} ${action} requested`)
      await reload()
    } catch (e) { notify.error(errorMessage(e)) } finally { setBusy(null) }
  }

  async function updateSelection(name: string, selected: boolean) {
    if (!canWrite) return
    setSelectionBusy(name)
    try {
      const current = new Set(runtime?.selected_services ?? [])
      if (selected) current.add(name)
      else current.delete(name)
      await apiJson('/api/runtime/selection', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ selected_services: Array.from(current) }),
      })
      notify.success('Saved launcher selection')
      await reload()
    } catch (e) {
      notify.error(errorMessage(e))
    } finally {
      setSelectionBusy(null)
    }
  }

  async function showLogs(name: string) {
    if (openLogs === name) { setOpenLogs(null); return }
    try {
      const data = await apiJson<{ lines: string[] }>(`/api/runtime/logs/${name}`)
      setLogLines(data.lines); setOpenLogs(name)
    } catch (e) { notify.error(errorMessage(e)) }
  }




  return (
    <Layout>
      <div className="p-6">
        <PageHeader actions={<Button onClick={() => void reload()}><RefreshCw size={14} /> Reload</Button>} />
        {!canWrite && <div className="mb-5 rounded-md border border-yellow-500/30 bg-yellow-500/10 px-4 py-3 text-xs text-warning">Read-only view. A superadmin is required to change settings or control processes.</div>}

        <Tabs label="Runtime Control sections" tabs={[
          { id: 'services', label: 'Services', content: <>
        <div className="mb-5 empty:hidden"><LoadView load={polled} onRetry={reload}>{() => null}</LoadView></div>
        {runtime && <Card>
            <div className="mb-4 flex flex-wrap items-start justify-between gap-3 border-b border-zinc-200 pb-4 dark:border-white/10"><div><h2 className="flex items-center gap-2 text-base font-semibold text-zinc-900 dark:text-zinc-100"><Activity size={16} className="text-link" /> Bridge and layer control</h2><p className="mt-1 text-xs text-muted">{runningCount} of {runtime.services.length} services run. A ticked service starts again at the next launch.</p></div><div className="relative"><Search size={14} className="absolute left-2.5 top-2.5 text-muted" /><input value={filter} onChange={e => setFilter(e.target.value)} aria-label="Filter services" placeholder="Filter" className="w-32 rounded-md border border-zinc-300 bg-zinc-100 py-2 pl-8 pr-2 text-xs dark:border-white/10 dark:bg-hud-2" /></div></div>
            <div className="mb-4 flex gap-1 overflow-x-auto pb-1">{groups.map(item => <button key={item} onClick={() => setGroup(item)} className={`min-h-6 whitespace-nowrap rounded-full border px-2.5 py-1 text-[10px] ${group === item ? 'border-accent-ring bg-accent-ring/10 text-link' : 'border-zinc-300 text-muted dark:border-zinc-700'}`}>{item}</button>)}</div>
            <div className="mb-4 flex items-center gap-1 overflow-x-auto pb-1"><span className="shrink-0 text-[10px] uppercase tracking-wider text-muted">Role</span>{kinds.map(item => <button key={item} onClick={() => setKind(item)} className={`min-h-6 whitespace-nowrap rounded-full border px-2.5 py-1 text-[10px] ${kind === item ? 'border-accent-ring bg-accent-ring/10 text-link' : 'border-zinc-300 text-muted dark:border-zinc-700'}`}>{item}</button>)}</div>
            <div className={`-mx-2 divide-y divide-zinc-200/60 dark:divide-white/[0.05] ${denseRows ? 'text-[11px]' : ''}`}>
              {filtered.length === 0 && <p className="px-3 py-3 text-xs text-muted">{managed.length ? 'No service matches the filter.' : 'The control agent lists no service. Check that it runs on this gateway.'}</p>}
              {filtered.map((item, index) => {
                const state = runtime?.services.find(service => service.name === item.name)
                const action = busy?.startsWith(`${item.name}:`) ? busy.split(':')[1] : null
                const selected = selectedServices.has(item.name)
                const presentation = servicePresentation(state, selected)
                // Set only while the service genuinely cannot start. A running
                // service is never blocked, whatever its configuration says.
                const blockedReason = !state?.running && state?.status === 'needs-config'
                  ? (state.details?.reason || 'required configuration is missing')
                  : ''
                return (
                  <div
                    key={item.name}
                    className={`group relative px-3 ${denseRows ? 'py-2.5' : 'py-3'} transition-colors hover:bg-black/[0.02] dark:hover:bg-white/[0.03] ${rowAnimations ? '' : ''}`}
                    style={{ animationDelay: rowAnimations ? `${Math.min(index, 16) * 18}ms` : undefined }}
                  >
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                      <label className="flex size-6 shrink-0 items-center justify-center">
                      <input
                        type="checkbox"
                        aria-label={`Start ${item.name} at the next launch`}
                        checked={selected || item.kind === 'infrastructure'}
                        // Infrastructure is always in the launch set and cannot be
                        // deselected — dropping the router or control agent from the
                        // next launch is another way to lose control of the pod.
                        disabled={!canWrite || selectionBusy === item.name || item.kind === 'infrastructure'}
                        onChange={e => updateSelection(item.name, e.target.checked)}
                        className="h-4 w-4 rounded-md border-zinc-400 bg-transparent accent-accent-fill focus:ring-accent-ring disabled:opacity-30 dark:border-zinc-600"
                      />
                      </label>
                      <span className={`h-2 w-2 shrink-0 rounded-full ${presentation.dot}`} />
                      <div className="min-w-[12rem] flex-1">
                        <div className="flex items-center gap-1.5">
                          <p className="truncate text-sm font-semibold text-zinc-900 dark:text-zinc-100">{item.name}</p>
                          {item.kind && (
                            <span className={`shrink-0 rounded-md px-1.5 py-0.5 text-[9px] font-medium uppercase tracking-wide ${KIND_STYLE[item.kind] ?? KIND_STYLE.infrastructure}`}>
                              {item.kind}
                            </span>
                          )}
                        </div>
                        <p className="mt-0.5 truncate text-xs text-muted">
                          {item.description}{state?.pid ? ` · PID ${state.pid}` : ''}{serviceTelemetry(state)}
                        </p>
                        {item.source && (
                          <p className="truncate font-mono text-[10px] text-muted" title={item.source}>
                            {item.source}
                          </p>
                        )}
                      </div>
                      <div className="ml-auto flex items-center gap-1">
                        <span className={`mr-2 text-right text-[10px] uppercase tracking-wide sm:tracking-[0.18em] ${presentation.text}`}>{presentation.label}</span>
                        <button aria-label={blockedReason ? `Cannot start ${item.name}: ${blockedReason}` : `Start ${item.name}`} title={blockedReason ? `Cannot start — ${blockedReason}` : 'Start'} disabled={!canWrite || !!action || state?.running || !!blockedReason} onClick={() => serviceAction(item.name, 'start')} className="flex size-7 shrink-0 items-center justify-center rounded-md text-muted transition hover:bg-emerald-500/10 hover:text-nominal disabled:opacity-30"><Play size={13} /></button>
                        <button aria-label={`Stop ${item.name}`} title={item.kind === 'infrastructure' ? 'Infrastructure cannot be stopped from here' : 'Stop'} disabled={!canWrite || !!action || !state?.running || item.kind === 'infrastructure'} onClick={() => serviceAction(item.name, 'stop')} className="flex size-7 shrink-0 items-center justify-center rounded-md text-muted transition hover:bg-red-500/10 hover:text-critical disabled:opacity-30"><Square size={12} /></button>
                        <button aria-label={blockedReason ? `Cannot restart ${item.name}: ${blockedReason}` : `Restart ${item.name}`} title={blockedReason ? `Cannot restart — ${blockedReason}` : 'Restart'} disabled={!canWrite || !!action || item.name === 'admin-control' || !!blockedReason} onClick={() => serviceAction(item.name, 'restart')} className="flex size-7 shrink-0 items-center justify-center rounded-md text-muted transition hover:bg-accent-ring/10 hover:text-link disabled:opacity-30"><RefreshCw size={13} className={action === 'restart' ? 'animate-spin' : ''} /></button>
                        <button aria-label={`Show logs of ${item.name}`} title="Show logs" onClick={() => showLogs(item.name)} className="flex size-7 shrink-0 items-center justify-center rounded-md text-muted transition hover:bg-zinc-200 dark:hover:bg-white/10"><FileText size={13} /></button>
                      </div>
                    </div>
                    {openLogs === item.name && <pre tabIndex={0} aria-label={`Log of ${item.name}`} className="relative z-10 mt-2 max-h-40 overflow-auto rounded-md bg-zinc-950 p-2 font-mono text-[10px] leading-4 text-zinc-300">{logLines.join('\n') || 'No log output yet.'}</pre>}
                  </div>
                )
              })}
            </div>
          </Card>}
        {runtime && <details className="mt-5">
          <summary className="min-h-6 w-fit cursor-pointer py-1 text-sm text-link">Launcher details</summary>
          <div className="mt-3">
        {runtime && <div className="mb-5 grid grid-cols-2 gap-3 lg:grid-cols-5">
          {[['CONTROL AGENT', `127.0.0.1:${runtime.control_port}`], ['RUNNING SERVICES', `${runningCount}/${runtime.services.length}`], ['SAVED SETTINGS', `${configuredCount}`], ['SAVED SELECTION', `${selectedList.length}`], ['CONFIG FILE', runtime.env_file]].map(([label, value]) => <Card key={label} className="p-5"><span className="hud-label text-[10px] text-muted">{label}</span><p className="mt-2 truncate text-xl font-semibold tracking-tight text-zinc-900 dark:text-zinc-100" title={value}>{value}</p></Card>)}
        </div>}
        {selectedList.length > 0 && <Card className="mb-5 p-4"><div className="mb-2 flex items-center justify-between"><span className="hud-label text-[11px] font-semibold text-zinc-600 dark:text-zinc-300">Saved selection</span><span className="text-[10px] text-muted">Restored automatically on the next launcher run</span></div><div className="flex flex-wrap gap-2">{selectedList.map(name => <span key={name} className="rounded-full border border-zinc-300 bg-zinc-100 px-2.5 py-1 font-mono text-[10px] text-zinc-700 dark:border-white/10 dark:bg-hud-2 dark:text-zinc-300">{name}</span>)}</div></Card>}

          </div>
        </details>}
          </> },
          { id: 'integrations', label: 'Integrations', content: <IntegrationSettings /> },
        ]} />
      </div>
    </Layout>
  )
}
