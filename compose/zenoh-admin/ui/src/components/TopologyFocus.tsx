import { NODE_H, NODE_W, NodeCard, PAD } from '@/components/TopologyMap'
import { useLabels } from '@/store/labels'
import type { TopologyNode, TopologyTransportEdge } from '@/lib/topology'

// The view a click on a device opens: the device on the left, one pill per
// connection in the middle, the router or system at the other end on the right. Clicking an end card re-centres on it.
const PILL_W = 176
const PILL_H = 40
const GAP = 70
const ROW_GAP = 16
const LIVE = '#0e9f6e'

export interface Connection {
  peer: TopologyNode
  kind: 'Parent' | 'Downstream' | 'Dials' | 'Dialled by'
  detail: string
}

export function connectionsOf(node: TopologyNode, nodes: TopologyNode[], transportEdges: TopologyTransportEdge[]): Connection[] {
  const byNamespace = new Map(nodes.map((n) => [n.namespace, n]))
  const out: Connection[] = []
  const parent = node.parent_namespace ? byNamespace.get(node.parent_namespace) : undefined
  if (parent) out.push({ peer: parent, kind: 'Parent', detail: 'logical parent' })
  for (const child of nodes.filter((n) => n.parent_namespace === node.namespace)) out.push({ peer: child, kind: 'Downstream', detail: 'logical child' })
  for (const edge of transportEdges) {
    const other = edge.source === node.namespace ? edge.target : edge.target === node.namespace ? edge.source : null
    const peer = other ? byNamespace.get(other) : undefined
    if (peer) out.push({ peer, kind: edge.source === node.namespace ? 'Dials' : 'Dialled by', detail: edge.protocols.join(', ') || 'transport' })
  }
  return out
}

export function focusLayout(connections: Connection[]) {
  const rows = Math.max(1, connections.length)
  const height = rows * (NODE_H + ROW_GAP) - ROW_GAP
  const midX = NODE_W + GAP
  const peerX = midX + PILL_W + GAP
  return {
    height,
    width: peerX + NODE_W,
    midX,
    peerX,
    centerY: (height - NODE_H) / 2,
    rowY: (i: number) => i * (NODE_H + ROW_GAP),
  }
}

function link(x1: number, y1: number, x2: number, y2: number) {
  const half = (x2 - x1) / 2
  return `M ${x1} ${y1} C ${x1 + half} ${y1}, ${x2 - half} ${y2}, ${x2} ${y2}`
}

export function TopologyFocus({
  node,
  connections,
  onSelect,
}: {
  node: TopologyNode
  connections: Connection[]
  onSelect: (namespace: string) => void
}) {
  const labels = useLabels((s) => s.labels)
  const l = focusLayout(connections)
  const mid = (i: number) => l.rowY(i) + (NODE_H - PILL_H) / 2
  return (
    <g transform={`translate(${PAD},${PAD})`}>
      {connections.map((c, i) => (
        <g key={`${c.kind}${c.peer.namespace}${i}`}>
          <path d={link(NODE_W, l.centerY + NODE_H / 2, l.midX, mid(i) + PILL_H / 2)} fill="none" stroke={LIVE} strokeWidth={2} strokeDasharray="5 5" className="topology-edge-live" />
          <path d={link(l.midX + PILL_W, mid(i) + PILL_H / 2, l.peerX, l.rowY(i) + NODE_H / 2)} fill="none" stroke={LIVE} strokeWidth={2} strokeDasharray="5 5" className="topology-edge-live" />
          <g transform={`translate(${l.midX},${mid(i)})`}>
            <rect width={PILL_W} height={PILL_H} rx={PILL_H / 2} className="topology-node-surface" stroke="currentColor" style={{ color: 'rgb(63 63 70 / 0.6)' }} />
            <circle cx={16} cy={PILL_H / 2} r={3.5} fill={LIVE} />
            <text x={28} y={PILL_H / 2} dominantBaseline="middle" fontSize={11} fontWeight={600} className="fill-zinc-800 dark:fill-zinc-100">{c.kind}</text>
            <line x1={PILL_W - 66} x2={PILL_W - 66} y1={8} y2={PILL_H - 8} stroke="currentColor" style={{ color: 'rgb(63 63 70 / 0.6)' }} />
            <text x={PILL_W - 33} y={PILL_H / 2} textAnchor="middle" dominantBaseline="middle" fontSize={9} fontFamily="JetBrains Mono, monospace" className="fill-zinc-500">
              {(c.detail.split(',')[0] || '').slice(0, 9).toUpperCase()}
            </text>
          </g>
          <NodeCard node={c.peer} x={l.peerX} y={l.rowY(i)} labels={labels} onSelect={onSelect} />
        </g>
      ))}
      <NodeCard node={node} x={0} y={l.centerY} labels={labels} selected />
      {connections.length === 0 && (
        <text x={NODE_W + GAP} y={l.centerY + NODE_H / 2} dominantBaseline="middle" fontSize={12} className="fill-zinc-500">No links reported.</text>
      )}
    </g>
  )
}
