"use client";

import { useEffect } from "react";
import type { AskResponse } from "@/lib/api-client";
import { formatLatencyMs, summarizeTrace } from "@/lib/ask-helpers";

interface TraceDrawerProps {
  open: boolean;
  answer: AskResponse | null;
  onClose: () => void;
}

export function TraceDrawer({ open, answer, onClose }: TraceDrawerProps) {
  useEffect(() => {
    if (!open) {
      return;
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open || !answer) {
    return null;
  }

  const summary = summarizeTrace(answer.trace);

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-zinc-950/25 backdrop-blur-[1px]"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Investigation trace"
        className="flex h-full w-full max-w-xl flex-col border-l border-zinc-200 bg-white shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-start justify-between border-b border-zinc-200 px-6 py-4">
          <div>
            <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
              Investigation Trace
            </p>
            <h2 className="mt-1 text-base font-semibold tracking-tight text-zinc-950">
              {summary.totalSteps} tool call{summary.totalSteps === 1 ? "" : "s"} ·{" "}
              {formatLatencyMs(summary.totalLatencyMs)}
            </h2>
            <p className="mt-1 font-mono text-[11px] text-zinc-500">
              id: {answer.investigation_id} · model: {answer.model}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded border border-zinc-200 bg-white px-2.5 py-1 text-xs font-medium text-zinc-700 transition-colors hover:border-zinc-400 hover:text-zinc-950"
          >
            Close
          </button>
        </div>

        {/* Summary strip */}
        <div className="grid grid-cols-4 divide-x divide-zinc-200 border-b border-zinc-200 bg-zinc-50/70">
          <div className="px-4 py-2.5">
            <p className="text-[10px] uppercase tracking-wider text-zinc-400">Status</p>
            <p className="mt-0.5 font-mono text-xs font-medium text-zinc-900">{answer.status}</p>
          </div>
          <div className="px-4 py-2.5">
            <p className="text-[10px] uppercase tracking-wider text-zinc-400">Calls</p>
            <p className="mt-0.5 font-mono text-xs font-medium tabular-nums text-zinc-900">
              {answer.tool_calls_used}
            </p>
          </div>
          <div className="px-4 py-2.5">
            <p className="text-[10px] uppercase tracking-wider text-zinc-400">Tokens</p>
            <p className="mt-0.5 font-mono text-xs font-medium tabular-nums text-zinc-900">
              {answer.tokens_used.toLocaleString()}
            </p>
          </div>
          <div className="px-4 py-2.5">
            <p className="text-[10px] uppercase tracking-wider text-zinc-400">Cache</p>
            <p className="mt-0.5 font-mono text-xs font-medium text-zinc-900">
              {answer.cached ? "hit" : "miss"}
            </p>
          </div>
        </div>

        {/* Body */}
        <div className="flex-1 space-y-5 overflow-y-auto px-6 py-5">
          {answer.missing_note && (
            <div className="rounded-md border border-amber-200 bg-amber-50/70 px-3.5 py-2.5 text-xs text-amber-950">
              <p className="font-mono text-[10px] uppercase tracking-wider text-amber-700">
                Missing Evidence Note
              </p>
              <p className="mt-1 leading-relaxed">{answer.missing_note}</p>
            </div>
          )}

          {summary.toolCounts.length > 0 && (
            <div>
              <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                Tool Distribution
              </p>
              <div className="mt-2 flex flex-wrap gap-2">
                {summary.toolCounts.map((item) => (
                  <span
                    key={item.toolName}
                    className="rounded border border-zinc-200 bg-zinc-50 px-2 py-0.5 font-mono text-[11px] text-zinc-700"
                  >
                    {item.toolName} <span className="text-zinc-400">×{item.count}</span>
                  </span>
                ))}
              </div>
            </div>
          )}

          <div>
            <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
              Ordered Tool Steps
            </p>
            {answer.trace.length === 0 ? (
              <p className="mt-2 text-xs text-zinc-500">
                No tool calls were recorded for this investigation.
              </p>
            ) : (
              <ol className="mt-3 space-y-3">
                {answer.trace.map((step) => (
                  <li
                    key={`${step.step_index}-${step.tool_name}`}
                    className="rounded-md border border-zinc-200 bg-white p-3.5"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-[11px] tabular-nums text-zinc-400">
                          #{step.step_index}
                        </span>
                        <span className="font-mono text-xs font-medium text-zinc-950">
                          {step.tool_name}
                        </span>
                        <span
                          className={[
                            "rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase",
                            step.ok
                              ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                              : "border-red-200 bg-red-50 text-red-800",
                          ].join(" ")}
                        >
                          {step.ok ? "ok" : "error"}
                        </span>
                      </div>
                      <span className="font-mono text-[11px] tabular-nums text-zinc-400">
                        {formatLatencyMs(step.latency_ms)}
                      </span>
                    </div>

                    <p className="mt-2 text-xs text-zinc-700">{step.summary}</p>

                    <pre className="mt-2 overflow-x-auto rounded border border-zinc-100 bg-zinc-50 px-2.5 py-1.5 font-mono text-[11px] text-zinc-600">
                      {JSON.stringify(step.arguments)}
                    </pre>
                  </li>
                ))}
              </ol>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
