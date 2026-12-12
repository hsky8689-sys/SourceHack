// The welcome page's decoration: three call-graph nodes drawn as floating spheres, main() -> dive() -> explain(),
// joined by the graph's dashed edges drawn as hanging chains.
//
// main() and dive() follow the form (main() level with the gap between the two inputs, dive() above it and
// further away, so smaller and fainter); explain() follows the page's top-right corner. They are measured, not
// fixed, so the chains still meet the nodes when the window or the form changes size. Below `md` there is no
// room beside the form: the page shows MainNode above the title instead.
import { useCallback, useEffect, useId, useRef, useState } from 'react'

type Point = { x: number; y: number }
type Layout = { main: Point; dive: Point; explain: Point }
type Kind = 'root' | 'function'

const ACCENT = { root: '#7F52FF', function: '#9B72FF' } as const
const RADIUS = { main: 26, dive: 15, explain: 17 }

export default function WelcomeNodes({ watch }: { watch?: unknown }) {
  const svgRef = useRef<SVGSVGElement>(null)
  const [layout, setLayout] = useState<Layout | null>(null)
  const ids = useGradients()

  const measure = useCallback(() => {
    const page = svgRef.current?.parentElement
    const form = page?.querySelector('form')
    if (!page || !form) return
    const p = page.getBoundingClientRect()
    const f = form.getBoundingClientRect()
    const inputs = form.querySelectorAll('input')
    // level with the gap between the repository and branch inputs, else the form's middle
    const gapY = inputs.length >= 2
      ? (inputs[0].getBoundingClientRect().bottom + inputs[1].getBoundingClientRect().top) / 2
      : f.top + f.height / 2
    const left = f.left - p.left
    const top = f.top - p.top
    setLayout({
      main: { x: left - 62, y: gapY - p.top },
      dive: { x: left - 150, y: top + 30 },
      explain: { x: p.width - Math.max(96, p.width * 0.09), y: Math.max(72, p.height * 0.13) },
    })
  }, [])

  useEffect(() => {
    measure()
    const page = svgRef.current?.parentElement
    const form = page?.querySelector('form')
    const observer = new ResizeObserver(measure)
    if (page) observer.observe(page)
    if (form) observer.observe(form) // the error line or a web font changes its height, and so its position
    return () => observer.disconnect()
  }, [measure, watch])

  return (
    <svg ref={svgRef} className="absolute inset-0 w-full h-full pointer-events-none hidden md:block" aria-hidden="true">
      <Gradients ids={ids} />
      {layout && (
        <>
          <Chain from={layout.main} to={layout.dive} fromR={RADIUS.main} toR={RADIUS.dive} width={3.2} />
          <Chain from={layout.dive} to={layout.explain} fromR={RADIUS.dive} toR={RADIUS.explain} width={2.6} faint />
          <Sphere at={layout.main} r={RADIUS.main} kind="root" label="main()" ids={ids} bob="animate-bob-a" />
          <Sphere at={layout.dive} r={RADIUS.dive} kind="function" label="dive()" ids={ids} bob="animate-bob-b" far
            labelAbove />
          <Sphere at={layout.explain} r={RADIUS.explain} kind="function" label="explain()" ids={ids} bob="animate-bob-c" />
        </>
      )}
    </svg>
  )
}

/** main() alone, for narrow screens: above the title, where the side nodes don't fit. */
export function MainNode() {
  const ids = useGradients()
  return (
    <svg viewBox="-40 -36 80 76" width={80} height={76} className="mx-auto mb-1 md:hidden overflow-visible" aria-hidden="true">
      <Gradients ids={ids} />
      <Sphere at={{ x: 0, y: 0 }} r={22} kind="root" ids={ids} bob="animate-bob-a" />
    </svg>
  )
}

type Ids = { root: string; function: string; shadow: string }

function useGradients(): Ids {
  const id = useId().replace(/:/g, '')
  return { root: `${id}-root`, function: `${id}-fn`, shadow: `${id}-shadow` }
}

