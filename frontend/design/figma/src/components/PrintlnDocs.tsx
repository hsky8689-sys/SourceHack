import { useState } from 'react';

interface PrintlnDocsProps {
  firstValue: string;
  secondValue: string;
  onReset: () => void;
}

const EXAMPLES = [
  {
    title: 'Printing strings and templates',
    code: `fun main() {
    val language = "Kotlin"
    println("Hello, $language!")
    println(42)
}`,
    output: `Hello, Kotlin!
42`,
  },
  {
    title: 'Printing null and custom objects',
    code: `data class User(val name: String)

fun main() {
    val user: User? = null
    println(user)
    println(User("Ada"))
}`,
    output: `null
User(name=Ada)`,
  },
  {
    title: 'Printing an empty line',
    code: `fun main() {
    print("First line")
    println()
    println("Second line")
}`,
    output: `First line
Second line`,
  },
];

const PLATFORMS = ['Common', 'JVM', 'JS', 'Native', 'Wasm'];

export default function PrintlnDocs({
  firstValue,
  secondValue,
  onReset,
}: PrintlnDocsProps) {
  const [copiedIndex, setCopiedIndex] = useState<number | 'sig' | null>(null);

  const copyText = (text: string, id: number | 'sig') => {
    navigator.clipboard?.writeText(text).catch(() => {});
    setCopiedIndex(id);
    window.setTimeout(() => {
      setCopiedIndex((prev) => (prev === id ? null : prev));
    }, 1600);
  };

  const signatureBlock = `expect fun println(message: Any?)
expect fun println()`;

  return (
    <article className="max-w-4xl mx-auto px-6 sm:px-10 py-10 sm:py-12 text-slate-900">
      {/* Top breadcrumb & reset */}
      <div className="flex flex-wrap items-center justify-between gap-4 pb-6 border-b border-slate-200">
        <nav
          aria-label="Breadcrumb"
          className="flex items-center gap-2 text-xs sm:text-sm font-mono text-slate-500"
        >
          <span className="text-slate-700 font-medium">kotlin-stdlib</span>
          <span>/</span>
          <span className="text-slate-700 font-medium">kotlin.io</span>
          <span>/</span>
          <span className="text-[#6B38FB] font-semibold">println</span>
        </nav>

        <div className="flex items-center gap-3">
          <span className="hidden sm:inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-slate-100 text-slate-600 text-xs font-mono">
            <span className="w-1.5 h-1.5 rounded-full bg-emerald-500" />
            {firstValue} · {secondValue}
          </span>
          <button
            type="button"
            onClick={onReset}
            className="px-3 py-1.5 text-xs font-medium text-slate-600 hover:text-slate-900 bg-slate-100 hover:bg-slate-200/80 rounded-lg transition-colors cursor-pointer"
          >
            Reset
          </button>
        </div>
      </div>

      {/* Function Title & Badges */}
      <header className="pt-8 pb-6">
        <div className="flex flex-wrap items-center gap-2 mb-4">
          {PLATFORMS.map((platform) => (
            <span
              key={platform}
              className="px-2.5 py-0.5 text-xs font-medium rounded-md bg-slate-100 text-slate-700 border border-slate-200/80"
            >
              {platform}
            </span>
          ))}
          <span className="px-2.5 py-0.5 text-xs font-mono rounded-md bg-[#F4F0FF] text-[#6B38FB] border border-[#E4D9FF]">
            1.0+
          </span>
        </div>

        <h1 className="text-3xl sm:text-4xl font-bold tracking-tight text-slate-950 font-mono">
          println
        </h1>
        <p className="mt-3 text-base sm:text-lg text-slate-600 leading-relaxed">
          Prints the given <code className="font-mono text-sm px-1.5 py-0.5 rounded bg-slate-100 text-slate-800">message</code> and the line separator to the standard output stream.
        </p>
      </header>

      {/* Signatures */}
      <section className="mb-10" aria-labelledby="signatures-heading">
        <div className="flex items-center justify-between mb-3">
          <h2
            id="signatures-heading"
            className="text-xs font-semibold uppercase tracking-wider text-slate-500"
          >
            Declarations
          </h2>
          <button
            type="button"
            onClick={() => copyText(signatureBlock, 'sig')}
            className="text-xs font-mono text-slate-500 hover:text-slate-900 transition-colors cursor-pointer"
          >
            {copiedIndex === 'sig' ? 'Copied' : 'Copy'}
          </button>
        </div>

        <div className="rounded-xl bg-slate-950 text-slate-100 p-5 font-mono text-sm leading-7 overflow-x-auto border border-slate-800">
          <div>
            <span className="text-purple-400">inline fun</span>{' '}
            <span className="text-sky-300">println</span>
            <span className="text-slate-300">(message: </span>
            <span className="text-amber-300">Any?</span>
            <span className="text-slate-300">)</span>
          </div>
          <div>
            <span className="text-purple-400">inline fun</span>{' '}
            <span className="text-sky-300">println</span>
            <span className="text-slate-300">()</span>
          </div>
        </div>
      </section>

      {/* Parameters & Return */}
      <section className="mb-10 grid grid-cols-1 md:grid-cols-2 gap-6">
        <div className="rounded-xl border border-slate-200 p-5 bg-slate-50/50">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-3">
            Parameters
          </h2>
          <dl className="space-y-2">
            <dt className="font-mono text-sm font-semibold text-slate-900">
              message: <span className="text-[#6B38FB] font-normal">Any?</span>
            </dt>
            <dd className="text-sm text-slate-600 leading-relaxed">
              The object to print. Its <code className="font-mono text-xs bg-slate-200/70 px-1 py-0.5 rounded">toString()</code> representation is written; if <code className="font-mono text-xs bg-slate-200/70 px-1 py-0.5 rounded">null</code>, the string <code className="font-mono text-xs bg-slate-200/70 px-1 py-0.5 rounded">&quot;null&quot;</code> is printed.
            </dd>
          </dl>
        </div>

        <div className="rounded-xl border border-slate-200 p-5 bg-slate-50/50">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-3">
            Return Value
          </h2>
          <dl className="space-y-2">
            <dt className="font-mono text-sm font-semibold text-slate-900">
              Unit
            </dt>
            <dd className="text-sm text-slate-600 leading-relaxed">
              Performs a side effect on the standard output stream and does not return a meaningful value. When called with no arguments, writes only the platform line separator.
            </dd>
          </dl>
        </div>
      </section>

      {/* Examples */}
      <section className="mb-10" aria-labelledby="examples-heading">
        <h2
          id="examples-heading"
          className="text-lg font-semibold text-slate-950 mb-4"
        >
          Examples
        </h2>
        <div className="space-y-5">
          {EXAMPLES.map((example, idx) => (
            <div
              key={example.title}
              className="rounded-xl border border-slate-200 overflow-hidden bg-white"
            >
              <div className="flex items-center justify-between px-4 py-2.5 bg-slate-50 border-b border-slate-200">
                <span className="text-xs font-medium text-slate-700">
                  {example.title}
                </span>
                <button
                  type="button"
                  onClick={() => copyText(example.code, idx)}
                  className="text-xs font-mono text-slate-500 hover:text-slate-900 transition-colors cursor-pointer"
                >
                  {copiedIndex === idx ? 'Copied' : 'Copy'}
                </button>
              </div>
              <pre className="p-4 bg-slate-950 text-slate-100 font-mono text-xs sm:text-sm leading-6 overflow-x-auto">
                <code>{example.code}</code>
              </pre>
              <div className="px-4 py-3 bg-slate-50/80 border-t border-slate-200">
                <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400 mb-1">
                  Output
                </div>
                <pre className="font-mono text-xs text-slate-700 leading-5 whitespace-pre-wrap">
                  {example.output}
                </pre>
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* Platform Behavior */}
      <section className="mb-10" aria-labelledby="platform-heading">
        <h2
          id="platform-heading"
          className="text-lg font-semibold text-slate-950 mb-4"
        >
          Platform Behavior
        </h2>
        <div className="divide-y divide-slate-200 rounded-xl border border-slate-200">
          <div className="p-4 flex flex-col sm:flex-row sm:items-baseline gap-1 sm:gap-6">
            <span className="font-mono text-xs font-semibold text-slate-900 w-24 shrink-0">
              JVM
            </span>
            <p className="text-sm text-slate-600">
              Delegates directly to <code className="font-mono text-xs bg-slate-100 px-1 py-0.5 rounded">System.out.println(message)</code>, including primitive overloads (<code className="font-mono text-xs bg-slate-100 px-1 py-0.5 rounded">Int</code>, <code className="font-mono text-xs bg-slate-100 px-1 py-0.5 rounded">Long</code>, <code className="font-mono text-xs bg-slate-100 px-1 py-0.5 rounded">Boolean</code>, <code className="font-mono text-xs bg-slate-100 px-1 py-0.5 rounded">CharArray</code>) to avoid unnecessary boxing.
            </p>
          </div>
          <div className="p-4 flex flex-col sm:flex-row sm:items-baseline gap-1 sm:gap-6">
            <span className="font-mono text-xs font-semibold text-slate-900 w-24 shrink-0">
              JS / Wasm
            </span>
            <p className="text-sm text-slate-600">
              Buffers or forwards output to <code className="font-mono text-xs bg-slate-100 px-1 py-0.5 rounded">console.log</code> in browser and Node.js environments.
            </p>
          </div>
          <div className="p-4 flex flex-col sm:flex-row sm:items-baseline gap-1 sm:gap-6">
            <span className="font-mono text-xs font-semibold text-slate-900 w-24 shrink-0">
              Native
            </span>
            <p className="text-sm text-slate-600">
              Writes UTF-8 encoded characters followed by a newline directly to C <code className="font-mono text-xs bg-slate-100 px-1 py-0.5 rounded">stdout</code> and flushes the line.
            </p>
          </div>
        </div>
      </section>

      {/* See Also */}
      <section className="pt-4 border-t border-slate-200">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-3">
          See Also
        </h2>
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          {[
            { name: 'print()', desc: 'Without newline' },
            { name: 'readln()', desc: 'Read line from stdin' },
            { name: 'readlnOrNull()', desc: 'Nullable stdin read' },
            { name: 'System.out', desc: 'JVM PrintStream' },
          ].map((item) => (
            <div
              key={item.name}
              className="rounded-lg border border-slate-200 p-3 bg-slate-50/40"
            >
              <div className="font-mono text-xs font-semibold text-[#6B38FB]">
                {item.name}
              </div>
              <div className="text-xs text-slate-500 mt-0.5">{item.desc}</div>
            </div>
          ))}
        </div>
      </section>
    </article>
  );
}
