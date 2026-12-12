// The "current function" panel, in the order decided on 2026-12-12:
// 1) signature  2) explanation  3) example run  4) risky behaviour (dark orange)  5) ← display call tree →
import { memo, useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { LEVELS, loadDoc } from '../api'
import type { ApiError, Claim, Doc, Evidence, ExampleStep, FunctionNode } from '../api'
import { functionTitle } from '../layout'
import { CHEVRON } from './chevrons'
import HoverFill, { Chevron } from './HoverFill'

type Props = {
  fn: FunctionNode
  repoUrl: string
  repo: string
  commit: string
  level: number
  onLevel: (level: number) => void
  canBack: boolean
  canForward: boolean
  onBack: () => void
  onForward: () => void
  onDisplayTree: () => void
  showingItsTree: boolean
  onReset: () => void
}

const KEYWORDS = new Set(
  ('public private protected internal static async override virtual abstract sealed readonly extern unsafe partial ' +
    'void string int bool long double float decimal object var new return ref out in params this base dynamic char ' +
    'byte short uint ulong')
    .split(' '),
)

function FunctionPanel(props: Props) {
  const { fn, repoUrl, repo, commit, level } = props
  const [attempt, setAttempt] = useState(0) // "Try again" and "Generate new explanation" bump it
  const [result, setResult] = useState<{ key: string; doc?: Doc; error?: ApiError }>()
  const [regenerateError, setRegenerateError] = useState<{ key: string; message: string } | null>(null)
  const key = `${commit}|${fn.id}|${level}|${attempt}`

  useEffect(() => {
    let live = true
    loadDoc(repoUrl, commit, fn.id, level).then(
      (doc) => live && setResult({ key, doc }),
      (error: ApiError) => live && setResult({ key, error }),
    )
    return () => {
      live = false
    }
  }, [repoUrl, commit, fn.id, level, key])

  const current = result?.key === key ? result : undefined
  const levelName = LEVELS.find((l) => l.number === level)?.name ?? ''
  const docKey = `${commit}|${fn.id}|${level}`
  // Debug mode (temporary): the backend serves cached docs only, until a generate button asks for a new one.
  const needsGenerate = current?.error?.code === 'generate_response_required'

  // A new doc replaces the cached one in api.ts; bumping `attempt` makes the effect pick it up.
  // If it fails (budget used up, Gemini down), the old doc comes back and the reason shows by the button.
  const regenerate = () => {
    setRegenerateError(null)
    loadDoc(repoUrl, commit, fn.id, level, true, true).catch((error: ApiError) => {
      setRegenerateError({ key: docKey, message: error.message })
      setAttempt((a) => a + 1)
    })
    setAttempt((a) => a + 1)
  }

  // The first doc for this level, asked for by the user. The effect picks up the pending request; a failure
  // (budget used up, Gemini down) shows where the doc would be.
  const generate = () => {
    loadDoc(repoUrl, commit, fn.id, level, false, true).catch(() => undefined)
    setAttempt((a) => a + 1)
  }

  return (
    <article className="max-w-4xl mx-auto px-6 sm:px-10 py-10 sm:py-12 text-slate-900">
      {/* Breadcrumb, depth meter and reset */}
      <div className="flex flex-wrap items-center justify-between gap-4 pb-6 border-b border-slate-200">
        <nav aria-label="Breadcrumb" className="flex flex-wrap items-center gap-2 text-xs sm:text-sm font-mono text-slate-500 min-w-0">
          <span className="text-slate-700 font-medium">{repo}</span>
          <span className="px-1.5 py-0.5 rounded bg-slate-100 text-slate-500 text-[11px]">{commit.slice(0, 7)}</span>
          <span>/</span>
          <span className="text-slate-700 font-medium truncate">{fn.origin === 'library' ? fn.package : fn.file}</span>
          {fn.owner && (
            <>
              <span>/</span>
              <span className="text-[#6B38FB] font-semibold">{fn.owner}</span>
            </>
          )}
        </nav>
        <div className="flex flex-wrap items-center gap-3">
          <label className="flex items-center gap-2 text-xs text-slate-500">
            Explain for
            <select
              value={level}
              onChange={(e) => props.onLevel(Number(e.target.value))}
              className="px-2.5 py-1.5 text-xs font-medium text-slate-700 bg-slate-100 hover:bg-slate-200/80 rounded-lg border-0 cursor-pointer focus:outline-none focus:ring-2 focus:ring-slate-900/10"
            >
              {LEVELS.map((l) => (
                <option key={l.number} value={l.number}>
                  {l.number}. {l.name}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            onClick={current?.doc ? regenerate : generate}
            disabled={!current?.doc && !needsGenerate}
            title={
              current?.doc?.budget
                ? `Asks Gemini again: uses 1 of the ${current.doc.budget.repo_left} new explanations left today`
                : `Asks Gemini${current?.doc ? ' again' : ''}: uses 1 of today's new explanations for this repository`
            }
            className="flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-[#6B38FB] hover:text-[#4C1D95] bg-[#F4F0FF] hover:bg-[#E9E1FF] rounded-lg transition-colors cursor-pointer disabled:opacity-50 disabled:cursor-default"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" className={`w-3.5 h-3.5 ${current ? '' : 'animate-spin'}`}>
              <path d="M21 12a9 9 0 1 1-2.64-6.36M21 3v6h-6" />
            </svg>
            {needsGenerate ? 'Generate explanation' : 'Generate new explanation'}
          </button>
          <button
            type="button"
            onClick={props.onReset}
            className="px-3 py-1.5 text-xs font-medium text-slate-600 hover:text-slate-900 bg-slate-100 hover:bg-slate-200/80 rounded-lg transition-colors cursor-pointer"
          >
            New repository
          </button>
        </div>
      </div>
      {regenerateError?.key === docKey && (
        <p className="mt-3 rounded-lg border border-orange-200 bg-orange-50 px-3 py-2 text-xs text-orange-900" role="alert">
          No new explanation: {regenerateError.message} The one below is the previous explanation.
        </p>
      )}

      {/* Title & badges */}
      <header className="pt-8 pb-6">
        <div className="flex flex-wrap items-center gap-2 mb-4">
          <Badge>{fn.kind === 'lambda' ? 'request handler' : fn.kind}</Badge>
          <Badge>{fn.origin === 'library' ? `library · ${fn.package}` : 'your code'}</Badge>
          <span className="px-2.5 py-0.5 text-xs font-mono rounded-md bg-[#F4F0FF] text-[#6B38FB] border border-[#E4D9FF]">
            {fn.file}:{fn.line}
          </span>
        </div>
        <h1 className="text-3xl sm:text-4xl font-bold tracking-tight text-slate-950 font-mono break-words">
          {functionTitle(fn, false)}
        </h1>
      </header>

      {/* 1) Signature */}
      <Section title="Signature" aside={<CopyButton text={fn.signature} />}>
        <Signature fn={fn} />
      </Section>

      {!current ? (
        <Writing levelName={levelName} />
      ) : current.error ? (
        <p
          className={`mb-10 rounded-xl border p-4 text-sm ${
            current.error.status === 429 ? 'border-orange-200 bg-orange-50 text-orange-900' : 'border-slate-200 bg-slate-50 text-slate-700'
          }`}
        >
          {current.error.message}{' '}
          {needsGenerate ? (
            <button type="button" onClick={generate} className="underline text-[#6B38FB] cursor-pointer">
              Generate explanation
            </button>
          ) : current.error.status !== 429 && (
            <button type="button" onClick={() => setAttempt(attempt + 1)} className="underline text-[#6B38FB] cursor-pointer">
              Try again
            </button>
          )}
        </p>
      ) : (
        <DocSections doc={current.doc!} />
      )}

      {/* 5) Previous · display call tree · next */}
      <nav className="mt-12 flex items-stretch h-[52px] rounded-2xl border border-slate-200 overflow-hidden" aria-label="Function navigation">
        <HoverFill onClick={props.onBack} disabled={!props.canBack} label="Previous function" className="w-20 sm:w-28">
          <Chevron path={CHEVRON.left} turn="group-hover:-translate-x-1" />
        </HoverFill>
        <HoverFill
          onClick={props.onDisplayTree}
          disabled={props.showingItsTree}
          label="Display function call tree"
          className="flex-1 border-x border-slate-200"
        >
          <span className="text-sm font-medium">
            {props.showingItsTree ? 'Its call tree is on top' : 'Display function call tree'}
          </span>
        </HoverFill>
        <HoverFill onClick={props.onForward} disabled={!props.canForward} label="Next function" className="w-20 sm:w-28">
          <Chevron path={CHEVRON.right} turn="group-hover:translate-x-1" />
        </HoverFill>
      </nav>
    </article>
  )
}

export default memo(FunctionPanel)

// ---- the doc --------------------------------------------------------------------------------

function DocSections({ doc }: { doc: Doc }) {
  const [sourcesOpen, setSourcesOpen] = useState(false)
  const [showFailed, setShowFailed] = useState(false)
  const sourcesRef = useRef<HTMLDivElement>(null)
  const [citing, setCiting] = useState<{ id: string; clicks: number } | null>(null)

  // clicking "E3" opens the sources; then scroll to E3 and outline it (DOM only, no state)
  useEffect(() => {
    if (!citing || !sourcesOpen) return
    const target = sourcesRef.current?.querySelector<HTMLElement>(`[data-ev="${citing.id}"]`)
    if (!target) return
    target.scrollIntoView({ behavior: 'smooth', block: 'center' })
    target.classList.remove('flash')
    void target.offsetWidth // restart the animation
    target.classList.add('flash')
  }, [citing, sourcesOpen])

  const cite = (id: string) => {
    setSourcesOpen(true)
    setCiting((c) => ({ id, clicks: (c?.clicks ?? 0) + 1 })) // a new object even for the same id: flash again
  }

  const of = (section: Claim['section']) => doc.claims.filter((c) => c.section === section)
  const description = of('description')
  const parameters = of('parameter')
  const usage = of('usage')
  const errors = of('exception')
  const risks = of('risk')
  const cited = new Set([...doc.claims.flatMap((c) => c.evidence_ids), ...(doc.example?.steps.flatMap((s) => s.evidence_ids) ?? [])])
  const sources = doc.evidence.filter((e) => cited.has(e.id))

  return (
    <>
      {/* 2) Explanation */}
      <Section title="Explanation" aside={<span className="text-xs text-slate-400">{doc.level_name}</span>}>
        {doc.claims.length === 0 && <p className="text-sm text-slate-500">No sentence passed the checks.</p>}
        <div className="space-y-3 text-base text-slate-700 leading-relaxed">
          {description.map((c, i) => (
            <p key={i}>
              {c.text} <Cites ids={c.evidence_ids} onCite={cite} />
            </p>
          ))}
        </div>
        {(parameters.length > 0 || usage.length > 0 || errors.length > 0) && (
          <div className="mt-6 grid grid-cols-1 md:grid-cols-2 gap-6">
            <ClaimCard title="Parameters" claims={parameters} onCite={cite} />
            <ClaimCard title="How it is used" claims={usage} onCite={cite} />
            <ClaimCard title="Errors" claims={errors} onCite={cite} />
          </div>
        )}
      </Section>

      {/* 3) Example run */}
      <Section title="Example run" aside={<span className="text-xs text-slate-400">inputs chosen by Gemini</span>}>
        {doc.example ? (
          <div className="rounded-xl border border-slate-200 overflow-hidden bg-white">
            <div className="px-4 py-3 bg-slate-50 border-b border-slate-200">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400 mb-1">Inputs</div>
              <p className="text-sm text-slate-700">{doc.example.scenario}</p>
            </div>
            <ol className="divide-y divide-slate-100">
              {doc.example.steps.map((step, i) => (
                <li key={i} className="px-4 py-3 flex gap-3">
                  <span className="mt-0.5 w-6 h-6 shrink-0 rounded-full bg-[#F4F0FF] text-[#6B38FB] text-xs font-semibold flex items-center justify-center">
                    {i + 1}
                  </span>
                  <div className="min-w-0 flex-1">
                    <StepCode step={step} evidence={doc.evidence} />
                    <p className="mt-1.5 text-sm text-slate-700 leading-relaxed">
                      {step.text} <Cites ids={step.evidence_ids} onCite={cite} />
                    </p>
                  </div>
                </li>
              ))}
            </ol>
            <div className="px-4 py-3 bg-slate-50/80 border-t border-slate-200">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400 mb-1">Result</div>
              <p className="text-sm text-slate-700">{doc.example.result}</p>
            </div>
          </div>
        ) : (
          <p className="text-sm text-slate-500">No step of the example matched the code, so none is shown.</p>
        )}
      </Section>

      {/* 4) Risky behaviour: dark orange, not alarm red */}
      <Section title="Risky behavior" titleClass="text-orange-800">
        {risks.length === 0 ? (
          <p className="text-sm text-slate-500">Nothing risky in the evidence.</p>
        ) : (
          <ul className="space-y-3">
            {risks.map((c, i) => (
              <li key={i} className="flex gap-3 rounded-xl border border-orange-200 bg-orange-50/70 p-4 text-sm text-orange-900 leading-relaxed">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" className="w-4 h-4 mt-0.5 shrink-0 text-orange-700">
                  <path d="M12 9v4M12 17h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z" />
                </svg>
                <span>
                  {c.text} <Cites ids={c.evidence_ids} onCite={cite} tone="orange" />
                </span>
              </li>
            ))}
          </ul>
        )}
      </Section>

      {/* What it all cites, and how it was made */}
      <div className="border-t border-slate-200 pt-4 text-xs text-slate-500 space-y-3">
        <div className="flex flex-wrap items-center gap-x-5 gap-y-1">
          <button type="button" onClick={() => setSourcesOpen(!sourcesOpen)} className="font-medium text-[#6B38FB] hover:underline cursor-pointer">
            {sourcesOpen ? 'Hide' : 'Show'} the code it cites ({sources.length})
          </button>
          <span>{doc.cache === 'computed' ? `Written now by ${doc.model}` : `From the cache · ${doc.model}`}</span>
          {doc.budget && <span>{doc.budget.repo_left} new explanations left today for this repository</span>}
          {doc.unverified.length + doc.dropped_steps.length > 0 && (
            <button type="button" onClick={() => setShowFailed(!showFailed)} className="hover:underline cursor-pointer">
              {doc.unverified.length + doc.dropped_steps.length} failed the checks ({showFailed ? 'hide' : 'show'})
            </button>
          )}
        </div>
        {showFailed && (
          <ul className="space-y-1 line-through decoration-slate-300">
            {doc.unverified.map((c, i) => (
              <li key={`c${i}`}>{c.text} <span className="no-underline">· cites {c.evidence_ids.join(', ') || 'nothing'}</span></li>
            ))}
            {doc.dropped_steps.map((s, i) => (
              <li key={`s${i}`}>step at line {s.line}: {s.text}</li>
            ))}
          </ul>
        )}
        {sourcesOpen && (
          <div ref={sourcesRef} className="space-y-3 pt-1">
            {sources.map((e) => (
              <Source key={e.id} evidence={e} />
            ))}
          </div>
        )}
      </div>
    </>
  )
}

function Writing({ levelName }: { levelName: string }) {
  return (
    <div className="mb-10" aria-live="polite">
      <p className="flex items-center gap-2 text-sm text-slate-500 mb-4">
        <span className="w-3.5 h-3.5 rounded-full border-2 border-slate-200 border-t-[#7F52FF] animate-spin" />
        Gemini is writing the “{levelName}” explanation…
      </p>
      <div className="space-y-3 animate-pulse">
        <div className="h-4 rounded bg-slate-100 w-11/12" />
        <div className="h-4 rounded bg-slate-100 w-9/12" />
        <div className="h-24 rounded-xl bg-slate-100" />
        <div className="h-16 rounded-xl bg-orange-50" />
      </div>
    </div>
  )
}

function Section({ title, aside, titleClass = 'text-slate-500', children }: {
  title: string
  aside?: ReactNode
  titleClass?: string
  children: ReactNode
}) {
  return (
    <section className="mb-10">
      <div className="flex items-center justify-between mb-3">
        <h2 className={`text-xs font-semibold uppercase tracking-wider ${titleClass}`}>{title}</h2>
        {aside}
      </div>
      {children}
    </section>
  )
}

function Badge({ children }: { children: ReactNode }) {
  return (
    <span className="px-2.5 py-0.5 text-xs font-medium rounded-md bg-slate-100 text-slate-700 border border-slate-200/80">
      {children}
    </span>
  )
}

function ClaimCard({ title, claims, onCite }: { title: string; claims: Claim[]; onCite: (id: string) => void }) {
  if (claims.length === 0) return null
  return (
    <div className="rounded-xl border border-slate-200 p-5 bg-slate-50/50">
      <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-3">{title}</h3>
      <ul className="space-y-2 text-sm text-slate-600 leading-relaxed">
        {claims.map((c, i) => (
          <li key={i}>
            {c.text} <Cites ids={c.evidence_ids} onCite={onCite} />
          </li>
        ))}
      </ul>
    </div>
  )
}

function Cites({ ids, onCite, tone = 'purple' }: { ids: string[]; onCite: (id: string) => void; tone?: 'purple' | 'orange' }) {
  const colors = tone === 'orange'
    ? 'bg-orange-100 text-orange-800 border-orange-200 hover:border-orange-400'
    : 'bg-[#F4F0FF] text-[#6B38FB] border-[#E4D9FF] hover:border-[#6B38FB]'
  return (
    <span className="whitespace-nowrap">
      {ids.map((id) => (
        <button
          key={id}
          type="button"
          onClick={() => onCite(id)}
          title="Show the code this cites"
          className={`ml-1 px-1.5 rounded border font-mono text-[10px] align-middle cursor-pointer transition-colors ${colors}`}
        >
          {id}
        </button>
      ))}
    </span>
  )
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <button
      type="button"
      onClick={() => {
        navigator.clipboard?.writeText(text).catch(() => {})
        setCopied(true)
        window.setTimeout(() => setCopied(false), 1600)
      }}
      className="text-xs font-mono text-slate-500 hover:text-slate-900 transition-colors cursor-pointer"
    >
      {copied ? 'Copied' : 'Copy'}
    </button>
  )
}

/** The declaration, coloured like the design's code blocks. */
function Signature({ fn }: { fn: FunctionNode }) {
  const tokens = fn.signature.match(/[A-Za-z_][\w]*|\s+|[^\sA-Za-z_]+/g) ?? [fn.signature]
  return (
    <div className="rounded-xl bg-slate-950 text-slate-100 p-5 font-mono text-sm leading-7 overflow-x-auto border border-slate-800">
      {tokens.map((t, i) => {
        const color = KEYWORDS.has(t)
          ? 'text-purple-400'
          : t === fn.name
            ? 'text-sky-300'
            : /^[A-Z]/.test(t)
              ? 'text-amber-300'
              : 'text-slate-300'
        return (
          <span key={i} className={color}>
            {t}
          </span>
        )
      })}
    </div>
  )
}

/** The line of code a walkthrough step runs, taken from the evidence it cites. */
function StepCode({ step, evidence }: { step: ExampleStep; evidence: Evidence[] }) {
  const pattern = new RegExp(`^${step.line}\\| ?(.*)$`, 'm')
  let code: string | null = null
  let file = ''
  for (const id of step.evidence_ids) {
    const e = evidence.find((x) => x.id === id)
    const match = e ? pattern.exec(e.text) : null
    if (e && match) {
      code = match[1].trim()
      file = e.location.file.split('/').pop() ?? ''
      break
    }
  }
  return (
    <pre className="rounded-lg bg-slate-950 text-slate-100 px-3 py-2 font-mono text-xs leading-5 overflow-x-auto">
      <span className="select-none text-slate-500 mr-3">
        {file}:{step.line}
      </span>
      {code ?? ''}
    </pre>
  )
}

function Source({ evidence }: { evidence: Evidence }) {
  const isCode = evidence.kind === 'code' || evidence.kind === 'library-code'
  if (!isCode) {
    const labels: Partial<Record<Evidence['kind'], string>> = { unknown: 'not followed', registration: 'dependency injection', chain: 'called from' }
    const label = labels[evidence.kind] ?? evidence.kind
    return (
      <p data-ev={evidence.id} className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-slate-600">
        <span className="font-mono text-[#6B38FB] mr-2">{evidence.id}</span>
        {label}: {evidence.text.replace(/^UNKNOWN: /, '')}
      </p>
    )
  }
  const [header, ...lines] = evidence.text.split('\n')
  return (
    <figure data-ev={evidence.id} className="rounded-xl border border-slate-200 overflow-hidden">
      <figcaption className="flex items-center gap-2 px-4 py-2 bg-slate-50 border-b border-slate-200 font-mono text-[11px] text-slate-600">
        <span className="text-[#6B38FB] font-semibold">{evidence.id}</span>
        {header.startsWith('(source not available)') ? evidence.location.file : header}
        {evidence.kind === 'library-code' && (
          <span className="px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200">library</span>
        )}
      </figcaption>
      <pre className="p-4 bg-slate-950 text-slate-100 font-mono text-xs leading-6 overflow-x-auto max-h-80">
        {lines.map((line, i) => {
          const match = /^(\d+)\| ?(.*)$/.exec(line)
          return (
            <div key={i} className="whitespace-pre">
              {match ? (
                <>
                  <span className="inline-block w-10 pr-3 text-right text-slate-500 select-none">{match[1]}</span>
                  {match[2]}
                </>
              ) : (
                <span className="text-slate-500">{line}</span>
              )}
            </div>
          )
        })}
      </pre>
    </figure>
  )
}
