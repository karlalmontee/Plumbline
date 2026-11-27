"use client";

import { useRef } from "react";
import type { DependencyListEntry, ExplorerNode } from "@/lib/graph-helpers";

interface DependencyListViewProps {
  entries: DependencyListEntry[];
  selectedNodeId: string | null;
  onSelectNode: (node: ExplorerNode) => void;
}

export function DependencyListView({
  entries,
  selectedNodeId,
  onSelectNode,
}: DependencyListViewProps) {
  const rowRefs = useRef<Array<HTMLButtonElement | null>>([]);

  const handleKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>, index: number) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      const next = Math.min(entries.length - 1, index + 1);
      rowRefs.current[next]?.focus();
      onSelectNode(entries[next].node);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      const prev = Math.max(0, index - 1);
      rowRefs.current[prev]?.focus();
      onSelectNode(entries[prev].node);
    } else if (e.key === "Home") {
      e.preventDefault();
      rowRefs.current[0]?.focus();
      if (entries[0]) onSelectNode(entries[0].node);
    } else if (e.key === "End") {
      e.preventDefault();
      const last = entries.length - 1;
      rowRefs.current[last]?.focus();
      if (entries[last]) onSelectNode(entries[last].node);
    }
  };

  if (entries.length === 0) {
    return (
      <div className="rounded-lg border border-zinc-200 bg-white p-8 text-center text-xs text-zinc-500">
        No nodes match the active filters.
      </div>
    );
  }

  return (
    <section
      role="region"
      aria-label="Accessible textual dependency list"
      className="overflow-hidden rounded-lg border border-zinc-200 bg-white"
    >
      <div className="flex items-center justify-between border-b border-zinc-200 bg-zinc-50/70 px-4 py-2.5">
        <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-500">
          Textual Dependency List ({entries.length} visible)
        </p>
        <p className="font-mono text-[10px] text-zinc-400">
          Use Tab or Arrow Up/Down to navigate nodes
        </p>
      </div>

      <ul role="listbox" aria-label="Graph nodes" className="max-h-[34rem] divide-y divide-zinc-100 overflow-y-auto">
        {entries.map((entry, idx) => {
          const isSelected = entry.node.id === selectedNodeId;
          return (
            <li key={entry.node.id} role="option" aria-selected={isSelected}>
              <button
                ref={(el) => {
                  rowRefs.current[idx] = el;
                }}
                type="button"
                onClick={() => onSelectNode(entry.node)}
                onKeyDown={(e) => handleKeyDown(e, idx)}
                className={[
                  "w-full px-4 py-3 text-left transition-colors focus:outline-none focus:ring-2 focus:ring-inset focus:ring-zinc-950",
                  isSelected ? "bg-zinc-950 text-white" : "bg-white hover:bg-zinc-50",
                ].join(" ")}
              >
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <span className="font-mono text-xs font-medium">{entry.node.label}</span>
                  <span
                    className={[
                      "font-mono text-[10px] tabular-nums",
                      isSelected ? "text-zinc-300" : "text-zinc-500",
                    ].join(" ")}
                  >
                    {entry.node.kind ?? entry.node.level} · {entry.node.directory} · in{" "}
                    {entry.node.fan_in} / out {entry.node.fan_out}
                  </span>
                </div>

                {(entry.outgoing.length > 0 || entry.incoming.length > 0) && (
                  <div
                    className={[
                      "mt-1.5 space-y-0.5 font-mono text-[11px]",
                      isSelected ? "text-zinc-300" : "text-zinc-600",
                    ].join(" ")}
                  >
                    {entry.outgoing.slice(0, 4).map((o) => (
                      <p key={`o-${o.edge.id}-${o.edge.target}`} className="truncate">
                        depends on {o.peerLabel} [{o.edge.edge_type} / {o.edge.origin} /{" "}
                        {Math.round(o.edge.confidence * 100)}%]
                      </p>
                    ))}
                    {entry.outgoing.length > 4 && (
                      <p className="text-[10px] opacity-75">
                        +{entry.outgoing.length - 4} more outgoing
                      </p>
                    )}
                    {entry.incoming.slice(0, 2).map((inc) => (
                      <p key={`i-${inc.edge.id}-${inc.edge.source}`} className="truncate opacity-80">
                        used by {inc.peerLabel} [{inc.edge.edge_type} / {inc.edge.origin}]
                      </p>
                    ))}
                  </div>
                )}
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
