// The call graph on top, ported from the Figma design's KotlinGraph: pan, zoom, glow on hover, snap-back
// when fewer than 3 nodes stay in view. Data comes from layoutTree() instead of a fixed list.
//
// Re-renders: panning only changes the camera's transform; the nodes and edges are a memoized scene that
// re-renders on hover or selection. Hovers on buttons are CSS, not state.
import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent, RefObject } from 'react'
import type { FunctionNode } from '../api'
import { ACCENTS } from '../layout'
import type { GraphEdge, GraphNode, Layout } from '../layout'

type PanMachineState = 'IDLE' | 'DRAGGING' | 'SNAPPING_BACK'

const MIN_VISIBLE_NODES = 3
const MIN_ZOOM = 0.2
const MAX_ZOOM = 2.4
const ZOOM_STEP = 0.22
const EASE = 'cubic-bezier(0.22, 1, 0.36, 1)'
const CLICK_SLOP = 5 // px a pointer may move and still count as a click

type Props = {
  layout: Layout
  title: string
  stats: string
  selectedId: string | null
  onSelect: (fn: FunctionNode) => void
  onOverview: (() => void) | null // back to the Program.cs graph, when showing another function's tree
  loading: boolean
}

/** A zoom that fits the whole layout in the graph area, which is 46vh tall (at least 320px) and full width. */
function fitZoom(layout: Layout): number {
  const { minX, maxX, minY, maxY } = layout.bounds
  const width = window.innerWidth - 80
  const height = Math.max(320, window.innerHeight * 0.46) - 110
  const zoom = Math.min(1, width / (2 * Math.max(-minX, maxX)), height / (2 * Math.max(-minY, maxY)))
  return Math.max(MIN_ZOOM, +zoom.toFixed(2))
}

function useElementSize(ref: RefObject<HTMLDivElement | null>) {
  const [size, setSize] = useState({ width: 0, height: 0 })
  useEffect(() => {
    const element = ref.current
    if (!element) return
    const observer = new ResizeObserver(([entry]) =>
      setSize({ width: entry.contentRect.width, height: entry.contentRect.height }),
    )
    observer.observe(element)
    return () => observer.disconnect()
  }, [ref])
  return size
}

