"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  createApiClient,
  PlumblineApiError,
  type RevisionGraphResponse,
  type RevisionHealthResponse,
} from "@/lib/api-client";
import {
  buildFollowUpQuestionsFromHealth,
  computeHotspotModules,
  extractCoChangePairs,
} from "@/lib/impact-health-helpers";
import { readSessionState, writeSessionState } from "@/lib/session-storage";
import { shortSha } from "@/lib/workspace-helpers";

type CouplingSort = "total" | "instability" | "fan_in" | "fan_out";

interface PersistedHealthState {
  revisionInput: string;
  activeRevisionId: number;
  sortBy: CouplingSort;
  health: RevisionHealthResponse | null;
  fileGraph: RevisionGraphResponse | null;
}

const HEALTH_SESSION_KEY = "plumbline_health_session_v1";

export function HealthDashboard() {
  const searchParams = useSearchParams();
  const client = useMemo(() => createApiClient(), []);

  const urlRev = searchParams.get("revision");
  const [revisionInput, setRevisionInput] = useState(urlRev ?? "1");
  const [activeRevisionId, setActiveRevisionId] = useState<number>(() => {
    const parsed = Number.parseInt(urlRev ?? "1", 10);
    return Number.isFinite(parsed) && parsed >= 1 ? parsed : 1;
  });

  const [health, setHealth] = useState<RevisionHealthResponse | null>(null);
  const [fileGraph, setFileGraph] = useState<RevisionGraphResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<{ code: string; message: string } | null>(null);
  const [sortBy, setSortBy] = useState<CouplingSort>("total");
  const [hydrated, setHydrated] = useState(false);

  const loadHealth = useCallback(
    async (revId: number) => {
      setLoading(true);
      setError(null);
      try {
        const [healthRes, graphRes] = await Promise.all([
          client.getRevisionHealth(revId),
          client.getRevisionGraph(revId, { level: "file", max_nodes: 400 }).catch(() => null),
        ]);
        setHealth(healthRes);
        setFileGraph(graphRes);
      } catch (err: unknown) {
        setHealth(null);
        setFileGraph(null);
        if (err instanceof PlumblineApiError) {
          setError({ code: err.code, message: err.message });
        } else if (err instanceof Error) {
          setError({ code: "NETWORK_ERROR", message: err.message });
        } else {
          setError({ code: "NETWORK_ERROR", message: "Unable to load architecture health." });
        }
      } finally {
        setLoading(false);
      }
    },
    [client],
  );

  // Hydrate saved Health dashboard state on mount before deciding whether to fetch
  useEffect(() => {
    const saved = readSessionState<Partial<PersistedHealthState>>(HEALTH_SESSION_KEY);
    let restoredRevId = activeRevisionId;
    let hasMatchingSavedHealth = false;

    if (saved && typeof saved === "object") {
      if (
        saved.sortBy === "total" ||
        saved.sortBy === "instability" ||
        saved.sortBy === "fan_in" ||
        saved.sortBy === "fan_out"
      ) {
        setSortBy(saved.sortBy);
      }
      if (!urlRev && typeof saved.activeRevisionId === "number" && saved.activeRevisionId >= 1) {
        restoredRevId = saved.activeRevisionId;
        setActiveRevisionId(saved.activeRevisionId);
        setRevisionInput(saved.revisionInput || String(saved.activeRevisionId));
      }
      if (saved.health && saved.health.revision_id === restoredRevId) {
        setHealth(saved.health);
        setFileGraph(saved.fileGraph ?? null);
        hasMatchingSavedHealth = true;
      }
    }

    setHydrated(true);
    if (!hasMatchingSavedHealth) {
      void loadHealth(restoredRevId);
    }
    // Hydrate once on initial mount
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Persist Health state whenever revision, sort order, or metrics change
  useEffect(() => {
    if (!hydrated) return;
    writeSessionState<PersistedHealthState>(HEALTH_SESSION_KEY, {
      revisionInput,
      activeRevisionId,
      sortBy,
      health,
      fileGraph,
    });
  }, [hydrated, revisionInput, activeRevisionId, sortBy, health, fileGraph]);

  const hotspots = useMemo(
    () => (health ? computeHotspotModules(health.modules, 10) : []),
    [health],
  );
  const coChangePairs = useMemo(() => extractCoChangePairs(fileGraph), [fileGraph]);
  const followUps = useMemo(
    () => (health ? buildFollowUpQuestionsFromHealth(health) : []),
    [health],
  );

  const sortedModules = useMemo(() => {
    if (!health) return [];
    return [...health.modules].sort((a, b) => {
      if (sortBy === "instability") return b.instability - a.instability;
      if (sortBy === "fan_in") return b.fan_in - a.fan_in;
      if (sortBy === "fan_out") return b.fan_out - a.fan_out;
      return b.fan_in + b.fan_out - (a.fan_in + a.fan_out);
    });
  }, [health, sortBy]);

  const handleLoad = (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const parsed = Number.parseInt(revisionInput.trim(), 10);
    if (Number.isFinite(parsed) && parsed >= 1) {
      setActiveRevisionId(parsed);
      void loadHealth(parsed);
    }
  };

  return (
    <div className="space-y-8">
      {/* Header */}
      <section className="border-b border-zinc-200 pb-6">
        <p className="font-mono text-xs uppercase tracking-widest text-zinc-400">
          05 / Architecture Health
        </p>
        <div className="mt-2 flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="text-3xl font-semibold tracking-tight text-zinc-950">
              Deterministic architecture diagnostics.
            </h1>
            <p className="mt-2 max-w-2xl text-sm leading-relaxed text-zinc-600">
              Review import cycles, fan-in and fan-out coupling, structural hotspots, detected entry
              points, and separate historical co-change pairs—computed without an LLM.
            </p>
          </div>

          <form onSubmit={handleLoad} className="flex items-end gap-2">
            <div>
              <label htmlFor="health-rev" className="block text-[11px] font-medium text-zinc-600">
                Revision ID
              </label>
              <input
                id="health-rev"
                type="number"
                min={1}
                value={revisionInput}
                onChange={(e) => setRevisionInput(e.target.value)}
                className="mt-1 w-24 rounded-md border border-zinc-300 bg-white px-2.5 py-1.5 font-mono text-xs text-zinc-950 focus:border-zinc-950 focus:outline-none"
              />
            </div>
            <button
              type="submit"
              disabled={loading}
              className="rounded-md bg-zinc-950 px-3 py-1.5 text-xs font-medium text-white hover:bg-zinc-800 disabled:bg-zinc-400"
            >
              Load
            </button>
          </form>
        </div>
      </section>

      {error && (
        <div
          role="alert"
          className="rounded-lg border border-red-200 bg-red-50/70 px-4 py-3 text-xs text-red-950"
        >
          <p className="font-mono text-[11px] font-medium uppercase">{error.code}</p>
          <p className="mt-1">{error.message}</p>
        </div>
      )}

      {loading && (
        <div className="rounded-lg border border-zinc-200 bg-white px-6 py-14 text-center font-mono text-xs text-zinc-400">
          Loading architecture health metrics for revision #{activeRevisionId}...
        </div>
      )}

      {!loading && health && (
        <div className="space-y-8">
          {/* KPI Cards */}
          <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <div className="rounded-lg border border-zinc-200 bg-white p-4">
              <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                Modules
              </p>
              <p className="mt-1 font-mono text-2xl font-semibold tabular-nums text-zinc-950">
                {health.module_count}
              </p>
              <p className="mt-0.5 font-mono text-[10px] text-zinc-500">
                SHA {shortSha(health.commit_sha)}
              </p>
            </div>

            <div className="rounded-lg border border-zinc-200 bg-white p-4">
              <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                Import Cycles
              </p>
              <p
                className={[
                  "mt-1 font-mono text-2xl font-semibold tabular-nums",
                  health.cycle_count > 0 ? "text-red-700" : "text-zinc-950",
                ].join(" ")}
              >
                {health.cycle_count}
              </p>
              <p className="mt-0.5 font-mono text-[10px] text-zinc-500">SCCs of size &gt; 1</p>
            </div>

            <div className="rounded-lg border border-zinc-200 bg-white p-4">
              <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                SDP Violations
              </p>
              <p className="mt-1 font-mono text-2xl font-semibold tabular-nums text-zinc-950">
                {health.stability_violations.length}
              </p>
              <p className="mt-0.5 font-mono text-[10px] text-zinc-500">Stable -&gt; Unstable</p>
            </div>

            <div className="rounded-lg border border-zinc-200 bg-white p-4">
              <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                Entry Points
              </p>
              <p className="mt-1 font-mono text-2xl font-semibold tabular-nums text-zinc-950">
                {health.entry_points.length}
              </p>
              <p className="mt-0.5 font-mono text-[10px] text-zinc-500">CLI / App / Routes</p>
            </div>

            <div className="rounded-lg border-2 border-dotted border-purple-300 bg-purple-50/30 p-4">
              <p className="font-mono text-[10px] uppercase tracking-widest text-purple-800">
                Co-Change Pairs
              </p>
              <p className="mt-1 font-mono text-2xl font-semibold tabular-nums text-purple-950">
                {coChangePairs.length}
              </p>
              <p className="mt-0.5 font-mono text-[10px] text-purple-800">Historical signal</p>
            </div>
          </section>

          {/* Row 1: Import Cycles + Structural Hotspots */}
          <section className="grid gap-6 lg:grid-cols-12">
            {/* Import Cycles */}
            <div className="rounded-lg border border-zinc-200 bg-white p-5 lg:col-span-6">
              <div className="flex items-baseline justify-between border-b border-zinc-100 pb-3">
                <h2 className="text-sm font-semibold text-zinc-950">Import Cycles</h2>
                <span className="font-mono text-[11px] tabular-nums text-zinc-500">
                  {health.cycle_count} detected
                </span>
              </div>

              {health.cycles.length === 0 ? (
                <p className="mt-4 text-xs text-zinc-500">
                  No circular import dependencies detected across indexed modules.
                </p>
              ) : (
                <ul className="mt-4 space-y-3">
                  {health.cycles.map((cycle, idx) => (
                    <li
                      key={`cycle-${idx}`}
                      className="rounded-md border border-red-200 bg-red-50/40 p-3.5"
                    >
                      <p className="font-mono text-[10px] uppercase tracking-widest text-red-800">
                        Cycle #{idx + 1} · {cycle.members.length} modules
                      </p>
                      <p className="mt-1.5 break-all font-mono text-xs text-zinc-950">
                        {cycle.shortest_cycle.join(" -> ")}
                      </p>
                      <p className="mt-1 font-mono text-[10px] text-zinc-500">
                        SCC members: {cycle.members.join(", ")}
                      </p>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            {/* Coupling Hotspots */}
            <div className="rounded-lg border border-zinc-200 bg-white p-5 lg:col-span-6">
              <div className="flex items-baseline justify-between border-b border-zinc-100 pb-3">
                <h2 className="text-sm font-semibold text-zinc-950">Coupling Hotspots</h2>
                <span className="font-mono text-[11px] text-zinc-500">
                  Top by fan-in + fan-out
                </span>
              </div>

              {hotspots.length === 0 ? (
                <p className="mt-4 text-xs text-zinc-500">
                  No coupled modules recorded in this revision.
                </p>
              ) : (
                <ul className="mt-4 space-y-3">
                  {hotspots.map((h) => (
                    <li key={h.module_name} className="space-y-1">
                      <div className="flex items-baseline justify-between gap-2 font-mono text-xs">
                        <Link
                          href={`/impact?revision=${health.revision_id}&path=${encodeURIComponent(h.path)}`}
                          className="truncate font-medium text-zinc-900 hover:underline"
                          title={`Analyze impact for ${h.path}`}
                        >
                          {h.module_name}
                        </Link>
                        <span className="shrink-0 text-[11px] tabular-nums text-zinc-500">
                          in {h.fan_in} · out {h.fan_out} · I={h.instability.toFixed(2)}
                        </span>
                      </div>
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-zinc-100">
                        <div
                          className="h-full bg-zinc-900"
                          style={{ width: `${h.share_of_max}%` }}
                        />
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </section>

          {/* Row 2: Historical Co-Change (visually distinct) + Entry Points */}
          <section className="grid gap-6 lg:grid-cols-12">
            {/* Historical Co-Change */}
            <div
              data-signal="historical"
              className="rounded-lg border-2 border-dotted border-purple-300 bg-purple-50/30 p-5 lg:col-span-6"
            >
              <div className="flex items-start justify-between gap-2 border-b border-purple-200/70 pb-3">
                <div>
                  <span className="rounded border border-purple-300 bg-purple-100 px-2 py-0.5 font-mono text-[10px] font-medium uppercase tracking-wider text-purple-950">
                    Historical Signal · Non-Structural
                  </span>
                  <h2 className="mt-1.5 text-sm font-semibold text-zinc-950">
                    Git Historical Co-Change
                  </h2>
                </div>
                <span className="font-mono text-[11px] tabular-nums text-purple-900">
                  {coChangePairs.length} pairs
                </span>
              </div>

              {coChangePairs.length === 0 ? (
                <p className="mt-4 text-xs leading-relaxed text-purple-950/80">
                  No historical co-change edges are present in this revision (shallow clones omit
                  multi-commit git history). Structural coupling metrics above remain unaffected.
                </p>
              ) : (
                <ul className="mt-4 space-y-2">
                  {coChangePairs.slice(0, 12).map((pair, idx) => (
                    <li
                      key={`${pair.source}-${pair.target}-${idx}`}
                      className="rounded border border-purple-200 bg-white/85 px-3 py-2 font-mono text-xs"
                    >
                      <div className="flex items-baseline justify-between gap-2">
                        <span className="truncate text-zinc-900">
                          {pair.source} <span className="text-purple-600">&lt;-&gt;</span>{" "}
                          {pair.target}
                        </span>
                        <span className="shrink-0 tabular-nums text-[11px] text-purple-900">
                          {Math.round(pair.confidence * 100)}%
                        </span>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            {/* Entry Points */}
            <div className="rounded-lg border border-zinc-200 bg-white p-5 lg:col-span-6">
              <div className="flex items-baseline justify-between border-b border-zinc-100 pb-3">
                <h2 className="text-sm font-semibold text-zinc-950">Detected Entry Points</h2>
                <span className="font-mono text-[11px] tabular-nums text-zinc-500">
                  {health.entry_points.length}
                </span>
              </div>

              {health.entry_points.length === 0 ? (
                <p className="mt-4 text-xs text-zinc-500">
                  No __main__, CLI, framework app, or route entry points detected.
                </p>
              ) : (
                <ul className="mt-4 max-h-72 space-y-2 overflow-y-auto">
                  {health.entry_points.map((ep, idx) => (
                    <li
                      key={`${ep.qualified_name}-${ep.start_line}-${idx}`}
                      className="rounded border border-zinc-100 bg-zinc-50/70 px-3 py-2"
                    >
                      <div className="flex items-baseline justify-between gap-2 font-mono text-xs">
                        <span className="truncate font-medium text-zinc-950">
                          {ep.qualified_name}
                        </span>
                        <span className="shrink-0 rounded border border-zinc-200 bg-white px-1.5 py-0.5 text-[10px] uppercase text-zinc-600">
                          {ep.kind}
                        </span>
                      </div>
                      <p className="mt-1 font-mono text-[11px] text-zinc-500">
                        {ep.path}:{ep.start_line}-{ep.end_line} · {ep.reason}
                      </p>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </section>

          {/* Row 3: Coupling Table + Stability Violations */}
          <section className="rounded-lg border border-zinc-200 bg-white p-5">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-100 pb-3">
              <div>
                <h2 className="text-sm font-semibold text-zinc-950">
                  Module Coupling &amp; Instability
                </h2>
                <p className="mt-0.5 text-xs text-zinc-500">
                  Instability I = fan-out / (fan-in + fan-out). Values near 0 are stable; values
                  near 1 are unstable.
                </p>
              </div>
              <div className="inline-flex rounded-md border border-zinc-200 bg-zinc-50 p-0.5 font-mono text-[11px]">
                {(
                  [
                    { id: "total", label: "Total" },
                    { id: "fan_in", label: "Fan-in" },
                    { id: "fan_out", label: "Fan-out" },
                    { id: "instability", label: "Instability" },
                  ] as const
                ).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => setSortBy(opt.id)}
                    className={[
                      "rounded px-2.5 py-1 transition-colors",
                      sortBy === opt.id
                        ? "bg-zinc-950 font-medium text-white"
                        : "text-zinc-600 hover:text-zinc-950",
                    ].join(" ")}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>

            {health.stability_violations.length > 0 && (
              <div className="mt-4 rounded-md border border-amber-200 bg-amber-50/60 p-3.5">
                <p className="font-mono text-[10px] font-medium uppercase tracking-widest text-amber-800">
                  Stability Dependency Principle Flags ({health.stability_violations.length})
                </p>
                <ul className="mt-2 space-y-1 font-mono text-[11px] text-amber-950">
                  {health.stability_violations.slice(0, 6).map((v, idx) => (
                    <li key={`${v.source_module}-${v.target_module}-${idx}`}>
                      {v.source_module} (I={v.source_instability.toFixed(2)}) -&gt;{" "}
                      {v.target_module} (I={v.target_instability.toFixed(2)})
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <div className="mt-4 max-h-80 overflow-auto">
              <table className="w-full border-collapse text-left font-mono text-xs">
                <thead>
                  <tr className="border-b border-zinc-200 text-[10px] uppercase tracking-wider text-zinc-400">
                    <th className="py-2 pr-4 font-medium">Module</th>
                    <th className="py-2 pr-4 font-medium">Package</th>
                    <th className="py-2 pr-4 text-right font-medium">Fan-in</th>
                    <th className="py-2 pr-4 text-right font-medium">Fan-out</th>
                    <th className="py-2 text-right font-medium">Instability</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-100">
                  {sortedModules.map((m) => (
                    <tr key={m.module_name} className="hover:bg-zinc-50">
                      <td className="py-2 pr-4">
                        <Link
                          href={`/impact?revision=${health.revision_id}&path=${encodeURIComponent(m.path)}`}
                          className="font-medium text-zinc-900 hover:underline"
                        >
                          {m.module_name}
                        </Link>
                      </td>
                      <td className="py-2 pr-4 text-zinc-500">{m.package}</td>
                      <td className="py-2 pr-4 text-right tabular-nums text-zinc-800">
                        {m.fan_in}
                      </td>
                      <td className="py-2 pr-4 text-right tabular-nums text-zinc-800">
                        {m.fan_out}
                      </td>
                      <td className="py-2 text-right tabular-nums text-zinc-800">
                        {m.instability.toFixed(2)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          {/* Suggested Follow-Up Questions */}
          {followUps.length > 0 && (
            <section className="rounded-lg border border-zinc-200 bg-white p-5">
              <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                Suggested Follow-Up Questions
              </p>
              <div className="mt-3 grid gap-2.5 sm:grid-cols-3">
                {followUps.map((fu) => (
                  <Link
                    key={fu.question}
                    href={`/ask?revision=${health.revision_id}&q=${encodeURIComponent(fu.question)}`}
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
