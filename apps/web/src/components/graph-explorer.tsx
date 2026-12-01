"use client";

import {
  Background,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  createApiClient,
  PlumblineApiError,
  type RevisionGraphResponse,
} from "@/lib/api-client";
import {
  buildDependencyList,
  buildExplorerGraph,
  computeDeterministicLayout,
  DEFAULT_NODE_CAP,
  extractFilterOptions,
  getEdgeVisualStyle,
  HARD_NODE_CAP,
  type EdgeTypeValue,
  type ExplorerNode,
  type GraphFilters,
  type GraphLevel,
} from "@/lib/graph-helpers";
import { shortSha } from "@/lib/workspace-helpers";
import { DependencyListView } from "./dependency-list-view";
import { GraphInspector } from "./graph-inspector";

type ViewMode = "canvas" | "list" | "split";

interface PlumblineNodeData extends Record<string, unknown> {
  explorerNode: ExplorerNode;
  selected: boolean;
  neighbor: boolean;
  dimmed: boolean;
}

type PlumblineFlowNode = Node<PlumblineNodeData, "plumblineNode">;

function PlumblineNodeCard({ data }: NodeProps<PlumblineFlowNode>) {
  const n = data.explorerNode;
  return (
    <div
      className={[
        "w-56 rounded-md border px-3 py-2 text-left transition-all",
        data.selected
          ? "border-[#b84a27] bg-[#1c1917] text-[#f7f5f0] ring-2 ring-[#b84a27]/25"
          : data.neighbor
            ? "border-[#b84a27]/60 bg-white text-zinc-950 shadow-sm"
            : n.isCluster
              ? "border-stone-400 border-dashed bg-[#f7f5f0] text-zinc-950 hover:border-zinc-900"
              : "border-stone-300 bg-white text-zinc-950 hover:border-zinc-900",
        data.dimmed ? "opacity-35" : "opacity-100",
      ].join(" ")}
    >
      <Handle
        type="target"
        position={Position.Left}
        className={
          data.selected
            ? "!h-2 !w-2 !border-0 !bg-[#b84a27]"
            : "!h-1.5 !w-1.5 !border-0 !bg-stone-400"
        }
      />
      <div className="flex items-center justify-between gap-2 font-mono text-[10px]">
        <span className={data.selected ? "text-stone-300" : "text-stone-400"}>
          {n.isCluster ? "cluster" : (n.kind ?? n.level)}
        </span>
        <span className={data.selected ? "tabular-nums text-stone-300" : "tabular-nums text-stone-500"}>
          {n.fan_in} in · {n.fan_out} out
        </span>
      </div>
      <p className="mt-1 truncate font-mono text-xs font-medium" title={n.label}>
        {n.label}
      </p>
      <p
        className={[
          "mt-0.5 truncate font-mono text-[10px]",
          data.selected ? "text-stone-400" : "text-stone-500",
        ].join(" ")}
      >
        {n.directory}
      </p>
      <Handle
        type="source"
        position={Position.Right}
        className={
          data.selected
            ? "!h-2 !w-2 !border-0 !bg-[#b84a27]"
            : "!h-1.5 !w-1.5 !border-0 !bg-stone-400"
        }
      />
    </div>
  );
}

const NODE_TYPES = { plumblineNode: PlumblineNodeCard };

interface CanvasToolbarProps {
  nodeCount: number;
  edgeCount: number;
}

function CanvasToolbar({ nodeCount, edgeCount }: CanvasToolbarProps) {
  const { zoomIn, zoomOut, fitView } = useReactFlow();
  return (
    <div className="flex items-center justify-between border-b border-zinc-200 bg-zinc-50/80 px-3.5 py-2">
      <span className="font-mono text-[11px] tabular-nums text-zinc-500">
        {nodeCount} nodes · {edgeCount} edges
      </span>
      <div className="flex items-center gap-1.5">
        <button
          type="button"
          onClick={() => void zoomOut()}
          className="rounded border border-zinc-200 bg-white px-2 py-0.5 font-mono text-[11px] text-zinc-700 hover:border-zinc-900"
        >
          Zoom -
        </button>
        <button
          type="button"
          onClick={() => void zoomIn()}
          className="rounded border border-zinc-200 bg-white px-2 py-0.5 font-mono text-[11px] text-zinc-700 hover:border-zinc-900"
        >
          Zoom +
        </button>
        <button
          type="button"
          onClick={() => void fitView({ padding: 0.2 })}
          className="rounded border border-zinc-200 bg-white px-2 py-0.5 font-mono text-[11px] text-zinc-700 hover:border-zinc-900"
        >
          Fit
        </button>
      </div>
    </div>
  );
}

