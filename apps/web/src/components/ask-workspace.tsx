"use client";

import { useSearchParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import {
  createApiClient,
  PlumblineApiError,
  type AskResponse,
  type RevisionOverviewResponse,
  type VerifiedCitationResponse,
  type VerifiedClaimResponse,
} from "@/lib/api-client";
import {
  formatCitationLabel,
  getVerificationBadgeMeta,
  partitionClaims,
} from "@/lib/ask-helpers";
import { DEMO_CHANGE_EVENT, isDemoModeEnabled } from "@/lib/demo-mode";
import { buildFollowUpQuestionsFromAnswer } from "@/lib/impact-health-helpers";
import { shortSha } from "@/lib/workspace-helpers";
import { CodeViewer } from "./code-viewer";
import { RetrievalDrawer } from "./retrieval-drawer";
import { TraceDrawer } from "./trace-drawer";

interface ErrorState {
  code: string;
  message: string;
  requestId?: string;
}

const SAMPLE_QUESTIONS = [
  "What are the main entry points and how does a request flow through the codebase?",
  "Which modules are most central to the architecture and what depends on them?",
  "How are configuration and error handling structured?",
] as const;

function citationKey(c: VerifiedCitationResponse): string {
  return `${c.path}:${c.start_line}:${c.end_line}:${c.symbol ?? ""}`;
}

interface ClaimCardProps {
  claim: VerifiedClaimResponse;
  selectedKey: string | null;
  onSelectCitation: (citation: VerifiedCitationResponse) => void;
}

function ClaimCard({ claim, selectedKey, onSelectCitation }: ClaimCardProps) {
  const badge = getVerificationBadgeMeta(claim.status);

  return (
    <article
      className={[
        "rounded-lg border border-zinc-200 border-l-2 bg-white p-4",
        badge.borderAccentClass,
      ].join(" ")}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span
            title={badge.description}
            className={[
              "rounded border px-2 py-0.5 font-mono text-[10px] font-medium uppercase tracking-wider",
              badge.badgeClass,
            ].join(" ")}
          >
            {badge.label}
          </span>
          <span className="font-mono text-[11px] text-zinc-400">
            {claim.id} · {claim.kind}
          </span>
        </div>

        {claim.edge_evidence.length > 0 && (
          <span className="font-mono text-[11px] tabular-nums text-zinc-500">
            {claim.edge_evidence.length} graph edge{claim.edge_evidence.length === 1 ? "" : "s"}
          </span>
        )}
      </div>

      <p className="mt-2.5 text-sm leading-relaxed text-zinc-900">{claim.text}</p>

      {claim.reason && (
        <p className="mt-1.5 text-xs text-zinc-500">{claim.reason}</p>
      )}

      {/* Citation Chips */}
      {claim.citations.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-1.5">
          {claim.citations.map((cit, idx) => {
            const key = citationKey(cit);
            const isSelected = selectedKey === key;
            const label = formatCitationLabel(cit);
            return (
              <button
                key={`${key}-${idx}`}
                type="button"
                onClick={() => onSelectCitation(cit)}
                className={[
                  "rounded border px-2 py-1 font-mono text-[11px] tabular-nums transition-colors",
                  isSelected
                    ? "border-zinc-950 bg-zinc-950 text-white"
                    : cit.valid
                      ? "border-zinc-200 bg-zinc-50 text-zinc-800 hover:border-zinc-900 hover:bg-white"
                      : "border-red-200 bg-red-50 text-red-800 hover:border-red-400",
                ].join(" ")}
                title={cit.symbol ? `${label} (${cit.symbol})` : label}
              >
                {label}
                {!cit.valid ? " [invalid]" : ""}
              </button>
            );
          })}
        </div>
      )}

      {/* Missing identifiers / verifier failures */}
      {(claim.missing_identifiers.length > 0 || claim.failures.length > 0) && (
        <div className="mt-3 rounded border border-zinc-200 bg-zinc-50 px-3 py-2 font-mono text-[11px] text-zinc-600">
          {claim.missing_identifiers.length > 0 && (
            <p>
              missing identifiers:{" "}
              <span className="text-red-800">{claim.missing_identifiers.join(", ")}</span>
            </p>
          )}
          {claim.failures.length > 0 && (
            <p className="mt-0.5">
              verifier flags: <span className="text-zinc-800">{claim.failures.join(", ")}</span>
            </p>
          )}
        </div>
      )}
    </article>
  );
}

