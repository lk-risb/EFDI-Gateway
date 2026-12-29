import {useLayoutEffect, useMemo, useRef, useState} from 'react'
import { useLabels } from '@/store/labels'
import { meshLayout } from '@/components/topologyMesh'
import {Crosshair, Network, Router as RouterIcon, Server} from 'lucide-react'
import { linkFlow, rateText } from '@/lib/linkFlow'
import type {TopologyNode, TopologyTransportEdge} from '@/lib/topology'

// Layered, left-to-right map: fixed columns, nodes stacked vertically inside a column,
// links drawn as cubic curves from the side of one card that faces the other. The layout is just a few columns, so no
// dependency is needed. The data runs left to right: the upstream
// routers the gateway dials, the gateway with the C2 systems (TAK, SitaWare) stacked above it (they are fed by the gateway, not downstream of it), then the edge routers that dial in.
export type Layer = 'edge' | 'gateway' | 'upstream' | 'c2'

const COLUMNS: Layer[][] = [['upstream'], ['c2', 'gateway'], ['edge']]
export const TITLES: Record<Layer, string> = {
  edge: 'Edge routers',
  gateway: 'Gateway',
  upstream: 'Upstream routers',
  c2: 'C2 systems',
}
export const ICONS = { edge: RouterIcon, gateway: Network, upstream: Server, c2: Crosshair }

export const NODE_W = 262
export const NODE_H = 68
const COL_GAP = 130
const ROW_GAP = 16
const HEADER = 0
export const PAD = 14
const LIVE = '#0e9f6e'

export function layerOf(node: TopologyNode): Layer {
  if (node.layer) return node.layer
  if (node.role === 'c2') return 'c2'
  if (node.role === 'hq' && node.reported !== false) return 'gateway'
  return node.reported === false ? 'upstream' : 'edge'
}

export function statusColor(node: TopologyNode): string {
  if (node.pending) return '#a1a1aa'
  if (!node.online) return '#ef4444'
  if (!node.healthy) return '#f59e0b'
  return '#22c55e'
}

/** NetBird DNS name of the machine, when known. */
export function dnsName(node: TopologyNode): string | null {
  return node.host ? node.host + (node.host_port ? `:${node.host_port}` : '') : null
}

/** The big name: the one we set up, else the C2 title, else the DNS name / a generic one. */
export function nodeLabel(node: TopologyNode, labels: Record<string, string> = {}): string {
  if (labels[node.namespace]) return labels[node.namespace]
  if (node.c2) return node.c2.title
  if (node.role === 'hq' && node.reported !== false) return 'Gateway'
  return dnsName(node) ?? node.namespace.replace(/^router:/, 'Router ')
}

/** The small line under the name: the DNS name, unless it is already the name shown. */
export function secondaryName(node: TopologyNode, labels: Record<string, string> = {}): string | null {
  if (node.c2 && node.hostname) return node.hostname      // the machine's name on top; its address goes in the status line
  const dns = dnsName(node)
  return dns && dns !== nodeLabel(node, labels) ? dns : null
}

const PENDING_TEXT: Record<string, string> = {
  listed: 'pending · listed, no contact yet',
  issued: 'pending · certificate issued',
  in_transit: 'pending · on its way',
  delivered: 'pending · delivered, waiting for contact',
}

export function subtitle(node: TopologyNode): string {
  if (node.pending) return PENDING_TEXT[node.pending] ?? 'pending'
  if (node.c2) return `${node.hostname && node.host ? node.host : 'C2'} · ${node.online ? 'connected' : 'not running'}`
  if (node.behind) return `${node.online ? (node.healthy ? 'online' : 'degraded') : 'offline'} · through ${node.behind}`
  if (node.reported === false) return 'observed peer'
  if (node.role === 'hq') return 'organization router'
  return node.online ? (node.healthy ? 'online' : 'degraded') : 'offline'
}

const clip = (text: string, max: number) => (text.length > max ? `${text.slice(0, max - 1)}…` : text)

export interface Placed {
  node: TopologyNode
  x: number
  y: number
}

// A column with more cards than this wraps into side-by-side sub-columns, so 60+ upstream routers stay readable when the map is fitted.
const MAX_ROWS = 12
const SUB_GAP = 24

