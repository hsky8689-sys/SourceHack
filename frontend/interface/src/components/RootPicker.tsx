// The root picker: a sticky button at the top of the page opens a modal with the repository's files.
// Pick a file (light orange), then one of its functions, and the graph is rebuilt with that function as its
// root. Most of a web app hangs under controllers, which the framework calls by reflection, so Program.cs's
// graph never reaches it; this is how the rest of the code gets a graph.
//
// The file list is fetched on the first open and kept here (and in api.ts per commit), so reopening is instant.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { loadFiles } from '../api'
import type { FileEntry, FileFunction, FunctionNode } from '../api'
import { functionTitle } from '../layout'
import CodePopover from './CodePopover'
import type { Anchor } from './CodePopover'

type Folder = { name: string; path: string; folders: Folder[]; files: FileEntry[] }

type Preview = { fn: FileFunction; anchor: Anchor }
type PreviewHandlers = { onPreview: (fn: FileFunction, row: DOMRect, x: number) => void; onPreviewLeave: () => void }

type Props = {
  repoUrl: string
  commit: string
  currentFiles: string[] // the file the shown graph starts in (Program.cs's graph may start in several)
  currentRoot: FunctionNode | null // null: the graph of Program.cs's functions
  rootCount: number
  onChangeRoot: (functionId: string) => Promise<void> // throws if the graph can't be built
}

