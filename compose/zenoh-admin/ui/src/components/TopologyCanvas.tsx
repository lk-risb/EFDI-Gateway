import {useCallback, useEffect, useMemo, useLayoutEffect, useRef, useState} from 'react'
import {Maximize2, Minus, Plus} from 'lucide-react'
import {PAD, TopologyLayers, useTopologyDrawing} from '@/components/TopologyMap'
import {connectionsOf, focusLayout, TopologyFocus} from '@/components/TopologyFocus'
import type {TopologyNode, TopologyTransportEdge} from '@/lib/topology'

const MIN_K = 0.3
const MAX_K = 2.5
const DOT_GAP = 24   // distance between background dots, in map units

interface View { x: number; y: number; k: number }

/** The topology as a canvas: drag to pan, wheel or the buttons to zoom. Three views: one device with its
 *  connections (it on the left, the connections in the middle, what they reach on the right), the layered map, and the mesh.
 *  Clicking a card in any view asks the page to show that device. */
export function TopologyCanvas({
  nodes,
  transportEdges = [],
  selected,
  mode,
  onSelect,
}: {
  nodes: TopologyNode[]
  transportEdges?: TopologyTransportEdge[]
  selected: string | null
  mode: 'device' | 'layers' | 'mesh'
  onSelect: (namespace: string) => void
}) {
  const view = useTopologyDrawing(nodes, mode === 'mesh' ? { transportEdges } : undefined)
  const box = useRef<HTMLDivElement>(null)
  const [t, setT] = useState<View>({ x: 0, y: 0, k: 1 })
  const touched = useRef(false)            // the user has moved the view: stop re-fitting on new data
  const drag = useRef<{ x: number; y: number; tx: number; ty: number; moved: boolean } | null>(null)
  const afterDrag = useRef(false)          // the click that ends a drag must not select the card under the pointer

  const focusNode = mode === 'device' && selected ? nodes.find((n) => n.namespace === selected) : undefined
  const connections = useMemo(
    () => (focusNode ? connectionsOf(focusNode, nodes, transportEdges) : []),
    [focusNode, nodes, transportEdges],
  )
  const size = focusNode ? focusLayout(connections) : view.drawing
  const contentW = size.width + PAD * 2
  const contentH = size.height + PAD * 2

  // Opening or leaving a device view re-fits the canvas.
  useEffect(() => { touched.current = false }, [selected, mode])

  const fit = useCallback(() => {
    const el = box.current
    if (!el) return
    const k = Math.min(el.clientWidth / contentW, el.clientHeight / contentH, 1)
    setT({ k, x: (el.clientWidth - contentW * k) / 2, y: (el.clientHeight - contentH * k) / 2 })
  }, [contentW, contentH])

  useLayoutEffect(() => {
    if (!touched.current) fit()
  }, [fit])

  const zoomAt = useCallback((factor: number, px: number, py: number) => {
    touched.current = true
    setT((v) => {
      const k = Math.min(MAX_K, Math.max(MIN_K, v.k * factor))
      const ratio = k / v.k
      return { k, x: px - (px - v.x) * ratio, y: py - (py - v.y) * ratio }
    })
  }, [])

  // The wheel listener must be non-passive to stop the page from scrolling while the pointer zooms the map.
  useEffect(() => {
    const el = box.current
    if (!el) return
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      const r = el.getBoundingClientRect()
      zoomAt(Math.exp(-e.deltaY * 0.0015), e.clientX - r.left, e.clientY - r.top)
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => el.removeEventListener('wheel', onWheel)
  }, [zoomAt])

  function centerZoom(factor: number) {
    const el = box.current
    if (el) zoomAt(factor, el.clientWidth / 2, el.clientHeight / 2)
  }

  function onPointerDown(e: React.PointerEvent) {
    if (e.button !== 0) return
    drag.current = { x: e.clientX, y: e.clientY, tx: t.x, ty: t.y, moved: false }
  }
  function onPointerMove(e: React.PointerEvent) {
    const d = drag.current
    if (!d) return
    const dx = e.clientX - d.x
    const dy = e.clientY - d.y
    if (!d.moved && Math.hypot(dx, dy) < 4) return
    // Capture the pointer only once this is really a drag: capturing on press would send the click to the canvas
    // instead of the card, and the cards could not be selected.
    if (!d.moved) e.currentTarget.setPointerCapture(e.pointerId)
    d.moved = true
    touched.current = true
    setT((v) => ({ ...v, x: d.tx + dx, y: d.ty + dy }))
  }
  function onPointerUp() {
    const d = drag.current
    drag.current = null
    if (d?.moved) {
      afterDrag.current = true
      setTimeout(() => { afterDrag.current = false }, 0)
    }
  }

  return (
    <div
      ref={box}
      className="relative h-full w-full overflow-hidden touch-none select-none cursor-grab active:cursor-grabbing bg-zinc-50 dark:bg-hud-0"
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
    >
      {nodes.length === 0 ? (
        <p className="p-6 text-sm text-muted">No routers discovered yet.</p>
      ) : (
        <svg width="100%" height="100%" role="group" aria-label="Router topology: pan with the mouse, zoom with the wheel">
          {/* Dotted background that pans and zooms with the map */}
          <defs>
            <pattern id="topology-dots" width={DOT_GAP * t.k} height={DOT_GAP * t.k} x={t.x} y={t.y} patternUnits="userSpaceOnUse">
              <circle cx={1} cy={1} r={Math.max(0.7, t.k)} className="fill-zinc-300 dark:fill-white/[0.12]" />
            </pattern>
          </defs>
          <rect width="100%" height="100%" fill="url(#topology-dots)" />
          <g transform={`translate(${t.x},${t.y}) scale(${t.k})`}>
            {focusNode ? (
              <TopologyFocus
                node={focusNode}
                connections={connections}
                onSelect={(namespace) => { if (!afterDrag.current) onSelect(namespace) }}
              />
            ) : (
              <TopologyLayers
                {...view}
                transportEdges={transportEdges}
                onSelect={(namespace) => { if (!afterDrag.current) onSelect(namespace) }}
              />
            )}
          </g>
        </svg>
      )}
      <div className="absolute bottom-4 left-4 flex flex-col overflow-hidden rounded-lg border border-zinc-200 bg-white shadow-sm dark:border-white/10 dark:bg-hud-1" onPointerDown={(e) => e.stopPropagation()}>
        {[
          { label: 'Zoom in', icon: <Plus size={16} />, onClick: () => centerZoom(1.25) },
          { label: 'Zoom out', icon: <Minus size={16} />, onClick: () => centerZoom(0.8) },
          { label: 'Fit to view', icon: <Maximize2 size={15} />, onClick: () => { touched.current = false; fit() } },
        ].map((b) => (
          <button
            key={b.label}
            onClick={b.onClick}
            aria-label={b.label}
            title={b.label}
            className="flex h-9 w-9 items-center justify-center text-zinc-600 hover:bg-zinc-100 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-white/[0.05] dark:hover:text-white"
          >
            {b.icon}
          </button>
        ))}
      </div>
    </div>
  )
}
