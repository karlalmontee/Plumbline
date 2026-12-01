"use client";

import { useSearchParams } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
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

interface AskSessionEntry {
  question: string;
  revisionId: number;
  answer: AskResponse;
}

interface PersistedAskState {
  revisionInput: string;
  question: string;
  answer: AskResponse | null;
  selectedCitation: VerifiedCitationResponse | null;
  history: AskSessionEntry[];
}

const ASK_SESSION_STORAGE_KEY = "plumbline_ask_session_v1";
const MAX_SESSION_HISTORY = 6;

function loadPersistedAskState(): PersistedAskState | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.sessionStorage.getItem(ASK_SESSION_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<PersistedAskState>;
    if (!parsed || typeof parsed !== "object") return null;
    return {
      revisionInput: typeof parsed.revisionInput === "string" ? parsed.revisionInput : "1",
      question: typeof parsed.question === "string" ? parsed.question : "",
      answer: parsed.answer ?? null,
      selectedCitation: parsed.selectedCitation ?? null,
      history: Array.isArray(parsed.history) ? parsed.history.slice(0, MAX_SESSION_HISTORY) : [],
    };
  } catch {
    return null;
  }
}

function savePersistedAskState(state: PersistedAskState): void {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.setItem(ASK_SESSION_STORAGE_KEY, JSON.stringify(state));
  } catch {
    // Ignore storage quota / private-browsing errors
  }
}

