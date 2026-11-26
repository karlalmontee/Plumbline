"use client";

import { useEffect, useRef, useState } from "react";
import {
  PlumblineApiError,
  type FileSpanResponse,
  type PlumblineApiClient,
  type VerifiedCitationResponse,
} from "@/lib/api-client";
import { formatCitationLabel } from "@/lib/ask-helpers";
import { shortSha } from "@/lib/workspace-helpers";

interface CodeViewerProps {
  client: PlumblineApiClient;
  revisionId: number | null;
  commitSha: string | null;
  citation: VerifiedCitationResponse | null;
  onClear?: () => void;
}

export function CodeViewer({
  client,
  revisionId,
  commitSha,
  citation,
  onClear,
}: CodeViewerProps) {
  const [span, setSpan] = useState<FileSpanResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const firstHighlightRef = useRef<HTMLTableRowElement | null>(null);

  useEffect(() => {
    if (!citation || revisionId === null) {
      setSpan(null);
      setError(null);
      setLoading(false);
      return;
    }

    let cancelled = false;
    setLoading(true);
    setError(null);

    client
      .getFileSpan(revisionId, {
        path: citation.path,
        start_line: Math.max(1, citation.start_line),
        end_line: Math.max(citation.start_line, citation.end_line),
        context_lines: 12,
      })
      .then((res) => {
        if (!cancelled) {
          setSpan(res);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setSpan(null);
          if (err instanceof PlumblineApiError) {
            setError(`${err.code}: ${err.message}`);
          } else if (err instanceof Error) {
            setError(err.message);
          } else {
            setError("Unable to load source lines for this citation.");
          }
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [client, revisionId, citation]);

  useEffect(() => {
    if (span && firstHighlightRef.current) {
      firstHighlightRef.current.scrollIntoView({ block: "center", behavior: "smooth" });
    }
  }, [span]);

  if (!citation) {
    return (
      <aside className="rounded-lg border border-dashed border-zinc-300 bg-white p-8 text-center">
        <p className="font-mono text-[11px] uppercase tracking-widest text-zinc-400">
          Code Viewer
        </p>
        <h2 className="mt-2 text-sm font-medium text-zinc-900">No citation selected</h2>
        <p className="mx-auto mt-2 max-w-xs text-xs leading-relaxed text-zinc-500">
          Select any citation chip in an answer claim to inspect the exact cited lines in the pinned
          revision.
        </p>
      </aside>
    );
  }

  const label = formatCitationLabel(citation);
  const pinnedSha = span?.commit_sha ?? commitSha ?? citation.revision;

  return (
    <aside
      aria-label="Pinned revision code viewer"
      className="flex flex-col overflow-hidden rounded-lg border border-zinc-200 bg-white"
    >
      {/* Header */}
      <div className="border-b border-zinc-200 bg-zinc-50/70 px-4 py-3">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
              Pinned Code Viewer
            </p>
            <p className="mt-0.5 truncate font-mono text-xs font-medium text-zinc-950" title={label}>
              {label}
            </p>
          </div>
          {onClear && (
            <button
              type="button"
              onClick={onClear}
              className="shrink-0 rounded border border-zinc-200 bg-white px-2 py-0.5 text-[11px] text-zinc-600 transition-colors hover:border-zinc-400 hover:text-zinc-950"
            >
              Close
            </button>
          )}
        </div>

        <div className="mt-2 flex flex-wrap items-center gap-2 font-mono text-[11px]">
          <span className="rounded border border-zinc-200 bg-white px-1.5 py-0.5 text-zinc-600">
            SHA {shortSha(pinnedSha)}
          </span>
          <span
            className={[
              "rounded border px-1.5 py-0.5 uppercase tracking-wider",
              citation.valid
                ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                : "border-red-200 bg-red-50 text-red-800",
            ].join(" ")}
          >
            {citation.valid ? "Citation Valid" : "Citation Invalid"}
          </span>
          {span && (
            <span className="text-zinc-400">
              source: {span.source} · {span.total_lines} lines
            </span>
          )}
        </div>

        {citation.symbol && (
          <p className="mt-1.5 truncate font-mono text-[11px] text-zinc-500">
            symbol: <span className="text-zinc-800">{citation.symbol}</span>
          </p>
        )}

        {!citation.valid && (citation.reason || citation.failures.length > 0) && (
          <div className="mt-2 rounded border border-red-200 bg-red-50/70 px-2.5 py-1.5 text-[11px] text-red-900">
            {citation.reason && <p>{citation.reason}</p>}
            {citation.failures.length > 0 && (
              <p className="mt-0.5 font-mono text-[10px] text-red-700">
                failures: {citation.failures.join(", ")}
              </p>
            )}
          </div>
        )}
      </div>

      {/* Body */}
      <div className="max-h-[34rem] overflow-auto bg-white">
        {loading && (
          <div className="px-4 py-8 text-center font-mono text-xs text-zinc-400">
            Loading pinned lines...
          </div>
        )}

        {!loading && error && (
          <div className="space-y-3 p-4">
            <div className="rounded border border-amber-200 bg-amber-50/60 px-3 py-2 text-xs text-amber-950">
              <p className="font-medium">Full file span unavailable</p>
              <p className="mt-1 font-mono text-[11px] text-amber-800">{error}</p>
            </div>
            {citation.excerpt && (
              <div>
                <p className="mb-1.5 font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                  Verifier Excerpt
                </p>
                <pre className="overflow-x-auto rounded border border-zinc-200 bg-zinc-50 p-3 font-mono text-[12px] leading-5 text-zinc-800">
                  {citation.excerpt}
                </pre>
              </div>
            )}
          </div>
        )}

        {!loading && !error && span && span.lines.length > 0 && (
          <table className="w-full border-collapse font-mono text-[12px] leading-5">
            <tbody>
              {span.lines.map((line) => {
                const isFirstHighlight =
                  line.highlighted && line.line_number === span.highlight_start;
                return (
                  <tr
                    key={line.line_number}
                    ref={isFirstHighlight ? firstHighlightRef : undefined}
                    className={
                      line.highlighted
                        ? "bg-amber-50/90 text-zinc-950"
                        : "text-zinc-700 hover:bg-zinc-50"
                    }
                  >
                    <td
                      className={[
                        "w-12 select-none border-r px-2.5 py-0.5 text-right align-top tabular-nums",
                        line.highlighted
                          ? "border-amber-300 border-l-2 border-l-zinc-950 font-medium text-zinc-950"
                          : "border-zinc-100 text-zinc-400",
                      ].join(" ")}
                    >
                      {line.line_number}
                    </td>
                    <td className="whitespace-pre px-3 py-0.5 align-top">{line.text || " "}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}

        {!loading && !error && span && span.lines.length === 0 && (
          <div className="px-4 py-8 text-center text-xs text-zinc-500">
            No stored lines found for this file in revision #{span.revision_id}.
          </div>
        )}
      </div>
    </aside>
  );
}
