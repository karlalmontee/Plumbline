"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type ReactNode } from "react";
import { setDemoModeEnabled } from "@/lib/demo-mode";

type SpecimenId = "verified" | "partial" | "unverified";

interface SpecimenClaim {
  id: SpecimenId;
  badge: string;
  badgeClass: string;
  statement: string;
  citation: string;
  checks: ReadonlyArray<{ label: string; outcome: string; ok: boolean }>;
  note: string;
}

const SPECIMEN_CLAIMS: readonly SpecimenClaim[] = [
  {
    id: "verified",
    badge: "VERIFIED",
    badgeClass: "border-verified text-verified bg-verified-soft",
    statement:
      "AuthService.login normalizes the username via nested helper normalize() before issuing a prefixed token.",
    citation: "pkg/service.py:12-19 · sha ab8149664182",
    checks: [
      { label: "Commit SHA", outcome: "Pinned match", ok: true },
      { label: "File & Span", outcome: "Lines 12-19 within 30 lines", ok: true },
      { label: "Identifiers", outcome: "AuthService.login, normalize found", ok: true },
      { label: "Graph Edge", outcome: "CALLS (local_scope, conf 0.95)", ok: true },
    ],
    note: "Shown in primary answer with clickable span inspection.",
  },
  {
    id: "partial",
    badge: "PARTIAL",
    badgeClass: "border-accent text-accent bg-accent-soft",
    statement:
      "AuthService.login delegates token signing to TokenSigner.sign inside the auth module.",
    citation: "pkg/service.py:12-19 · sha ab8149664182",
    checks: [
      { label: "Commit SHA", outcome: "Pinned match", ok: true },
      { label: "File & Span", outcome: "Lines 12-19 exist", ok: true },
      { label: "Identifiers", outcome: "TokenSigner.sign missing from span", ok: false },
      { label: "Graph Edge", outcome: "No CALLS edge to TokenSigner", ok: false },
    ],
    note: "Flagged with missing_identifiers so readers inspect before trusting.",
  },
  {
    id: "unverified",
    badge: "UNVERIFIED",
    badgeClass: "border-unsupported text-unsupported bg-unsupported-soft",
    statement: "Active sessions are cached in Redis with a 15-minute sliding TTL.",
    citation: "pkg/redis_cache.py:1-20 · sha ab8149664182",
    checks: [
      { label: "Commit SHA", outcome: "Pinned match", ok: true },
      { label: "File & Span", outcome: "file_not_found in indexed revision", ok: false },
      { label: "Identifiers", outcome: "Unverifiable", ok: false },
      { label: "UI Policy", outcome: "Collapsed by default", ok: false },
    ],
    note: "Hidden from verified facts and collapsed by default in the Ask workspace.",
  },
];

const PILLARS = [
  {
    numeral: "01",
    title: "Static Code Graph",
    body: "Hardened shallow git fetch pinned to a 40-hex commit SHA. Tree-sitter extracts symbols, imports, exports, and resolved call edges for Python, TypeScript, and JavaScript — zero repo code ever runs.",
    meta: "Zero LLM · Zero Execution",
  },
  {
    numeral: "02",
    title: "Bounded Investigator",
    body: "A tool-using agent explores the pinned graph through 5 read-only tools wrapped in untrusted-data boundaries, with hard step (8) and token (12,000) budgets and SHA-keyed SQLite answer caching.",
    meta: "5 Read-Only Tools · Visible Trace",
  },
  {
    numeral: "03",
    title: "Mechanical Verifier",
    body: "Before an answer renders, ClaimVerifier checks commit SHA, file existence, 1-based line spans, named identifiers, structural edges, and secret redaction — labeling every claim honestly.",
    meta: "Deterministic · Auditable",
  },
] as const;