function clearPersistedAskState(): void {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.removeItem(ASK_SESSION_STORAGE_KEY);
  } catch {
    // Ignore storage errors
  }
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

  const urlRevision = searchParams.get("revision");
  const urlQuestion = searchParams.get("q");
  const [revisionInput, setRevisionInput] = useState(urlRevision ?? "1");
  const [question, setQuestion] = useState(urlQuestion ?? "");
  const [overview, setOverview] = useState<RevisionOverviewResponse | null>(null);

  const [asking, setAsking] = useState(false);
  const [error, setError] = useState<ErrorState | null>(null);
  const [answer, setAnswer] = useState<AskResponse | null>(null);
  const [history, setHistory] = useState<AskSessionEntry[]>([]);
  const [hydrated, setHydrated] = useState(false);

  // Selected citation for Code Viewer
  const [selectedCitation, setSelectedCitation] = useState<VerifiedCitationResponse | null>(null);

  // Selected suggested follow-up confirmation banner
  const [selectedFollowUp, setSelectedFollowUp] = useState<string | null>(null);
  const formRef = useRef<HTMLElement | null>(null);
  const questionInputRef = useRef<HTMLTextAreaElement | null>(null);

  // Unverified claims are collapsed by default
  const [showUnverified, setShowUnverified] = useState(false);

  // Drawers
  const [traceOpen, setTraceOpen] = useState(false);
  const [retrievalOpen, setRetrievalOpen] = useState(false);
  const [demoOn, setDemoOn] = useState(false);

  // Hydrate persisted Ask session across page navigation so answers are never lost
  useEffect(() => {
    const saved = loadPersistedAskState();
    if (saved) {
      if (!urlRevision && saved.revisionInput) {
        setRevisionInput(saved.revisionInput);
      }
      if (!urlQuestion && saved.question) {
        setQuestion(saved.question);
      }
      if (saved.answer) {
        setAnswer(saved.answer);
      }
      if (saved.selectedCitation) {
        setSelectedCitation(saved.selectedCitation);
      }
      if (saved.history.length > 0) {
        setHistory(saved.history);
      }
    }
    setHydrated(true);
    // Only hydrate once on initial mount
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Persist Ask session state whenever answers or inputs change
  useEffect(() => {
    if (!hydrated) return;
    savePersistedAskState({
      revisionInput,
      question,
      answer,
      selectedCitation,
      history,
    });
  }, [hydrated, revisionInput, question, answer, selectedCitation, history]);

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

  const runInvestigation = async (revRaw: string, questionRaw: string) => {
    const revId = Number.parseInt(revRaw.trim(), 10);
    if (!Number.isFinite(revId) || revId < 1) {
      setError({
        code: "INVALID_REVISION",
        message: "Enter a valid numeric revision ID (e.g. 1).",
      });
      return;
    }
    const trimmedQ = questionRaw.trim();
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
    setSelectedFollowUp(null);

    try {
      const res = await client.askRevision(revId, { question: trimmedQ });
      setAnswer(res);
      // Auto-select the first valid citation if available so the code viewer opens cleanly
      const firstValid =
        res.claims.flatMap((c) => c.citations).find((cit) => cit.valid) ??
        res.claims.flatMap((c) => c.citations)[0] ??
        null;
      setSelectedCitation(firstValid);
      setHistory((prev) => {
        const deduped = prev.filter(
          (item) =>
            !(
              item.revisionId === revId &&
              item.question.trim().toLowerCase() === trimmedQ.toLowerCase()
            ),
        );
        return [{ question: trimmedQ, revisionId: revId, answer: res }, ...deduped].slice(
          0,
          MAX_SESSION_HISTORY,
        );
      });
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

  const handleSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    await runInvestigation(revisionInput, question);
  };

  const handleSelectFollowUp = (followUpQuestion: string) => {
    setQuestion(followUpQuestion);
    setSelectedFollowUp(followUpQuestion);
    setError(null);
    formRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
    window.setTimeout(() => {
      questionInputRef.current?.focus();
    }, 250);
  };

  const handleSelectHistoryEntry = (entry: AskSessionEntry) => {
    setRevisionInput(String(entry.revisionId));
    setQuestion(entry.question);
    setAnswer(entry.answer);
    setSelectedFollowUp(null);
    setError(null);
    const firstValid =
      entry.answer.claims.flatMap((c) => c.citations).find((cit) => cit.valid) ??
      entry.answer.claims.flatMap((c) => c.citations)[0] ??
      null;
    setSelectedCitation(firstValid);
  };

  const handleClearSession = () => {
    setAnswer(null);
    setSelectedCitation(null);
    setSelectedFollowUp(null);
    setHistory([]);
    setQuestion("");
    setError(null);
    clearPersistedAskState();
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
      <section ref={formRef} className="rounded-lg border border-zinc-200 bg-white p-6">
        {selectedFollowUp && (
          <div
            role="status"
            aria-live="polite"
            className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-md border border-[#b84a27]/40 bg-[#faf4f0] px-4 py-3 text-xs text-stone-900"
          >
            <div className="min-w-0 flex-1">
              <p className="font-mono text-[10px] font-semibold uppercase tracking-widest text-[#b84a27]">
                Follow-Up Question Selected
              </p>
              <p className="mt-0.5 text-xs text-stone-700">
                Loaded into the question box below. Review or edit it, then click{" "}
                <span className="font-medium text-stone-950">Investigate Now</span> to proceed.
              </p>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <button
                type="button"
                disabled={asking}
                onClick={() => void runInvestigation(revisionInput, question)}
                className="rounded-md bg-[#b84a27] px-3.5 py-1.5 font-mono text-[11px] font-medium text-white transition-colors hover:bg-[#9c3d1f] disabled:cursor-not-allowed disabled:opacity-50"
              >
                {asking ? "Investigating..." : "Investigate Now"}
              </button>
              <button
                type="button"
                onClick={() => setSelectedFollowUp(null)}
                className="rounded border border-stone-300 bg-white px-2.5 py-1.5 font-mono text-[11px] text-stone-700 transition-colors hover:border-stone-900"
              >
                Dismiss
              </button>
            </div>
          </div>
        )}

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
                ref={questionInputRef}
                id="ask-question"
                rows={2}
                value={question}
                onChange={(e) => {
                  setQuestion(e.target.value);
                  if (selectedFollowUp && e.target.value !== selectedFollowUp) {
                    setSelectedFollowUp(null);
                  }
                }}
                placeholder="How does request routing dispatch to view functions in this revision?"
                disabled={asking}
                className={[
                  "mt-1.5 w-full resize-y rounded-md border bg-white px-3 py-2 text-sm text-zinc-950 placeholder:text-zinc-400 focus:outline-none disabled:bg-zinc-50",
                  selectedFollowUp
                    ? "border-[#b84a27] ring-2 ring-[#b84a27]/15 focus:border-[#b84a27]"
                    : "border-zinc-300 focus:border-zinc-950",
                ].join(" ")}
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
                  onClick={() => {
                    setQuestion(sample);
                    setSelectedFollowUp(null);
                  }}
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

        {history.length > 0 && (
          <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-zinc-100 pt-3">
            <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
              <span className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                Saved in session:
              </span>
              {history.map((entry) => {
                const isActive =
                  answer?.investigation_id === entry.answer.investigation_id &&
                  answer?.question === entry.question;
                return (
                  <button
                    key={`${entry.revisionId}-${entry.answer.investigation_id}-${entry.question}`}
                    type="button"
                    onClick={() => handleSelectHistoryEntry(entry)}
                    title={entry.question}
                    className={[
                      "max-w-[260px] truncate rounded border px-2.5 py-1 font-mono text-[11px] transition-colors",
                      isActive
                        ? "border-zinc-950 bg-zinc-950 text-white"
                        : "border-zinc-200 bg-zinc-50 text-zinc-700 hover:border-zinc-900 hover:bg-white",
                    ].join(" ")}
                  >
                    Rev #{entry.revisionId} · {entry.question}
                  </button>
                );
              })}
            </div>
            <button
              type="button"
              onClick={handleClearSession}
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
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-400">
                    Suggested Follow-Up Questions (From Retrieved Symbols)
                  </p>
                  <span className="font-mono text-[10px] text-zinc-400">
                    Click one to load it into the question box
                  </span>
                </div>
                <div className="mt-3 grid gap-2 sm:grid-cols-2">
                  {followUps.map((fu) => {
                    const isPicked = selectedFollowUp === fu.question;
                    return (
                      <button
                        key={fu.question}
                        type="button"
                        onClick={() => handleSelectFollowUp(fu.question)}
                        className={[
                          "rounded-md border p-3 text-left transition-colors",
                          isPicked
                            ? "border-[#b84a27] bg-[#faf4f0]"
                            : "border-zinc-200 bg-zinc-50/70 hover:border-zinc-950 hover:bg-white",
                        ].join(" ")}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <p className="font-mono text-[11px] font-medium text-zinc-950">
                            {fu.label}
                          </p>
                          {isPicked && (
                            <span className="rounded bg-[#b84a27] px-1.5 py-0.5 font-mono text-[9px] uppercase tracking-wider text-white">
                              Selected
                            </span>
                          )}
                        </div>
                        <p className="mt-1 text-xs leading-relaxed text-zinc-600">{fu.question}</p>
                      </button>
                    );
                  })}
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
