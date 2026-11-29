"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { setDemoModeEnabled } from "@/lib/demo-mode";

const PILLARS = [
  {
    index: "01",
    title: "Deterministic Core",
    body: "Hardened read-only git fetch pinned to a 40-hex commit SHA. Tree-sitter parses Python, TypeScript, and JavaScript statically into symbols, imports, and resolved call edges — zero repository code is ever executed.",
    meta: "Zero LLM · Zero Code Execution",
  },
  {
    index: "02",
    title: "Bounded Investigator",
    body: "Natural-language questions run through a tool-using agent restricted to 5 read-only tools wrapped in untrusted-data boundaries, with hard call (8) and token (12,000) budgets and SHA-keyed SQLite caching.",
    meta: "5 Read-Only Tools · SHA-Keyed Cache",
  },
  {
    index: "03",
    title: "Mechanical ClaimVerifier",
    body: "Every emitted claim is checked against the pinned revision for file existence, 1-based line bounds, named identifiers, structural graph edges, and secret redaction. Unverified claims are collapsed by default.",
    meta: "Physical Grounding · Honest Limits",
  },
] as const;

const METRICS = [
  {
    value: "0.875 / 1.000",
    label: "Hybrid + Graph File MRR",
    detail: "pallets/flask dev (N=8) and held-out test (N=3), vs. 0.615 / 0.667 naive baseline",
    source: "eval/results/ablation_dev.md",
  },
  {
    value: "0.95 / 1.00",
    label: "Call Resolution P & R",
    detail: "Python (N=42 sites) and TypeScript/JS (N=13 sites) deterministic resolver",
    source: "eval/results/per_language.md",
  },
  {
    value: "188 / 188",
    label: "Security & Red-Team Tests",
    detail: "0 planted secrets leaked, 0 non-git subprocesses during hostile repo indexing",
    source: "docs/threat-model.md",
  },
  {
    value: "5 Tiers",
    label: "Separated Blast Radius",
    detail: "Direct, Import, Type, Heuristic, and visually distinct Historical Co-Change",
    source: "eval/results/impact.md",
  },
] as const;

const SURFACES = [
  {
    name: "Web Workspace",
    command: "/workspace · /ask · /graph · /impact · /health · /diff",
    description:
      "Interactive React Flow dependency graph, accessible list view, pinned code viewer, and offline Static Demo Mode.",
    href: "/workspace",
  },
  {
    name: "Typer CLI",
    command: "repopilot index | ask | impact | health | diff",
    description:
      "Runs directly against a local SQLite database with no HTTP server required, supporting both GitHub URLs and local checkouts.",
    href: "/health",
  },
  {
    name: "Read-Only MCP Server",
    command: "repopilot mcp --db .plumbline/plumbline.db",
    description:
      "Official Python MCP SDK server exposing search_symbol, get_callers, impact, and ask over strict read-only SQLite.",
    href: "/ask",
  },
  {
    name: "PR Blast-Radius Action",
    command: "repopilot pr-comment --base-dir ... --head-dir ... --dry-run",
    description:
      "Optional, zero-LLM composite GitHub Action commenting architectural diffs and 5-tier blast radius on pull requests.",
    href: "/diff",
  },
] as const;