export default function RootPicker({ repoUrl, commit, currentFiles, currentRoot, rootCount, onChangeRoot }: Props) {
  const [open, setOpen] = useState(false)
  const [files, setFiles] = useState<FileEntry[] | null>(null)
  const [loadError, setLoadError] = useState('')
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  const [selected, setSelected] = useState<FileFunction | null>(null)
  const [building, setBuilding] = useState(false)
  const [buildError, setBuildError] = useState('')
  const trigger = useRef<HTMLButtonElement>(null)

  // The code popup: shown after a short hover over a function, pinned by a click inside it
  const [preview, setPreview] = useState<Preview | null>(null)
  const [pinned, setPinned] = useState(false)
  const pinnedRef = useRef(false)
  const shownRef = useRef(false)
  const openTimer = useRef<ReturnType<typeof setTimeout>>(undefined)
  const closeTimer = useRef<ReturnType<typeof setTimeout>>(undefined)
  useLayoutEffect(() => {
    // read by the hover handlers, which are created once and must see the latest state
    pinnedRef.current = pinned
    shownRef.current = preview !== null
  }, [pinned, preview])
  useEffect(() => () => {
    clearTimeout(openTimer.current)
    clearTimeout(closeTimer.current)
  }, [])

  const previewHandlers = useMemo<PreviewHandlers>(() => ({
    onPreview: (fn, row, x) => {
      if (pinnedRef.current) return
      clearTimeout(closeTimer.current)
      clearTimeout(openTimer.current)
      // the first popup waits for a deliberate hover; moving on to the next row switches quickly
      openTimer.current = setTimeout(() => setPreview({ fn, anchor: { left: x, top: row.top, bottom: row.bottom } }),
        shownRef.current ? 90 : 380)
    },
    onPreviewLeave: () => {
      if (pinnedRef.current) return
      clearTimeout(openTimer.current)
      closeTimer.current = setTimeout(() => setPreview(null), 220) // time to move into the popup
    },
  }), [])
  const keepPreview = useCallback(() => clearTimeout(closeTimer.current), [])
  const leavePreview = useCallback(() => {
    if (!pinnedRef.current) closeTimer.current = setTimeout(() => setPreview(null), 220)
  }, [])
  const pin = useCallback(() => {
    clearTimeout(closeTimer.current)
    setPinned(true)
  }, [])
  const closePreview = useCallback(() => {
    clearTimeout(openTimer.current)
    clearTimeout(closeTimer.current)
    setPinned(false)
    setPreview(null)
  }, [])

  const tree = useMemo(() => (files ? buildTree(files) : null), [files])

  const fetchFiles = useCallback(() => {
    setLoadError('')
    loadFiles(repoUrl, commit).then(
      (response) => {
        setFiles(response.files)
        // open the way to the current file, and everything when the repository is small
        const open = new Set<string>(currentFiles)
        for (const file of currentFiles) {
          const parts = file.split('/')
          for (let i = 1; i < parts.length; i++) open.add(parts.slice(0, i).join('/'))
        }
        if (response.files.length <= 40) for (const f of response.files) addAncestors(open, f.path)
        setExpanded(open)
      },
      (error: unknown) => setLoadError(error instanceof Error ? error.message : String(error)),
    )
  }, [repoUrl, commit, currentFiles])

  const show = () => {
    setOpen(true)
    setBuildError('')
    if (!files) fetchFiles()
  }
  const close = useCallback(() => {
    closePreview()
    setOpen(false)
    trigger.current?.focus()
  }, [closePreview])

  const toggle = useCallback((path: string) => {
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(path)) next.delete(path)
      else next.add(path)
      return next
    })
  }, [])

  const build = async () => {
    if (!selected) return
    setBuilding(true)
    setBuildError('')
    try {
      await onChangeRoot(selected.id)
      setSelected(null)
      close()
    } catch (error) {
      setBuildError(error instanceof Error ? error.message : String(error))
    } finally {
      setBuilding(false)
    }
  }

  const canBuild = selected !== null && selected.id !== currentRoot?.id && !building

  return (
    <>
      <div className="sticky top-0 z-40 h-0 flex justify-center pointer-events-none">
        <button
          ref={trigger}
          type="button"
          onClick={show}
          aria-haspopup="dialog"
          className="pointer-events-auto mt-3 flex items-center gap-2 px-3.5 py-1.5 rounded-full text-xs font-medium text-slate-100 bg-slate-900/85 backdrop-blur-md border border-slate-700/70 shadow-lg hover:bg-slate-800 hover:border-[#7F52FF]/70 transition-colors cursor-pointer"
        >
          <FolderIcon className="w-3.5 h-3.5 text-orange-300" />
          Change root function
        </button>
      </div>

      {open && (
        <Modal onClose={close} labelledBy="root-picker-title">
          <h2 id="root-picker-title" className="sr-only">
            Choose the function the graph starts from
          </h2>
          <div className="h-full min-h-0 flex flex-col gap-4">
            {/* 1. what the graph shows now */}
            <section className="shrink-0 rounded-xl border border-slate-800 bg-[#121826] px-4 py-3">
              <p className="text-[11px] font-medium uppercase tracking-wider text-slate-500">Current file</p>
              <p className="mt-0.5 font-mono text-sm text-orange-300 truncate" title={currentFiles.join(', ')}>
                {currentFiles.join(', ') || '—'}
              </p>
              <p className="mt-2.5 text-[11px] font-medium uppercase tracking-wider text-slate-500">Root function</p>
              <p className="mt-0.5 font-mono text-sm text-slate-100 truncate">
                {currentRoot ? qualifiedName(currentRoot) : `All ${rootCount} functions declared in Program.cs`}
              </p>
            </section>

            {/* 2. the repository's files: folders grey, files light orange, a file's functions under it */}
            <section
              aria-label="Files"
              className="flex-1 min-h-0 overflow-auto rounded-xl border border-slate-800 bg-[#121826] py-2"
              onScroll={() => !pinnedRef.current && preview && closePreview()} // the row it points at moved
            >
              {loadError ? (
                <div className="px-4 py-3 text-sm text-red-400">
                  {loadError}{' '}
                  <button type="button" onClick={fetchFiles} className="underline cursor-pointer text-slate-300">
                    Try again
                  </button>
                </div>
              ) : !tree ? (
                <p className="px-4 py-3 text-sm text-slate-500 flex items-center gap-2">
                  <span className="w-3.5 h-3.5 rounded-full border-2 border-slate-600 border-t-slate-300 animate-spin" />
                  Loading the file tree…
                </p>
              ) : tree.folders.length === 0 && tree.files.length === 0 ? (
                <p className="px-4 py-3 text-sm text-slate-500">This commit declares no functions.</p>
              ) : (
                <FolderContents
                  folder={tree}
                  depth={0}
                  expanded={expanded}
                  onToggle={toggle}
                  selectedId={selected?.id ?? null}
                  currentId={currentRoot?.id ?? null}
                  onSelect={setSelected}
                  preview={previewHandlers}
                />
              )}
            </section>

            {/* 3. the action */}
            <div className="shrink-0 flex flex-col gap-2">
              <p className="text-xs text-slate-400 truncate min-h-4">
                {selected ? (
                  <>
                    Selected: <span className="font-mono text-slate-200">{qualifiedName(selected)}</span>
                    <span className="text-slate-500"> · {selected.file}:{selected.line}</span>
                  </>
                ) : (
                  'Open a file and pick one of its functions.'
                )}
              </p>
              {buildError && (
                <p className="text-xs text-red-400" role="alert">
                  {buildError}
                </p>
              )}
              <button
                type="button"
                onClick={build}
                disabled={!canBuild}
                className="w-full py-3 px-4 rounded-xl text-sm font-medium text-white bg-[#7F52FF] hover:bg-[#6E40F5] active:scale-[0.99] disabled:opacity-40 disabled:cursor-not-allowed disabled:active:scale-100 transition-all cursor-pointer flex items-center justify-center gap-2"
              >
                {building && <span className="w-3.5 h-3.5 rounded-full border-2 border-white/30 border-t-white animate-spin" />}
                Change current root function and build its dependency graph
              </button>
            </div>
          </div>
          {preview && (
            <CodePopover
              key={preview.fn.id}
              fn={preview.fn}
              repoUrl={repoUrl}
              commit={commit}
              anchor={preview.anchor}
              pinned={pinned}
              onPin={pin}
              onClose={closePreview}
              onMouseEnter={keepPreview}
              onMouseLeave={leavePreview}
            />
          )}
        </Modal>
      )}
    </>
  )
}

