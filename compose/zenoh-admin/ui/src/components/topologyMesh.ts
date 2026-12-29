import { NODE_H, NODE_W, type Placed } from '@/components/TopologyMap'
import type { TopologyNode, TopologyTransportEdge } from '@/lib/topology'

const MARGIN = 36   // free space kept between two cards
const ITERATIONS = 320

/** Mesh layout: connected devices pull together, all devices push apart, then any cards still overlapping are pushed
 *  apart. Deterministic (the start is a ring in a fixed order), so a refresh of the same data does not move anything. */
export function meshLayout(nodes: TopologyNode[], transportEdges: TopologyTransportEdge[]) {
  const sorted = [...nodes].sort((a, b) => a.namespace.localeCompare(b.namespace))
  const index = new Map(sorted.map((n, i) => [n.namespace, i]))
  const links = new Set<string>()
  const add = (a: string | null | undefined, b: string | null | undefined) => {
    const i = a ? index.get(a) : undefined
    const j = b ? index.get(b) : undefined
    if (i !== undefined && j !== undefined && i !== j) links.add(i < j ? `${i}:${j}` : `${j}:${i}`)
  }
  for (const n of sorted) add(n.namespace, n.parent_namespace)
  for (const e of transportEdges) add(e.source, e.target)
  const pairs = [...links].map((l) => l.split(':').map(Number) as [number, number])

  const count = sorted.length
  const radius = Math.max(260, count * 90)
  const pos = sorted.map((_, i) => ({ x: Math.cos((2 * Math.PI * i) / count) * radius * 1.4, y: Math.sin((2 * Math.PI * i) / count) * radius }))
  const ideal = NODE_W + 160

  for (let step = 0; step < ITERATIONS; step++) {
    const cooling = 1 - step / ITERATIONS
    const force = pos.map(() => ({ x: 0, y: 0 }))
    for (let i = 0; i < count; i++) {
      for (let j = i + 1; j < count; j++) {
        const dx = pos[i].x - pos[j].x
        const dy = (pos[i].y - pos[j].y) * 1.6   // cards are wide: spread more along y than x
        const d = Math.max(1, Math.hypot(dx, dy))
        const push = (ideal * ideal) / d
        force[i].x += (dx / d) * push; force[i].y += ((dy / d) * push) / 1.6
        force[j].x -= (dx / d) * push; force[j].y -= ((dy / d) * push) / 1.6
      }
    }
    for (const [i, j] of pairs) {
      const dx = pos[j].x - pos[i].x
      const dy = pos[j].y - pos[i].y
      const d = Math.max(1, Math.hypot(dx, dy))
      const pull = (d * d) / ideal
      force[i].x += (dx / d) * pull; force[i].y += (dy / d) * pull
      force[j].x -= (dx / d) * pull; force[j].y -= (dy / d) * pull
    }
    for (let i = 0; i < count; i++) {
      force[i].x -= pos[i].x * 0.02; force[i].y -= pos[i].y * 0.02   // weak pull to the middle keeps islands together
      const len = Math.max(1, Math.hypot(force[i].x, force[i].y))
      const move = Math.min(len, 40 * cooling + 2)
      pos[i].x += (force[i].x / len) * move
      pos[i].y += (force[i].y / len) * move
    }
  }

  // Separate cards that still overlap.
  for (let pass = 0; pass < 60; pass++) {
    let moved = false
    for (let i = 0; i < count; i++) {
      for (let j = i + 1; j < count; j++) {
        const ox = NODE_W + MARGIN - Math.abs(pos[i].x - pos[j].x)
        const oy = NODE_H + MARGIN - Math.abs(pos[i].y - pos[j].y)
        if (ox <= 0 || oy <= 0) continue
        moved = true
        if (ox < oy) {
          const s = (pos[i].x <= pos[j].x ? -1 : 1) * (ox / 2)
          pos[i].x += s; pos[j].x -= s
        } else {
          const s = (pos[i].y <= pos[j].y ? -1 : 1) * (oy / 2)
          pos[i].y += s; pos[j].y -= s
        }
      }
    }
    if (!moved) break
  }

  const minX = Math.min(...pos.map((p) => p.x))
  const minY = Math.min(...pos.map((p) => p.y))
  const placed: Placed[] = sorted.map((node, i) => ({ node, x: pos[i].x - minX, y: pos[i].y - minY }))
  return {
    placed,
    titles: [] as { x: number; text: string }[],
    mesh: true,
    width: Math.max(NODE_W, ...placed.map((p) => p.x + NODE_W)),
    height: Math.max(NODE_H, ...placed.map((p) => p.y + NODE_H)),
  }
}