export function layout(nodes: TopologyNode[]) {
  const groups = new Map<number, TopologyNode[]>()
  for (const node of nodes) {
    const column = COLUMNS.findIndex(layers => layers.includes(layerOf(node)))
    groups.set(column, [...(groups.get(column) ?? []), node])
  }
  const used = COLUMNS.map((_, index) => index).filter(index => groups.has(index))
  const tallest = Math.min(MAX_ROWS, Math.max(1, ...used.map(index => groups.get(index)!.length)))
  const fullHeight = tallest * (NODE_H + ROW_GAP) - ROW_GAP
  const placed: Placed[] = []
  const titles: { x: number; text: string }[] = []
  let left = 0
  used.forEach(column => {
    const members = [...groups.get(column)!].sort(
      (a, b) => COLUMNS[column].indexOf(layerOf(a)) - COLUMNS[column].indexOf(layerOf(b)) || nodeLabel(a).localeCompare(nodeLabel(b)),
    )
    const subs = Math.ceil(members.length / MAX_ROWS)
    const rows = Math.ceil(members.length / subs)
    const blockHeight = rows * (NODE_H + ROW_GAP) - ROW_GAP
    const top = HEADER + (fullHeight - blockHeight) / 2
    members.forEach((node, index) => {
      placed.push({ node, x: left + Math.floor(index / rows) * (NODE_W + SUB_GAP), y: top + (index % rows) * (NODE_H + ROW_GAP) })
    })
    titles.push({ x: left, text: COLUMNS[column].filter(layer => members.some(node => layerOf(node) === layer)).map(layer => TITLES[layer]).join(' · ') })
    left += subs * NODE_W + (subs - 1) * SUB_GAP + COL_GAP
  })
  // Links between cards of one column arc out to the right of them; leave room so the compact view does not cut the arcs off.
  const width = Math.max(NODE_W, left - COL_GAP) + 40
  return { placed, titles, mesh: false, width, height: HEADER + fullHeight }
}

/** Cubic curve from the side of `a` that faces `b` to the side of `b` that faces `a` (same column: an arc on the right side). */
export function curve(a: Placed, b: Placed): string {
  const ay = a.y + NODE_H / 2
  const by = b.y + NODE_H / 2
  if (a.x === b.x) {
    const x = a.x + NODE_W
    return `M ${x} ${ay} C ${x + 46} ${ay}, ${x + 46} ${by}, ${x} ${by}`
  }
  const leftToRight = a.x < b.x
  const sx = leftToRight ? a.x + NODE_W : a.x
  const tx = leftToRight ? b.x : b.x + NODE_W
  const half = (tx - sx) / 2
  return `M ${sx} ${ay} C ${sx + half} ${ay}, ${tx - half} ${by}, ${tx} ${by}`
}

/** Straight link between two cards, from the edge of one to the edge of the other (mesh layout). */
export function line(a: Placed, b: Placed): string {
  const ax = a.x + NODE_W / 2, ay = a.y + NODE_H / 2
  const bx = b.x + NODE_W / 2, by = b.y + NODE_H / 2
  const dx = bx - ax, dy = by - ay
  const t = Math.min(dx === 0 ? Infinity : NODE_W / 2 / Math.abs(dx), dy === 0 ? Infinity : NODE_H / 2 / Math.abs(dy))
  const edgeAt = (cx: number, cy: number, sign: 1 | -1) => `${cx + dx * t * sign} ${cy + dy * t * sign}`
  return `M ${edgeAt(ax, ay, 1)} L ${edgeAt(bx, by, -1)}`
}

export interface TopologyDrawing {
  drawing: ReturnType<typeof layout>
  byNamespace: Map<string, Placed>
}

export function useTopologyDrawing(nodes: TopologyNode[], mesh?: { transportEdges: TopologyTransportEdge[] }): TopologyDrawing {
  const edges = mesh?.transportEdges
  const drawing = useMemo(() => (edges ? meshLayout(nodes, edges) : layout(nodes)), [nodes, edges])
  const byNamespace = useMemo(() => new Map(drawing.placed.map(item => [item.node.namespace, item])), [drawing])
  return { drawing, byNamespace }
}

/** Link label: an opaque 4 px-radius plate in the canvas colour (so links pass behind the text), 12 px text,
 *  the plate measured from the rendered text plus 6 px each side (a fixed width per character left a gap in our font). */
function EdgeLabel({ text, x, y, angle, opacity }: { text: string; x: number; y: number; angle: number; opacity: number }) {
  const ref = useRef<SVGTextElement>(null)
  const [width, setWidth] = useState(text.length * 7)
  useLayoutEffect(() => {
    if (ref.current) setWidth(ref.current.getComputedTextLength())
  }, [text])
  return (
    <g transform={`translate(${x},${y}) rotate(${angle})`} opacity={opacity} className="pointer-events-none select-none">
      <rect x={-(width + 12) / 2} y={-9} width={width + 12} height={18} rx={4} className="fill-zinc-50 dark:fill-hud-0" />
      <text ref={ref} textAnchor="middle" dominantBaseline="central" fontSize={12} className="fill-zinc-700 dark:fill-green-50">{text}</text>
    </g>
  )
}

