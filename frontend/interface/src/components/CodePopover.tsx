// A function's code, next to its row in the file tree. Hovering shows it; a click inside pins it: then it stays,
// scrolls, and closes on its X or on a click anywhere outside it, which closes only the popup, never the modal
// behind it (that click is swallowed). Escape closes it first, too.
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { cachedSource, loadSource } from '../api'
import type { FileFunction } from '../api'
import { functionTitle } from '../layout'

export type Anchor = { left: number; top: number; bottom: number } // the row's box and the pointer, in viewport px

type Props = {
  fn: FileFunction
  repoUrl: string
  commit: string
  anchor: Anchor
  pinned: boolean
  onPin: () => void
  onClose: () => void
  onMouseEnter: () => void
  onMouseLeave: () => void
}

const WIDTH = 640
const GAP = 6

export default function CodePopover({ fn, repoUrl, commit, anchor, pinned, onPin, onClose, onMouseEnter, onMouseLeave }: Props) {
  const box = useRef<HTMLDivElement>(null)
  const body = useRef<HTMLDivElement>(null)
  const [text, setText] = useState<string | undefined>(() => cachedSource(repoUrl, commit, fn.file))
  const [error, setError] = useState('')
  const [overflowing, setOverflowing] = useState(false)

  useEffect(() => {
    // one popup per function (it's keyed by the function's id), so the state above starts fresh for each
    let live = true
    loadSource(repoUrl, commit, fn.file).then(
      (t) => live && setText(t),
      (e: unknown) => live && setError(e instanceof Error ? e.message : String(e)),
    )
    return () => {
      live = false
    }
  }, [repoUrl, commit, fn.file])

  // Pinned: a press outside closes the popup and nothing else, so the modal and the tree stay as they were
  useEffect(() => {
    if (!pinned) return
    const onDown = (e: MouseEvent) => {
      if (box.current?.contains(e.target as Node)) return
      e.stopPropagation()
      e.preventDefault()
      swallowNextClick() // the press's click comes on mouseup, after this popup is gone
      onClose()
    }
    document.addEventListener('mousedown', onDown, true)
    return () => document.removeEventListener('mousedown', onDown, true)
  }, [pinned, onClose])

  // Escape closes the popup before the modal: this listener runs first and stops the event
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      e.stopPropagation()
      onClose()
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [onClose])

  const lines = useMemo(
    () => (text === undefined ? null : functionLines(text, fn.line, fn.end_line)),
    [text, fn.line, fn.end_line],
  )

  useLayoutEffect(() => {
    const el = body.current
    setOverflowing(!!el && (el.scrollHeight > el.clientHeight + 1 || el.scrollWidth > el.clientWidth + 1))
  }, [lines, pinned])

  // Below the row if there's room, else above it; never past the window's edges
  const vw = window.innerWidth
  const vh = window.innerHeight
  const width = Math.min(WIDTH, vw - 32)
  const left = Math.min(Math.max(anchor.left - 40, 16), vw - width - 16)
  const below = vh - anchor.bottom - GAP - 16
  const above = anchor.top - GAP - 16
  const placeBelow = below >= 240 || below >= above
  const maxHeight = Math.min(placeBelow ? below : above, vh * 0.6)
  const position = placeBelow ? { top: anchor.bottom + GAP } : { bottom: vh - anchor.top + GAP }

  return createPortal(
    <div
      ref={box}
      role="dialog"
      aria-label={`Code of ${functionTitle(fn)}`}
      onMouseDown={() => !pinned && onPin()}
      onMouseEnter={onMouseEnter}
      onMouseLeave={onMouseLeave}
      style={{ left, width, maxHeight, ...position }}
      className={`fixed z-[60] flex flex-col rounded-xl border bg-[#0B0F17] shadow-[0_16px_48px_rgba(0,0,0,0.6)] animate-[fade-in_120ms_ease-out] ${
        pinned ? 'border-[#7F52FF]/70' : 'border-slate-700 cursor-pointer'
      }`}
    >
      {pinned && (
        <button
          type="button"
          onClick={onClose}
          aria-label="Close code"
          className="absolute -top-2.5 -right-2.5 z-10 grid place-items-center w-6 h-6 rounded-full bg-red-500 text-white shadow-lg ring-2 ring-black/40 hover:bg-red-600 active:scale-95 transition-all cursor-pointer"
        >
          <svg viewBox="0 0 16 16" className="w-3 h-3" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden="true">
            <path d="M4 4l8 8M12 4l-8 8" />
          </svg>
        </button>
      )}

      <div className="shrink-0 flex items-baseline gap-2 px-3.5 py-2 border-b border-slate-800 text-xs">
        <span className="font-mono text-slate-100 truncate">
          {fn.owner && fn.kind !== 'constructor' && <span className="text-slate-500">{fn.owner}.</span>}
          {functionTitle(fn)}
        </span>
        <span className="shrink-0 font-mono text-slate-500">
          {fn.file.split('/').pop()}:{fn.line}–{fn.end_line}
        </span>
        <span className="ml-auto shrink-0 pr-2 text-[11px] text-slate-500">{pinned ? 'pinned' : 'click to pin'}</span>
      </div>

      <div ref={body} className={`relative min-h-0 flex-1 ${pinned ? 'overflow-auto' : 'overflow-hidden'}`}>
        {error ? (
          <p className="px-3.5 py-3 text-xs text-red-400">{error}</p>
        ) : lines === null ? (
          <p className="px-3.5 py-3 text-xs text-slate-500">Loading the code…</p>
        ) : (
          <pre className="py-2 font-mono text-[12px] leading-[1.55] text-slate-200">
            {lines.map((line, i) => (
              <div key={i} className="flex">
                <span className="sticky left-0 w-12 shrink-0 select-none bg-[#0B0F17] pr-3 text-right text-slate-600">
                  {fn.line + i}
                </span>
                <span className="whitespace-pre pr-4">{line || ' '}</span>
              </div>
            ))}
          </pre>
        )}
        {!pinned && overflowing && (
          <div className="pointer-events-none sticky bottom-0 h-10 -mt-10 bg-gradient-to-t from-[#0B0F17] to-transparent" />
        )}
      </div>
      {!pinned && overflowing && (
        <p className="shrink-0 px-3.5 py-1.5 border-t border-slate-800 text-[11px] text-slate-500">
          Longer than this: click to pin, then scroll.
        </p>
      )}
    </div>,
    document.body,
  )
}

/** Stops the next click anywhere on the page (or forgets about it after a second, if none comes). */
function swallowNextClick(): void {
  const swallow = (e: MouseEvent) => {
    e.stopPropagation()
    e.preventDefault()
    done()
  }
  const done = () => {
    document.removeEventListener('click', swallow, true)
    clearTimeout(timer)
  }
  const timer = setTimeout(done, 1000)
  document.addEventListener('click', swallow, true)
}

/** The function's lines, with the indentation they all share removed. */
function functionLines(text: string, start: number, end: number): string[] {
  const lines = text.split(/\r?\n/).slice(start - 1, end)
  const indents = lines.filter((l) => l.trim()).map((l) => l.length - l.trimStart().length)
  const shared = indents.length ? Math.min(...indents) : 0
  return lines.map((l) => l.slice(Math.min(shared, l.length - l.trimStart().length)))
}