function FolderContents({ folder, depth, expanded, onToggle, selectedId, currentId, onSelect, preview }: {
  folder: Folder
  depth: number
  expanded: Set<string>
  onToggle: (path: string) => void
  selectedId: string | null
  currentId: string | null
  onSelect: (fn: FileFunction) => void
  preview: PreviewHandlers
}) {
  const indent = { paddingLeft: 12 + depth * 16 }
  return (
    <ul>
      {folder.folders.map((sub) => {
        const isOpen = expanded.has(sub.path)
        return (
          <li key={sub.path}>
            <button
              type="button"
              onClick={() => onToggle(sub.path)}
              aria-expanded={isOpen}
              style={indent}
              className="w-full flex items-center gap-1.5 pr-3 py-1 text-left text-[13px] text-slate-500 hover:text-slate-300 hover:bg-white/[0.03] cursor-pointer"
            >
              <Caret open={isOpen} />
              <FolderIcon className="w-3.5 h-3.5 shrink-0" />
              <span className="truncate">{sub.name}</span>
            </button>
            {isOpen && (
              <FolderContents
                folder={sub}
                depth={depth + 1}
                expanded={expanded}
                onToggle={onToggle}
                selectedId={selectedId}
                currentId={currentId}
                onSelect={onSelect}
                preview={preview}
              />
            )}
          </li>
        )
      })}
      {folder.files.map((file) => {
        const isOpen = expanded.has(file.path)
        return (
          <li key={file.path}>
            <button
              type="button"
              onClick={() => onToggle(file.path)}
              aria-expanded={isOpen}
              style={indent}
              className={`w-full flex items-center gap-1.5 pr-3 py-1 text-left text-[13px] text-orange-300 hover:text-orange-200 hover:bg-orange-400/10 cursor-pointer ${
                isOpen ? 'bg-orange-400/[0.06]' : ''
              }`}
            >
              <Caret open={isOpen} />
              <FileIcon className="w-3.5 h-3.5 shrink-0" />
              <span className="truncate">{file.path.split('/').pop()}</span>
              <span className="ml-auto shrink-0 text-[11px] text-slate-600">{file.functions.length}</span>
            </button>
            {isOpen && (
              <ul>
                {file.functions.map((fn) => (
                  <li key={fn.id}>
                    <FunctionRow
                      fn={fn}
                      depth={depth + 1}
                      selected={fn.id === selectedId}
                      current={fn.id === currentId}
                      onSelect={onSelect}
                      preview={preview}
                    />
                  </li>
                ))}
              </ul>
            )}
          </li>
        )
      })}
    </ul>
  )
}

function FunctionRow({ fn, depth, selected, current, onSelect, preview }: {
  fn: FileFunction
  depth: number
  selected: boolean
  current: boolean
  onSelect: (fn: FileFunction) => void
  preview: PreviewHandlers
}) {
  return (
    <button
      type="button"
      onClick={() => onSelect(fn)}
      onMouseEnter={(e) => preview.onPreview(fn, e.currentTarget.getBoundingClientRect(), e.clientX)}
      onMouseLeave={preview.onPreviewLeave}
      aria-pressed={selected}
      style={{ paddingLeft: 12 + depth * 16 + 20 }}
      className={`w-full flex items-center gap-2 pr-3 py-1 text-left font-mono text-[12px] cursor-pointer transition-colors ${
        selected ? 'bg-[#7F52FF]/25 text-white' : 'text-slate-300 hover:bg-white/[0.05] hover:text-white'
      }`}
    >
      <span className="w-6 shrink-0 text-right text-[11px] text-slate-600">{fn.line}</span>
      <span className="truncate">
        {fn.owner && fn.kind !== 'constructor' && <span className="text-slate-500">{fn.owner}.</span>}
        {functionTitle(fn)}
      </span>
      {fn.entry && (
        <span className="shrink-0 px-1.5 rounded bg-emerald-400/10 text-[10px] text-emerald-300">{fn.entry}</span>
      )}
      {current && <span className="shrink-0 px-1.5 rounded bg-[#7F52FF]/20 text-[10px] text-[#C4B5FD]">current root</span>}
    </button>
  )
}

