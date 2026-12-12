// Call trees saved in localStorage, so "Display function call tree" doesn't ask the server twice.
// Keys hold the commit, and a commit never changes, so a saved tree never goes stale.
// At most MAX_TREES are kept; the least recently used goes first, also when the browser's quota is full.
import type { TreeResponse } from './api'

const PREFIX = 'sourcehack:tree:'
const INDEX = 'sourcehack:trees' // tree keys, least recently used first
const LAST = 'sourcehack:last'
const MAX_TREES = 40

function treeKey(repoUrl: string, commit: string, root: string | null): string {
  return `${PREFIX}${repoUrl.toLowerCase()}@${commit}:${root ?? 'Program.cs'}`
}

function readIndex(): string[] {
  try {
    const index: unknown = JSON.parse(localStorage.getItem(INDEX) ?? '[]')
    return Array.isArray(index) ? index.filter((k): k is string => typeof k === 'string') : []
  } catch {
    return []
  }
}

function writeIndex(index: string[]): void {
  try {
    localStorage.setItem(INDEX, JSON.stringify(index))
  } catch {
    // full: the trees themselves are still readable
  }
}

function touch(key: string): void {
  const index = readIndex().filter((k) => k !== key)
  index.push(key)
  while (index.length > MAX_TREES) localStorage.removeItem(index.shift()!)
  writeIndex(index)
}

export function readTree(repoUrl: string, commit: string, root: string | null): TreeResponse | null {
  const key = treeKey(repoUrl, commit, root)
  try {
    const raw = localStorage.getItem(key)
    if (raw === null) return null
    touch(key)
    return JSON.parse(raw) as TreeResponse
  } catch {
    return null
  }
}

export function saveTree(repoUrl: string, commit: string, root: string | null, tree: TreeResponse): void {
  const key = treeKey(repoUrl, commit, root)
  const raw = JSON.stringify(tree)
  for (;;) {
    try {
      localStorage.setItem(key, raw)
      touch(key)
      return
    } catch {
      // over the quota: drop the least recently used tree and try again
      const index = readIndex().filter((k) => k !== key)
      const oldest = index.shift()
      if (oldest === undefined) return
      localStorage.removeItem(oldest)
      writeIndex(index)
    }
  }
}

export type LastSession = { repoUrl: string; branch: string; level: number }

export function readLast(): Partial<LastSession> {
  try {
    return JSON.parse(localStorage.getItem(LAST) ?? '{}') as Partial<LastSession>
  } catch {
    return {}
  }
}

export function saveLast(last: LastSession): void {
  try {
    localStorage.setItem(LAST, JSON.stringify(last))
  } catch {
    // not important enough to evict trees for
  }
}
