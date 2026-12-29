import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'
import { createFileRoute, redirect } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState } from 'react'
import { ChevronsUpDown, Network, Search, Server, Workflow, type LucideIcon } from 'lucide-react'
import { Layout } from '@/components/Layout'
import { PageHeader } from '@/components/PageHeader'
import { StatusPill } from '@/components/StatusPill'
import { TopologyCanvas } from '@/components/TopologyCanvas'
import { TopologyDetails } from '@/components/TopologyDetails'
import { layerOf, nodeLabel, secondaryName, TITLES, type Layer } from '@/components/TopologyMap'
import { useLabels } from '@/store/labels'
import { fetchTopology, type TopologyNode } from '@/lib/topology'
import { cn } from '@/lib/utils'
import { useAuth } from '@/store/auth'

export const Route = createFileRoute('/topology')({
  beforeLoad: () => {
    if (!useAuth.getState().token) throw redirect({ to: '/login' })
  },
  component: TopologyPage,
})

const LAYERS: Layer[] = ['upstream', 'gateway', 'c2', 'edge']
type View = 'device' | 'layers' | 'mesh'
const VIEWS: { id: View; label: string; icon: LucideIcon }[] = [
  { id: 'device', label: 'Device', icon: Server },
  { id: 'layers', label: 'Layers', icon: Workflow },
  { id: 'mesh', label: 'Mesh', icon: Network },
]