function CallGraph({ layout, title, stats, selectedId, onSelect, onOverview, loading }: Props) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const size = useElementSize(containerRef)
  const [hoveredId, setHoveredId] = useState<string | null>(null)

  // Camera & state machine (from the design)
  const [pan, setPan] = useState({ x: 0, y: 0 })
  const [committedPan, setCommittedPan] = useState({ x: 0, y: 0 })
  const [zoom, setZoom] = useState(() => fitZoom(layout))
  const [machineState, setMachineState] = useState<PanMachineState>('IDLE')
  const [boundaryWarning, setBoundaryWarning] = useState(false)

  const dragStartRef = useRef<{
    pointerId: number
    startX: number
    startY: number
    originPanX: number
    originPanY: number
    nodeId: string | null // the node the pointer went down on: a click opens it
  } | null>(null)
  const snapTimerRef = useRef<number | null>(null)
  const warningTimerRef = useRef<number | null>(null)

  const nodeMap = useMemo(() => new Map(layout.nodes.map((n) => [n.id, n])), [layout])
  const hoveredNode = hoveredId ? (nodeMap.get(hoveredId) ?? null) : null
  const minVisible = Math.min(MIN_VISIBLE_NODES, layout.nodes.length)

  const countIn = useCallback(
    (candidatePan: { x: number; y: number }, candidateZoom: number, width: number, height: number) => {
      if (width === 0 || height === 0) return layout.nodes.length
      let count = 0
      for (const node of layout.nodes) {
        const sx = width / 2 + candidatePan.x + node.x * candidateZoom
        const sy = height / 2 + candidatePan.y + node.y * candidateZoom
        if (sx >= 0 && sx <= width && sy >= 0 && sy <= height) count += 1
      }
      return count
    },
    [layout],
  )
  // follows the container's size too, which changes when the docs panel opens or closes
  const visibleCount = useMemo(() => countIn(pan, zoom, size.width, size.height), [countIn, pan, zoom, size])
  const countVisibleNodes = (candidatePan: { x: number; y: number }, candidateZoom: number) => {
    const rect = containerRef.current?.getBoundingClientRect()
    return countIn(candidatePan, candidateZoom, rect?.width ?? 0, rect?.height ?? 0)
  }

  // Scroll to zoom: a native listener, because React's wheel listener is passive and can't stop the page scrolling
  useEffect(() => {
    const element = containerRef.current
    if (!element) return
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      const delta = e.deltaY < 0 ? 0.12 : -0.12
      setZoom((prev) => Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, +(prev + delta).toFixed(2))))
    }
    element.addEventListener('wheel', onWheel, { passive: false })
    return () => element.removeEventListener('wheel', onWheel)
  }, [])

  useEffect(
    () => () => {
      if (snapTimerRef.current) window.clearTimeout(snapTimerRef.current)
      if (warningTimerRef.current) window.clearTimeout(warningTimerRef.current)
    },
    [],
  )

  const triggerSnapBack = () => {
    setMachineState('SNAPPING_BACK')
    setPan(committedPan)
    setBoundaryWarning(true)
    if (snapTimerRef.current) window.clearTimeout(snapTimerRef.current)
    if (warningTimerRef.current) window.clearTimeout(warningTimerRef.current)
    snapTimerRef.current = window.setTimeout(() => setMachineState('IDLE'), 380)
    warningTimerRef.current = window.setTimeout(() => setBoundaryWarning(false), 1500)
  }

  const handlePointerDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return
    if ((e.target as HTMLElement).closest('button')) return // zoom buttons and the overview link
    if (snapTimerRef.current) window.clearTimeout(snapTimerRef.current)
    const nodeId = (e.target as Element).closest('[data-node]')?.getAttribute('data-node') ?? null
    e.currentTarget.setPointerCapture(e.pointerId)
    dragStartRef.current = {
      pointerId: e.pointerId, startX: e.clientX, startY: e.clientY, originPanX: pan.x, originPanY: pan.y, nodeId,
    }
    setMachineState('DRAGGING')
  }

  const handlePointerMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragStartRef.current
    if (!drag || drag.pointerId !== e.pointerId) return
    setPan({ x: drag.originPanX + (e.clientX - drag.startX), y: drag.originPanY + (e.clientY - drag.startY) })
  }

  const finishDrag = (e: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragStartRef.current
    if (!drag || drag.pointerId !== e.pointerId) return
    dragStartRef.current = null
    if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId)

    const moved = Math.hypot(e.clientX - drag.startX, e.clientY - drag.startY)
    if (moved < CLICK_SLOP) {
      // a click, not a drag: open the function under the pointer
      setPan({ x: drag.originPanX, y: drag.originPanY })
      setMachineState('IDLE')
      const fn = drag.nodeId ? nodeMap.get(drag.nodeId)?.fn : undefined
      if (fn) onSelect(fn)
      return
    }
    if (countVisibleNodes(pan, zoom) >= minVisible) {
      setCommittedPan(pan)
      setMachineState('IDLE')
      setBoundaryWarning(false)
    } else {
      triggerSnapBack()
    }
  }

  const applyZoom = (delta: number) =>
    setZoom((prev) => Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, +(prev + delta).toFixed(2))))

  const handleResetView = () => {
    setMachineState('SNAPPING_BACK')
    setPan({ x: 0, y: 0 })
    setCommittedPan({ x: 0, y: 0 })
    setZoom(fitZoom(layout))
    setBoundaryWarning(false)
    if (snapTimerRef.current) window.clearTimeout(snapTimerRef.current)
    snapTimerRef.current = window.setTimeout(() => setMachineState('IDLE'), 380)
  }

  return (
    <div
      ref={containerRef}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={finishDrag}
      onPointerCancel={finishDrag}
      className={`relative w-full h-full bg-[#0B0F17] text-slate-100 select-none overflow-hidden touch-none ${
        machineState === 'DRAGGING' ? 'cursor-grabbing' : 'cursor-grab'
      }`}
      style={{
        backgroundImage: 'radial-gradient(rgba(148, 163, 184, 0.14) 0.65px, transparent 0.65px)',
        backgroundSize: `${20 * zoom}px ${20 * zoom}px`,
        backgroundPosition: `calc(50% + ${pan.x}px) calc(50% + ${pan.y}px)`,
      }}
    >
      {/* Top HUD */}
      <div className="relative z-10 flex items-center justify-between gap-4 px-6 pt-4 pointer-events-none">
        <div className="flex items-center gap-2.5 text-xs font-mono text-slate-400 min-w-0">
          <span className="inline-block w-2 h-2 shrink-0 rounded-full bg-[#7F52FF] shadow-[0_0_8px_#7F52FF]" />
          <span className="truncate">{title}</span>
          <span className="hidden sm:inline-block shrink-0 px-2 py-0.5 rounded bg-slate-800/80 text-slate-300 border border-slate-700/60">
            {visibleCount} visible
          </span>
          {onOverview && (
            <button
              type="button"
              onClick={onOverview}
              className="pointer-events-auto shrink-0 px-2 py-0.5 rounded border border-slate-700/60 text-slate-300 hover:text-white hover:bg-slate-800 transition-colors cursor-pointer"
            >
              ← Program.cs
            </button>
          )}
          {loading && <span className="shrink-0 text-[#A78BFA]">loading tree…</span>}
        </div>

        <div className="text-xs font-mono text-slate-400 text-right truncate transition-opacity duration-300">
          {boundaryWarning ? (
            <span className="text-amber-300">Keep at least {minVisible} nodes in view</span>
          ) : hoveredNode ? (
            <span className="text-slate-200">
              <span className="text-[#A78BFA]">{hoveredNode.label}</span>
              {' — '}
              {hoveredNode.sublabel}
            </span>
          ) : (
            <span>Drag to pan · Scroll to zoom · Click a function to read it</span>
          )}
        </div>
      </div>

      {/* Pan & Zoom Camera Layer centered in the viewport */}
      <div className="absolute inset-0 flex items-center justify-center pointer-events-none">
        <div
          style={{
            transform: `translate3d(${pan.x}px, ${pan.y}px, 0) scale(${zoom})`,
            transformOrigin: 'center center',
            transition: machineState === 'DRAGGING' ? 'none' : `transform 380ms ${EASE}`,
          }}
          className="pointer-events-auto"
        >
          <Scene layout={layout} nodeMap={nodeMap} hoveredId={hoveredId} selectedId={selectedId} onHover={setHoveredId} />
        </div>
      </div>

      {/* Legend and counts (bottom-left) */}
      <div className="absolute bottom-4 left-6 z-20 flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] font-mono text-slate-400 pointer-events-none">
        <Legend color={ACCENTS.function} text="your code" />
        <Legend color={ACCENTS.library} text="library code" />
        <Legend color={ACCENTS.unknown} text="not followed" />
        <span className="hidden md:inline text-slate-500">{stats}</span>
      </div>

      {/* Zoom controls (bottom-right) */}
      <div className="absolute bottom-4 right-5 z-20 flex items-center gap-1.5 rounded-xl bg-slate-900/85 backdrop-blur-md border border-slate-700/70 p-1 shadow-lg">
        <button
          type="button"
          onClick={() => applyZoom(-ZOOM_STEP)}
          disabled={zoom <= MIN_ZOOM}
          aria-label="Zoom out"
          className="w-7 h-7 flex items-center justify-center rounded-lg text-slate-200 hover:bg-slate-800 disabled:opacity-40 disabled:pointer-events-none transition-colors cursor-pointer font-mono text-sm"
        >
          −
        </button>
        <span className="px-1.5 text-[11px] font-mono text-slate-300 min-w-[42px] text-center">
          {Math.round(zoom * 100)}%
        </span>
        <button
          type="button"
          onClick={() => applyZoom(ZOOM_STEP)}
          disabled={zoom >= MAX_ZOOM}
          aria-label="Zoom in"
          className="w-7 h-7 flex items-center justify-center rounded-lg text-slate-200 hover:bg-slate-800 disabled:opacity-40 disabled:pointer-events-none transition-colors cursor-pointer font-mono text-sm"
        >
          +
        </button>
        <div className="w-px h-4 bg-slate-700/80 mx-0.5" />
        <button
          type="button"
          onClick={handleResetView}
          aria-label="Reset graph position and zoom"
          className="px-2 h-7 flex items-center justify-center rounded-lg text-[11px] font-mono text-slate-300 hover:text-white hover:bg-slate-800 transition-colors cursor-pointer"
        >
          Reset
        </button>
      </div>
    </div>
  )
}