export function LandingPage() {
  const router = useRouter();

  const launchDemo = (targetHref: string) => {
    setDemoModeEnabled(true);
    router.push(targetHref);
  };

  return (
    <div className="space-y-20 pb-8">
      {/* Hero */}
      <section className="grid gap-12 border-b border-zinc-200 pb-16 lg:grid-cols-12 lg:items-start">
        <div className="space-y-6 lg:col-span-7">
          <p className="font-mono text-[11px] uppercase tracking-[0.18em] text-zinc-500">
            Architecture Investigator · Commit-Pinned · Zero Code Execution
          </p>

          <h1 className="text-4xl font-semibold tracking-tight text-zinc-950 sm:text-5xl">
            Codebase answers you can verify.
          </h1>

          <p className="max-w-2xl text-base leading-relaxed text-zinc-600">
            Plumbline parses unfamiliar Python and TypeScript/JavaScript repositories into a
            deterministic Tree-sitter code graph, investigates architectural questions with a
            bounded read-only agent, and mechanically checks every cited file, line span,
            identifier, and call edge against an exact 40-character commit SHA.
          </p>

          <div className="flex flex-wrap items-center gap-3 pt-2">
            <Link
              href="/workspace"
              className="rounded border border-zinc-950 bg-zinc-950 px-5 py-2.5 text-sm font-medium text-white transition-colors hover:bg-zinc-800"
            >
              Open Workspace
            </Link>
            <button
              type="button"
              onClick={() => launchDemo("/workspace")}
              className="rounded border border-zinc-300 bg-white px-5 py-2.5 text-sm font-medium text-zinc-900 transition-colors hover:border-zinc-950"
            >
              Try Static Demo (No Backend)
            </button>
            <button
              type="button"
              onClick={() => launchDemo("/ask?revision=1")}
              className="px-2 py-2.5 font-mono text-xs text-zinc-600 underline decoration-zinc-300 underline-offset-4 transition-colors hover:text-zinc-950 hover:decoration-zinc-950"
            >
              Inspect Verified Q&amp;A
            </button>
          </div>

          <div className="flex flex-wrap gap-x-6 gap-y-2 pt-2 font-mono text-[11px] text-zinc-500">
            <span>Python · TypeScript · JavaScript</span>
            <span>SQLite FTS5 + NetworkX</span>
            <span>Read-Only MCP + CLI</span>
          </div>
        </div>

        {/* Illustrative Verification Specimen */}
        <div className="rounded-lg border border-zinc-200 bg-white p-5 lg:col-span-5">
          <div className="flex items-center justify-between border-b border-zinc-100 pb-3">
            <span className="font-mono text-[11px] uppercase tracking-wider text-zinc-500">
              ClaimVerifier Output
            </span>
            <span className="rounded border border-zinc-200 bg-zinc-50 px-2 py-0.5 font-mono text-[10px] uppercase tracking-wider text-zinc-600">
              Illustrative Specimen
            </span>
          </div>

          <div className="mt-4 space-y-3">
            <div className="rounded border border-zinc-200 bg-zinc-50/70 p-3.5">
              <div className="flex items-center justify-between gap-2">
                <span className="rounded border border-emerald-200 bg-emerald-50 px-2 py-0.5 font-mono text-[10px] font-medium uppercase tracking-wider text-emerald-800">
                  Verified
                </span>
                <span className="font-mono text-[11px] text-zinc-500">
                  pkg/service.py:12-19
                </span>
              </div>
              <p className="mt-2 text-xs leading-relaxed text-zinc-800">
                <code className="font-mono text-[11px] text-zinc-950">AuthService.login</code>{" "}
                normalizes the username via nested helper{" "}
                <code className="font-mono text-[11px] text-zinc-950">normalize</code> before
                issuing a prefixed token.
              </p>
              <div className="mt-2.5 flex flex-wrap gap-2 font-mono text-[10px] text-zinc-500">
                <span>sha: a1b2c3d4e5f6</span>
                <span>·</span>
                <span>edge: CALLS (resolver, 0.95)</span>
              </div>
            </div>

            <div className="rounded border border-rose-200/80 bg-rose-50/40 p-3.5">
              <div className="flex items-center justify-between gap-2">
                <span className="rounded border border-rose-200 bg-rose-50 px-2 py-0.5 font-mono text-[10px] font-medium uppercase tracking-wider text-rose-800">
                  Unverified · Collapsed by Default
                </span>
                <span className="font-mono text-[11px] text-rose-700">file_not_found</span>
              </div>
              <p className="mt-2 text-xs leading-relaxed text-zinc-600">
                Cited <code className="font-mono text-[11px]">pkg/redis_cache.py:1-20</code> does
                not exist in the pinned revision and is hidden from verified facts.
              </p>
            </div>
          </div>
        </div>
      </section>

      {/* Architecture Pillars */}
      <section className="space-y-6">
        <div className="flex flex-col gap-1 sm:flex-row sm:items-baseline sm:justify-between">
          <h2 className="text-xl font-semibold tracking-tight text-zinc-950">
            Deterministic core, model at the edge, verifier in the middle
          </h2>
          <span className="font-mono text-xs text-zinc-500">ADR-0001 through ADR-0006</span>
        </div>

        <div className="grid gap-6 md:grid-cols-3">
          {PILLARS.map((pillar) => (
            <div
              key={pillar.index}
              className="flex flex-col justify-between rounded-lg border border-zinc-200 bg-white p-6"
            >
              <div className="space-y-3">
                <div className="font-mono text-xs text-zinc-400">{pillar.index}</div>
                <h3 className="text-base font-semibold text-zinc-950">{pillar.title}</h3>
                <p className="text-sm leading-relaxed text-zinc-600">{pillar.body}</p>
              </div>
              <div className="mt-6 border-t border-zinc-100 pt-3 font-mono text-[11px] text-zinc-500">
                {pillar.meta}
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* Measured Evaluation Strip */}
      <section className="space-y-6">
        <div className="flex flex-col gap-1 sm:flex-row sm:items-baseline sm:justify-between">
          <h2 className="text-xl font-semibold tracking-tight text-zinc-950">
            Measured evaluation results
          </h2>
          <span className="font-mono text-xs text-zinc-500">
            Every figure sourced from eval/results/
          </span>
        </div>

        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {METRICS.map((metric) => (
            <div
              key={metric.label}
              className="flex flex-col justify-between rounded-lg border border-zinc-200 bg-white p-5"
            >
              <div className="space-y-2">
                <div className="font-mono text-2xl font-semibold tracking-tight text-zinc-950">
                  {metric.value}
                </div>
                <div className="text-sm font-medium text-zinc-900">{metric.label}</div>
                <p className="text-xs leading-relaxed text-zinc-600">{metric.detail}</p>
              </div>
              <div className="mt-4 border-t border-zinc-100 pt-2.5 font-mono text-[10px] text-zinc-400">
                {metric.source}
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* Interfaces */}
      <section className="space-y-6">
        <div className="flex flex-col gap-1 sm:flex-row sm:items-baseline sm:justify-between">
          <h2 className="text-xl font-semibold tracking-tight text-zinc-950">
            One deterministic engine, four interfaces
          </h2>
          <span className="font-mono text-xs text-zinc-500">Web · CLI · MCP · GitHub Action</span>
        </div>

        <div className="grid gap-4 md:grid-cols-2">
          {SURFACES.map((surface) => (
            <div
              key={surface.name}
              className="flex flex-col justify-between rounded-lg border border-zinc-200 bg-white p-5"
            >
              <div className="space-y-2">
                <div className="flex items-baseline justify-between gap-2">
                  <h3 className="text-sm font-semibold text-zinc-950">{surface.name}</h3>
                  <Link
                    href={surface.href}
                    className="font-mono text-[11px] text-zinc-500 underline decoration-zinc-300 underline-offset-4 hover:text-zinc-950"
                  >
                    Open
                  </Link>
                </div>
                <p className="text-xs leading-relaxed text-zinc-600">{surface.description}</p>
              </div>
              <div className="mt-4 rounded border border-zinc-100 bg-zinc-50 px-3 py-2 font-mono text-[11px] text-zinc-700">
                {surface.command}
              </div>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
