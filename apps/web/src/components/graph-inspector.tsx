"use client";

import { useEffect, useState } from "react";
import {
  PlumblineApiError,
  type FileSpanResponse,
  type GraphEdgeResponse,
  type PlumblineApiClient,
} from "@/lib/api-client";
import type { ExplorerNode } from "@/lib/graph-helpers";
import { shortSha } from "@/lib/workspace-helpers";

interface GraphInspectorProps {
  client: PlumblineApiClient;
  revisionId: number | null;
  commitSha: string | null;
  node: ExplorerNode | null;
  allNodes: ExplorerNode[];
  edges: GraphEdgeResponse[];
  onSelectNodeById: (nodeId: string) => void;
  onExpandCluster?: (directory: string) => void;
  onClose?: () => void;
}

export function GraphInspector({
  client,
  revisionId,
  commitSha,
  node,
  allNodes,
  edges,
  onSelectNodeById,
  onExpandCluster,
  onClose,
}: GraphInspectorProps) {
  const [snippet, setSnippet] = useState<FileSpanResponse | null>(null);
  const [loadingSnippet, setLoadingSnippet] = useState(false);
  const [snippetError, setSnippetError] = useState<string | null>(null);

  useEffect(() => {
    if (!node || node.isCluster || !node.path || revisionId === null) {
      setSnippet(null);
      setSnippetError(null);
      setLoadingSnippet(false);
      return;
    }

    let cancelled = false;
    setLoadingSnippet(true);
    setSnippetError(null);

    const startLine = Math.max(1, node.start_line ?? 1);
    const endLine = Math.max(startLine, Math.min(node.end_line ?? startLine + 14, startLine + 24));

    client
      .getFileSpan(revisionId, {
        path: node.path,
        start_line: startLine,
        end_line: endLine,
        context_lines: 3,
      })
      .then((res) => {
        if (!cancelled) {
          setSnippet(res);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setSnippet(null);
          if (err instanceof PlumblineApiError) {
            setSnippetError(`${err.code}: ${err.message}`);
          } else if (err instanceof Error) {
            setSnippetError(err.message);
          } else {
            setSnippetError("Unable to load definition snippet.");
          }
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoadingSnippet(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [client, revisionId, node]);

  if (!node) {
    return (
      <aside className="rounded-lg border border-dashed border-zinc-300 bg-white p-6 text-center">
        <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
          Node Inspector
        </p>
        <h2 className="mt-2 text-sm font-medium text-zinc-900">No node selected</h2>
        <p className="mx-auto mt-1.5 max-w-xs text-xs leading-relaxed text-zinc-500">
          Click any node on the canvas or select a row in the accessible dependency list to view its
          metadata, edges, and pinned definition snippet.
        </p>
      </aside>
    );
  }

  const labelById = new Map(allNodes.map((n) => [n.id, n.label]));
  const incoming = edges.filter((e) => e.target === node.id);
  const outgoing = edges.filter((e) => e.source === node.id);

  return (
    <aside
      aria-label="Selected node metadata and definition"
      className="flex flex-col overflow-hidden rounded-lg border border-zinc-200 bg-white"
    >
      {/* Header */}
      <div className="border-b border-zinc-200 bg-zinc-50/70 px-4 py-3">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
              {node.isCluster ? "Collapsed Directory Cluster" : `${node.kind ?? node.level} Node`}
            </p>
            <h2 className="mt-0.5 break-all font-mono text-xs font-semibold text-zinc-950">
              {node.label}
            </h2>
          </div>
          {onClose && (
            <button
              type="button"
              onClick={onClose}
              className="shrink-0 rounded border border-zinc-200 bg-white px-2 py-0.5 text-[11px] text-zinc-600 hover:border-zinc-400 hover:text-zinc-950"
            >
              Close
            </button>
          )}
        </div>

        <div className="mt-2 flex flex-wrap gap-1.5 font-mono text-[10px]">
          <span className="rounded border border-zinc-200 bg-white px-1.5 py-0.5 text-zinc-600">
            dir: {node.directory}
          </span>
          <span className="rounded border border-zinc-200 bg-white px-1.5 py-0.5 text-zinc-600">
            lang: {node.language}
          </span>
          {commitSha && (
            <span className="rounded border border-zinc-200 bg-white px-1.5 py-0.5 text-zinc-600">
              SHA {shortSha(commitSha)}
            </span>
          )}
        </div>
      </div>

      {/* Metadata metrics */}
      <div className="grid grid-cols-3 divide-x divide-zinc-200 border-b border-zinc-200 text-center">
        <div className="px-3 py-2">
          <p className="font-mono text-[10px] uppercase tracking-wider text-zinc-400">Fan-in</p>
          <p className="mt-0.5 font-mono text-sm font-semibold tabular-nums text-zinc-950">
            {node.fan_in}
          </p>
        </div>
        <div className="px-3 py-2">
          <p className="font-mono text-[10px] uppercase tracking-wider text-zinc-400">Fan-out</p>
          <p className="mt-0.5 font-mono text-sm font-semibold tabular-nums text-zinc-950">
            {node.fan_out}
          </p>
        </div>
        <div className="px-3 py-2">
          <p className="font-mono text-[10px] uppercase tracking-wider text-zinc-400">
            {node.isCluster ? "Members" : "Lines"}
          </p>
          <p className="mt-0.5 font-mono text-xs font-semibold tabular-nums text-zinc-950">
            {node.isCluster
              ? node.memberCount
              : node.start_line
                ? `${node.start_line}-${node.end_line ?? node.start_line}`
                : "n/a"}
          </p>
        </div>
      </div>

      {/* Details body */}
      <div className="max-h-[34rem] space-y-4 overflow-y-auto p-4">
        {node.path && (
          <div className="font-mono text-[11px] text-zinc-600">
            <span className="text-zinc-400">path: </span>
            <span className="break-all text-zinc-900">{node.path}</span>
          </div>
        )}

        {node.isCluster && onExpandCluster && (
          <div className="rounded border border-zinc-200 bg-zinc-50 p-3">
            <p className="text-xs text-zinc-700">
              This cluster groups {node.memberCount} nodes in{" "}
              <span className="font-mono font-medium">{node.directory}</span>.
            </p>
            <button
              type="button"
              onClick={() => onExpandCluster(node.directory)}
              className="mt-2.5 rounded border border-zinc-950 bg-zinc-950 px-3 py-1 text-xs font-medium text-white hover:bg-zinc-800"
            >
              Expand Cluster
            </button>
          </div>
        )}

        {/* Definition Snippet */}
        {!node.isCluster && (
          <div>
            <div className="flex items-baseline justify-between">
              <h3 className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                Definition Snippet
              </h3>
              {snippet && (
                <span className="font-mono text-[10px] text-zinc-400">
                  source: {snippet.source}
                </span>
              )}
            </div>

            {loadingSnippet && (
              <p className="mt-2 font-mono text-[11px] text-zinc-400">Loading snippet...</p>
            )}

            {!loadingSnippet && snippetError && (
              <p className="mt-2 rounded border border-zinc-200 bg-zinc-50 px-2.5 py-2 font-mono text-[11px] text-zinc-600">
                {snippetError}
              </p>
            )}

            {!loadingSnippet && !snippetError && snippet && snippet.lines.length > 0 && (
              <div className="mt-2 max-h-56 overflow-auto rounded border border-zinc-200 bg-zinc-50/40">
                <table className="w-full border-collapse font-mono text-[11px] leading-5">
                  <tbody>
                    {snippet.lines.map((ln) => (
                      <tr
                        key={ln.line_number}
                        className={ln.highlighted ? "bg-amber-50/80 text-zinc-950" : "text-zinc-600"}
                      >
                        <td className="w-10 select-none border-r border-zinc-200 px-2 py-0.5 text-right tabular-nums text-zinc-400">
                          {ln.line_number}
                        </td>
                        <td className="whitespace-pre px-2.5 py-0.5">{ln.text || " "}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {!loadingSnippet && !snippetError && (!snippet || snippet.lines.length === 0) && (
              <p className="mt-2 text-xs text-zinc-500">
                No source lines available for this node.
              </p>
            )}
          </div>
        )}

        {/* Outgoing Edges */}
        <div className="border-t border-zinc-100 pt-3">
          <h3 className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
            Outgoing Dependencies ({outgoing.length})
          </h3>
          {outgoing.length === 0 ? (
            <p className="mt-1.5 text-xs text-zinc-500">None in current view.</p>
          ) : (
            <ul className="mt-2 space-y-1.5">
              {outgoing.map((edge) => (
                <li
                  key={`out-${edge.id}-${edge.target}`}
                  className="rounded border border-zinc-100 bg-zinc-50/60 px-2.5 py-1.5"
                >
                  <button
                    type="button"
                    onClick={() => onSelectNodeById(edge.target)}
                    className="block w-full truncate text-left font-mono text-[11px] font-medium text-zinc-900 hover:underline"
                  >
                    {labelById.get(edge.target) ?? edge.target}
                  </button>
                  <p className="mt-0.5 font-mono text-[10px] text-zinc-500">
                    {edge.edge_type} · {edge.origin} · {Math.round(edge.confidence * 100)}%
                  </p>
                </li>
              ))}
            </ul>
          )}
        </div>

        {/* Incoming Edges */}
        <div className="border-t border-zinc-100 pt-3">
          <h3 className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
            Incoming Dependents ({incoming.length})
          </h3>
          {incoming.length === 0 ? (
            <p className="mt-1.5 text-xs text-zinc-500">None in current view.</p>
          ) : (
            <ul className="mt-2 space-y-1.5">
              {incoming.map((edge) => (
                <li
                  key={`in-${edge.id}-${edge.source}`}
                  className="rounded border border-zinc-100 bg-zinc-50/60 px-2.5 py-1.5"
                >
                  <button
                    type="button"
                    onClick={() => onSelectNodeById(edge.source)}
                    className="block w-full truncate text-left font-mono text-[11px] font-medium text-zinc-900 hover:underline"
                  >
                    {labelById.get(edge.source) ?? edge.source}
                  </button>
                  <p className="mt-0.5 font-mono text-[10px] text-zinc-500">
                    {edge.edge_type} · {edge.origin} · {Math.round(edge.confidence * 100)}%
                  </p>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </aside>
  );
}
