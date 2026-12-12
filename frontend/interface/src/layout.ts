// The backend's call tree as nodes on the design's canvas: a radial tree, the root in the middle.
// A function already placed elsewhere (seen, recursive, or called twice) gets a cross edge, not a second node.
import type { FunctionNode, TreeNode } from './api'

export type NodeType = 'center' | 'function' | 'library' | 'unknown' | 'more'

export type GraphNode = {
  id: string
  label: string
  sublabel: string
  x: number
  y: number
  r: number
  accent: string
  type: NodeType
  fn?: FunctionNode // what a click opens; absent for the center of Program.cs and for unknown calls
}

export type GraphEdge = { from: string; to: string; cross: boolean }

export type Layout = {
  nodes: GraphNode[]
  edges: GraphEdge[]
  bounds: { minX: number; maxX: number; minY: number; maxY: number }
}

export const ACCENTS: Record<NodeType, string> = {
  center: '#7F52FF',
  function: '#9B72FF',
  library: '#34D399',
  unknown: '#FBBF24',
  more: '#38BDF8',
}

const CENTER_ID = '__center__'
const MIN_RING = 170
const LEAF_SPACING = 64 // px of arc each leaf gets on the outer ring
const FLATTEN = 0.62 // the canvas is wide: squeeze the circle into an ellipse

type Item = { node: GraphNode; children: Item[]; leaves: number; depth: number }

export function functionTitle(fn: Pick<FunctionNode, 'name' | 'kind' | 'parameters'>, withTypes = true): string {
  const types = fn.parameters.map((p) => p.split(' ').slice(0, -1).join(' ') || p).join(', ')
  const args = withTypes ? `(${types})` : '()'
  if (fn.name === 'top-level statements') return fn.name
  if (fn.kind === 'constructor') return `new ${fn.name}${args}`
  return `${fn.name}${args}`
}

function truncate(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text
}

function graphNode(node: TreeNode, depth: number): GraphNode {
  const r = depth === 0 ? 22 : depth === 1 ? 16 : depth === 2 ? 14 : 12
  if (node.kind === 'unknown') {
    return {
      id: node.id, type: 'unknown', r: 11, x: 0, y: 0, accent: ACCENTS.unknown,
      label: truncate(`${node.name}()`, 30),
      sublabel: `not followed: ${node.reason}`,
    }
  }
  const type: NodeType = node.origin === 'library' ? 'library' : node.state === 'more' ? 'more' : 'function'
  const where = node.origin === 'library' ? `${node.package} · library` : `${node.owner ?? ''} · ${node.file}:${node.line}`
  return {
    id: node.id, type, r, x: 0, y: 0, accent: ACCENTS[type], fn: node,
    label: truncate(functionTitle(node), 34),
    sublabel: type === 'more' ? `${where} · display its tree for more` : where,
  }
}

export function layoutTree(roots: FunctionNode[], centerLabel: string): Layout {
  const placed = new Map<string, Item>()
  const cross: GraphEdge[] = []

  function build(node: TreeNode, depth: number, parent: string | null): Item | null {
    if (node.kind !== 'unknown' && (node.state === 'seen' || node.state === 'recursive' || placed.has(node.id))) {
      if (parent !== null) cross.push({ from: parent, to: node.id, cross: true })
      return null
    }
    const item: Item = { node: graphNode(node, depth), children: [], leaves: 1, depth }
    placed.set(node.id, item)
    if (node.kind !== 'unknown') {
      for (const child of node.children ?? []) {
        const built = build(child, depth + 1, node.id)
        if (built) item.children.push(built)
      }
    }
    item.leaves = item.children.reduce((sum, c) => sum + c.leaves, 0) || 1
    return item
  }

  let center: Item
  if (roots.length === 1) {
    center = build(roots[0], 0, null)!
  } else {
    center = {
      node: {
        id: CENTER_ID, type: 'center', r: 22, x: 0, y: 0, accent: ACCENTS.center,
        label: centerLabel, sublabel: `${roots.length} functions`,
      },
      children: [], leaves: 1, depth: 0,
    }
    placed.set(CENTER_ID, center)
    for (const root of roots) {
      const built = build(root, 1, CENTER_ID)
      if (built) center.children.push(built)
    }
    center.leaves = center.children.reduce((sum, c) => sum + c.leaves, 0) || 1
  }
  center.node.r = 22

  const items = [...placed.values()]
  const maxDepth = Math.max(1, ...items.map((i) => i.depth))
  const ring = Math.max(MIN_RING, (center.leaves * LEAF_SPACING) / (2 * Math.PI * maxDepth))
  const edges: GraphEdge[] = []

  function place(item: Item, start: number, end: number): void {
    const middle = (start + end) / 2
    item.node.x = Math.cos(middle) * item.depth * ring
    item.node.y = Math.sin(middle) * item.depth * ring * FLATTEN
    let cursor = start
    for (const child of item.children) {
      const span = ((end - start) * child.leaves) / item.leaves
      edges.push({ from: item.node.id, to: child.node.id, cross: false })
      place(child, cursor, cursor + span)
      cursor += span
    }
  }
  place(center, -Math.PI, Math.PI)

  const nodes = items.map((i) => i.node)
  const label = (n: GraphNode) => (n.label.length * 7) / 2 // half the label's width, roughly
  const bounds = {
    minX: Math.min(...nodes.map((n) => n.x - Math.max(n.r, label(n)))),
    maxX: Math.max(...nodes.map((n) => n.x + Math.max(n.r, label(n)))),
    minY: Math.min(...nodes.map((n) => n.y - n.r)),
    maxY: Math.max(...nodes.map((n) => n.y + n.r + 20)),
  }
  return { nodes, edges: [...edges, ...cross.filter((e) => placed.has(e.to))], bounds }
}