const CAP_OPTIONS = [20, 40, 60, 90, HARD_NODE_CAP] as const;

function GraphExplorerInner() {
  const searchParams = useSearchParams();
  const client = useMemo(() => createApiClient(), []);

  const [revisionInput, setRevisionInput] = useState(searchParams.get("revision") ?? "1");
  const [activeRevisionId, setActiveRevisionId] = useState<number>(() => {
    const parsed = Number.parseInt(searchParams.get("revision") ?? "1", 10);
    return Number.isFinite(parsed) && parsed >= 1 ? parsed : 1;
  });

  const [level, setLevel] = useState<GraphLevel>("module");
  const [viewMode, setViewMode] = useState<ViewMode>("canvas");
  const [nodeCap, setNodeCap] = useState<number>(DEFAULT_NODE_CAP);

  const [graph, setGraph] = useState<RevisionGraphResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<{ code: string; message: string } | null>(null);

  const [filters, setFilters] = useState<GraphFilters>({
    language: "all",
    directory: "all",
    kind: "all",
    edgeTypes: [],
    query: "",
  });
  const [collapsedDirs, setCollapsedDirs] = useState<Set<string>>(() => new Set());
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);

  const fetchGraph = useCallback(
    async (revId: number, lvl: GraphLevel) => {
      setLoading(true);
      setError(null);
      try {
        // Request up to 400 from backend so client-side filters/cluster-collapse have full context
        // while the rendered view strictly enforces HARD_NODE_CAP (120).
        const res = await client.getRevisionGraph(revId, { level: lvl, max_nodes: 400 });
        setGraph(res);
        setSelectedNodeId(null);
      } catch (err: unknown) {
        setGraph(null);
        if (err instanceof PlumblineApiError) {
          setError({ code: err.code, message: err.message });
        } else if (err instanceof Error) {
          setError({ code: "NETWORK_ERROR", message: err.message });
        } else {
          setError({ code: "NETWORK_ERROR", message: "Unable to load dependency graph." });
        }
      } finally {
        setLoading(false);
      }
    },
    [client],
  );

  useEffect(() => {
    void fetchGraph(activeRevisionId, level);
  }, [activeRevisionId, level, fetchGraph]);

  const filterOptions = useMemo(
    () => (graph ? extractFilterOptions(graph.nodes, graph.edges) : null),
    [graph],
  );

  const processed = useMemo(() => {
    if (!graph) {
      return null;
    }
    return buildExplorerGraph(graph.nodes, graph.edges, filters, collapsedDirs, nodeCap);
  }, [graph, filters, collapsedDirs, nodeCap]);

  const connectedNodeIds = useMemo(() => {
    if (!processed || !selectedNodeId) return null;
    const set = new Set<string>([selectedNodeId]);
    for (const e of processed.edges) {
      if (e.source === selectedNodeId) set.add(e.target);
      if (e.target === selectedNodeId) set.add(e.source);
    }
    return set;
  }, [processed, selectedNodeId]);

  const flowNodes: PlumblineFlowNode[] = useMemo(() => {
    if (!processed) return [];
    const positions = computeDeterministicLayout(processed.nodes);
    return processed.nodes.map((n) => {
      const isSelected = n.id === selectedNodeId;
      const isNeighbor = Boolean(connectedNodeIds && !isSelected && connectedNodeIds.has(n.id));
      const isDimmed = Boolean(connectedNodeIds && !connectedNodeIds.has(n.id));
      return {
        id: n.id,
        type: "plumblineNode",
        position: positions[n.id] ?? { x: 0, y: 0 },
        data: {
          explorerNode: n,
          selected: isSelected,
          neighbor: isNeighbor,
          dimmed: isDimmed,
        },
      };
    });
  }, [processed, selectedNodeId, connectedNodeIds]);

  const flowEdges: Edge[] = useMemo(() => {
    if (!processed) return [];
    const isDense = processed.edges.length > 18;
    return processed.edges.map((e) => {
      const style = getEdgeVisualStyle(e.edge_type, e.origin);
      const isOutgoing = Boolean(selectedNodeId && e.source === selectedNodeId);
      const isIncoming = Boolean(selectedNodeId && e.target === selectedNodeId);
      const isConnected = isOutgoing || isIncoming;

      if (selectedNodeId) {
        if (isConnected) {
          const highlightStroke = isOutgoing ? "#b84a27" : "#2c5282";
          return {
            id: `${e.id}-${e.source}-${e.target}`,
            source: e.source,
            target: e.target,
            zIndex: 10,
            label: style.typeLabel,
            labelStyle: {
              fontSize: 10,
              fontWeight: 500,
              fill: highlightStroke,
              fontFamily: "var(--font-mono)",
            },
            labelBgStyle: { fill: "#faf8f4", fillOpacity: 0.94 },
            labelBgPadding: [4, 2] as [number, number],
            style: {
              stroke: highlightStroke,
              strokeWidth: 2.1,
              strokeDasharray: style.strokeDasharray,
              opacity: 1,
            },
            markerEnd: {
              type: MarkerType.ArrowClosed,
              color: highlightStroke,
              width: 14,
              height: 14,
            },
          };
        }

        return {
          id: `${e.id}-${e.source}-${e.target}`,
          source: e.source,
          target: e.target,
          zIndex: 0,
          style: {
            stroke: style.stroke,
            strokeWidth: 1,
            strokeDasharray: style.strokeDasharray,
            opacity: 0.08,
          },
        };
      }

      const baseOpacity =
        isDense && e.edge_type === "REFERENCES"
          ? Math.min(style.opacity, 0.28)
          : isDense
            ? Math.min(style.opacity, 0.55)
            : style.opacity;

      return {
        id: `${e.id}-${e.source}-${e.target}`,
        source: e.source,
        target: e.target,
        label: isDense ? undefined : style.typeLabel,
        labelStyle: { fontSize: 10, fill: "#57534e", fontFamily: "var(--font-mono)" },
        labelBgStyle: { fill: "#faf8f4", fillOpacity: 0.92 },
        style: {
          stroke: style.stroke,
          strokeWidth: isDense && e.edge_type === "REFERENCES" ? 1.1 : style.strokeWidth,
          strokeDasharray: style.strokeDasharray,
          opacity: baseOpacity,
        },
        markerEnd: {
          type: MarkerType.ArrowClosed,
          color: style.stroke,
          width: 12,
          height: 12,
        },
      };
    });
  }, [processed, selectedNodeId]);

  const depListEntries = useMemo(
    () => (processed ? buildDependencyList(processed.nodes, processed.edges) : []),
    [processed],
  );

  const selectedNode = useMemo(
    () => processed?.nodes.find((n) => n.id === selectedNodeId) ?? null,
    [processed, selectedNodeId],
  );

  const toggleEdgeType = (et: EdgeTypeValue) => {
    setFilters((prev) => {
      const exists = prev.edgeTypes.includes(et);
      return {
        ...prev,
        edgeTypes: exists ? prev.edgeTypes.filter((x) => x !== et) : [...prev.edgeTypes, et],
      };
    });
  };

  const toggleDirectoryCollapse = (dir: string) => {
    setCollapsedDirs((prev) => {
      const next = new Set(prev);
      if (next.has(dir)) {
        next.delete(dir);
      } else {
        next.add(dir);
      }
      return next;
    });
  };

  const handleLoadRevision = (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const parsed = Number.parseInt(revisionInput.trim(), 10);
    if (Number.isFinite(parsed) && parsed >= 1) {
      setCollapsedDirs(new Set());
      setFilters({ language: "all", directory: "all", kind: "all", edgeTypes: [], query: "" });
      setActiveRevisionId(parsed);
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <section className="border-b border-zinc-200 pb-6">
        <p className="font-mono text-xs uppercase tracking-widest text-zinc-400">
          03 / Dependency Explorer
        </p>
        <div className="mt-2 flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="text-3xl font-semibold tracking-tight text-zinc-950">
              Inspect structural dependencies.
            </h1>
            <p className="mt-2 max-w-2xl text-sm leading-relaxed text-zinc-600">
              Explore file, module, and symbol graphs with distinct edge styles per type and origin,
              directory cluster collapse, strict node caps, and a keyboard-accessible textual view.
            </p>
          </div>
          {graph && (
            <div className="rounded-md border border-zinc-200 bg-white px-3.5 py-2 font-mono text-[11px] text-zinc-600">
              <span className="text-zinc-400">Rev #{graph.revision_id}</span> · SHA{" "}
              <span className="font-medium text-zinc-950">{shortSha(graph.commit_sha)}</span> ·{" "}
              {graph.total_nodes} total nodes
            </div>
          )}
        </div>
      </section>

      {/* Primary Controls Bar */}
      <section className="rounded-lg border border-zinc-200 bg-white p-4 space-y-4">
        <div className="flex flex-wrap items-end justify-between gap-4">
          {/* Revision loader */}
          <form onSubmit={handleLoadRevision} className="flex items-end gap-2">
            <div>
              <label htmlFor="graph-rev-id" className="block text-[11px] font-medium text-zinc-600">
                Revision ID
              </label>
              <input
                id="graph-rev-id"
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

          {/* Level selector */}
          <div>
            <p className="text-[11px] font-medium text-zinc-600">Granularity Level</p>
            <div className="mt-1 inline-flex rounded-md border border-zinc-200 bg-zinc-50 p-0.5">
              {(["file", "module", "symbol"] as const).map((lvl) => (
                <button
                  key={lvl}
                  type="button"
                  onClick={() => setLevel(lvl)}
                  className={[
                    "rounded px-3 py-1 font-mono text-xs capitalize transition-colors",
                    level === lvl
                      ? "bg-zinc-950 font-medium text-white"
                      : "text-zinc-600 hover:text-zinc-950",
                  ].join(" ")}
                >
                  {lvl}
                </button>
              ))}
            </div>
          </div>

          {/* View mode */}
          <div>
            <p className="text-[11px] font-medium text-zinc-600">View Mode</p>
            <div className="mt-1 inline-flex rounded-md border border-zinc-200 bg-zinc-50 p-0.5">
              {(
                [
                  { id: "canvas", label: "Canvas" },
                  { id: "list", label: "Text List" },
                  { id: "split", label: "Split" },
                ] as const
              ).map((m) => (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => setViewMode(m.id)}
                  className={[
                    "rounded px-3 py-1 font-mono text-xs transition-colors",
                    viewMode === m.id
                      ? "bg-zinc-950 font-medium text-white"
                      : "text-zinc-600 hover:text-zinc-950",
                  ].join(" ")}
                >
                  {m.label}
                </button>
              ))}
            </div>
          </div>

          {/* Hard Node Cap */}
          <div>
            <label htmlFor="node-cap" className="block text-[11px] font-medium text-zinc-600">
              Node Cap (max {HARD_NODE_CAP})
            </label>
            <select
              id="node-cap"
              value={nodeCap}
              onChange={(e) => setNodeCap(Number(e.target.value))}
              className="mt-1 rounded-md border border-zinc-300 bg-white px-2.5 py-1.5 font-mono text-xs text-zinc-950 focus:border-zinc-950 focus:outline-none"
            >
              {CAP_OPTIONS.map((cap) => (
                <option key={cap} value={cap}>
                  {cap} nodes
                </option>
              ))}
            </select>
          </div>
        </div>

        {/* Filters Row */}
        {filterOptions && (
          <div className="grid gap-3 border-t border-zinc-100 pt-4 sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <label htmlFor="filter-query" className="block text-[11px] font-medium text-zinc-600">
                Search Node
              </label>
              <input
                id="filter-query"
                type="text"
                value={filters.query}
                onChange={(e) => setFilters((f) => ({ ...f, query: e.target.value }))}
                placeholder="Filter by label or path..."
                className="mt-1 w-full rounded-md border border-zinc-200 bg-zinc-50 px-2.5 py-1.5 font-mono text-xs text-zinc-950 placeholder:text-zinc-400 focus:border-zinc-950 focus:bg-white focus:outline-none"
              />
            </div>

            <div>
              <label htmlFor="filter-lang" className="block text-[11px] font-medium text-zinc-600">
                Language
              </label>
              <select
                id="filter-lang"
                value={filters.language}
                onChange={(e) => setFilters((f) => ({ ...f, language: e.target.value }))}
                className="mt-1 w-full rounded-md border border-zinc-200 bg-zinc-50 px-2.5 py-1.5 font-mono text-xs text-zinc-950 focus:border-zinc-950 focus:bg-white focus:outline-none"
              >
                <option value="all">All languages</option>
                {filterOptions.languages.map((lang) => (
                  <option key={lang} value={lang}>
                    {lang}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label htmlFor="filter-dir" className="block text-[11px] font-medium text-zinc-600">
                Directory
              </label>
              <select
                id="filter-dir"
                value={filters.directory}
                onChange={(e) => setFilters((f) => ({ ...f, directory: e.target.value }))}
                className="mt-1 w-full rounded-md border border-zinc-200 bg-zinc-50 px-2.5 py-1.5 font-mono text-xs text-zinc-950 focus:border-zinc-950 focus:bg-white focus:outline-none"
              >
                <option value="all">All directories</option>
                {filterOptions.directories.map((dir) => (
                  <option key={dir} value={dir}>
                    {dir}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label htmlFor="filter-kind" className="block text-[11px] font-medium text-zinc-600">
                Node Kind
              </label>
              <select
                id="filter-kind"
                value={filters.kind}
                onChange={(e) => setFilters((f) => ({ ...f, kind: e.target.value }))}
                className="mt-1 w-full rounded-md border border-zinc-200 bg-zinc-50 px-2.5 py-1.5 font-mono text-xs text-zinc-950 focus:border-zinc-950 focus:bg-white focus:outline-none"
              >
                <option value="all">All kinds</option>
                {filterOptions.kinds.map((k) => (
                  <option key={k} value={k}>
                    {k}
                  </option>
                ))}
              </select>
            </div>
          </div>
        )}

        {/* Edge Type Filter + Cluster Collapse Controls */}
        {filterOptions && (
          <div className="flex flex-wrap items-center justify-between gap-4 border-t border-zinc-100 pt-3">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                Edge Types:
              </span>
              {filterOptions.edgeTypes.length === 0 ? (
                <span className="font-mono text-[11px] text-zinc-400">none</span>
              ) : (
                filterOptions.edgeTypes.map((et) => {
                  const active = filters.edgeTypes.includes(et);
                  return (
                    <button
                      key={et}
                      type="button"
                      onClick={() => toggleEdgeType(et)}
                      className={[
                        "rounded border px-2 py-0.5 font-mono text-[11px] transition-colors",
                        active
                          ? "border-zinc-950 bg-zinc-950 text-white"
                          : "border-zinc-200 bg-zinc-50 text-zinc-700 hover:border-zinc-400",
                      ].join(" ")}
                    >
                      {et}
                    </button>
                  );
                })
              )}
            </div>

            {filterOptions.directories.length > 1 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                  Clusters:
                </span>
                <button
                  type="button"
                  onClick={() => setCollapsedDirs(new Set(filterOptions.directories))}
                  className="rounded border border-zinc-200 bg-white px-2 py-0.5 font-mono text-[11px] text-zinc-700 hover:border-zinc-900"
                >
                  Collapse All
                </button>
                <button
                  type="button"
                  onClick={() => setCollapsedDirs(new Set())}
                  className="rounded border border-zinc-200 bg-white px-2 py-0.5 font-mono text-[11px] text-zinc-700 hover:border-zinc-900"
                >
                  Expand All
                </button>
                {filterOptions.directories.slice(0, 6).map((dir) => {
                  const isCollapsed = collapsedDirs.has(dir);
                  return (
                    <button
                      key={dir}
                      type="button"
                      onClick={() => toggleDirectoryCollapse(dir)}
                      className={[
                        "rounded border px-2 py-0.5 font-mono text-[11px] transition-colors",
                        isCollapsed
                          ? "border-zinc-950 bg-zinc-950 text-white"
                          : "border-zinc-200 bg-zinc-50 text-zinc-600 hover:border-zinc-400",
                      ].join(" ")}
                    >
                      {isCollapsed ? `+ ${dir}` : `- ${dir}`}
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        )}
      </section>

      {/* Edge Style Legend */}
      <section className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-stone-200 bg-white px-4 py-2.5 font-mono text-[11px] text-stone-600">
        <div className="flex flex-wrap items-center gap-4">
          <span className="text-[10px] uppercase tracking-widest text-stone-400">Type:</span>
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-0.5 w-4 bg-[#2c5282]" /> IMPORTS
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-0.5 w-4 bg-[#0f766e]" /> CALLS
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-0.5 w-4 bg-[#b84a27]" /> EXTENDS
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-0.5 w-4 bg-[#a39e93]" /> REFERENCES
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-0.5 w-4 bg-[#4338ca]" /> ROUTES_TO
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-0.5 w-4 bg-[#7e22ce]" /> CO_CHANGES_WITH
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-4">
          <span className="text-[10px] uppercase tracking-widest text-stone-400">Selected:</span>
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-0.5 w-4 bg-[#b84a27]" /> outgoing
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-0.5 w-4 bg-[#2c5282]" /> incoming
          </span>
        </div>
      </section>

      {/* Cap notice */}
      {processed && (processed.capped || graph?.truncated) && (
        <div className="rounded-md border border-amber-200 bg-amber-50/70 px-4 py-2.5 font-mono text-xs text-amber-950">
          Rendering {processed.nodes.length} of {processed.filteredTotalNodes} matching nodes
          (strict cap: {processed.effectiveCap}, hard limit: {HARD_NODE_CAP}). Narrow filters or
          collapse directory clusters to inspect specific subgraphs.
        </div>
      )}

      {/* Error State */}
      {error && (
        <div
          role="alert"
          className="rounded-lg border border-red-200 bg-red-50/70 px-4 py-3 text-xs text-red-950"
        >
          <p className="font-mono text-[11px] font-medium uppercase">{error.code}</p>
          <p className="mt-1">{error.message}</p>
        </div>
      )}

      {/* Loading State */}
      {loading && (
        <div className="rounded-lg border border-zinc-200 bg-white px-6 py-14 text-center font-mono text-xs text-zinc-400">
          Loading {level}-level dependency graph for revision #{activeRevisionId}...
        </div>
      )}

      {/* Main Explorer Workspace */}
      {!loading && processed && (
        <section className="grid items-start gap-6 lg:grid-cols-12">
          <div className="space-y-4 lg:col-span-8">
            {(viewMode === "canvas" || viewMode === "split") && (
              <div className="overflow-hidden rounded-lg border border-zinc-200 bg-white">
                <CanvasToolbar
                  nodeCount={processed.nodes.length}
                  edgeCount={processed.edges.length}
                />
                <div className="h-[34rem] w-full bg-[#faf8f4]">
                  <ReactFlow
                    nodes={flowNodes}
                    edges={flowEdges}
                    nodeTypes={NODE_TYPES}
                    onNodeClick={(_evt, n) => setSelectedNodeId(n.id)}
                    onPaneClick={() => setSelectedNodeId(null)}
                    fitView
                    fitViewOptions={{ padding: 0.2 }}
                    minZoom={0.2}
                    maxZoom={2}
                    proOptions={{ hideAttribution: true }}
                  >
                    <Background color="#d6d3cb" gap={20} size={1} />
                  </ReactFlow>
                </div>
              </div>
            )}

            {(viewMode === "list" || viewMode === "split") && (
              <DependencyListView
                entries={depListEntries}
                selectedNodeId={selectedNodeId}
                onSelectNode={(n) => setSelectedNodeId(n.id)}
              />
            )}
          </div>

          {/* Right Inspector */}
          <div className="lg:sticky lg:top-20 lg:col-span-4">
            <GraphInspector
              client={client}
              revisionId={graph?.revision_id ?? null}
              commitSha={graph?.commit_sha ?? null}
              node={selectedNode}
              allNodes={processed.nodes}
              edges={processed.edges}
              onSelectNodeById={(id) => setSelectedNodeId(id)}
              onExpandCluster={(dir) => toggleDirectoryCollapse(dir)}
              onClose={() => setSelectedNodeId(null)}
            />
          </div>
        </section>
      )}
    </div>
  );
}

export function GraphExplorer() {
  return (
    <ReactFlowProvider>
      <GraphExplorerInner />
    </ReactFlowProvider>
  );
}