// Device picker with search, next to the view tabs (NetBird's peer selector).
function DevicePicker({ nodes, selected, onSelect }: { nodes: TopologyNode[]; selected: TopologyNode | undefined; onSelect: (namespace: string) => void }) {
  const labels = useLabels((s) => s.labels)
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [open])
  const matches = nodes.filter((n) => `${nodeLabel(n, labels)} ${secondaryName(n, labels) ?? ''} ${n.namespace}`.toLowerCase().includes(query.toLowerCase()))
  return (
    <div ref={box} className="relative">
      <button onClick={() => setOpen((v) => !v)} aria-expanded={open} className="flex h-11 w-64 items-center justify-between gap-2 rounded-md border border-zinc-200 bg-white px-3 text-left text-sm dark:border-white/10 dark:bg-hud-1">
        <span className="min-w-0 leading-tight">
          <span className="block truncate text-zinc-900 dark:text-zinc-100">{selected ? nodeLabel(selected, labels) : 'Select a device'}</span>
          {selected && secondaryName(selected, labels) && <span className="block truncate font-mono text-[10px] text-muted">{secondaryName(selected, labels)}</span>}
        </span>
        <ChevronsUpDown size={14} className="shrink-0 text-muted" />
      </button>
      {open && (
        <div className="absolute left-0 top-10 z-20 w-72 rounded-md border border-zinc-200 bg-white p-1 shadow-lg dark:border-white/10 dark:bg-hud-1">
          <label className="flex items-center gap-2 border-b border-zinc-200 px-2 pb-1.5 pt-1 dark:border-white/10">
            <Search size={14} className="text-muted" />
            <input autoFocus aria-label="Search devices" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search devices…" className="w-full bg-transparent text-sm outline-none" />
          </label>
          <ul className="mt-1 max-h-64 overflow-auto">
            {matches.length === 0 && <li className="px-2 py-2 text-xs text-muted">No device matches.</li>}
            {matches.map((n) => (
              <li key={n.namespace}>
                <button onClick={() => { onSelect(n.namespace); setOpen(false); setQuery('') }} className={cn('flex w-full flex-col rounded px-2 py-1.5 text-left hover:bg-zinc-100 dark:hover:bg-white/[0.05]', n.namespace === selected?.namespace && 'bg-zinc-100 dark:bg-white/[0.07]')}>
                  <span className="truncate text-sm text-zinc-900 dark:text-zinc-100">{nodeLabel(n, labels)}</span>
                  <span className="truncate font-mono text-[10px] text-muted">{secondaryName(n, labels) ?? n.namespace}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

function TopologyPage() {
  const map = useLoad(fetchTopology, { every: 5000 })
  const nodes = useMemo(() => map.load.data?.nodes ?? [], [map.load.data])
  const edges = useMemo(() => map.load.data?.transport_edges ?? [], [map.load.data])
  const [selected, setSelected] = useState<string | null>(null)
  const [view, setView] = useState<View>('device')
  const [hidden, setHidden] = useState<Set<Layer>>(new Set())
  const [showTransport, setShowTransport] = useState(true)

  const visible = useMemo(() => nodes.filter((n) => !hidden.has(layerOf(n))), [nodes, hidden])
  const visibleSet = useMemo(() => new Set(visible.map((n) => n.namespace)), [visible])
  const visibleEdges = useMemo(
    () => (showTransport ? edges.filter((e) => visibleSet.has(e.source) && visibleSet.has(e.target)) : []),
    [edges, showTransport, visibleSet],
  )
  // The device view starts on this pod's gateway; a device that disappears (or is filtered out) falls back to it too.
  const home = (nodes.find((n) => layerOf(n) === 'gateway') ?? nodes[0])?.namespace ?? null
  const pickable = view === 'device' ? nodes : visible
  const node = pickable.find((n) => n.namespace === (selected ?? home)) ?? pickable.find((n) => n.namespace === home)
  const showDevice = (namespace: string) => { setSelected(namespace); setView('device') }

  const toggle = (layer: Layer) =>
    setHidden((prev) => {
      const next = new Set(prev)
      if (next.has(layer)) next.delete(layer)
      else next.add(layer)
      return next
    })

  return (
    <Layout>
      <div className="flex h-[calc(100vh-var(--topbar,3.5rem))] flex-col">
        <div className="px-4 pt-3 sm:px-5 [&>div]:mb-3">
          <PageHeader count={map.load.data?.nodes.length} countLabel="routers" actions={map.load.data && <>
            <StatusPill text={`${nodes.filter((n) => n.online && n.healthy).length} healthy`} tone="ok" />
            {nodes.some((n) => n.pending) && <StatusPill text={`${nodes.filter((n) => n.pending).length} pending edge`} tone="neutral" />}
          </>} />
        </div>
        <div className="relative flex min-h-0 flex-1">
        <div className="pointer-events-none absolute left-5 top-5 z-10 flex flex-wrap items-center gap-3 [&>*]:pointer-events-auto">
          <div className="flex rounded-lg border border-zinc-200 bg-white p-1 dark:border-white/10 dark:bg-hud-1" role="group" aria-label="Topology view">
            {VIEWS.map((v) => (
              <button
                key={v.id}
                aria-pressed={view === v.id}
                onClick={() => setView(v.id)}
                className={cn('flex items-center gap-2 rounded-md px-3 py-1.5 text-xs font-medium transition-colors', view === v.id ? 'bg-zinc-100 text-zinc-900 dark:bg-white/10 dark:text-white' : 'text-muted hover:text-zinc-900 dark:hover:text-white')}
              >
                <v.icon size={14} />
                {v.label}
              </button>
            ))}
          </div>
          {view === 'device' ? (
            <DevicePicker nodes={nodes} selected={node} onSelect={showDevice} />
          ) : (
            <div className="flex flex-wrap items-center gap-1.5">
              {LAYERS.map((layer) => (
                <button key={layer} onClick={() => toggle(layer)} aria-pressed={!hidden.has(layer)} className={cn('rounded-full border px-3 py-1 text-xs transition-colors', !hidden.has(layer) ? 'border-accent-ring/50 bg-accent-fill/15 text-zinc-800 dark:text-zinc-100' : 'border-zinc-200 text-muted line-through dark:border-white/10')}>
                  {TITLES[layer]}
                </button>
              ))}
              <button onClick={() => setShowTransport((v) => !v)} aria-pressed={showTransport} className={cn('rounded-full border px-3 py-1 text-xs transition-colors', showTransport ? 'border-accent-ring/50 bg-accent-fill/15 text-zinc-800 dark:text-zinc-100' : 'border-zinc-200 text-muted line-through dark:border-white/10')}>
                Transport links
              </button>
            </div>
          )}
        </div>
        <span className="pointer-events-none absolute right-5 top-5 z-10 rounded-md border border-[#004990] bg-[#004990]/20 px-2 py-1 text-xs font-medium text-link">Beta</span>
        <div className="absolute inset-x-5 top-20 z-10 empty:hidden"><LoadView load={map.load} onRetry={() => void map.reload()}>{() => null}</LoadView></div>
        {map.load.data && <p className="pointer-events-none absolute bottom-4 left-16 z-10 pr-5 text-xs text-muted">{view === 'device' ? '' : `${visible.length} of ${nodes.length} shown · `}drag to pan, wheel to zoom{view === 'device' ? ', click a router to centre on it' : ', click a card to open it in the Device view'}</p>}
          <div className="min-w-0 flex-1">
            {map.load.data && <TopologyCanvas
              nodes={view === 'device' ? nodes : visible}
              transportEdges={view === 'device' ? edges : visibleEdges}
              selected={node ? node.namespace : null}
              mode={view}
              onSelect={showDevice}
            />}
          </div>
          {view === 'device' && node && (
            <div className="absolute inset-y-0 right-0 z-10 w-full max-w-sm shadow-xl lg:static lg:w-[26rem] lg:max-w-none lg:shadow-none">
              <TopologyDetails node={node} nodes={nodes} transportEdges={edges} onSelect={showDevice} onClose={() => setView('layers')} />
            </div>
          )}
        </div>
      </div>
    </Layout>
  )
}