function Modal({ onClose, labelledBy, children }: { onClose: () => void; labelledBy: string; children: ReactNode }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    const overflow = document.body.style.overflow
    document.body.style.overflow = 'hidden' // the page behind doesn't scroll while the modal is open
    return () => {
      window.removeEventListener('keydown', onKey)
      document.body.style.overflow = overflow
    }
  }, [onClose])

  return (
    // a press that starts on the blurred backdrop closes; one that starts inside the panel doesn't
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 backdrop-blur-md animate-[fade-in_160ms_ease-out]"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={labelledBy}
        className="relative h-[80vh] w-[70vw] min-w-[320px] rounded-2xl border border-slate-700/70 bg-[#0F1420] p-5 shadow-[0_24px_80px_rgba(0,0,0,0.6)] animate-[pop-in_200ms_cubic-bezier(0.22,1,0.36,1)]"
      >
        <button
          type="button"
          onClick={onClose}
          aria-label="Close"
          autoFocus
          className="absolute -top-3 -right-3 z-10 grid place-items-center w-8 h-8 rounded-full bg-red-500 text-white shadow-lg ring-4 ring-black/30 hover:bg-red-600 active:scale-95 transition-all cursor-pointer"
        >
          <svg viewBox="0 0 16 16" className="w-3.5 h-3.5" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true">
            <path d="M4 4l8 8M12 4l-8 8" />
          </svg>
        </button>
        {children}
      </div>
    </div>
  )
}

/** "Owner.Name(int, string)", or "new Owner(...)" for a constructor. */
function qualifiedName(fn: Pick<FunctionNode, 'name' | 'kind' | 'parameters' | 'owner'>): string {
  const title = functionTitle(fn)
  return fn.owner && fn.kind !== 'constructor' ? `${fn.owner}.${title}` : title
}

/** Folders from the file paths. A folder holding only one folder shows as one row ("src/Web"), as editors do. */
function buildTree(files: FileEntry[]): Folder {
  const root: Folder = { name: '', path: '', folders: [], files: [] }
  for (const file of files) {
    let folder = root
    for (const part of file.path.split('/').slice(0, -1)) {
      const path = folder.path ? `${folder.path}/${part}` : part
      let next = folder.folders.find((f) => f.path === path)
      if (!next) {
        next = { name: part, path, folders: [], files: [] }
        folder.folders.push(next)
      }
      folder = next
    }
    folder.files.push(file)
  }
  return compact(root)
}

function compact(folder: Folder): Folder {
  const folders = folder.folders.map((sub) => {
    let merged = compact(sub)
    while (merged.folders.length === 1 && merged.files.length === 0) {
      const only = merged.folders[0]
      merged = { ...only, name: `${merged.name}/${only.name}` }
    }
    return merged
  })
  folders.sort((a, b) => a.name.localeCompare(b.name))
  return { ...folder, folders }
}

function addAncestors(paths: Set<string>, file: string): void {
  const parts = file.split('/')
  for (let i = 1; i < parts.length; i++) paths.add(parts.slice(0, i).join('/'))
}

function Caret({ open }: { open: boolean }) {
  return (
    <svg viewBox="0 0 16 16" className={`w-3 h-3 shrink-0 transition-transform ${open ? 'rotate-90' : ''}`} fill="currentColor" aria-hidden="true">
      <path d="M6 4l4 4-4 4z" />
    </svg>
  )
}

function FolderIcon({ className }: { className: string }) {
  return (
    <svg viewBox="0 0 16 16" className={className} fill="currentColor" aria-hidden="true">
      <path d="M1.5 3.5A1 1 0 012.5 2.5h3.6l1.5 1.5h5.9a1 1 0 011 1v7.5a1 1 0 01-1 1h-11a1 1 0 01-1-1z" />
    </svg>
  )
}

function FileIcon({ className }: { className: string }) {
  return (
    <svg viewBox="0 0 16 16" className={className} fill="none" stroke="currentColor" strokeWidth="1.3" aria-hidden="true">
      <path d="M4 1.75h5.5L13 5.25v9H4z M9.5 1.75v3.5H13" strokeLinejoin="round" />
    </svg>
  )
}
