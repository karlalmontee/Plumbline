"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import {
  createApiClient,
  PlumblineApiError,
  type ImpactResponse,
  type RevisionOverviewResponse,
} from "@/lib/api-client";
import {
  buildFollowUpQuestionsFromImpact,
  getImpactTierSections,
} from "@/lib/impact-health-helpers";
import { clearSessionState, readSessionState, writeSessionState } from "@/lib/session-storage";
import { shortSha } from "@/lib/workspace-helpers";

type TargetMode = "symbol" | "path";

interface ImpactSessionEntry {
  revisionId: number;
  targetMode: TargetMode;
  targetValue: string;
  depth: number;
  impact: ImpactResponse;
}

interface PersistedImpactState {
  revisionInput: string;
  targetMode: TargetMode;
  targetValue: string;
  depth: number;
  impact: ImpactResponse | null;
  history: ImpactSessionEntry[];
}

const IMPACT_SESSION_KEY = "plumbline_impact_session_v1";
const MAX_IMPACT_HISTORY = 6;

export function ImpactWorkspace() {
  const searchParams = useSearchParams();
  const client = useMemo(() => createApiClient(), []);

  const urlRev = searchParams.get("revision");
  const urlSymbol = searchParams.get("symbol");
  const urlPath = searchParams.get("path");

  const [revisionInput, setRevisionInput] = useState(urlRev ?? "1");
  const [targetMode, setTargetMode] = useState<TargetMode>(
    urlPath && !urlSymbol ? "path" : "symbol",
  );
  const [targetValue, setTargetValue] = useState(urlSymbol ?? urlPath ?? "");
  const [depth, setDepth] = useState<number>(2);

  const [overview, setOverview] = useState<RevisionOverviewResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<{ code: string; message: string } | null>(null);
  const [impact, setImpact] = useState<ImpactResponse | null>(null);
  const [history, setHistory] = useState<ImpactSessionEntry[]>([]);
  const [hydrated, setHydrated] = useState(false);

  // Hydrate saved Impact activity on mount unless URL params explicitly override
  useEffect(() => {
    const saved = readSessionState<Partial<PersistedImpactState>>(IMPACT_SESSION_KEY);
    if (saved && typeof saved === "object") {
      if (!urlRev && typeof saved.revisionInput === "string" && saved.revisionInput) {
        setRevisionInput(saved.revisionInput);
      }
      if (!urlSymbol && !urlPath) {
        if (saved.targetMode === "symbol" || saved.targetMode === "path") {
          setTargetMode(saved.targetMode);
        }
        if (typeof saved.targetValue === "string") {
          setTargetValue(saved.targetValue);
        }
      }
      if (typeof saved.depth === "number" && saved.depth >= 1 && saved.depth <= 6) {
        setDepth(saved.depth);
      }
      if (saved.impact) {
        setImpact(saved.impact);
      }
      if (Array.isArray(saved.history) && saved.history.length > 0) {
        setHistory(saved.history.slice(0, MAX_IMPACT_HISTORY));
      }
    }
    setHydrated(true);
    // Hydrate once on initial mount
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Persist Impact state whenever inputs or results change
  useEffect(() => {
    if (!hydrated) return;
    writeSessionState<PersistedImpactState>(IMPACT_SESSION_KEY, {
      revisionInput,
      targetMode,
      targetValue,
      depth,
      impact,
      history,
    });
  }, [hydrated, revisionInput, targetMode, targetValue, depth, impact, history]);

  useEffect(() => {
    const revId = Number.parseInt(revisionInput.trim(), 10);
    if (!Number.isFinite(revId) || revId < 1) {
      setOverview(null);
      return;
    }
    let cancelled = false;
    client
      .getRevisionOverview(revId)
      .then((res) => {
        if (!cancelled) setOverview(res);
      })
      .catch(() => {
        if (!cancelled) setOverview(null);
      });
    return () => {
      cancelled = true;
    };
  }, [client, revisionInput]);

  const handleAnalyze = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const revId = Number.parseInt(revisionInput.trim(), 10);
    if (!Number.isFinite(revId) || revId < 1) {
      setError({ code: "INVALID_REVISION", message: "Enter a valid numeric revision ID." });
      return;
    }
    const trimmed = targetValue.trim();
    if (!trimmed) {
      setError({
        code: "MISSING_TARGET",
        message:
          targetMode === "symbol"
            ? "Enter a qualified symbol name (e.g. pkg.service.AuthService.login)."
            : "Enter a relative file path (e.g. pkg/service.py).",
      });
      return;
    }

    setLoading(true);
    setError(null);
    try {
      const payload =
        targetMode === "symbol"
          ? { symbol: trimmed, depth }
          : { path: trimmed, depth };
      const res = await client.analyzeImpact(revId, payload);
      setImpact(res);
      setHistory((prev) => {
        const deduped = prev.filter(
          (item) =>
            !(
              item.revisionId === revId &&
              item.targetMode === targetMode &&
              item.targetValue === trimmed &&
              item.depth === depth
            ),
        );
        return [
          { revisionId: revId, targetMode, targetValue: trimmed, depth, impact: res },
          ...deduped,
        ].slice(0, MAX_IMPACT_HISTORY);
      });
    } catch (err: unknown) {
      setImpact(null);
      if (err instanceof PlumblineApiError) {
        setError({ code: err.code, message: err.message });
      } else if (err instanceof Error) {
        setError({ code: "NETWORK_ERROR", message: err.message });
      } else {
        setError({ code: "NETWORK_ERROR", message: "Unable to run impact analysis." });
      }
    } finally {
      setLoading(false);
    }
  };

  const sections = impact ? getImpactTierSections(impact) : [];
  const followUps = impact ? buildFollowUpQuestionsFromImpact(impact) : [];
  const totalStructural = impact
    ? impact.direct_reference.items.length +
      impact.import_dependency.items.length +
      impact.type_relation.items.length
    : 0;

  return (
    <div className="space-y-8">
      {/* Header */}
      <section className="border-b border-zinc-200 pb-6">
        <p className="font-mono text-xs uppercase tracking-widest text-zinc-400">
          04 / Tiered Impact Analysis
        </p>
        <div className="mt-2 flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="text-3xl font-semibold tracking-tight text-zinc-950">
              Estimate blast radius by evidence tier.
            </h1>
            <p className="mt-2 max-w-2xl text-sm leading-relaxed text-zinc-600">
              Reverse-dependency search separates direct references, imports, type relations,
              heuristics, and git historical co-change into distinct tiers that are never merged.
            </p>
          </div>
          {overview && (
            <div className="rounded-md border border-zinc-200 bg-white px-3.5 py-2 font-mono text-[11px] text-zinc-600">
              <span className="text-zinc-400">Rev #{overview.revision_id}</span> · SHA{" "}
              <span className="font-medium text-zinc-950">{shortSha(overview.commit_sha)}</span>
            </div>
          )}
        </div>
      </section>

      {/* Static-Analysis Caveat Banner */}
      <section
        role="note"
        aria-label="Static analysis limitations caveat"
        className="rounded-lg border border-amber-200 bg-amber-50/70 px-5 py-3.5 text-xs text-amber-950"
      >
        <p className="font-mono text-[10px] font-medium uppercase tracking-widest text-amber-800">
          Static-Analysis Caveat
        </p>
        <p className="mt-1 leading-relaxed">
          Blast radius is computed statically from parsed ASTs and resolved edges—it cannot detect
          dynamic dispatch, reflection (<code className="font-mono">getattr</code> /{" "}
          <code className="font-mono">eval</code>), runtime plugin registries, monkey-patching, or
          external callers outside this repository. Historical co-change (Tier 5) reflects past git
          commit correlation and is not a structural code dependency.
        </p>
      </section>

      {/* Target Form */}
      <section className="rounded-lg border border-zinc-200 bg-white p-6">
        <form onSubmit={handleAnalyze} className="space-y-4">
          <div className="grid gap-4 sm:grid-cols-12">
            <div className="sm:col-span-2">
              <label htmlFor="impact-rev" className="block text-xs font-medium text-zinc-700">
                Revision ID
              </label>
              <input
                id="impact-rev"
                type="number"
                min={1}
                value={revisionInput}
                onChange={(e) => setRevisionInput(e.target.value)}
                disabled={loading}
                className="mt-1.5 w-full rounded-md border border-zinc-300 bg-white px-3 py-2 font-mono text-xs text-zinc-950 focus:border-zinc-950 focus:outline-none"
              />
            </div>

            <div className="sm:col-span-3">
              <p className="text-xs font-medium text-zinc-700">Target Mode</p>
              <div className="mt-1.5 inline-flex w-full rounded-md border border-zinc-200 bg-zinc-50 p-0.5">
                {(["symbol", "path"] as const).map((mode) => (
                  <button
                    key={mode}
                    type="button"
                    onClick={() => setTargetMode(mode)}
                    className={[
                      "flex-1 rounded px-2.5 py-1.5 font-mono text-xs capitalize transition-colors",
                      targetMode === mode
                        ? "bg-zinc-950 font-medium text-white"
                        : "text-zinc-600 hover:text-zinc-950",
                    ].join(" ")}
                  >
                    {mode === "symbol" ? "Symbol" : "File Path"}
                  </button>
                ))}
              </div>
            </div>

            <div className="sm:col-span-5">
              <label htmlFor="impact-target" className="block text-xs font-medium text-zinc-700">
                {targetMode === "symbol" ? "Qualified Symbol Name" : "Relative File Path"}
              </label>
              <input
                id="impact-target"
                type="text"
                value={targetValue}
                onChange={(e) => setTargetValue(e.target.value)}
                placeholder={
                  targetMode === "symbol" ? "pkg.service.AuthService.login" : "pkg/service.py"
                }
                disabled={loading}
                className="mt-1.5 w-full rounded-md border border-zinc-300 bg-white px-3 py-2 font-mono text-xs text-zinc-950 placeholder:text-zinc-400 focus:border-zinc-950 focus:outline-none"
              />
            </div>

            <div className="sm:col-span-2">
              <label htmlFor="impact-depth" className="block text-xs font-medium text-zinc-700">
                Depth (1–6)
              </label>
              <select
                id="impact-depth"
                value={depth}
                onChange={(e) => setDepth(Number(e.target.value))}
                disabled={loading}
                className="mt-1.5 w-full rounded-md border border-zinc-300 bg-white px-3 py-2 font-mono text-xs text-zinc-950 focus:border-zinc-950 focus:outline-none"
              >
                {[1, 2, 3, 4, 5, 6].map((d) => (
                  <option key={d} value={d}>
                    {d} hop{d === 1 ? "" : "s"}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-zinc-100 pt-4">
            {/* Quick-pick from revision overview */}
            <div className="flex flex-wrap items-center gap-1.5">
              {overview && overview.modules.length > 0 && (
                <>
                  <span className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                    Quick Pick:
                  </span>
                  {overview.modules.slice(0, 4).map((m) => (
                    <button
                      key={m.path}
                      type="button"
                      onClick={() => {
                        setTargetMode("path");
                        setTargetValue(m.path);
                      }}
                      className="rounded border border-zinc-200 bg-zinc-50 px-2 py-1 font-mono text-[11px] text-zinc-700 hover:border-zinc-900 hover:bg-white"
                    >
                      {m.path}
                    </button>
                  ))}
                </>
              )}
            </div>

            <button
              type="submit"
              disabled={loading}
              className="rounded-md bg-zinc-950 px-4 py-2 text-xs font-medium text-white transition-colors hover:bg-zinc-800 disabled:bg-zinc-400"
            >
              {loading ? "Analyzing..." : "Analyze Impact"}
            </button>
          </div>
        </form>

        {history.length > 0 && (
          <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-zinc-100 pt-3">
            <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
              <span className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                Saved in session:
              </span>
              {history.map((entry) => {
                const isActive =
                  impact?.revision_id === entry.revisionId &&
                  targetMode === entry.targetMode &&
                  targetValue === entry.targetValue &&
                  depth === entry.depth;
                return (
                  <button
                    key={`${entry.revisionId}-${entry.targetMode}-${entry.targetValue}-${entry.depth}`}
                    type="button"
                    onClick={() => {
                      setRevisionInput(String(entry.revisionId));
                      setTargetMode(entry.targetMode);
                      setTargetValue(entry.targetValue);
                      setDepth(entry.depth);
                      setImpact(entry.impact);
                      setError(null);
                    }}
                    title={`${entry.targetValue} (${entry.depth} hops)`}
                    className={[
                      "max-w-[260px] truncate rounded border px-2.5 py-1 font-mono text-[11px] transition-colors",
                      isActive
                        ? "border-zinc-950 bg-zinc-950 text-white"
                        : "border-zinc-200 bg-zinc-50 text-zinc-700 hover:border-zinc-900 hover:bg-white",
                    ].join(" ")}
                  >
                    Rev #{entry.revisionId} · {entry.targetValue} ({entry.depth}h)
                  </button>
                );
              })}
            </div>
            <button
              type="button"
              onClick={() => {
                setImpact(null);
                setHistory([]);
                setTargetValue("");
                setError(null);
                clearSessionState(IMPACT_SESSION_KEY);
              }}
              className="shrink-0 font-mono text-[11px] text-zinc-500 underline-offset-2 hover:text-zinc-950 hover:underline"
            >
              Clear saved
            </button>
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="mt-4 rounded-md border border-red-200 bg-red-50/70 px-4 py-3 text-xs text-red-950"
          >
            <p className="font-mono text-[11px] font-medium uppercase">{error.code}</p>
            <p className="mt-1">{error.message}</p>
          </div>
        )}
      </section>

      {/* Empty State */}
      {!loading && !impact && (
        <section className="rounded-lg border border-dashed border-zinc-300 bg-white px-6 py-12 text-center">
          <p className="font-mono text-[11px] uppercase tracking-widest text-zinc-400">
            Ready to Analyze
          </p>
          <h2 className="mt-2 text-base font-medium text-zinc-900">No impact query run yet</h2>
          <p className="mx-auto mt-2 max-w-md text-xs leading-relaxed text-zinc-500">
            Select a symbol or file path from an indexed revision and choose a hop depth to inspect
            structural dependents, heuristics, and separate git co-change history.
          </p>
        </section>
      )}

      {/* Results */}
      {!loading && impact && (
        <div className="space-y-6">
          {/* Summary KPI Strip */}
          <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <div className="rounded-lg border border-zinc-200 bg-white p-4">
              <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                Target
              </p>
              <p className="mt-1 truncate font-mono text-xs font-semibold text-zinc-950" title={impact.target}>
                {impact.target}
              </p>
              <p className="mt-0.5 font-mono text-[10px] text-zinc-500">
                {impact.target_type} · depth {impact.max_depth}
              </p>
            </div>

            <div className="rounded-lg border border-zinc-200 bg-white p-4">
              <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                Structural Tiers
              </p>
              <p className="mt-1 font-mono text-2xl font-semibold tabular-nums text-zinc-950">
                {totalStructural}
              </p>
              <p className="mt-0.5 font-mono text-[10px] text-zinc-500">
                Direct + Import + Type
              </p>
            </div>

            <div className="rounded-lg border border-dashed border-amber-300 bg-amber-50/30 p-4">
              <p className="font-mono text-[10px] uppercase tracking-widest text-amber-800">
                Heuristic Tier
              </p>
              <p className="mt-1 font-mono text-2xl font-semibold tabular-nums text-amber-950">
                {impact.heuristic_reference.items.length}
              </p>
              <p className="mt-0.5 font-mono text-[10px] text-amber-800">Unresolved matches</p>
            </div>

            <div className="rounded-lg border-2 border-dotted border-purple-300 bg-purple-50/30 p-4">
              <p className="font-mono text-[10px] uppercase tracking-widest text-purple-800">
                Historical Co-Change
              </p>
              <p className="mt-1 font-mono text-2xl font-semibold tabular-nums text-purple-950">
                {impact.historical_co_change.items.length}
              </p>
              <p className="mt-0.5 font-mono text-[10px] text-purple-800">Non-structural signal</p>
            </div>

            <div className="rounded-lg border border-zinc-200 bg-white p-4">
              <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                Cycles Seen
              </p>
              <p className="mt-1 font-mono text-2xl font-semibold text-zinc-950">
                {impact.cycles_encountered ? "Yes" : "No"}
              </p>
              <p className="mt-0.5 font-mono text-[10px] text-zinc-500">
                SHA {shortSha(impact.commit_sha)}
              </p>
            </div>
          </section>

          {/* 5 Strictly Separate Tier Sections */}
          <div className="space-y-5">
            {sections.map((section) => (
              <section
                key={section.key}
                data-tier={section.key}
                data-category={section.category}
                className={["rounded-lg border p-5", section.containerClass].join(" ")}
              >
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-zinc-200/70 pb-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                        Tier 0{section.tierNumber}
                      </span>
                      <span
                        className={[
                          "rounded border px-2 py-0.5 font-mono text-[10px] font-medium uppercase tracking-wider",
                          section.badgeClass,
                        ].join(" ")}
                      >
                        {section.categoryLabel}
                      </span>
                    </div>
                    <h2 className="mt-1.5 text-sm font-semibold text-zinc-950">
                      {section.bucket.label}
                    </h2>
                    <p className="mt-0.5 text-xs text-zinc-600">{section.bucket.description}</p>
                  </div>
                  <span className="font-mono text-xs font-semibold tabular-nums text-zinc-900">
                    {section.bucket.items.length} item
                    {section.bucket.items.length === 1 ? "" : "s"}
                  </span>
                </div>

                {section.category === "historical" && (
                  <p className="mt-3 rounded border border-purple-200 bg-white/80 px-3 py-2 text-[11px] text-purple-950">
                    Historical co-change is mined from git commits and kept separate from structural
                    dependencies. Commits often include unrelated edits, so treat these as review
                    hints rather than proven code coupling.
                  </p>
                )}

                {section.bucket.items.length === 0 ? (
                  <p className="mt-3 text-xs text-zinc-500">
                    No impacted items found in this tier at depth {impact.max_depth}.
                  </p>
                ) : (
                  <div className="mt-4 overflow-x-auto">
                    <table className="w-full border-collapse text-left font-mono text-xs">
                      <thead>
                        <tr className="border-b border-zinc-200 text-[10px] uppercase tracking-wider text-zinc-400">
                          <th className="py-2 pr-4 font-medium">Symbol / Path</th>
                          <th className="py-2 pr-4 font-medium">Hop</th>
                          <th className="py-2 pr-4 font-medium">Edge &amp; Origin</th>
                          <th className="py-2 pr-4 font-medium">Confidence</th>
                          <th className="py-2 font-medium">Evidence / Note</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-zinc-100">
                        {section.bucket.items.map((item, idx) => (
                          <tr key={`${item.symbol_id}-${item.edge_type}-${idx}`}>
                            <td className="py-2.5 pr-4 align-top">
                              <p className="font-medium text-zinc-950">{item.symbol}</p>
                              <p className="mt-0.5 text-[11px] text-zinc-500">{item.path}</p>
                            </td>
                            <td className="py-2.5 pr-4 align-top tabular-nums text-zinc-700">
                              d={item.depth}
                            </td>
                            <td className="py-2.5 pr-4 align-top">
                              <span className="rounded border border-zinc-200 bg-white px-1.5 py-0.5 text-[10px] text-zinc-800">
                                {item.edge_type}
                              </span>
                              <p className="mt-1 text-[10px] text-zinc-500">
                                origin: {item.origin}
                                {item.resolution_method ? ` · ${item.resolution_method}` : ""}
                              </p>
                            </td>
                            <td className="py-2.5 pr-4 align-top tabular-nums">
                              <span className="text-zinc-900">
                                {Math.round(item.confidence * 100)}%
                              </span>
                              <div className="mt-1 h-1 w-16 overflow-hidden rounded-full bg-zinc-200">
                                <div
                                  className={
                                    section.category === "historical"
                                      ? "h-full bg-purple-600"
                                      : "h-full bg-zinc-900"
                                  }
                                  style={{ width: `${Math.round(item.confidence * 100)}%` }}
                                />
                              </div>
                            </td>
                            <td className="py-2.5 align-top text-[11px] text-zinc-600">
                              {item.evidence_path ? (
                                <p>
                                  {item.evidence_path}
                                  {item.evidence_start ? `:${item.evidence_start}` : ""}
                                  {item.evidence_end && item.evidence_end !== item.evidence_start
                                    ? `-${item.evidence_end}`
                                    : ""}
                                </p>
                              ) : null}
                              {item.note ? <p className="text-zinc-500">{item.note}</p> : null}
                              {!item.evidence_path && !item.note && (
                                <span className="text-zinc-400">via {item.via_symbol}</span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            ))}
          </div>

          {/* Suggested Follow-Up Questions */}
          {followUps.length > 0 && (
            <section className="rounded-lg border border-zinc-200 bg-white p-5">
              <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                Suggested Follow-Up Investigations
              </p>
              <div className="mt-3 grid gap-2.5 sm:grid-cols-3">
                {followUps.map((fu) => (
                  <Link
                    key={fu.question}
                    href={`/ask?revision=${impact.revision_id}&q=${encodeURIComponent(fu.question)}`}
                    className="rounded-md border border-zinc-200 bg-zinc-50/60 p-3 transition-colors hover:border-zinc-950 hover:bg-white"
                  >
                    <p className="font-mono text-[11px] font-medium text-zinc-950">{fu.label}</p>
                    <p className="mt-1 text-xs leading-relaxed text-zinc-600">{fu.question}</p>
                  </Link>
                ))}
              </div>
            </section>
          )}
        </div>
      )}
    </div>
  );
}