/** One device card: icon tile, the name we set up, the DNS name, a status line and a status dot. */
export function NodeCard({
  node,
  x,
  y,
  labels,
  selected = false,
  dimmed = false,
  onSelect,
}: {
  node: TopologyNode
  x: number
  y: number
  labels: Record<string, string>
  selected?: boolean
  dimmed?: boolean
  onSelect?: (namespace: string) => void
}) {
  const Icon = ICONS[layerOf(node)]
  return (
    <g
      data-topology-node=""
      transform={`translate(${x},${y})`}
      className={onSelect ? 'cursor-pointer' : undefined}
      opacity={dimmed ? 0.3 : node.pending ? 0.7 : 1}
      onClick={() => onSelect?.(node.namespace)}
      {...(onSelect && {
        role: 'button', tabIndex: 0, 'aria-label': `${nodeLabel(node, labels)}, ${subtitle(node)}`,
        onKeyDown: (e: React.KeyboardEvent) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onSelect(node.namespace) } },
      })}
    >
      <title>{`${nodeLabel(node, labels)} (${node.host ?? node.namespace}) — ${subtitle(node)}`}</title>
      <rect
        width={NODE_W}
        height={NODE_H}
        rx={10}
        className={selected ? 'topology-node-surface-selected' : 'topology-node-surface'}
        stroke={selected ? '#2dd4bf' : 'currentColor'}
        strokeWidth={selected ? 2 : 1}
        strokeDasharray={node.pending ? '5 4' : undefined}
        style={selected ? undefined : { color: 'rgb(63 63 70 / 0.6)' }}
      />
      <rect x={12} y={(NODE_H - 36) / 2} width={36} height={36} rx={8} className="fill-zinc-200 dark:fill-white/10" />
      <Icon x={20} y={(NODE_H - 20) / 2} width={20} height={20} className="text-zinc-600 dark:text-zinc-300" />
      <circle cx={14} cy={NODE_H / 2 + 15} r={4.5} fill={statusColor(node)} className="stroke-white dark:stroke-zinc-900" strokeWidth={1.5} />
      <text x={58} y={22} className="fill-zinc-800 dark:fill-zinc-100" fontSize={14} fontWeight={600} dominantBaseline="middle">
        {clip(nodeLabel(node, labels), 22)}
      </text>
      <text x={58} y={39} className="fill-zinc-500" fontSize={10} fontFamily="JetBrains Mono, monospace" dominantBaseline="middle">
        {clip(secondaryName(node, labels) ?? node.namespace.replace(/^router:/, ''), 34)}
      </text>
      <text x={58} y={54} className="fill-zinc-500" fontSize={9.5} dominantBaseline="middle">
        {subtitle(node)}
      </text>
    </g>
  )
}

/** The cards and links of the map, drawn inside an <svg> the caller owns (so a canvas can pan and zoom it).
 *  With `highlight`, selecting a card dims everything that is not connected to it and draws its links in the accent colour. */