function Legend({ color, text }: { color: string; text: string }) {
  return (
    <span className="flex items-center gap-1.5">
      <span className="w-2 h-2 rounded-full" style={{ background: color }} />
      {text}
    </span>
  )
}

type SceneProps = {
  layout: Layout
  nodeMap: Map<string, GraphNode>
  hoveredId: string | null
  selectedId: string | null
  onHover: (id: string | null) => void
}

/** Nodes and edges. Memoized: panning and zooming don't re-render it. */
const Scene = memo(function Scene({ layout, nodeMap, hoveredId, selectedId, onHover }: SceneProps) {
  const neighbours = useMemo(() => {
    const map = new Map<string, Set<string>>()
    for (const e of layout.edges) {
      if (!map.has(e.from)) map.set(e.from, new Set())
      if (!map.has(e.to)) map.set(e.to, new Set())
      map.get(e.from)!.add(e.to)
      map.get(e.to)!.add(e.from)
    }
    return map
  }, [layout])

  const isEdgeHighlighted = (edge: GraphEdge) => hoveredId !== null && (edge.from === hoveredId || edge.to === hoveredId)
  const isNodeConnected = (id: string) =>
    hoveredId !== null && (id === hoveredId || (neighbours.get(hoveredId)?.has(id) ?? false))

  return (
    <svg
      viewBox="-640 -310 1280 620"
      width={1280}
      height={620}
      className="overflow-visible"
      role="img"
      aria-label="Interactive pannable and zoomable call graph"
    >
      <defs>
        <filter id="node-glow" x="-50%" y="-50%" width="200%" height="200%">
          <feGaussianBlur stdDeviation="6" result="blur" />
          <feMerge>
            <feMergeNode in="blur" />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
      </defs>

      {/* Edges */}
      <g>
        {layout.edges.map((edge) => {
          const from = nodeMap.get(edge.from)
          const to = nodeMap.get(edge.to)
          if (!from || !to) return null
          const active = isEdgeHighlighted(edge)
          const dimmed = hoveredId !== null && !active
          const style = {
            transition: `stroke 420ms ${EASE}, stroke-width 420ms ${EASE}, stroke-opacity 420ms ${EASE}`,
          }
          const stroke = active ? '#A78BFA' : '#334155'
          const width = active ? 2.4 : 1.25
          const opacity = dimmed ? 0.25 : active ? 0.95 : 0.65
          if (edge.cross) {
            // a call to a function drawn elsewhere: a curve, so it doesn't run along the tree's edges
            const mx = (from.x + to.x) / 2 - (to.y - from.y) * 0.25
            const my = (from.y + to.y) / 2 + (to.x - from.x) * 0.25
            return (
              <path
                key={`${edge.from}->${edge.to}`}
                d={`M ${from.x} ${from.y} Q ${mx} ${my} ${to.x} ${to.y}`}
                fill="none"
                stroke={stroke}
                strokeWidth={width}
                strokeOpacity={opacity * 0.8}
                strokeDasharray={active ? undefined : '2 5'}
                style={style}
              />
            )
          }
          return (
            <line
              key={`${edge.from}-${edge.to}`}
              x1={from.x}
              y1={from.y}
              x2={to.x}
              y2={to.y}
              stroke={stroke}
              strokeWidth={width}
              strokeOpacity={opacity}
              strokeDasharray={active ? undefined : '4 4'}
              style={style}
            />
          )
        })}
      </g>

      {/* Nodes */}
      <g>
        {layout.nodes.map((node) => {
          const isHovered = hoveredId === node.id
          const isSelected = selectedId === node.id
          const isPrimary = node.type === 'center' || (node.x === 0 && node.y === 0)
          const connected = isNodeConnected(node.id)
          const dimmed = hoveredId !== null && !connected
          const lit = isHovered || isSelected

          return (
            <g
              key={node.id}
              data-node={node.id}
              transform={`translate(${node.x}, ${node.y})`}
              onMouseEnter={() => onHover(node.id)}
              onMouseLeave={() => onHover(null)}
              className={node.fn ? 'cursor-pointer' : 'cursor-help'}
              style={{ opacity: dimmed ? 0.42 : 1, transition: `opacity 420ms ${EASE}` }}
            >
              <g
                style={{
                  transform: isHovered ? 'scale(1.38)' : 'scale(1)',
                  transformOrigin: '0px 0px',
                  transition: `transform 450ms ${EASE}`,
                }}
              >
                <circle
                  r={node.r + 6}
                  fill={node.accent}
                  fillOpacity={lit ? 0.22 : isPrimary ? 0.12 : 0}
                  style={{ transition: `fill-opacity 420ms ${EASE}` }}
                />
                <circle
                  r={node.r}
                  fill={isPrimary ? '#1E1B4B' : '#111827'}
                  stroke={lit || connected ? node.accent : '#475569'}
                  strokeWidth={lit ? 2.5 : isPrimary ? 2.2 : 1.5}
                  strokeDasharray={node.type === 'unknown' ? '3 2' : undefined}
                  filter={lit ? 'url(#node-glow)' : undefined}
                  style={{ transition: `stroke 420ms ${EASE}, stroke-width 420ms ${EASE}` }}
                />
                <circle r={isPrimary ? 3 : 2.1} cy={-node.r + 6.5} fill={node.accent} fillOpacity={0.9} />
                <text
                  y={node.r + 15}
                  textAnchor="middle"
                  fill={lit ? '#F8FAFC' : '#CBD5E1'}
                  fontSize={isPrimary ? 13 : 11.5}
                  fontWeight={lit || isPrimary ? 600 : 500}
                  fontFamily="var(--font-mono)"
                  className="pointer-events-none"
                  style={{ transition: `fill 420ms ${EASE}` }}
                >
                  {node.label}
                </text>
              </g>
            </g>
          )
        })}
      </g>
    </svg>
  )
})

export default memo(CallGraph)
