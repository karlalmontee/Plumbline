"use client";

import { useSearchParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import {
  createApiClient,
  PlumblineApiError,
  type RevisionDiffResponse,
} from "@/lib/api-client";
import { clearSessionState, readSessionState, writeSessionState } from "@/lib/session-storage";
import { shortSha } from "@/lib/workspace-helpers";

interface DiffSessionEntry {
  baseId: number;
  headId: number;
  diff: RevisionDiffResponse;
}

interface PersistedDiffState {
  baseInput: string;
  headInput: string;
  edgeTab: "added" | "removed";
  diff: RevisionDiffResponse | null;
  history: DiffSessionEntry[];
}

const DIFF_SESSION_KEY = "plumbline_diff_session_v1";
const MAX_DIFF_HISTORY = 6;

function formatSigned(n: number): string {
  if (n > 0) return `+${n}`;
  return String(n);
}

function formatSignedFloat(n: number): string {
  if (n > 0) return `+${n.toFixed(2)}`;
  return n.toFixed(2);
}

export function DiffWorkspace() {
  const searchParams = useSearchParams();
  const client = useMemo(() => createApiClient(), []);

  const urlBase = searchParams.get("base");
  const urlHead = searchParams.get("head");
  const [baseInput, setBaseInput] = useState(urlBase ?? "1");
  const [headInput, setHeadInput] = useState(urlHead ?? "2");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<{ code: string; message: string } | null>(null);
  const [diff, setDiff] = useState<RevisionDiffResponse | null>(null);
  const [edgeTab, setEdgeTab] = useState<"added" | "removed">("added");
  const [history, setHistory] = useState<DiffSessionEntry[]>([]);
  const [hydrated, setHydrated] = useState(false);

  // Hydrate saved Diff activity on mount unless URL params explicitly override
  useEffect(() => {
    const saved = readSessionState<Partial<PersistedDiffState>>(DIFF_SESSION_KEY);
    if (saved && typeof saved === "object") {
      if (!urlBase && typeof saved.baseInput === "string" && saved.baseInput) {
        setBaseInput(saved.baseInput);
      }
      if (!urlHead && typeof saved.headInput === "string" && saved.headInput) {
        setHeadInput(saved.headInput);
      }
      if (saved.edgeTab === "added" || saved.edgeTab === "removed") {
        setEdgeTab(saved.edgeTab);
      }
      if (saved.diff) {
        setDiff(saved.diff);
      }
      if (Array.isArray(saved.history) && saved.history.length > 0) {
        setHistory(saved.history.slice(0, MAX_DIFF_HISTORY));
      }
    }
    setHydrated(true);
    // Hydrate once on initial mount
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Persist Diff state whenever inputs, tab, or results change
  useEffect(() => {
    if (!hydrated) return;
    writeSessionState<PersistedDiffState>(DIFF_SESSION_KEY, {
      baseInput,
      headInput,
      edgeTab,
      diff,
      history,
    });
  }, [hydrated, baseInput, headInput, edgeTab, diff, history]);

  const handleCompare = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const baseId = Number.parseInt(baseInput.trim(), 10);
    const headId = Number.parseInt(headInput.trim(), 10);
    if (!Number.isFinite(baseId) || baseId < 1 || !Number.isFinite(headId) || headId < 1) {
      setError({
        code: "INVALID_REVISIONS",
        message: "Enter valid positive numeric revision IDs for both base and head.",
      });
      return;
    }

    setLoading(true);
    setError(null);
    try {
      const res = await client.getRevisionDiff(baseId, headId);
      setDiff(res);
      setHistory((prev) => {
        const deduped = prev.filter(
          (item) => !(item.baseId === baseId && item.headId === headId),
        );
        return [{ baseId, headId, diff: res }, ...deduped].slice(0, MAX_DIFF_HISTORY);
      });
    } catch (err: unknown) {
      setDiff(null);
      if (err instanceof PlumblineApiError) {
        setError({ code: err.code, message: err.message });
      } else if (err instanceof Error) {
        setError({ code: "NETWORK_ERROR", message: err.message });
      } else {
        setError({ code: "NETWORK_ERROR", message: "Unable to compute revision diff." });
      }
    } finally {
      setLoading(false);
    }
  };

  const handleSwap = () => {
    setBaseInput(headInput);
    setHeadInput(baseInput);
  };

  const activeEdgeList = diff ? (edgeTab === "added" ? diff.added_edges : diff.removed_edges) : [];

  return (
    <div className="space-y-8">
      {/* Header */}
      <section className="border-b border-zinc-200 pb-6">
        <p className="font-mono text-xs uppercase tracking-widest text-zinc-400">
          06 / Architectural Revision Diff
        </p>
        <h1 className="mt-2 text-3xl font-semibold tracking-tight text-zinc-950">
          Compare two indexed commit SHAs.
        </h1>
        <p className="mt-2 max-w-2xl text-sm leading-relaxed text-zinc-600">
          Deterministic architectural diff computed without an LLM: added and removed modules,
          edges by type, new or resolved import cycles, coupling shifts, and changed entry points.
        </p>
      </section>

      {/* Compare Form */}
      <section className="rounded-lg border border-zinc-200 bg-white p-6">
        <form onSubmit={handleCompare} className="flex flex-wrap items-end gap-4">
          <div>
            <label htmlFor="diff-base" className="block text-xs font-medium text-zinc-700">
              Base Revision ID
            </label>
            <input
              id="diff-base"
              type="number"
              min={1}
              value={baseInput}
              onChange={(e) => setBaseInput(e.target.value)}
              disabled={loading}
              className="mt-1.5 w-32 rounded-md border border-zinc-300 bg-white px-3 py-2 font-mono text-xs text-zinc-950 focus:border-zinc-950 focus:outline-none"
            />
          </div>

          <button
            type="button"
            onClick={handleSwap}
            disabled={loading}
            className="rounded-md border border-zinc-200 bg-zinc-50 px-3 py-2 font-mono text-xs text-zinc-700 hover:border-zinc-900 hover:bg-white"
          >
            Swap
          </button>

          <div>
            <label htmlFor="diff-head" className="block text-xs font-medium text-zinc-700">
              Head Revision ID
            </label>
            <input
              id="diff-head"
              type="number"
              min={1}
              value={headInput}
              onChange={(e) => setHeadInput(e.target.value)}
              disabled={loading}
              className="mt-1.5 w-32 rounded-md border border-zinc-300 bg-white px-3 py-2 font-mono text-xs text-zinc-950 focus:border-zinc-950 focus:outline-none"
            />
          </div>

          <button
            type="submit"
            disabled={loading}
            className="rounded-md bg-zinc-950 px-4 py-2 text-xs font-medium text-white transition-colors hover:bg-zinc-800 disabled:bg-zinc-400"
          >
            {loading ? "Comparing..." : "Compare Revisions"}
          </button>
        </form>

        {history.length > 0 && (
          <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-zinc-100 pt-3">
            <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
              <span className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                Saved in session:
              </span>
              {history.map((entry) => {
                const isActive =
                  diff?.base_revision_id === entry.baseId &&
                  diff?.head_revision_id === entry.headId;
                return (
                  <button
                    key={`${entry.baseId}->${entry.headId}`}
                    type="button"
                    onClick={() => {
                      setBaseInput(String(entry.baseId));
                      setHeadInput(String(entry.headId));
                      setDiff(entry.diff);
                      setError(null);
                    }}
                    className={[
                      "rounded border px-2.5 py-1 font-mono text-[11px] transition-colors",
                      isActive
                        ? "border-zinc-950 bg-zinc-950 text-white"
                        : "border-zinc-200 bg-zinc-50 text-zinc-700 hover:border-zinc-900 hover:bg-white",
                    ].join(" ")}
                  >
                    Rev #{entry.baseId} → #{entry.headId}
                  </button>
                );
              })}
            </div>
            <button
              type="button"
              onClick={() => {
                setDiff(null);
                setHistory([]);
                setError(null);
                clearSessionState(DIFF_SESSION_KEY);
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
      {!loading && !diff && (
        <section className="rounded-lg border border-dashed border-zinc-300 bg-white px-6 py-12 text-center">
          <p className="font-mono text-[11px] uppercase tracking-widest text-zinc-400">
            Ready to Compare
          </p>
          <h2 className="mt-2 text-base font-medium text-zinc-900">No diff computed yet</h2>
          <p className="mx-auto mt-2 max-w-md text-xs leading-relaxed text-zinc-500">
            Enter a base and head indexed revision ID above to compare structural architecture
            changes deterministically.
          </p>
        </section>
      )}

      {/* Results */}
      {!loading && diff && (
        <div className="space-y-8">
          {/* SHA Strip + KPI Cards */}
          <section className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-zinc-200 bg-white px-4 py-3 font-mono text-xs">
              <span className="text-zinc-600">
                Base Rev #{diff.base_revision_id} (
                <strong className="text-zinc-950">{shortSha(diff.base_commit_sha)}</strong>) -&gt;
                Head Rev #{diff.head_revision_id} (
                <strong className="text-zinc-950">{shortSha(diff.head_commit_sha)}</strong>)
              </span>
              <span className="text-[11px] uppercase tracking-wider text-zinc-400">
                Deterministic · No LLM
              </span>
            </div>

            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
              <div className="rounded-lg border border-zinc-200 bg-white p-4">
                <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                  Modules
                </p>
                <p className="mt-1 font-mono text-lg font-semibold tabular-nums text-zinc-950">
                  +{diff.added_modules.length} / -{diff.removed_modules.length}
                </p>
              </div>
              <div className="rounded-lg border border-zinc-200 bg-white p-4">
                <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                  Edges
                </p>
                <p className="mt-1 font-mono text-lg font-semibold tabular-nums text-zinc-950">
                  +{diff.added_edge_count} / -{diff.removed_edge_count}
                </p>
              </div>
              <div className="rounded-lg border border-zinc-200 bg-white p-4">
                <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                  Cycles
                </p>
                <p className="mt-1 font-mono text-lg font-semibold tabular-nums text-zinc-950">
                  +{diff.new_cycles.length} new · {diff.resolved_cycles.length} resolved
                </p>
              </div>
              <div className="rounded-lg border border-zinc-200 bg-white p-4">
                <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                  Coupling Shifts
                </p>
                <p className="mt-1 font-mono text-lg font-semibold tabular-nums text-zinc-950">
                  {diff.coupling_shifts.length}
                </p>
              </div>
              <div className="rounded-lg border border-zinc-200 bg-white p-4">
                <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                  Entry Points
                </p>
                <p className="mt-1 font-mono text-lg font-semibold tabular-nums text-zinc-950">
                  +{diff.added_entry_points.length} / -{diff.removed_entry_points.length}
                </p>
              </div>
            </div>
          </section>

          {/* Row 1: Modules + Cycles */}
          <section className="grid gap-6 lg:grid-cols-12">
            <div className="rounded-lg border border-zinc-200 bg-white p-5 lg:col-span-6 space-y-4">
              <h2 className="border-b border-zinc-100 pb-3 text-sm font-semibold text-zinc-950">
                Module Changes
              </h2>
              <div className="grid gap-4 sm:grid-cols-2">
                <div>
                  <p className="font-mono text-[10px] uppercase tracking-widest text-emerald-800">
                    Added ({diff.added_modules.length})
                  </p>
                  {diff.added_modules.length === 0 ? (
                    <p className="mt-2 text-xs text-zinc-500">None</p>
                  ) : (
                    <ul className="mt-2 space-y-1 font-mono text-xs text-emerald-950">
                      {diff.added_modules.map((m) => (
                        <li key={`add-${m}`}>+ {m}</li>
                      ))}
                    </ul>
                  )}
                </div>
                <div>
                  <p className="font-mono text-[10px] uppercase tracking-widest text-red-800">
                    Removed ({diff.removed_modules.length})
                  </p>
                  {diff.removed_modules.length === 0 ? (
                    <p className="mt-2 text-xs text-zinc-500">None</p>
                  ) : (
                    <ul className="mt-2 space-y-1 font-mono text-xs text-red-950">
                      {diff.removed_modules.map((m) => (
                        <li key={`rem-${m}`}>- {m}</li>
                      ))}
                    </ul>
                  )}
                </div>
              </div>
            </div>

            <div className="rounded-lg border border-zinc-200 bg-white p-5 lg:col-span-6 space-y-4">
              <h2 className="border-b border-zinc-100 pb-3 text-sm font-semibold text-zinc-950">
                Import Cycle Changes
              </h2>
              {diff.new_cycles.length === 0 && diff.resolved_cycles.length === 0 ? (
                <p className="text-xs text-zinc-500">
                  No import cycles were introduced or resolved between these revisions.
                </p>
              ) : (
                <div className="space-y-3">
                  {diff.new_cycles.map((c, idx) => (
                    <div
                      key={`nc-${idx}`}
                      className="rounded border border-red-200 bg-red-50/50 p-3 font-mono text-xs"
                    >
                      <p className="text-[10px] uppercase tracking-wider text-red-800">New Cycle</p>
                      <p className="mt-1 text-zinc-950">{c.shortest_cycle.join(" -> ")}</p>
                    </div>
                  ))}
                  {diff.resolved_cycles.map((c, idx) => (
                    <div
                      key={`rc-${idx}`}
                      className="rounded border border-emerald-200 bg-emerald-50/50 p-3 font-mono text-xs"
                    >
                      <p className="text-[10px] uppercase tracking-wider text-emerald-800">
                        Resolved Cycle
                      </p>
                      <p className="mt-1 text-zinc-950">{c.shortest_cycle.join(" -> ")}</p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </section>

          {/* Row 2: Edge Deltas by Type */}
          <section className="rounded-lg border border-zinc-200 bg-white p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-100 pb-3">
              <h2 className="text-sm font-semibold text-zinc-950">Edges by Type</h2>
              <div className="inline-flex rounded-md border border-zinc-200 bg-zinc-50 p-0.5 font-mono text-[11px]">
                <button
                  type="button"
                  onClick={() => setEdgeTab("added")}
                  className={[
                    "rounded px-2.5 py-1",
                    edgeTab === "added" ? "bg-zinc-950 text-white" : "text-zinc-600",
                  ].join(" ")}
                >
                  Added ({diff.added_edge_count})
                </button>
                <button
                  type="button"
                  onClick={() => setEdgeTab("removed")}
                  className={[
                    "rounded px-2.5 py-1",
                    edgeTab === "removed" ? "bg-zinc-950 text-white" : "text-zinc-600",
                  ].join(" ")}
                >
                  Removed ({diff.removed_edge_count})
                </button>
              </div>
            </div>

            {diff.edge_deltas_by_type.length > 0 && (
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left font-mono text-xs">
                  <thead>
                    <tr className="border-b border-zinc-200 text-[10px] uppercase tracking-wider text-zinc-400">
                      <th className="py-2 pr-4 font-medium">Edge Type</th>
                      <th className="py-2 pr-4 text-right font-medium">Added</th>
                      <th className="py-2 pr-4 text-right font-medium">Removed</th>
                      <th className="py-2 text-right font-medium">Net</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-100">
                    {diff.edge_deltas_by_type.map((d) => (
                      <tr key={d.edge_type}>
                        <td className="py-2 pr-4 font-medium text-zinc-950">{d.edge_type}</td>
                        <td className="py-2 pr-4 text-right tabular-nums text-emerald-800">
                          +{d.added}
                        </td>
                        <td className="py-2 pr-4 text-right tabular-nums text-red-800">
                          -{d.removed}
                        </td>
                        <td className="py-2 text-right tabular-nums text-zinc-900">
                          {formatSigned(d.net)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            <div className="max-h-60 overflow-y-auto rounded border border-zinc-100 bg-zinc-50/50 p-3 font-mono text-[11px]">
              {activeEdgeList.length === 0 ? (
                <p className="text-zinc-500">No {edgeTab} edges.</p>
              ) : (
                <ul className="space-y-1">
                  {activeEdgeList.slice(0, 100).map((e, idx) => (
                    <li key={`${e.source}-${e.edge_type}-${e.target}-${idx}`} className="truncate">
                      <span className={edgeTab === "added" ? "text-emerald-800" : "text-red-800"}>
                        {edgeTab === "added" ? "+" : "-"}
                      </span>{" "}
                      {e.source} <span className="text-zinc-400">[{e.edge_type}]</span> {e.target}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </section>

          {/* Row 3: Coupling Shifts + Changed Entry Points */}
          <section className="grid gap-6 lg:grid-cols-12">
            <div className="rounded-lg border border-zinc-200 bg-white p-5 lg:col-span-7">
              <h2 className="border-b border-zinc-100 pb-3 text-sm font-semibold text-zinc-950">
                Coupling &amp; Instability Shifts
              </h2>
              {diff.coupling_shifts.length === 0 ? (
                <p className="mt-4 text-xs text-zinc-500">
                  No fan-in, fan-out, or instability shifts on shared modules.
                </p>
              ) : (
                <div className="mt-3 max-h-72 overflow-auto">
                  <table className="w-full border-collapse text-left font-mono text-xs">
                    <thead>
                      <tr className="border-b border-zinc-200 text-[10px] uppercase tracking-wider text-zinc-400">
                        <th className="py-2 pr-3 font-medium">Module</th>
                        <th className="py-2 pr-3 text-right font-medium">Fan-in</th>
                        <th className="py-2 pr-3 text-right font-medium">Fan-out</th>
                        <th className="py-2 text-right font-medium">Instability</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-zinc-100">
                      {diff.coupling_shifts.map((s) => (
                        <tr key={s.module_name}>
                          <td className="py-2 pr-3 font-medium text-zinc-900">{s.module_name}</td>
                          <td className="py-2 pr-3 text-right tabular-nums text-zinc-700">
                            {s.base_fan_in}-&gt;{s.head_fan_in} ({formatSigned(s.delta_fan_in)})
                          </td>
                          <td className="py-2 pr-3 text-right tabular-nums text-zinc-700">
                            {s.base_fan_out}-&gt;{s.head_fan_out} ({formatSigned(s.delta_fan_out)})
                          </td>
                          <td className="py-2 text-right tabular-nums text-zinc-900">
                            {s.base_instability.toFixed(2)}-&gt;{s.head_instability.toFixed(2)} (
                            {formatSignedFloat(s.delta_instability)})
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>

            <div className="rounded-lg border border-zinc-200 bg-white p-5 lg:col-span-5 space-y-4">
              <h2 className="border-b border-zinc-100 pb-3 text-sm font-semibold text-zinc-950">
                Changed Entry Points
              </h2>
              {diff.added_entry_points.length === 0 && diff.removed_entry_points.length === 0 ? (
                <p className="text-xs text-zinc-500">No entry points added or removed.</p>
              ) : (
                <ul className="space-y-2 font-mono text-xs">
                  {diff.added_entry_points.map((ep, idx) => (
                    <li
                      key={`aep-${idx}`}
                      className="rounded border border-emerald-200 bg-emerald-50/40 px-3 py-2"
                    >
                      <p className="text-emerald-950">
                        + {ep.qualified_name} [{ep.kind}]
                      </p>
                      <p className="mt-0.5 text-[10px] text-zinc-500">
                        {ep.path}:{ep.start_line}-{ep.end_line}
                      </p>
                    </li>
                  ))}
                  {diff.removed_entry_points.map((ep, idx) => (
                    <li
                      key={`rep-${idx}`}
                      className="rounded border border-red-200 bg-red-50/40 px-3 py-2"
                    >
                      <p className="text-red-950">
                        - {ep.qualified_name} [{ep.kind}]
                      </p>
                      <p className="mt-0.5 text-[10px] text-zinc-500">
                        {ep.path}:{ep.start_line}-{ep.end_line}
                      </p>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
