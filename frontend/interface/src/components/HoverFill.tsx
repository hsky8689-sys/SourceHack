// The design's top-center arrow bar effect: a dark purple fill that grows from the middle out to both
// sides on hover, and the icon or text turning light. Pure CSS (group-hover), so hovering re-renders nothing.
import type { ReactNode } from 'react'

const EASE = 'ease-[cubic-bezier(0.22,1,0.36,1)]'

type Props = {
  children: ReactNode
  onClick: () => void
  label: string
  disabled?: boolean
  expanded?: boolean
  className?: string
}

export default function HoverFill({ children, onClick, label, disabled = false, expanded, className = '' }: Props) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      aria-expanded={expanded}
      className={`group relative flex items-center justify-center overflow-hidden bg-transparent focus:outline-none ${
        disabled ? 'opacity-35 pointer-events-none' : 'cursor-pointer'
      } ${className}`}
    >
      <span
        aria-hidden="true"
        className={`absolute inset-0 bg-[#1E1B4B] origin-center scale-x-0 group-hover:scale-x-100 transition-transform duration-500 ${EASE}`}
      />
      <span
        className={`relative z-10 flex items-center gap-2 text-slate-600 group-hover:text-purple-100 transition-colors duration-400 ${EASE}`}
      >
        {children}
      </span>
    </button>
  )
}

/** A chevron that turns with the design's easing. `turn` holds Tailwind rotate/translate classes. */
export function Chevron({ path, turn = '' }: { path: string; turn?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={`w-5 h-5 transition-transform duration-400 ${EASE} ${turn}`}
    >
      <path d={path} />
    </svg>
  )
}
