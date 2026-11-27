"use client";

import { useEffect } from "react";
import type { AskResponse, VerifiedCitationResponse } from "@/lib/api-client";
import { extractRetrievalDetails, formatLatencyMs } from "@/lib/ask-helpers";

interface RetrievalDrawerProps {
  open: boolean;
  answer: AskResponse | null;
  onClose: () => void;
  onSelectCitation: (citation: VerifiedCitationResponse) => void;
}

export function RetrievalDrawer({
  open,
  answer,
  onClose,
  onSelectCitation,
}: RetrievalDrawerProps) {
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

  const details = extractRetrievalDetails(answer);

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-zinc-950/25 backdrop-blur-[1px]"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Retrieval details"
        className="flex h-full w-full max-w-xl flex-col border-l border-zinc-200 bg-white shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-start justify-between border-b border-zinc-200 px-6 py-4">
          <div>
            <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
              Retrieval Details
            </p>
            <h2 className="mt-1 text-base font-semibold tracking-tight text-zinc-950">
              Evidence Sources &amp; Graph Resolution
            </h2>
            <p className="mt-1 text-xs text-zinc-500">
              Inspect every search query, cited file span, and verified graph edge backing this
              answer.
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

        {/* Body */}
        <div className="flex-1 space-y-6 overflow-y-auto px-6 py-5">
          {/* Search Queries */}
          <section>
            <div className="flex items-baseline justify-between">
              <h3 className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                Hybrid Search Queries
              </h3>
              <span className="font-mono text-[11px] tabular-nums text-zinc-400">
                {details.searchSteps.length}
              </span>
            </div>
            {details.searchSteps.length === 0 ? (
              <p className="mt-2 text-xs text-zinc-500">No search_symbol calls were issued.</p>
            ) : (
              <ul className="mt-2.5 space-y-2">
                {details.searchSteps.map((step) => (
                  <li
                    key={`${step.step_index}-search`}
                    className="rounded-md border border-zinc-200 bg-zinc-50/50 px-3 py-2"
                  >
                    <div className="flex items-center justify-between gap-2 font-mono text-xs">
                      <span className="truncate font-medium text-zinc-900">
                        {typeof step.arguments.query === "string"
                          ? step.arguments.query
                          : JSON.stringify(step.arguments)}
                      </span>
                      <span className="shrink-0 text-[11px] tabular-nums text-zinc-400">
                        {formatLatencyMs(step.latency_ms)}
                      </span>
                    </div>
                    <p className="mt-1 text-[11px] text-zinc-600">{step.summary}</p>
                  </li>
                ))}
              </ul>
            )}

            {details.searchedTerms.length > 0 && (
              <div className="mt-3">
                <p className="text-[11px] font-medium text-zinc-600">
                  Declared searched terms ({details.searchedTerms.length})
                </p>
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {details.searchedTerms.map((term) => (
                    <span
                      key={term}
                      className="rounded border border-zinc-200 bg-white px-2 py-0.5 font-mono text-[11px] text-zinc-700"
                    >
                      {term}
                    </span>
                  ))}
                </div>
              </div>
            )}
          </section>

          {/* Cited Files */}
          <section className="border-t border-zinc-100 pt-5">
            <div className="flex items-baseline justify-between">
              <h3 className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                Cited Files &amp; Spans
              </h3>
              <span className="font-mono text-[11px] tabular-nums text-zinc-400">
                {details.citedFiles.length} file{details.citedFiles.length === 1 ? "" : "s"}
              </span>
            </div>
            {details.citedFiles.length === 0 ? (
              <p className="mt-2 text-xs text-zinc-500">No files were cited in this answer.</p>
            ) : (
              <ul className="mt-2.5 space-y-2.5">
                {details.citedFiles.map((file) => (
                  <li
                    key={file.path}
                    className="rounded-md border border-zinc-200 bg-white px-3.5 py-2.5"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-mono text-xs font-medium text-zinc-900">
                        {file.path}
                      </span>
                      <span className="shrink-0 font-mono text-[11px] tabular-nums text-zinc-500">
                        {file.validCitations} valid
                        {file.invalidCitations > 0 ? ` · ${file.invalidCitations} invalid` : ""}
                      </span>
                    </div>
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {file.spans.map((sp, idx) => (
                        <button
                          key={`${file.path}-${sp.startLine}-${sp.endLine}-${idx}`}
                          type="button"
                          onClick={() => {
                            onSelectCitation({
                              revision: answer.commit_sha,
                              path: file.path,
                              start_line: sp.startLine,
                              end_line: sp.endLine,
                              symbol: null,
                              valid: sp.valid,
                              failures: [],
                              excerpt: null,
                              reason: null,
                            });
                            onClose();
                          }}
                          className={[
                            "rounded border px-2 py-0.5 font-mono text-[11px] tabular-nums transition-colors",
                            sp.valid
                              ? "border-zinc-200 bg-zinc-50 text-zinc-800 hover:border-zinc-950 hover:bg-white"
                              : "border-red-200 bg-red-50 text-red-800 hover:border-red-400",
                          ].join(" ")}
                        >
                          L{sp.startLine}
                          {sp.endLine !== sp.startLine ? `-${sp.endLine}` : ""}
                        </button>
                      ))}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </section>

          {/* Verified Graph Edge Evidence */}
          <section className="border-t border-zinc-100 pt-5">
            <div className="flex items-baseline justify-between">
              <h3 className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                Verified Graph Edge Evidence
              </h3>
              <span className="font-mono text-[11px] tabular-nums text-zinc-400">
                {details.edgeEvidence.length}
              </span>
            </div>
            {details.edgeEvidence.length === 0 ? (
              <p className="mt-2 text-xs text-zinc-500">
                No structural graph edges were attached to claims in this answer.
              </p>
            ) : (
              <ul className="mt-2.5 space-y-2">
                {details.edgeEvidence.map((ev, idx) => (
                  <li
                    key={`${ev.source}-${ev.edge_type}-${ev.target}-${idx}`}
                    className="rounded-md border border-zinc-200 bg-zinc-50/50 px-3 py-2 font-mono text-[11px]"
                  >
                    <p className="break-all text-zinc-900">
                      {ev.source} <span className="text-zinc-400">[{ev.edge_type}]</span>{" "}
                      {ev.target}
                    </p>
                    <p className="mt-1 text-[10px] text-zinc-500">
                      origin: {ev.origin ?? "unknown"} · method:{" "}
                      {ev.resolution_method ?? "n/a"} · confidence:{" "}
                      {Math.round(ev.confidence * 100)}%
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </section>

          {/* Graph & Read Span Activity */}
          {(details.graphSteps.length > 0 || details.readSpanSteps.length > 0) && (
            <section className="border-t border-zinc-100 pt-5">
              <h3 className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                Graph &amp; Span Inspections
              </h3>
              <ul className="mt-2.5 space-y-1.5">
                {[...details.graphSteps, ...details.readSpanSteps]
                  .sort((a, b) => a.step_index - b.step_index)
                  .map((step) => (
                    <li
                      key={`${step.step_index}-inspect`}
                      className="flex items-baseline justify-between gap-3 border-b border-zinc-100 py-1.5 font-mono text-[11px]"
                    >
                      <span className="truncate text-zinc-700">{step.summary}</span>
                      <span className="shrink-0 tabular-nums text-zinc-400">
                        {formatLatencyMs(step.latency_ms)}
                      </span>
                    </li>
                  ))}
              </ul>
            </section>
          )}
        </div>
      </div>
    </div>
  );
}