const MEASURED_RESULTS = [
  {
    metric: "Hybrid + Graph File MRR (pallets/flask)",
    scope: "Dev N=8 / Test N=3",
    value: "0.875 / 1.000",
    baseline: "vs. 0.615 / 0.667 naive",
    source: "eval/results/ablation_dev.md",
  },
  {
    metric: "Deterministic Call Resolution (P / R)",
    scope: "Python N=42 / TS N=13",
    value: "0.95 / 1.00",
    baseline: "Per-method provenance",
    source: "eval/results/per_language.md",
  },
  {
    metric: "Security, Zero-Exec & Red-Team Suite",
    scope: "6 security test modules",
    value: "188 / 188",
    baseline: "0 leaked secrets · 0 non-git exec",
    source: "docs/threat-model.md",
  },
  {
    metric: "History-Based Impact Validation",
    scope: "39 function-change commits",
    value: "5 Tiers",
    baseline: "Structural vs. Historical separated",
    source: "eval/results/impact.md",
  },
] as const;

const INTERFACES = [
  {
    title: "Web Workspace",
    summary:
      "Index any public GitHub repository, explore the React Flow dependency graph or accessible list view, inspect 5-tier blast radius, and diff two revisions.",
    command: "/workspace · /ask · /graph · /impact · /health · /diff",
    href: "/workspace",
    linkLabel: "Open Workspace",
  },
  {
    title: "Typer CLI",
    summary:
      "Run ingestion, health, impact, architectural diff, and verified Q&A directly against a local SQLite store with no HTTP server required.",
    command: "repopilot index <url-or-dir> && repopilot health",
    href: "/health",
    linkLabel: "View Health UI",
  },
  {
    title: "Read-Only MCP Server",
    summary:
      "Official Python MCP SDK server exposing search_symbol, get_callers, impact, and ask over strict read-only SQLite (?mode=ro) for Claude Code.",
    command: "repopilot mcp --db .plumbline/plumbline.db",
    href: "/ask",
    linkLabel: "View Ask UI",
  },
  {
    title: "PR Blast-Radius Action",
    summary:
      "Optional, zero-LLM composite GitHub Action that archives base and head snapshots and prints or posts tiered blast radius and cycle diffs.",
    command: "repopilot pr-comment --base-dir ... --head-dir ... --dry-run",
    href: "/diff",
    linkLabel: "View Diff UI",
  },
] as const;

const BOUNDARIES = [
  "Dynamic dispatch, reflection, monkey-patching, and runtime plugin loading cannot be guaranteed by static AST analysis.",
  "ClaimVerifier proves physical grounding (file, span, identifier, structural edge) at the pinned SHA — not semantic completeness.",
  "Private repositories, user accounts, billing, and autonomous code modification are intentionally out of scope.",
  "Checked-in answer-quality eval (eval/results/answers.json) is an offline mock baseline until run with GEMINI_API_KEY.",
] as const;

function EditorialSection({
  eyebrow,
  heading,
  children,
}: {
  eyebrow: string;
  heading: string;
  children: ReactNode;
}) {
  return (
    <section className="w-full border-t border-ink/80">
      <div className="mx-auto grid w-full max-w-[1480px] gap-10 px-6 py-20 sm:px-10 md:grid-cols-[240px_1fr] lg:px-12">
        <div className="label-caps pt-2.5">{eyebrow}</div>
        <div>
          <h2 className="font-display text-4xl leading-[1.06] tracking-tight text-ink sm:text-5xl">
            {heading}
          </h2>
          <div className="mt-10">{children}</div>
        </div>
      </div>
    </section>
  );
}