function Gradients({ ids }: { ids: Ids }) {
  return (
    <defs>
      {/* lit from the top left, like the highlight */}
      <radialGradient id={ids.root} cx="34%" cy="30%" r="78%">
        <stop offset="0%" stopColor="#5B4BB8" />
        <stop offset="42%" stopColor="#1E1B4B" />
        <stop offset="100%" stopColor="#0A0920" />
      </radialGradient>
      <radialGradient id={ids.function} cx="34%" cy="30%" r="78%">
        <stop offset="0%" stopColor="#3F4A5E" />
        <stop offset="45%" stopColor="#111827" />
        <stop offset="100%" stopColor="#04060B" />
      </radialGradient>
      <radialGradient id={ids.shadow}>
        <stop offset="0%" stopColor="#0F172A" stopOpacity={0.28} />
        <stop offset="100%" stopColor="#0F172A" stopOpacity={0} />
      </radialGradient>
    </defs>
  )
}

/** A graph node as a sphere: halo, shaded body with the accent rim, highlight, the graph's accent dot, and a
 * shadow on the floor below it. `far` makes it fainter, as if further back. `labelAbove` keeps the label clear of a
 * chain that arrives from below. */
function Sphere({ at, r, kind, label, ids, bob, far = false, labelAbove = false }: {
  at: Point; r: number; kind: Kind; label?: string; ids: Ids; bob: string; far?: boolean; labelAbove?: boolean
}) {
  const accent = ACCENT[kind]
  const root = kind === 'root'
  return (
    <g transform={`translate(${at.x} ${at.y})`} opacity={far ? 0.82 : 1}>
      <ellipse cy={r + 14} rx={r * 1.08} ry={Math.max(3, r * 0.2)} fill={`url(#${ids.shadow})`} />
      <g className={bob}>
        <circle r={r + (root ? 9 : 6)} fill={accent} fillOpacity={root ? 0.13 : 0.1} />
        <circle r={r} fill={`url(#${root ? ids.root : ids.function})`} stroke={accent} strokeWidth={root ? 2.2 : 1.5} />
        <ellipse
          cx={-r * 0.31} cy={-r * 0.42} rx={r * 0.35} ry={r * 0.2}
          fill="#ffffff" fillOpacity={0.22} transform={`rotate(-28 ${-r * 0.31} ${-r * 0.42})`}
        />
        <circle cy={-r + (root ? 7.5 : 5.5)} r={root ? 2.8 : 2} fill={root ? '#A78BFA' : accent} />
      </g>
      {label && (
        <text
          y={labelAbove ? -(r + 13) : r + 32} textAnchor="middle" fontFamily="var(--font-mono)" fontSize={root ? 12 : 11}
          fill={root ? '#334155' : far ? '#64748B' : '#475569'}
        >
          {label}
        </text>
      )}
    </g>
  )
}

/** The graph's dashed edge as a chain hanging between two nodes: a tube with a light top edge, sagging under
 * gravity, its dashes flowing from caller to callee. Its ends sit under the spheres, so the bobbing hides them. */
function Chain({ from, to, fromR, toR, width, faint = false }: {
  from: Point; to: Point; fromR: number; toR: number; width: number; faint?: boolean
}) {
  const dx = to.x - from.x
  const dy = to.y - from.y
  const length = Math.hypot(dx, dy) || 1
  const ux = dx / length
  const uy = dy / length
  const a = { x: from.x + ux * (fromR - 6), y: from.y + uy * (fromR - 6) }
  const b = { x: to.x - ux * (toR - 6), y: to.y - uy * (toR - 6) }
  // sag to the side of the line that faces down
  let px = -uy
  let py = ux
  if (py < 0) { px = -px; py = -py }
  const sag = Math.min(12, Math.max(8, length * 0.06)) // more, and the long chain dips onto the title
  const c = { x: (a.x + b.x) / 2 + px * sag, y: (a.y + b.y) / 2 + py * sag }
  const d = `M ${a.x} ${a.y} Q ${c.x} ${c.y} ${b.x} ${b.y}`
  return (
    <g opacity={faint ? 0.8 : 1}>
      <path d={d} fill="none" stroke="#64748B" strokeWidth={width} strokeLinecap="round" strokeDasharray="7 6"
        className="animate-chain" />
      <path d={d} transform="translate(0 -0.9)" fill="none" stroke="#E2E8F0" strokeWidth={1} strokeLinecap="round"
        strokeDasharray="7 6" opacity={0.8} className="animate-chain" />
    </g>
  )
}
