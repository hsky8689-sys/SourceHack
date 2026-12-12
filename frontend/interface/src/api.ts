// What the Django API returns (backend/api/views.py). Locally Vite proxies /api to Django.

export type FunctionNode = {
  id: string
  kind: 'method' | 'constructor' | 'function' | 'lambda'
  name: string
  owner: string | null
  parameters: string[]
  signature: string
  file: string
  line: number
  origin: 'project' | 'library'
  package: string | null
  // expanded: children listed; leaf: calls nothing we follow; seen: expanded earlier on the page;
  // recursive: calls back up its own branch; more: past the depth limit; library: not expanded
  state: 'expanded' | 'leaf' | 'seen' | 'recursive' | 'more' | 'library'
  children?: TreeNode[]
  low_level_calls?: number
}

export type UnknownNode = {
  id: string
  kind: 'unknown'
  name: string
  file: string
  line: number
  reason: string
  gap: 'resolver' | 'package'
  points_into: string[]
  state: 'unknown'
}

export type TreeNode = FunctionNode | UnknownNode

export type TreeResponse = {
  repo: string
  commit: string
  cache: string
  roots: FunctionNode[]
  counts: {
    files: number
    symbols: number
    call_sites: number
    edges: { resolved: number; heuristic: number; unresolved: number }
  }
  packages: { package: string; version: string; status: string; reason: string }[]
}

export type Evidence = {
  id: string
  kind: 'code' | 'library-code' | 'unknown' | 'registration' | 'chain'
  location: { file: string; start_line: number; end_line: number }
  text: string
  symbol_id: string | null
}

export type Claim = {
  section: 'description' | 'parameter' | 'usage' | 'exception' | 'risk'
  text: string
  evidence_ids: string[]
  symbols: string[]
}

export type ExampleStep = { line: number; text: string; evidence_ids: string[] }

export type Example = { scenario: string; steps: ExampleStep[]; result: string }

export type Doc = {
  symbol_id: string
  level: number
  level_name: string
  claims: Claim[]
  unverified: Claim[]
  evidence: Evidence[]
  model: string
  cache: 'memory' | 'vercel' | 'computed'
  budget: { repo_left: number; total_left: number; resets: string } | null
  example: Example | null // only the steps whose line is in the evidence they cite
  dropped_steps: ExampleStep[]
}

export class ApiError extends Error {
  status: number
  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

async function post<T>(path: string, body: object): Promise<T> {
  let response: Response
  try {
    response = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
  } catch {
    throw new ApiError('The server could not be reached.', 0)
  }
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new ApiError(data.message ?? `The server answered ${response.status}.`, response.status)
  return data as T
}

export const LEVELS: { number: number; name: string }[] = [
  { number: 1, name: "Like I'm five" },
  { number: 2, name: 'Beginner' },
  { number: 3, name: 'Developer' },
  { number: 4, name: 'Senior' },
  { number: 5, name: '35 years in' },
]

/** "https://github.com/a/b.git/" -> "https://github.com/a/b" (the backend wants exactly owner and repo). */
export function cleanRepoUrl(url: string): string {
  return url.trim().replace(/\/+$/, '').replace(/\.git$/, '')
}

export function loadTree(repoUrl: string, branch: string, root?: string, depth?: number): Promise<TreeResponse> {
  return post('/api/tree', { repo_url: repoUrl, branch, ...(root ? { root, depth } : {}) })
}

export function loadSubtree(repoUrl: string, commit: string, root: string): Promise<TreeResponse> {
  return post('/api/tree', { repo_url: repoUrl, commit, root, depth: 3 })
}

// Docs are written one at a time: Gemini's free tier allows few requests a minute.
let queue: Promise<unknown> = Promise.resolve()
const docs = new Map<string, Promise<Doc>>()

/** The doc for one function and level. fresh: ask for a new one even if one is cached ("Generate new explanation"). */
export function loadDoc(repoUrl: string, commit: string, functionId: string, level: number, fresh = false): Promise<Doc> {
  const key = `${repoUrl}|${commit}|${functionId}|${level}`
  const previous = docs.get(key)
  if (previous && !fresh) return previous
  const request = () =>
    post<Doc>('/api/docs', { repo_url: repoUrl, commit, function_id: functionId, level, ...(fresh ? { fresh } : {}) })
  const doc = queue.then(request, request)
  queue = doc.catch(() => undefined)
  docs.set(key, doc)
  doc.catch(() => {
    // a failure can be retried; a failed regeneration keeps the doc there was
    if (docs.get(key) !== doc) return
    if (previous) docs.set(key, previous)
    else docs.delete(key)
  })
  return doc
}
