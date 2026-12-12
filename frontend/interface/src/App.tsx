// The page, after the Figma design (frontend/design/figma/src/App.tsx): a full-screen form, then the call
// graph on top and the current function's panel below, with the top-center bar folding the panel away.
//
// State lives here; the graph and the panel are memoized and get stable callbacks, so selecting a function
// re-renders the panel and the graph's highlight, and nothing else.
import { useCallback, useEffect, useMemo, useState } from 'react'
import type { FormEvent } from 'react'
import { cleanRepoUrl, loadSubtree, loadTree } from './api'
import type { FunctionNode, TreeResponse } from './api'
import CallGraph from './components/CallGraph'
import FunctionPanel from './components/FunctionPanel'
import RootPicker from './components/RootPicker'
import WelcomeNodes, { MainNode } from './components/WelcomeNodes'
import { CHEVRON } from './components/chevrons'
import HoverFill, { Chevron } from './components/HoverFill'
import { functionTitle, layoutTree } from './layout'
import { readLast, readTree, saveLast, saveTree } from './storage'

type Analysis = { repoUrl: string; repo: string; commit: string; stats: string }
type Shown = { tree: TreeResponse; root: FunctionNode | null } // root null: Program.cs's functions
type History = { items: FunctionNode[]; index: number }

const EASE = 'ease-[cubic-bezier(0.22,1,0.36,1)]'