export function TopologyLayers({
  drawing,
  byNamespace,
  transportEdges = [],
  selected,
  onSelect,
  highlight = false,
}: TopologyDrawing & {
  transportEdges?: TopologyTransportEdge[]
  selected?: string | null
  onSelect?: (namespace: string) => void
  highlight?: boolean
}) {
  const labels = useLabels((s) => s.labels)
  const logical = drawing.placed.flatMap(item => {
    const parent = item.node.parent_namespace ? byNamespace.get(item.node.parent_namespace) : undefined
    return parent ? [{ key: `${parent.node.namespace}>${item.node.namespace}`, a: parent.node.namespace, b: item.node.namespace, d: (drawing.mesh ? line : curve)(parent, item) }] : []
  })
  const observed = transportEdges.flatMap(edge => {
    const source = byNamespace.get(edge.source)
    const target = byNamespace.get(edge.target)
    return source && target ? [{ edge, flow: linkFlow(source.node, target.node), d: (drawing.mesh ? line : curve)(source, target) }] : []
  })

  const focusing = highlight && !!selected
  const related = new Set<string>()
  if (focusing && selected) {
    related.add(selected)
    for (const l of logical) if (l.a === selected || l.b === selected) { related.add(l.a); related.add(l.b) }
    for (const { edge } of observed) if (edge.source === selected || edge.target === selected) { related.add(edge.source); related.add(edge.target) }
  }
  const touches = (a: string, b: string) => !focusing || a === selected || b === selected

  return (
    <g transform={`translate(${PAD},${PAD})`}>
      {logical.map(link => (
        <path
          key={link.key}
          d={link.d}
          fill="none"
          stroke={focusing && touches(link.a, link.b) ? LIVE : 'currentColor'}
          strokeWidth={focusing && touches(link.a, link.b) ? 2 : 1.5}
          opacity={touches(link.a, link.b) ? 1 : 0.25}
          className={focusing && touches(link.a, link.b) ? undefined : 'text-zinc-300 dark:text-white/15'}
        />
      ))}
      {observed.map(({ edge, flow, d }) => (
        <path
          key={`${edge.source}~${edge.target}`}
          d={d}
          fill="none"
          stroke={LIVE}
          strokeWidth={touches(edge.source, edge.target) ? 2.5 : 2}
          strokeDasharray="5 5"
          opacity={touches(edge.source, edge.target) ? 1 : 0.2}
          className={flow ? 'topology-edge-live' : undefined}
          style={flow && !flow.towardsTarget ? { animationDirection: 'reverse' } : undefined}
        >
          <title>{`Observed Zenoh transport link${edge.protocols.length ? ` (${edge.protocols.join(', ')})` : ''}${flow ? `: the gateway sends ${rateText(flow.out)}, receives ${rateText(flow.in)}` : ''}`}</title>
        </path>
      ))}
      {drawing.mesh && observed.map(({ edge }) => {
        const a = byNamespace.get(edge.source)!
        const b = byNamespace.get(edge.target)!
        const text = `${edge.protocols.join('/').toUpperCase()}${edge.ports?.length ? `:${edge.ports.join('/')}` : ''}`
        if (!text) return null
        const dx = b.x - a.x
        const dy = b.y - a.y
        let angle = (Math.atan2(dy, dx) * 180) / Math.PI
        if (angle > 90 || angle < -90) angle -= 180   // keep the text upright
        return (
          <EdgeLabel
            key={`label-${edge.source}~${edge.target}`}
            text={text}
            x={a.x + NODE_W / 2 + dx / 2}
            y={a.y + NODE_H / 2 + dy / 2}
            angle={angle}
            opacity={touches(edge.source, edge.target) ? 1 : 0.35}
          />
        )
      })}
      {drawing.placed.map(({ node, x, y }) => (
        <NodeCard
          key={node.namespace}
          node={node}
          x={x}
          y={y}
          labels={labels}
          selected={selected === node.namespace}
          dimmed={focusing && !related.has(node.namespace)}
          onSelect={onSelect}
        />
      ))}
    </g>
  )
}

export function TopologyMap({
  nodes,
  onSelect,
  selected,
  transportEdges = [],
  compact = false,
}: {
  nodes: TopologyNode[]
  onSelect?: (namespace: string) => void
  selected?: string | null
  transportEdges?: TopologyTransportEdge[]
  compact?: boolean
}) {
  const view = useTopologyDrawing(nodes)

  if (nodes.length === 0) {
    return <p className="text-sm text-muted">No routers discovered yet.</p>
  }

  return (
    <div
      className="overflow-auto hud-glass border border-zinc-200 dark:border-white/10"
      style={{ maxHeight: compact ? undefined : 640 }}
    >
      <svg
        width={compact ? '100%' : view.drawing.width + PAD * 2}
        height={compact ? undefined : view.drawing.height + PAD * 2}
        viewBox={compact ? `0 0 ${view.drawing.width + PAD * 2} ${view.drawing.height + PAD * 2}` : undefined}
        // Compact (dashboard): never enlarge past real size and never crop. Without the width cap a map of two columns
        // was blown up to the width of the panel, and the panel's height limit then cut the cards off.
        style={compact ? { maxWidth: view.drawing.width + PAD * 2, maxHeight: 280, display: 'block', margin: '0 auto' } : undefined}
        className={compact ? undefined : 'min-w-full'}
        role="group"
        aria-label="Router topology, the upstream routers on the left to the edge routers and C2 systems on the right"
      >
        <TopologyLayers {...view} transportEdges={transportEdges} selected={selected} onSelect={onSelect} />
      </svg>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-zinc-200 px-3 py-2 text-[10px] text-muted dark:border-white/10">
        <span className="flex items-center gap-1.5"><span className="inline-block size-2 rounded-full bg-green-500" /> Connected</span>
        <span className="flex items-center gap-1.5"><span className="inline-block size-2 rounded-full bg-amber-500" /> Degraded / timing out</span>
        <span className="flex items-center gap-1.5"><span className="inline-block size-2 rounded-full bg-red-500" /> Disconnected</span>
        <span className="flex items-center gap-1.5"><span className="inline-block w-5 border-t border-zinc-400 dark:border-white/30" /> Logical parent</span>
        {transportEdges.length > 0 && (
          <span className="flex items-center gap-1.5"><span className="inline-block w-5 border-t-2 border-dashed" style={{ borderColor: LIVE }} /> Observed transport</span>
        )}
      </div>
    </div>
  )
}