export function LandingPage() {
  const router = useRouter();
  const [selectedId, setSelectedId] = useState<SpecimenId>("verified");
  const activeSpecimen =
    SPECIMEN_CLAIMS.find((c) => c.id === selectedId) ?? SPECIMEN_CLAIMS[0];

  const launchDemo = (targetHref: string) => {
    setDemoModeEnabled(true);
    router.push(targetHref);
  };

  return (
    <div className="w-full">
      {/* Full-Bleed Architectural Hero */}
      <section className="rule-grid w-full">
        <div className="mx-auto grid w-full max-w-[1480px] gap-14 px-6 py-20 sm:px-10 lg:grid-cols-[1.15fr_0.95fr] lg:items-center lg:gap-16 lg:px-12 lg:py-24">
          <div className="animate-rise space-y-7">
            <div className="label-caps">
              Architecture Investigator · Commit-Pinned · Read-Only
            </div>

            <h1 className="font-display text-5xl leading-[0.95] tracking-tight text-ink sm:text-6xl lg:text-7xl xl:text-[4.85rem]">
              Codebase answers <em className="italic text-accent">you can verify.</em>
            </h1>

            <p className="max-w-xl text-base leading-relaxed text-muted sm:text-lg">
              Plumbline parses unfamiliar Python and TypeScript/JavaScript repositories into a
              deterministic code graph, investigates architectural questions with a bounded agent,
              and mechanically verifies every claim against a 40-character commit SHA.
            </p>

            <div className="flex flex-wrap items-center gap-3.5 pt-1">
              <Link
                href="/workspace"
                className="rounded-[2px] border border-ink bg-ink px-6 py-3 text-sm font-medium text-surface transition-colors hover:border-accent hover:bg-accent"
              >
                Open Workspace
              </Link>
              <button
                type="button"
                onClick={() => launchDemo("/workspace")}
                className="rounded-[2px] border border-ink bg-surface px-6 py-3 text-sm font-medium text-ink transition-colors hover:bg-ink hover:text-surface"
              >
                Try Static Demo
              </button>
              <button
                type="button"
                onClick={() => launchDemo("/ask?revision=1")}
                className="px-2 py-3 font-mono text-xs text-muted underline decoration-rule underline-offset-4 transition-colors hover:text-accent hover:decoration-accent"
              >
                Inspect Verified Q&amp;A
              </button>
            </div>

            <div className="flex flex-wrap gap-x-6 gap-y-2 border-t border-rule pt-5 font-mono text-[11px] text-muted">
              <span>Python · TypeScript · JavaScript</span>
              <span>SQLite FTS5 + NetworkX</span>
              <span>Web · CLI · MCP · PR Action</span>
            </div>
          </div>

          {/* Interactive Verification Ledger */}
          <div className="animate-rise rounded-[2px] border border-ink bg-surface shadow-[5px_5px_0_0_rgba(28,25,23,0.08)] [animation-delay:120ms]">
            <div className="flex items-center justify-between border-b border-ink px-5 py-3.5 font-mono text-[11px]">
              <span className="font-medium tracking-wider text-ink">VERIFICATION LEDGER</span>
              <span className="text-muted">Illustrative Specimen</span>
            </div>

            <div
              role="tablist"
              aria-label="Verification status examples"
              className="grid grid-cols-3 divide-x divide-rule border-b border-rule bg-recessed/65"
            >
              {SPECIMEN_CLAIMS.map((item) => {
                const active = item.id === activeSpecimen.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => setSelectedId(item.id)}
                    className={[
                      "px-3 py-2.5 font-mono text-[10px] uppercase tracking-widest transition-colors",
                      active
                        ? "bg-surface font-medium text-ink shadow-[inset_0_-2px_0_0_#b84a27]"
                        : "text-muted hover:text-ink",
                    ].join(" ")}
                  >
                    {item.badge}
                  </button>
                );
              })}
            </div>

            <div className="space-y-5 p-6">
              <div className="flex items-start justify-between gap-4">
                <p className="text-sm leading-relaxed text-ink">{activeSpecimen.statement}</p>
                <span
                  className={`shrink-0 rounded-[2px] border px-2 py-0.5 font-mono text-[10px] uppercase tracking-widest ${activeSpecimen.badgeClass}`}
                >
                  {activeSpecimen.badge}
                </span>
              </div>

              <div className="rounded-[2px] border border-rule bg-recessed/75 px-3.5 py-2 font-mono text-[11px] text-muted">
                {activeSpecimen.citation}
              </div>

              <dl className="divide-y divide-rule border-t border-rule">
                {activeSpecimen.checks.map((chk) => (
                  <div
                    key={chk.label}
                    className="flex items-center justify-between gap-4 py-2.5 text-xs"
                  >
                    <dt className="font-mono text-[11px] text-muted">{chk.label}</dt>
                    <dd
                      className={[
                        "font-mono text-[11px]",
                        chk.ok ? "text-verified" : "text-unsupported",
                      ].join(" ")}
                    >
                      {chk.outcome}
                    </dd>
                  </div>
                ))}
              </dl>

              <p className="border-t border-rule pt-3 font-mono text-[11px] text-muted">
                {activeSpecimen.note}
              </p>
            </div>
          </div>
        </div>
      </section>

      {/* Architecture */}
      <EditorialSection
        eyebrow="Architecture"
        heading="Deterministic core. Model at the edge. Verifier in the middle."
      >
        <div className="grid gap-px border border-rule bg-rule md:grid-cols-3">
          {PILLARS.map((pillar) => (
            <div key={pillar.numeral} className="flex flex-col justify-between bg-surface p-7">
              <div>
                <div className="font-display text-6xl leading-none text-accent">
                  {pillar.numeral}
                </div>
                <h3 className="mt-6 text-base font-semibold text-ink">{pillar.title}</h3>
                <p className="mt-2.5 text-sm leading-relaxed text-muted">{pillar.body}</p>
              </div>
              <div className="mt-7 border-t border-rule pt-3.5 font-mono text-[11px] text-muted">
                {pillar.meta}
              </div>
            </div>
          ))}
        </div>
      </EditorialSection>

      {/* Measured Evaluation */}
      <EditorialSection eyebrow="Evaluation" heading="Measured before it was shipped.">
        <p className="max-w-2xl text-sm leading-relaxed text-muted">
          Every figure below is measured from checked-in artifacts in{" "}
          <code className="font-mono text-xs text-ink">eval/results/</code> and{" "}
          <code className="font-mono text-xs text-ink">docs/threat-model.md</code>, with sample
          sizes and baselines reported alongside known failures.
        </p>

        <div className="mt-8 border border-ink bg-surface">
          {MEASURED_RESULTS.map((row) => (
            <div
              key={row.metric}
              className="grid gap-3 border-b border-rule px-6 py-5 last:border-b-0 sm:grid-cols-[1fr_auto] sm:items-center"
            >
              <div>
                <div className="text-sm font-medium text-ink">{row.metric}</div>
                <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 font-mono text-[11px] text-muted">
                  <span>{row.scope}</span>
                  <span>·</span>
                  <span>{row.baseline}</span>
                  <span>·</span>
                  <span>{row.source}</span>
                </div>
              </div>
              <div className="font-mono text-xl font-medium tracking-tight text-ink sm:text-right">
                {row.value}
              </div>
            </div>
          ))}
        </div>
      </EditorialSection>

      {/* Interfaces */}
      <EditorialSection eyebrow="Interfaces" heading="One engine, four ways to work.">
        <div className="grid gap-px border border-rule bg-rule md:grid-cols-2">
          {INTERFACES.map((item) => (
            <div key={item.title} className="flex flex-col justify-between bg-surface p-7">
              <div>
                <div className="flex items-baseline justify-between gap-3">
                  <h3 className="text-base font-semibold text-ink">{item.title}</h3>
                  <Link
                    href={item.href}
                    className="font-mono text-[11px] text-accent underline decoration-accent/40 underline-offset-4 hover:decoration-accent"
                  >
                    {item.linkLabel}
                  </Link>
                </div>
                <p className="mt-2.5 text-sm leading-relaxed text-muted">{item.summary}</p>
              </div>
              <code className="mt-6 block overflow-x-auto rounded-[2px] border border-rule bg-recessed px-3.5 py-2.5 font-mono text-[11px] text-ink">
                {item.command}
              </code>
            </div>
          ))}
        </div>
      </EditorialSection>

      {/* Honest Boundaries */}
      <EditorialSection eyebrow="Boundaries" heading="What Plumbline will not claim.">
        <ul className="grid gap-6 md:grid-cols-2">
          {BOUNDARIES.map((item) => (
            <li
              key={item}
              className="border-l-2 border-accent pl-4 text-sm leading-relaxed text-ink/85"
            >
              {item}
            </li>
          ))}
        </ul>
      </EditorialSection>
    </div>
  );
}