export default function App() {
  const [last] = useState(readLast)
  const [repoUrl, setRepoUrl] = useState(last.repoUrl ?? '')
  const [branch, setBranch] = useState(last.branch ?? 'main')
  const [level, setLevel] = useState(last.level ?? 3)
  const [showError, setShowError] = useState('')
  const [shakeKey, setShakeKey] = useState(0)
  const [startedAt, setStartedAt] = useState<number | null>(null)

  const [analysis, setAnalysis] = useState<Analysis | null>(null)
  const [shown, setShown] = useState<Shown | null>(null)
  const [history, setHistory] = useState<History>({ items: [], index: -1 })
  const [treeLoading, setTreeLoading] = useState(false)
  const [isDocsExpanded, setIsDocsExpanded] = useState(true)

  const current = history.items[history.index] ?? null
  const elapsed = useElapsed(startedAt)

  const fail = (message: string) => {
    setShowError(message)
    setShakeKey((k) => k + 1)
  }

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    const url = cleanRepoUrl(repoUrl)
    if (!url || !branch.trim()) return fail('Please fill in both inputs before submitting.')
    setShowError('')
    setStartedAt(Date.now())
    try {
      const tree = await loadTree(url, branch.trim())
      saveTree(url, tree.commit, null, tree)
      saveLast({ repoUrl: url, branch: branch.trim(), level })
      const { counts } = tree
      setAnalysis({
        repoUrl: url,
        repo: tree.repo,
        commit: tree.commit,
        stats: `${counts.files} files · ${counts.edges.resolved + counts.edges.heuristic} calls followed · ${counts.edges.unresolved} not`,
      })
      setShown({ tree, root: null })
      setHistory(tree.roots.length ? { items: [tree.roots[0]], index: 0 } : { items: [], index: -1 })
      setIsDocsExpanded(true)
    } catch (error) {
      fail(error instanceof Error ? error.message : String(error))
    } finally {
      setStartedAt(null)
    }
  }

  const handleReset = useCallback(() => {
    setAnalysis(null)
    setShown(null)
    setHistory({ items: [], index: -1 })
    setShowError('')
  }, [])

  const handleToggleDocs = () => {
    if (isDocsExpanded) window.scrollTo(0, 0)
    setIsDocsExpanded(!isDocsExpanded)
  }

  // Selecting a function: the panel shows it, and it joins the back/forward history
  const select = useCallback((fn: FunctionNode) => {
    setHistory((h) =>
      h.items[h.index]?.id === fn.id ? h : { items: [...h.items.slice(0, h.index + 1), fn], index: h.index + 1 },
    )
    setIsDocsExpanded(true)
  }, [])
  const back = useCallback(() => setHistory((h) => (h.index > 0 ? { ...h, index: h.index - 1 } : h)), [])
  const forward = useCallback(
    () => setHistory((h) => (h.index < h.items.length - 1 ? { ...h, index: h.index + 1 } : h)),
    [],
  )

  const changeLevel = useCallback(
    (next: number) => {
      setLevel(next)
      if (analysis) saveLast({ repoUrl: analysis.repoUrl, branch: branch.trim(), level: next })
    },
    [analysis, branch],
  )

  // The graph on top shows a tree: Program.cs's, or one function's. Saved trees load without a request.
  const showTree = useCallback(
    async (root: FunctionNode | null) => {
      if (!analysis) return
      const saved = readTree(analysis.repoUrl, analysis.commit, root?.id ?? null)
      if (saved) {
        setShown({ tree: saved, root })
      } else if (root) {
        setTreeLoading(true)
        try {
          const tree = await loadSubtree(analysis.repoUrl, analysis.commit, root.id)
          saveTree(analysis.repoUrl, analysis.commit, root.id, tree)
          setShown({ tree, root })
        } catch (error) {
          setShowError(error instanceof Error ? error.message : String(error))
        } finally {
          setTreeLoading(false)
        }
      }
      window.scrollTo({ top: 0, behavior: 'smooth' })
    },
    [analysis],
  )
  const displayCurrentTree = useCallback(() => {
    if (current) void showTree(current)
  }, [current, showTree])
  const showOverview = useCallback(() => void showTree(null), [showTree])

  // The root picker's choice: the graph is rebuilt from that function, and the panel shows it. Throws on failure,
  // so the picker can say what went wrong.
  const changeRoot = useCallback(
    async (functionId: string) => {
      if (!analysis) return
      let tree = readTree(analysis.repoUrl, analysis.commit, functionId)
      if (!tree) {
        tree = await loadSubtree(analysis.repoUrl, analysis.commit, functionId)
        saveTree(analysis.repoUrl, analysis.commit, functionId, tree)
      }
      const root = tree.roots[0]
      setShown({ tree, root })
      select(root)
      window.scrollTo({ top: 0, behavior: 'smooth' })
    },
    [analysis, select],
  )
  const currentFiles = useMemo(
    () => (!shown ? [] : shown.root ? [shown.root.file] : [...new Set(shown.tree.roots.map((r) => r.file))]),
    [shown],
  )

  const layout = useMemo(() => (shown ? layoutTree(shown.tree.roots, 'Program.cs') : null), [shown])

  // Arrow points down when expanded, up when collapsed; hovering flips it (CSS group-hover, as in the design)
  const turn = isDocsExpanded ? 'rotate-0 group-hover:rotate-180' : 'rotate-180 group-hover:rotate-0'

  if (!analysis || !shown || !layout) {
    return (
      <div className="relative w-full h-screen overflow-hidden bg-white flex items-center justify-center px-6">
        <WelcomeNodes watch={`${shakeKey}|${showError}`} />
        <form
          key={shakeKey}
          onSubmit={handleSubmit}
          noValidate
          className={`relative z-10 w-full max-w-sm flex flex-col gap-4 ${showError ? 'animate-shake' : ''}`}
        >
          <div className="text-center mb-2">
            <MainNode />
            <h1 className="text-xl font-semibold tracking-tight text-slate-950">Divebell</h1>
            <p className="mt-1 text-sm font-medium text-slate-700">Never dive into a codebase alone.</p>
            <p className="mt-2 text-sm text-slate-500">
              Map what calls what in any GitHub repository, then read each function explained at the depth you
              choose, from “like I’m five” to “35 years in”.
            </p>
          </div>
          <div className="flex flex-col gap-3">
            <TextInput
              value={repoUrl}
              onChange={(v) => {
                setRepoUrl(v)
                if (showError) setShowError('')
              }}
              placeholder="GitHub repository (https://github.com/owner/repo)"
              label="GitHub repository URL"
              invalid={!!showError && !repoUrl.trim()}
            />
            <TextInput
              value={branch}
              onChange={(v) => {
                setBranch(v)
                if (showError) setShowError('')
              }}
              placeholder="Branch (e.g. main)"
              label="Branch"
              invalid={!!showError && !branch.trim()}
            />
          </div>

          {showError && (
            <p className="text-xs text-red-600 text-center" role="alert">
              {showError}
            </p>
          )}

          <button
            type="submit"
            disabled={startedAt !== null}
            className="w-full py-3 px-4 text-sm font-medium text-white bg-slate-900 hover:bg-slate-800 active:scale-[0.99] disabled:opacity-70 disabled:cursor-progress rounded-xl transition-all cursor-pointer flex items-center justify-center gap-2"
          >
            {startedAt !== null ? (
              <>
                <span className="w-3.5 h-3.5 rounded-full border-2 border-white/30 border-t-white animate-spin" />
                Downloading, parsing, building the graph… {elapsed} s
              </>
            ) : (
              'Analyze'
            )}
          </button>
        </form>
      </div>
    )
  }

  return (
    <div className={`relative w-full bg-[#0B0F17] flex flex-col ${isDocsExpanded ? 'min-h-screen' : 'h-screen overflow-hidden'}`}>
      <RootPicker
        key={analysis.commit} // a new analysis starts with a new file list
        repoUrl={analysis.repoUrl}
        commit={analysis.commit}
        currentFiles={currentFiles}
        currentRoot={shown.root}
        rootCount={shown.tree.roots.length}
        onChangeRoot={changeRoot}
      />
      {/* Graph above the white area; grows to the full height when the white area folds away */}
      <section
        className={`w-full shrink-0 overflow-hidden transition-[height,opacity] duration-700 ${EASE} animate-[graph-in_700ms_cubic-bezier(0.22,1,0.36,1)] ${
          isDocsExpanded ? 'h-[46vh] min-h-[320px]' : 'h-[calc(100vh-52px)]'
        }`}
      >
        <CallGraph
          key={`${analysis.commit}:${shown.root?.id ?? 'Program.cs'}`} // a new tree starts with a fitted view
          layout={layout}
          title={shown.root ? `${functionTitle(shown.root)} · call tree` : 'Program.cs · call graph'}
          stats={analysis.stats}
          selectedId={current?.id ?? null}
          onSelect={select}
          onOverview={shown.root ? showOverview : null}
          loading={treeLoading}
        />
      </section>

      {/* White area: the current function's panel, or a 52px bar at the bottom */}
      <main
        className={`w-full bg-white rounded-t-3xl shadow-[0_-16px_48px_rgba(0,0,0,0.35)] transition-[border-radius,box-shadow] duration-700 ${EASE} ${
          isDocsExpanded ? 'flex-1 min-h-[54vh]' : 'h-[52px] shrink-0 overflow-hidden'
        }`}
      >
        {/* Top-center arrow bar from the design: purple fill from the middle out, chevron flips on hover */}
        <div className="relative z-20 w-full h-[52px] shrink-0 flex">
          <HoverFill
            onClick={handleToggleDocs}
            expanded={isDocsExpanded}
            label={isDocsExpanded ? 'Collapse documentation to bottom' : 'Expand documentation'}
            className="w-full h-full rounded-t-3xl"
          >
            <Chevron path={CHEVRON.down} turn={turn} />
          </HoverFill>
        </div>

        {showError && <p className="max-w-4xl mx-auto px-10 text-sm text-red-600">{showError}</p>}

        {current ? (
          <FunctionPanel
            fn={current}
            repoUrl={analysis.repoUrl}
            repo={analysis.repo}
            commit={analysis.commit}
            level={level}
            onLevel={changeLevel}
            canBack={history.index > 0}
            canForward={history.index < history.items.length - 1}
            onBack={back}
            onForward={forward}
            onDisplayTree={displayCurrentTree}
            showingItsTree={shown.root?.id === current.id}
            onReset={handleReset}
          />
        ) : (
          <p className="max-w-4xl mx-auto px-10 py-12 text-slate-500">
            This commit has no functions in a Program.cs.{' '}
            <button type="button" onClick={handleReset} className="underline cursor-pointer">
              Try another repository
            </button>
          </p>
        )}
      </main>
    </div>
  )
}

function TextInput({ value, onChange, placeholder, label, invalid }: {
  value: string
  onChange: (value: string) => void
  placeholder: string
  label: string
  invalid: boolean
}) {
  return (
    <input
      type="text"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      placeholder={placeholder}
      aria-label={label}
      className={`w-full px-4 py-3 text-sm text-slate-900 placeholder:text-slate-400 bg-white border rounded-xl transition-colors focus:outline-none focus:ring-2 focus:ring-slate-900/10 ${
        invalid ? 'border-red-400 focus:border-red-500' : 'border-slate-200 focus:border-slate-900'
      }`}
    />
  )
}

function useElapsed(startedAt: number | null): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (startedAt === null) return
    const timer = setInterval(() => setNow(Date.now()), 500)
    return () => clearInterval(timer)
  }, [startedAt])
  return startedAt === null ? 0 : Math.max(0, Math.floor((now - startedAt) / 1000))
}