export function AskWorkspace() {
  const searchParams = useSearchParams();
  const client = useMemo(() => createApiClient(), []);

  const initialRev = searchParams.get("revision") ?? "1";
  const initialQuestion = searchParams.get("q") ?? "";
  const [revisionInput, setRevisionInput] = useState(initialRev);
  const [question, setQuestion] = useState(initialQuestion);
  const [overview, setOverview] = useState<RevisionOverviewResponse | null>(null);

  const [asking, setAsking] = useState(false);
  const [error, setError] = useState<ErrorState | null>(null);
  const [answer, setAnswer] = useState<AskResponse | null>(null);

  // Selected citation for Code Viewer
  const [selectedCitation, setSelectedCitation] = useState<VerifiedCitationResponse | null>(null);

  // Unverified claims are collapsed by default
  const [showUnverified, setShowUnverified] = useState(false);

  // Drawers
  const [traceOpen, setTraceOpen] = useState(false);
  const [retrievalOpen, setRetrievalOpen] = useState(false);
  const [demoOn, setDemoOn] = useState(false);

  useEffect(() => {
    const sync = () => setDemoOn(isDemoModeEnabled());
    sync();
    window.addEventListener(DEMO_CHANGE_EVENT, sync);
    return () => window.removeEventListener(DEMO_CHANGE_EVENT, sync);
  }, []);

  // Sync revision metadata silently when revisionInput is a valid positive integer
  useEffect(() => {
    const parsed = Number.parseInt(revisionInput.trim(), 10);
    if (!Number.isFinite(parsed) || parsed < 1) {
      setOverview(null);
      return;
    }
    let cancelled = false;
    client
      .getRevisionOverview(parsed)
      .then((res) => {
        if (!cancelled) {
          setOverview(res);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setOverview(null);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [client, revisionInput]);

  const handleSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const revId = Number.parseInt(revisionInput.trim(), 10);
    if (!Number.isFinite(revId) || revId < 1) {
      setError({
        code: "INVALID_REVISION",
        message: "Enter a valid numeric revision ID (e.g. 1).",
      });
      return;
    }
    const trimmedQ = question.trim();
    if (!trimmedQ) {
      setError({
        code: "EMPTY_QUESTION",
        message: "Enter a question about the indexed repository.",
      });
      return;
    }

    setAsking(true);
    setError(null);
    setShowUnverified(false);

    try {
      const res = await client.askRevision(revId, { question: trimmedQ });
      setAnswer(res);
      // Auto-select the first valid citation if available so the code viewer opens cleanly
      const firstValid =
        res.claims.flatMap((c) => c.citations).find((cit) => cit.valid) ??
        res.claims.flatMap((c) => c.citations)[0] ??
        null;
      setSelectedCitation(firstValid);
    } catch (err: unknown) {
      if (err instanceof PlumblineApiError) {
        setError({
          code: err.code,
          message: err.message,
          requestId: err.requestId,
        });
      } else {
        setError({
          code: "NETWORK_ERROR",
          message:
            err instanceof Error
              ? err.message
              : "Unable to reach the Plumbline API. Confirm the local server is running.",
        });
      }
    } finally {
      setAsking(false);
    }
  };

  const partitioned = answer ? partitionClaims(answer.claims) : null;
  const followUps = answer ? buildFollowUpQuestionsFromAnswer(answer) : [];
  const selectedKey = selectedCitation ? citationKey(selectedCitation) : null;

  return (
    <div className="space-y-8">
      {/* Page Header */}
      <section className="border-b border-zinc-200 pb-6">
        <p className="font-mono text-xs uppercase tracking-widest text-zinc-400">
          02 / Verified Investigator
        </p>
        <div className="mt-2 flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="text-3xl font-semibold tracking-tight text-zinc-950">
              Ask the pinned codebase.
            </h1>
            <p className="mt-2 max-w-2xl text-sm leading-relaxed text-zinc-600">
              Every claim is checked against the indexed symbol table, structural graph, and pinned
              source lines. Click any citation chip to inspect the exact lines in the code viewer.
            </p>
          </div>
          {overview && (
            <div className="rounded-md border border-zinc-200 bg-white px-3.5 py-2 font-mono text-[11px] text-zinc-600">
              <span className="text-zinc-400">Rev #{overview.revision_id}</span> · SHA{" "}
              <span className="font-medium text-zinc-950">{shortSha(overview.commit_sha)}</span> ·{" "}
              {overview.symbol_count.toLocaleString()} symbols
            </div>
          )}
        </div>
      </section>

      {/* Ask Form */}
      <section className="rounded-lg border border-zinc-200 bg-white p-6">
        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="grid gap-4 sm:grid-cols-12">
            <div className="sm:col-span-3">
              <label
                htmlFor="ask-revision-id"
                className="block text-xs font-medium text-zinc-700"
              >
                Revision ID
              </label>
              <input
                id="ask-revision-id"
                type="number"
                min={1}
                value={revisionInput}
                onChange={(e) => setRevisionInput(e.target.value)}
                disabled={asking}
                className="mt-1.5 w-full rounded-md border border-zinc-300 bg-white px-3 py-2 font-mono text-xs text-zinc-950 focus:border-zinc-950 focus:outline-none disabled:bg-zinc-50"
              />
            </div>

            <div className="sm:col-span-9">
              <label htmlFor="ask-question" className="block text-xs font-medium text-zinc-700">
                Architectural Question
              </label>
              <textarea
                id="ask-question"
                rows={2}
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                placeholder="How does request routing dispatch to view functions in this revision?"
                disabled={asking}
                className="mt-1.5 w-full resize-y rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-950 placeholder:text-zinc-400 focus:border-zinc-950 focus:outline-none disabled:bg-zinc-50"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-zinc-100 pt-4">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                Prompts:
              </span>
              {SAMPLE_QUESTIONS.map((sample, idx) => (
                <button
                  key={sample}
                  type="button"
                  onClick={() => setQuestion(sample)}
                  className="rounded border border-zinc-200 bg-zinc-50 px-2 py-1 text-[11px] text-zinc-600 transition-colors hover:border-zinc-400 hover:bg-white hover:text-zinc-950"
                >
                  Example {idx + 1}
                </button>
              ))}
            </div>

            <button
              type="submit"
              disabled={asking}
              className="rounded-md bg-zinc-950 px-4 py-2 text-xs font-medium text-white transition-colors hover:bg-zinc-800 disabled:cursor-not-allowed disabled:bg-zinc-400"
            >
              {asking ? "Investigating..." : "Run Investigation"}
            </button>
          </div>
        </form>

        {error && (
          <div
            role="alert"
            className="mt-4 rounded-md border border-red-200 bg-red-50/70 px-4 py-3 text-xs text-red-950"
          >
            <div className="flex items-baseline justify-between gap-2">
              <span className="font-mono text-[11px] font-medium uppercase">{error.code}</span>
              {error.requestId && (
                <span className="font-mono text-[10px] text-red-700">req: {error.requestId}</span>
              )}
            </div>
            <p className="mt-1 leading-relaxed">{error.message}</p>
          </div>
        )}
      </section>

      {/* Loading State */}
      {asking && (
        <section className="rounded-lg border border-zinc-200 bg-white px-6 py-10 text-center">
          <p className="font-mono text-xs uppercase tracking-widest text-zinc-400">
            Running Read-Only Investigation
          </p>
          <p className="mt-2 text-sm text-zinc-600">
            Executing bounded symbol searches, reading cited spans, and verifying claims against the
            pinned SHA...
          </p>
        </section>
      )}

      {/* Empty State */}
      {!asking && !answer && (
        <section className="rounded-lg border border-dashed border-zinc-300 bg-white px-6 py-12 text-center">
          <p className="font-mono text-[11px] uppercase tracking-widest text-zinc-400">
            Ready to Investigate
          </p>
          <h2 className="mt-2 text-base font-medium text-zinc-900">No investigation run yet</h2>
          <p className="mx-auto mt-2 max-w-md text-xs leading-relaxed text-zinc-500">
            Index a repository on the Overview tab (or enter an existing revision ID above), then
            ask an architectural question to inspect verified claims, citations, and tool traces.
          </p>
        </section>
      )}

      {/* Split Workspace: Claims + Code Viewer */}
      {!asking && answer && partitioned && (
        <section className="grid items-start gap-6 lg:grid-cols-12">
          {/* Left Column: Summary + Claims */}
          <div className="space-y-5 lg:col-span-7">
            {/* Answer Summary Card */}
            <div className="rounded-lg border border-zinc-200 bg-white p-5">
              {demoOn && (
                <div className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded border border-amber-200 bg-amber-50/70 px-3 py-2 text-[11px] text-amber-950">
                  <span className="font-mono text-[10px] font-medium uppercase tracking-wider">
                    Illustrative Answer · Measured Verifier
                  </span>
                  <span className="text-amber-900">
                    Scripted walkthrough narrative; citations &amp; badges measured against pinned SHA.
                  </span>
                </div>
              )}
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-100 pb-3">
                <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] text-zinc-500">
                  <span>SHA {shortSha(answer.commit_sha)}</span>
                  <span>·</span>
                  <span>{answer.model}</span>
                  <span>·</span>
                  <span>{answer.cached ? "cached" : "fresh"}</span>
                </div>

                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setTraceOpen(true)}
                    className="rounded border border-zinc-300 bg-white px-2.5 py-1 font-mono text-[11px] font-medium text-zinc-800 transition-colors hover:border-zinc-950 hover:text-zinc-950"
                  >
                    Trace ({answer.trace.length})
                  </button>
                  <button
                    type="button"
                    onClick={() => setRetrievalOpen(true)}
                    className="rounded border border-zinc-300 bg-white px-2.5 py-1 font-mono text-[11px] font-medium text-zinc-800 transition-colors hover:border-zinc-950 hover:text-zinc-950"
                  >
                    Retrieval ({answer.searched.length})
                  </button>
                </div>
              </div>

              <p className="mt-3 text-sm leading-relaxed text-zinc-950">{answer.answer_summary}</p>

              {answer.missing_note && (
                <p className="mt-3 rounded border border-amber-200 bg-amber-50/70 px-3 py-2 text-xs text-amber-950">
                  {answer.missing_note}
                </p>
              )}

              {/* Verification Status Strip */}
              <div className="mt-4 grid grid-cols-4 gap-2 border-t border-zinc-100 pt-3.5">
                {(["verified", "partial", "inference", "unverified"] as const).map((status) => {
                  const meta = getVerificationBadgeMeta(status);
                  return (
                    <div
                      key={status}
                      className="rounded border border-zinc-100 bg-zinc-50/60 px-2.5 py-1.5"
                    >
                      <p className="font-mono text-[10px] uppercase tracking-wider text-zinc-400">
                        {meta.label}
                      </p>
                      <p className="mt-0.5 font-mono text-sm font-semibold tabular-nums text-zinc-950">
                        {partitioned.counts[status]}
                      </p>
                    </div>
                  );
                })}
              </div>
            </div>

            {/* Primary Claims (Verified / Partial / Inference) */}
            <div className="space-y-3">
              <div className="flex items-baseline justify-between">
                <h2 className="font-mono text-[11px] uppercase tracking-widest text-zinc-500">
                  Verified &amp; Supported Claims ({partitioned.primary.length})
                </h2>
              </div>

              {partitioned.primary.length === 0 ? (
                <div className="rounded-lg border border-zinc-200 bg-white p-5 text-xs text-zinc-500">
                  No claims passed verification or partial verification for this question.
                </div>
              ) : (
                partitioned.primary.map((claim) => (
                  <ClaimCard
                    key={claim.id}
                    claim={claim}
                    selectedKey={selectedKey}
                    onSelectCitation={setSelectedCitation}
                  />
                ))
              )}
            </div>

            {/* Unverified Claims — Collapsed by Default */}
            {partitioned.unverified.length > 0 && (
              <div className="rounded-lg border border-zinc-200 bg-zinc-50/60 p-4">
                <div className="flex items-center justify-between gap-3">
                  <div>
                    <p className="font-mono text-[11px] font-medium uppercase tracking-wider text-red-900">
                      Unverified Claims ({partitioned.unverified.length})
                    </p>
                    <p className="mt-0.5 text-xs text-zinc-500">
                      Collapsed by default because citations or identifiers could not be confirmed.
                    </p>
                  </div>
                  <button
                    type="button"
                    aria-expanded={showUnverified}
                    onClick={() => setShowUnverified((prev) => !prev)}
                    className="shrink-0 rounded border border-zinc-300 bg-white px-3 py-1.5 font-mono text-[11px] font-medium text-zinc-800 transition-colors hover:border-zinc-950"
                  >
                    {showUnverified ? "Hide" : "Show"}
                  </button>
                </div>

                {showUnverified && (
                  <div className="mt-4 space-y-3 border-t border-zinc-200 pt-4">
                    {partitioned.unverified.map((claim) => (
                      <ClaimCard
                        key={claim.id}
                        claim={claim}
                        selectedKey={selectedKey}
                        onSelectCitation={setSelectedCitation}
                      />
                    ))}
                  </div>
                )}
              </div>
            )}

            {/* Suggested Follow-Up Questions from Retrieved Symbols */}
            {followUps.length > 0 && (
              <div className="rounded-lg border border-zinc-200 bg-white p-4">
                <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                  Suggested Follow-Up Questions (From Retrieved Symbols)
                </p>
                <div className="mt-3 grid gap-2 sm:grid-cols-2">
                  {followUps.map((fu) => (
                    <button
                      key={fu.question}
                      type="button"
                      onClick={() => setQuestion(fu.question)}
                      className="rounded-md border border-zinc-200 bg-zinc-50/70 p-3 text-left transition-colors hover:border-zinc-950 hover:bg-white"
                    >
                      <p className="font-mono text-[11px] font-medium text-zinc-950">{fu.label}</p>
                      <p className="mt-1 text-xs leading-relaxed text-zinc-600">{fu.question}</p>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* Right Column: Sticky Pinned Code Viewer */}
          <div className="lg:sticky lg:top-20 lg:col-span-5">
            <CodeViewer
              client={client}
              revisionId={answer.revision_id}
              commitSha={answer.commit_sha}
              citation={selectedCitation}
              onClear={() => setSelectedCitation(null)}
            />
          </div>
        </section>
      )}

      {/* Drawers */}
      <TraceDrawer open={traceOpen} answer={answer} onClose={() => setTraceOpen(false)} />
      <RetrievalDrawer
        open={retrievalOpen}
        answer={answer}
        onClose={() => setRetrievalOpen(false)}
        onSelectCitation={setSelectedCitation}
      />
    </div>
  );
}
