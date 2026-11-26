import Link from "next/link";

const MODULES = [
  {
    index: "01",
    title: "Repository Overview",
    href: "/",
    summary:
      "Index a public GitHub repository at a pinned commit SHA, inspect parser coverage, and review detected entry points.",
    meta: "Ingestion & Coverage",
  },
  {
    index: "02",
    title: "Verified Investigator",
    href: "/ask",
    summary:
      "Ask architectural questions with tool-using investigation traces and deterministic per-claim verification badges.",
    meta: "Claims & Citations",
  },
  {
    index: "03",
    title: "Dependency Graph",
    href: "/graph",
    summary:
      "Explore file-level and symbol-level call, import, inheritance, and route graphs with explicit edge provenance.",
    meta: "Structural Edges",
  },
  {
    index: "04",
    title: "Tiered Impact",
    href: "/impact",
    summary:
      "Inspect reverse-dependency blast radius across five separated tiers, keeping historical co-change strictly distinct.",
    meta: "Change Reasoning",
  },
] as const;

export default function HomePage() {
  return (
    <div className="space-y-12">
      <section className="border-b border-zinc-200 pb-10">
        <p className="font-mono text-xs uppercase tracking-widest text-zinc-400">
          Architecture Investigator
        </p>
        <h1 className="mt-3 max-w-2xl text-3xl font-semibold tracking-tight text-zinc-950 sm:text-4xl">
          Codebase answers you can verify.
        </h1>
        <p className="mt-4 max-w-2xl text-sm leading-relaxed text-zinc-600">
          Plumbline parses repositories as read-only data pinned to an exact 40-character commit
          SHA. Every dependency edge carries its resolution provenance, and every factual claim is
          checked deterministically against indexed source spans.
        </p>

        <div className="mt-7 flex flex-wrap items-center gap-3">
          <Link
            href="/ask"
            className="inline-flex items-center rounded-md bg-zinc-950 px-4 py-2 text-xs font-medium text-white transition-colors hover:bg-zinc-800"
          >
            Open Investigator
          </Link>
          <Link
            href="/impact"
            className="inline-flex items-center rounded-md border border-zinc-300 bg-white px-4 py-2 text-xs font-medium text-zinc-800 transition-colors hover:border-zinc-400 hover:bg-zinc-50"
          >
            Run Impact Analysis
          </Link>
        </div>
      </section>

      <section aria-label="Capabilities" className="grid gap-4 sm:grid-cols-2">
        {MODULES.map((mod) => (
          <Link
            key={mod.index}
            href={mod.href}
            className="group flex flex-col justify-between rounded-lg border border-zinc-200 bg-white p-6 transition-colors hover:border-zinc-400"
          >
            <div>
              <div className="flex items-center justify-between">
                <span className="font-mono text-xs text-zinc-400">{mod.index}</span>
                <span className="font-mono text-[11px] text-zinc-400">{mod.meta}</span>
              </div>
              <h2 className="mt-4 text-base font-medium tracking-tight text-zinc-950 group-hover:underline group-hover:underline-offset-4">
                {mod.title}
              </h2>
              <p className="mt-2 text-sm leading-relaxed text-zinc-600">{mod.summary}</p>
            </div>
            <div className="mt-6 border-t border-zinc-100 pt-3 font-mono text-[11px] text-zinc-500">
              {mod.href}
            </div>
          </Link>
        ))}
      </section>
    </div>
  );
}
