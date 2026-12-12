import { FormEvent, useState } from 'react';
import KotlinGraph from './components/KotlinGraph';
import PrintlnDocs from './components/PrintlnDocs';

export default function App() {
  const [firstInput, setFirstInput] = useState('');
  const [secondInput, setSecondInput] = useState('');
  const [isSubmitted, setIsSubmitted] = useState(false);
  const [isDocsExpanded, setIsDocsExpanded] = useState(true);
  const [isArrowHovered, setIsArrowHovered] = useState(false);
  const [showError, setShowError] = useState(false);
  const [shakeKey, setShakeKey] = useState(0);

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (!firstInput.trim() || !secondInput.trim()) {
      setShowError(true);
      setShakeKey((k) => k + 1);
      return;
    }
    setShowError(false);
    setIsSubmitted(true);
    setIsDocsExpanded(true);
  };

  const handleReset = () => {
    setIsSubmitted(false);
    setIsDocsExpanded(true);
    setIsArrowHovered(false);
    setShowError(false);
  };

  const handleToggleDocs = () => {
    setIsDocsExpanded((prev) => {
      const next = !prev;
      if (!next) {
        window.scrollTo(0, 0);
      }
      return next;
    });
  };

  // Arrow points down when expanded (up), and up when collapsed (at bottom).
  // Hovering smoothly flips its direction (down <-> up).
  const arrowPointsUp = isDocsExpanded ? isArrowHovered : !isArrowHovered;

  return (
    <div
      className={`relative w-full bg-[#0B0F17] flex flex-col ${
        !isSubmitted || !isDocsExpanded
          ? 'h-screen overflow-hidden'
          : 'min-h-screen'
      }`}
    >
      {/* Graph-like structure above the white area; slides smoothly to center when white area collapses */}
      <section
        aria-hidden={!isSubmitted}
        className={`w-full shrink-0 overflow-hidden transition-[height,opacity] duration-700 ease-[cubic-bezier(0.22,1,0.36,1)] ${
          !isSubmitted
            ? 'h-0 opacity-0'
            : isDocsExpanded
              ? 'h-[46vh] min-h-[320px] opacity-100'
              : 'h-[calc(100vh-52px)] opacity-100'
        }`}
      >
        {isSubmitted && <KotlinGraph />}
      </section>

      {/* White area: full-screen form initially, scrollable full page when expanded, or 52px bottom arrow bar when collapsed */}
      <main
        className={`w-full bg-white transition-[border-radius,box-shadow] duration-700 ease-[cubic-bezier(0.22,1,0.36,1)] ${
          !isSubmitted
            ? 'h-screen overflow-hidden flex items-center justify-center px-6'
            : isDocsExpanded
              ? 'flex-1 min-h-[54vh] rounded-t-3xl shadow-[0_-16px_48px_rgba(0,0,0,0.35)]'
              : 'h-[52px] shrink-0 overflow-hidden rounded-t-3xl shadow-[0_-16px_48px_rgba(0,0,0,0.35)]'
        }`}
      >
        {!isSubmitted ? (
          <form
            key={shakeKey}
            onSubmit={handleSubmit}
            noValidate
            className={`w-full max-w-sm flex flex-col gap-4 ${
              showError ? 'animate-shake' : ''
            }`}
          >
            <div className="flex flex-col gap-3">
              <input
                type="text"
                value={firstInput}
                onChange={(e) => {
                  setFirstInput(e.target.value);
                  if (showError) setShowError(false);
                }}
                placeholder="Package (e.g. kotlin.io)"
                aria-label="First text input"
                className={`w-full px-4 py-3 text-sm text-slate-900 placeholder:text-slate-400 bg-white border rounded-xl transition-colors focus:outline-none focus:ring-2 focus:ring-slate-900/10 ${
                  showError && !firstInput.trim()
                    ? 'border-red-400 focus:border-red-500'
                    : 'border-slate-200 focus:border-slate-900'
                }`}
              />
              <input
                type="text"
                value={secondInput}
                onChange={(e) => {
                  setSecondInput(e.target.value);
                  if (showError) setShowError(false);
                }}
                placeholder="Function (e.g. println)"
                aria-label="Second text input"
                className={`w-full px-4 py-3 text-sm text-slate-900 placeholder:text-slate-400 bg-white border rounded-xl transition-colors focus:outline-none focus:ring-2 focus:ring-slate-900/10 ${
                  showError && !secondInput.trim()
                    ? 'border-red-400 focus:border-red-500'
                    : 'border-slate-200 focus:border-slate-900'
                }`}
              />
            </div>

            {showError && (
              <p className="text-xs text-red-600 text-center" role="alert">
                Please fill in both inputs before submitting.
              </p>
            )}

            <button
              type="submit"
              className="w-full py-3 px-4 text-sm font-medium text-white bg-slate-900 hover:bg-slate-800 active:scale-[0.99] rounded-xl transition-all cursor-pointer"
            >
              Submit
            </button>
          </form>
        ) : (
          <>
            {/* Select-like top-center arrow bar with center-outward dark purple hover background */}
            <div className="relative z-20 w-full h-[52px] shrink-0 flex items-center justify-center bg-transparent">
              <button
                type="button"
                onClick={handleToggleDocs}
                onMouseEnter={() => setIsArrowHovered(true)}
                onMouseLeave={() => setIsArrowHovered(false)}
                aria-expanded={isDocsExpanded}
                aria-label={
                  isDocsExpanded
                    ? 'Collapse documentation to bottom'
                    : 'Expand documentation'
                }
                className="relative w-full h-full flex items-center justify-center bg-transparent cursor-pointer focus:outline-none"
              >
                {/* Dark purple background expanding from middle to left & right simultaneously */}
                <span
                  aria-hidden="true"
                  className={`absolute inset-0 bg-[#1E1B4B] origin-center transition-transform duration-500 ease-[cubic-bezier(0.22,1,0.36,1)] ${
                    isArrowHovered ? 'scale-x-100' : 'scale-x-0'
                  }`}
                />

                {/* Arrow icon that smoothly flips direction on hover and toggle */}
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth={2}
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  className={`relative z-10 w-5 h-5 transition-all duration-400 ease-[cubic-bezier(0.22,1,0.36,1)] ${
                    arrowPointsUp ? 'rotate-180' : 'rotate-0'
                  } ${isArrowHovered ? 'text-purple-100' : 'text-slate-600'}`}
                >
                  <path d="M6 9l6 6 6-6" />
                </svg>
              </button>
            </div>

            <PrintlnDocs
              firstValue={firstInput.trim()}
              secondValue={secondInput.trim()}
              onReset={handleReset}
            />
          </>
        )}
      </main>
    </div>
  );
}
