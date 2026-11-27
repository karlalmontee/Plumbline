"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  createApiClient,
  PlumblineApiError,
  type JobStatusResponse,
  type RepositoryResponse,
  type RevisionOverviewResponse,
} from "@/lib/api-client";
import {
  DEMO_CHANGE_EVENT,
  getDemoRepoId,
  isDemoModeEnabled,
  revisionIdForDemoRepo,
} from "@/lib/demo-mode";
import {
  computeLanguageBreakdown,
  computeStageSteps,
  extractUnparsedSummary,
  formatBytes,
  formatPercent,
  formatTimestamp,
  shortSha,
  validateGithubUrlInput,
} from "@/lib/workspace-helpers";
import { DemoEvalPanel } from "./demo-eval-panel";

const LIMITS = [
  { label: "Max files", value: "2,000" },
  { label: "Max file size", value: "512 KB" },
  { label: "Max snapshot", value: "50 MB" },
  { label: "Execution", value: "Never (AST only)" },
] as const;

interface ErrorState {
  code: string;
  message: string;
  requestId?: string;
}

export function RepositoryWorkspace() {
  const client = useMemo(() => createApiClient(), []);

  // Setup form state
  const [repoUrl, setRepoUrl] = useState("");
  const [gitRef, setGitRef] = useState("");
  const [existingRevInput, setExistingRevInput] = useState("");
  const [formError, setFormError] = useState<string | null>(null);

  // Active workflow state
  const [submitting, setSubmitting] = useState(false);
  const [loadingOverview, setLoadingOverview] = useState(false);
  const [apiError, setApiError] = useState<ErrorState | null>(null);

  const [repo, setRepo] = useState<RepositoryResponse | null>(null);
  const [submittedRef, setSubmittedRef] = useState<string | null>(null);
  const [reusedRevision, setReusedRevision] = useState(false);
  const [job, setJob] = useState<JobStatusResponse | null>(null);
  const [overview, setOverview] = useState<RevisionOverviewResponse | null>(null);
  const [activeRevisionId, setActiveRevisionId] = useState<number | null>(null);
  const [demoOn, setDemoOn] = useState(false);

  const pollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const clearPoll = useCallback(() => {
    if (pollTimerRef.current !== null) {
      clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  useEffect(() => clearPoll, [clearPoll]);

  useEffect(() => {
    const syncDemo = () => {
      const enabled = isDemoModeEnabled();
      setDemoOn(enabled);
      if (enabled) {
        const revId = revisionIdForDemoRepo(getDemoRepoId());
        setExistingRevInput(String(revId));
        void client
          .getRevisionOverview(revId)
          .then((data) => {
            setOverview(data);
            setActiveRevisionId(revId);
            setApiError(null);
          })
          .catch(() => {
            // handled via manual load if needed
          });
      }
    };
    syncDemo();
    window.addEventListener(DEMO_CHANGE_EVENT, syncDemo);
    return () => window.removeEventListener(DEMO_CHANGE_EVENT, syncDemo);
  }, [client]);

  const toErrorState = (err: unknown): ErrorState => {
    if (err instanceof PlumblineApiError) {
      return {
        code: err.code,
        message: err.message,
        requestId: err.requestId,
      };
    }
    return {
      code: "NETWORK_ERROR",
      message:
        err instanceof Error
          ? err.message
          : "Unable to reach the Plumbline API. Confirm the local server is running.",
    };
  };

  const fetchOverview = useCallback(
    async (revisionId: number) => {
      setLoadingOverview(true);
      setApiError(null);
      try {
        const data = await client.getRevisionOverview(revisionId);
        setOverview(data);
        setActiveRevisionId(revisionId);
      } catch (err) {
        setApiError(toErrorState(err));
      } finally {
        setLoadingOverview(false);
      }
    },
    [client],
  );

  const pollJob = useCallback(
    async (jobId: number) => {
      try {
        const status = await client.getJob(jobId);
        setJob(status);
        if (status.status === "succeeded") {
          clearPoll();
          await fetchOverview(status.revision_id);
          return;
        }
        if (status.status === "failed") {
          clearPoll();
          setApiError({
            code: "INDEX_FAILED",
            message: status.error ?? "Indexing failed during processing.",
          });
          return;
        }
        pollTimerRef.current = setTimeout(() => {
          void pollJob(jobId);
        }, 1200);
      } catch (err) {
        clearPoll();
        setApiError(toErrorState(err));
      }
    },
    [clearPoll, client, fetchOverview],
  );

  const handleIndexSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const validationErr = validateGithubUrlInput(repoUrl);
    if (validationErr) {
      setFormError(validationErr);
      return;
    }

    clearPoll();
    setFormError(null);
    setApiError(null);
    setOverview(null);
    setJob(null);
    setReusedRevision(false);
    setSubmitting(true);

    try {
      const trimmedUrl = repoUrl.trim();
      const trimmedRef = gitRef.trim() || null;
      const registered = await client.registerRepository({ url: trimmedUrl });
      setRepo(registered);
      setSubmittedRef(trimmedRef ?? "default branch");

      const started = await client.startIndex(registered.id, {
        ref: trimmedRef,
      });
      setReusedRevision(started.reused);
      setActiveRevisionId(started.revision_id);

      await pollJob(started.job_id);
    } catch (err) {
      setApiError(toErrorState(err));
    } finally {
      setSubmitting(false);
    }
  };

  const handleLoadExisting = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const parsed = Number.parseInt(existingRevInput.trim(), 10);
    if (!Number.isFinite(parsed) || parsed < 1) {
      setFormError("Enter a valid numeric revision ID (e.g. 1).");
      return;
    }
    clearPoll();
    setFormError(null);
    setJob(null);
    setRepo(null);
    setSubmittedRef(null);
    setReusedRevision(false);
    await fetchOverview(parsed);
  };

  const stageSteps = job ? computeStageSteps(job) : [];
  const languageBars = overview ? computeLanguageBreakdown(overview.languages) : [];
  const unparsed = overview ? extractUnparsedSummary(overview) : null;
  const coverage = overview?.parser_coverage ?? null;

  return (
    <div className="space-y-10">
      {/* Page header */}
      <section className="border-b border-zinc-200 pb-8">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="font-mono text-xs uppercase tracking-widest text-zinc-400">
            01 / Repository Setup &amp; Overview
          </p>
          {demoOn && (
            <span className="rounded border border-emerald-200 bg-emerald-50 px-2 py-0.5 font-mono text-[10px] font-medium uppercase tracking-wider text-emerald-900">
              Measured · Pre-Indexed Demo Overview
            </span>
          )}
        </div>
        <h1 className="mt-2.5 text-3xl font-semibold tracking-tight text-zinc-950">
          Index a repository at an exact commit SHA.
        </h1>
        <p className="mt-3 max-w-2xl text-sm leading-relaxed text-zinc-600">
          Every symbol, dependency edge, and architectural answer is pinned to a 40-character commit
          SHA. Inspect parser coverage, skipped files, and entry points before running
          investigations.
        </p>
      </section>

      {/* Setup Panel */}
      <section className="grid gap-6 lg:grid-cols-12">
        <div className="rounded-lg border border-zinc-200 bg-white p-6 lg:col-span-8">
          <div className="flex items-baseline justify-between border-b border-zinc-100 pb-4">
            <h2 className="text-sm font-medium text-zinc-950">New Indexing Job</h2>
            <span className="font-mono text-[11px] text-zinc-400">
              API: {client.baseUrl}
            </span>
          </div>

          <form onSubmit={handleIndexSubmit} className="mt-5 space-y-4">
            <div>
              <label
                htmlFor="repo-url"
                className="block text-xs font-medium text-zinc-700"
              >
                Public GitHub Repository URL
              </label>
              <input
                id="repo-url"
                type="url"
                value={repoUrl}
                onChange={(e) => setRepoUrl(e.target.value)}
                placeholder="https://github.com/pallets/flask"
                disabled={submitting}
                className="mt-1.5 w-full rounded-md border border-zinc-300 bg-white px-3 py-2 font-mono text-xs text-zinc-950 placeholder:text-zinc-400 focus:border-zinc-950 focus:outline-none disabled:bg-zinc-50"
              />
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label
                  htmlFor="git-ref"
                  className="block text-xs font-medium text-zinc-700"
                >
                  Git Ref <span className="font-normal text-zinc-400">(optional)</span>
                </label>
                <input
                  id="git-ref"
                  type="text"
                  value={gitRef}
                  onChange={(e) => setGitRef(e.target.value)}
                  placeholder="main, v3.1.0, or 40-hex SHA"
                  disabled={submitting}
                  className="mt-1.5 w-full rounded-md border border-zinc-300 bg-white px-3 py-2 font-mono text-xs text-zinc-950 placeholder:text-zinc-400 focus:border-zinc-950 focus:outline-none disabled:bg-zinc-50"
                />
              </div>

              <div className="flex items-end">
                <button
                  type="submit"
                  disabled={submitting}
                  className="w-full rounded-md bg-zinc-950 px-4 py-2 text-xs font-medium text-white transition-colors hover:bg-zinc-800 disabled:cursor-not-allowed disabled:bg-zinc-400"
                >
                  {submitting ? "Submitting Job..." : "Index Repository"}
                </button>
              </div>
            </div>
          </form>

          {/* Load existing revision shortcut */}
          <form
            onSubmit={handleLoadExisting}
            className="mt-6 flex flex-col gap-2 border-t border-zinc-100 pt-5 sm:flex-row sm:items-end"
          >
            <div className="flex-1">
              <label
                htmlFor="existing-rev"
                className="block text-xs font-medium text-zinc-600"
              >
                Or open an already-indexed revision ID
              </label>
              <input
                id="existing-rev"
                type="number"
                min={1}
                value={existingRevInput}
                onChange={(e) => setExistingRevInput(e.target.value)}
                placeholder="1"
                className="mt-1.5 w-full rounded-md border border-zinc-200 bg-zinc-50 px-3 py-1.5 font-mono text-xs text-zinc-950 placeholder:text-zinc-400 focus:border-zinc-950 focus:bg-white focus:outline-none"
              />
            </div>
            <button
              type="submit"
              disabled={loadingOverview}
              className="rounded-md border border-zinc-300 bg-white px-4 py-1.5 text-xs font-medium text-zinc-800 transition-colors hover:border-zinc-400 hover:bg-zinc-50 disabled:opacity-50"
            >
              {loadingOverview ? "Loading..." : "Load Overview"}
            </button>
          </form>

          {formError && (
            <p role="alert" className="mt-4 text-xs text-red-700">
              {formError}
            </p>
          )}
        </div>

        {/* Limits & Privacy Notice */}
        <aside className="flex flex-col justify-between rounded-lg border border-zinc-200 bg-white p-6 lg:col-span-4">
          <div>
            <h2 className="border-b border-zinc-100 pb-4 text-sm font-medium text-zinc-950">
              Limits &amp; Privacy
            </h2>
            <dl className="mt-4 space-y-2.5">
              {LIMITS.map((item) => (
                <div key={item.label} className="flex items-baseline justify-between text-xs">
                  <dt className="text-zinc-500">{item.label}</dt>
                  <dd className="font-mono text-zinc-900">{item.value}</dd>
                </div>
              ))}
            </dl>
          </div>

          <div className="mt-6 border-t border-zinc-100 pt-4 text-xs leading-relaxed text-zinc-500">
            <p className="font-medium text-zinc-700">Privacy &amp; Safety Guarantee</p>
            <p className="mt-1">
              Public repositories only. Code is parsed read-only as untrusted data and never
              executed. <span className="font-mono">.env</span>, private keys, and certificates are
              skipped before reading; secret patterns are redacted prior to indexing.
            </p>
          </div>
        </aside>
      </section>

      {/* Error State */}
      {apiError && (
        <section
          role="alert"
          className="rounded-lg border border-red-200 bg-red-50/60 p-5 text-xs text-red-900"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-mono font-medium uppercase tracking-wider text-red-700">
              Error · {apiError.code}
            </span>
            {apiError.requestId && (
              <span className="font-mono text-[11px] text-red-600">
                request_id: {apiError.requestId}
              </span>
            )}
          </div>
          <p className="mt-2 text-sm text-red-900">{apiError.message}</p>
          {activeRevisionId !== null && (
            <button
              type="button"
              onClick={() => void fetchOverview(activeRevisionId)}
              className="mt-3 rounded border border-red-300 bg-white px-3 py-1 text-xs font-medium text-red-800 hover:bg-red-50"
            >
              Retry Overview
            </button>
          )}
        </section>
      )}

      {/* Indexing Progress View */}
      {job && (
        <section
          aria-label="Indexing Progress"
          className="rounded-lg border border-zinc-200 bg-white p-6"
        >
          <div className="flex flex-wrap items-baseline justify-between gap-3 border-b border-zinc-100 pb-4">
            <div>
              <p className="font-mono text-[11px] uppercase tracking-wider text-zinc-400">
                Job #{job.job_id} · Revision #{job.revision_id}
              </p>
              <h2 className="mt-1 text-sm font-medium text-zinc-950">
                Indexing Progress —{" "}
                <span className="font-mono uppercase">{job.status}</span>
              </h2>
            </div>
            <div className="flex items-center gap-2 font-mono text-xs">
              {reusedRevision && (
                <span className="rounded border border-zinc-200 bg-zinc-50 px-2 py-0.5 text-[11px] text-zinc-600">
                  CACHED SHA
                </span>
              )}
              <span className="text-zinc-500">{shortSha(job.commit_sha)}</span>
              <span className="font-medium text-zinc-950">
                {Math.round(job.progress * 100)}%
              </span>
            </div>
          </div>

          {/* Hairline progress bar */}
          <div className="mt-4 h-1 w-full overflow-hidden rounded-full bg-zinc-100">
            <div
              className="h-full bg-zinc-950 transition-all duration-300"
              style={{ width: `${Math.min(100, Math.max(0, Math.round(job.progress * 100)))}%` }}
            />
          </div>

          {/* Stages */}
          <ol className="mt-5 grid grid-cols-2 gap-2 sm:grid-cols-6">
            {stageSteps.map((step) => (
              <li
                key={step.name}
                className={[
                  "rounded border px-3 py-2 font-mono text-[11px]",
                  step.state === "done"
                    ? "border-zinc-900 bg-zinc-950 text-white"
                    : step.state === "active"
                      ? "border-zinc-950 bg-zinc-50 text-zinc-950"
                      : step.state === "failed"
                        ? "border-red-300 bg-red-50 text-red-800"
                        : "border-zinc-200 bg-white text-zinc-400",
                ].join(" ")}
              >
                <div className="uppercase tracking-wider">{step.name}</div>
                <div className="mt-0.5 text-[10px] opacity-75">
                  {step.state === "done"
                    ? "DONE"
                    : step.state === "active"
                      ? "ACTIVE"
                      : step.state === "failed"
                        ? "FAILED"
                        : "WAIT"}
                </div>
              </li>
            ))}
          </ol>

          {/* Warnings */}
          {job.warnings.length > 0 && (
            <div className="mt-5 rounded border border-amber-200 bg-amber-50/70 p-4">
              <p className="font-mono text-[11px] font-medium uppercase tracking-wider text-amber-800">
                Warnings ({job.warnings.length})
              </p>
              <ul className="mt-2 space-y-1 text-xs text-amber-900">
                {job.warnings.map((w, idx) => (
                  <li key={`${idx}-${w}`} className="font-mono">
                    {w}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </section>
      )}

      {/* Loading Skeleton */}
      {loadingOverview && !overview && (
        <section
          aria-busy="true"
          className="rounded-lg border border-zinc-200 bg-white p-8"
        >
          <p className="font-mono text-xs uppercase tracking-wider text-zinc-400">
            Loading Revision Overview...
          </p>
          <div className="mt-4 grid gap-4 sm:grid-cols-4">
            {[1, 2, 3, 4].map((n) => (
              <div key={n} className="h-20 animate-pulse rounded bg-zinc-100" />
            ))}
          </div>
        </section>
      )}

      {/* Empty State */}
      {!overview && !loadingOverview && !job && (
        <section className="rounded-lg border border-dashed border-zinc-300 bg-white p-10 text-center">
          <p className="font-mono text-xs uppercase tracking-widest text-zinc-400">
            No Revision Loaded
          </p>
          <p className="mx-auto mt-2 max-w-md text-sm text-zinc-600">
            Submit a public GitHub repository URL above to start indexing, or enter an existing
            revision ID to inspect its architecture overview.
          </p>
        </section>
      )}

      {/* Overview Section */}
      {overview && (
        <div className="space-y-8">
          {/* Overview Header */}
          <section className="rounded-lg border border-zinc-200 bg-white p-6">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div>
                <p className="font-mono text-[11px] uppercase tracking-wider text-zinc-400">
                  Revision #{overview.revision_id}
                </p>
                <h2 className="mt-1 text-xl font-semibold tracking-tight text-zinc-950">
                  {repo?.display_name ?? `Repository #${overview.repository_id}`}
                </h2>
                {repo?.canonical_url && (
                  <p className="mt-0.5 font-mono text-xs text-zinc-500">{repo.canonical_url}</p>
                )}
              </div>

              <span className="rounded border border-zinc-900 bg-zinc-950 px-2.5 py-1 font-mono text-[11px] uppercase tracking-wider text-white">
                {overview.status}
              </span>
            </div>

            <dl className="mt-5 grid gap-4 border-t border-zinc-100 pt-4 text-xs sm:grid-cols-3">
              <div>
                <dt className="text-zinc-400">Ref</dt>
                <dd className="mt-0.5 font-mono text-zinc-900">
                  {submittedRef ?? "pinned revision"}
                </dd>
              </div>
              <div>
                <dt className="text-zinc-400">Commit SHA</dt>
                <dd className="mt-0.5 break-all font-mono text-zinc-900">
                  {overview.commit_sha}
                </dd>
              </div>
              <div>
                <dt className="text-zinc-400">Indexed At</dt>
                <dd className="mt-0.5 font-mono text-zinc-900">
                  {formatTimestamp(job?.updated_at ?? repo?.created_at)}
                </dd>
              </div>
            </dl>
          </section>

          {/* Summary Cards */}
          <section aria-label="Summary Metrics" className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {[
              { label: "Files Indexed", value: overview.file_count.toLocaleString() },
              { label: "Symbols", value: overview.symbol_count.toLocaleString() },
              { label: "Structural Edges", value: overview.edge_count.toLocaleString() },
              { label: "Entry Points", value: overview.entry_points.length.toLocaleString() },
            ].map((card) => (
              <div
                key={card.label}
                className="rounded-lg border border-zinc-200 bg-white p-5"
              >
                <p className="text-xs text-zinc-500">{card.label}</p>
                <p className="mt-2 font-mono text-2xl font-semibold tabular-nums text-zinc-950">
                  {card.value}
                </p>
              </div>
            ))}
          </section>

          {/* Language Chart & Parser Coverage */}
          <section className="grid gap-6 lg:grid-cols-2">
            {/* Language Chart */}
            <div className="rounded-lg border border-zinc-200 bg-white p-6">
              <div className="flex items-baseline justify-between border-b border-zinc-100 pb-3">
                <h3 className="text-sm font-medium text-zinc-950">Language Distribution</h3>
                <span className="font-mono text-[11px] text-zinc-400">
                  {languageBars.length} languages
                </span>
              </div>

              {languageBars.length === 0 ? (
                <p className="mt-4 text-xs text-zinc-500">No indexed language counts recorded.</p>
              ) : (
                <ul className="mt-4 space-y-3">
                  {languageBars.map((bar) => (
                    <li key={bar.language} className="space-y-1">
                      <div className="flex items-baseline justify-between text-xs">
                        <span className="font-mono text-zinc-800">{bar.language}</span>
                        <span className="font-mono tabular-nums text-zinc-500">
                          {bar.files} ({bar.percent}%)
                        </span>
                      </div>
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-zinc-100">
                        <div
                          className="h-full bg-zinc-900"
                          style={{ width: `${Math.max(2, bar.percent)}%` }}
                        />
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            {/* Parser Coverage */}
            <div className="rounded-lg border border-zinc-200 bg-white p-6">
              <div className="flex items-baseline justify-between border-b border-zinc-100 pb-3">
                <h3 className="text-sm font-medium text-zinc-950">Parser Coverage</h3>
                <span className="font-mono text-[11px] text-zinc-400">
                  {coverage ? `${coverage.total_lines.toLocaleString()} lines` : "unavailable"}
                </span>
              </div>

              {!coverage ? (
                <p className="mt-4 text-xs text-zinc-500">
                  No parser coverage report stored for this revision.
                </p>
              ) : (
                <div className="mt-4 overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="border-b border-zinc-100 font-mono text-[11px] uppercase tracking-wider text-zinc-400">
                        <th className="pb-2 font-normal">Status</th>
                        <th className="pb-2 text-right font-normal">Files</th>
                        <th className="pb-2 text-right font-normal">Lines</th>
                        <th className="pb-2 text-right font-normal">Share</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-zinc-100 font-mono tabular-nums">
                      {(
                        [
                          ["ok", coverage.ok],
                          ["partial", coverage.partial],
                          ["failed", coverage.failed],
                          ["unsupported", coverage.unsupported],
                        ] as const
                      ).map(([label, bucket]) => (
                        <tr key={label}>
                          <td className="py-2 text-zinc-800">{label}</td>
                          <td className="py-2 text-right text-zinc-700">{bucket?.files ?? 0}</td>
                          <td className="py-2 text-right text-zinc-700">
                            {(bucket?.lines ?? 0).toLocaleString()}
                          </td>
                          <td className="py-2 text-right text-zinc-500">
                            {formatPercent(bucket?.files ?? 0, coverage.total_files)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </section>

          {/* Skipped Files & What We Could Not Parse */}
          <section className="grid gap-6 lg:grid-cols-2">
            {/* Skipped Files */}
            <div className="rounded-lg border border-zinc-200 bg-white p-6">
              <div className="flex items-baseline justify-between border-b border-zinc-100 pb-3">
                <h3 className="text-sm font-medium text-zinc-950">Skipped Files</h3>
                <span className="font-mono text-[11px] text-zinc-400">
                  {job ? `${job.scan_summary.skipped_count} skipped` : "from indexing job"}
                </span>
              </div>

              {!job ? (
                <p className="mt-4 text-xs text-zinc-500">
                  Skipped-file details are populated when indexing runs from this session.
                </p>
              ) : job.skipped_files.length === 0 ? (
                <p className="mt-4 text-xs text-zinc-500">
                  No files were skipped during scanning.
                </p>
              ) : (
                <div className="mt-4 space-y-4">
                  <div className="flex flex-wrap gap-2">
                    {Object.entries(job.scan_summary.skip_counts).map(([reason, count]) => (
                      <span
                        key={reason}
                        className="rounded border border-zinc-200 bg-zinc-50 px-2 py-0.5 font-mono text-[11px] text-zinc-700"
                      >
                        {reason}: {count}
                      </span>
                    ))}
                  </div>
                  <div className="max-h-56 overflow-y-auto border-t border-zinc-100 pt-2">
                    <table className="w-full text-left font-mono text-[11px]">
                      <tbody className="divide-y divide-zinc-100">
                        {job.skipped_files.slice(0, 50).map((sf) => (
                          <tr key={sf.path}>
                            <td className="py-1.5 pr-3 text-zinc-800">{sf.path}</td>
                            <td className="py-1.5 pr-3 text-zinc-500">{sf.reason}</td>
                            <td className="py-1.5 text-right tabular-nums text-zinc-400">
                              {formatBytes(sf.size_bytes)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>

            {/* What We Could Not Parse */}
            <div className="rounded-lg border border-zinc-200 bg-white p-6">
              <div className="flex items-baseline justify-between border-b border-zinc-100 pb-3">
                <h3 className="text-sm font-medium text-zinc-950">What We Could Not Parse</h3>
                <span className="font-mono text-[11px] text-zinc-400">Honesty Report</span>
              </div>

              {unparsed && !unparsed.hasIssues ? (
                <p className="mt-4 text-xs text-zinc-600">
                  All indexed files parsed cleanly with zero failed modules, zero partial parses,
                  and no unsupported frameworks detected.
                </p>
              ) : unparsed ? (
                <div className="mt-4 space-y-4 text-xs">
                  {unparsed.unsupportedFiles > 0 && (
                    <div className="rounded border border-zinc-200 bg-zinc-50 p-3">
                      <p className="font-medium text-zinc-800">Unsupported Languages / Assets</p>
                      <p className="mt-1 font-mono text-zinc-600">
                        {unparsed.unsupportedFiles} files (
                        {unparsed.unsupportedLines.toLocaleString()} lines) indexed as line-window
                        chunks only (no AST symbols).
                      </p>
                    </div>
                  )}

                  {unparsed.unsupportedFrameworks.length > 0 && (
                    <div>
                      <p className="font-medium text-zinc-800">
                        Unsupported Route Frameworks Detected
                      </p>
                      <div className="mt-1.5 flex flex-wrap gap-1.5">
                        {unparsed.unsupportedFrameworks.map((fw) => (
                          <span
                            key={fw}
                            className="rounded border border-zinc-200 bg-zinc-50 px-2 py-0.5 font-mono text-[11px] text-zinc-700"
                          >
                            {fw}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}

                  {unparsed.failedModules.length > 0 && (
                    <div>
                      <p className="font-medium text-red-800">
                        Failed Parses ({unparsed.failedModules.length})
                      </p>
                      <ul className="mt-1.5 space-y-1 font-mono text-[11px] text-red-700">
                        {unparsed.failedModules.map((m) => (
                          <li key={m.path}>{m.path}</li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {unparsed.partialModules.length > 0 && (
                    <div>
                      <p className="font-medium text-amber-800">
                        Partial Parses ({unparsed.partialModules.length})
                      </p>
                      <ul className="mt-1.5 space-y-1 font-mono text-[11px] text-amber-800">
                        {unparsed.partialModules.map((m) => (
                          <li key={m.path}>{m.path}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              ) : null}
            </div>
          </section>

          {/* Entry Points & Next Actions */}
          <section className="rounded-lg border border-zinc-200 bg-white p-6">
            <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-zinc-100 pb-3">
              <h3 className="text-sm font-medium text-zinc-950">Detected Entry Points</h3>
              <div className="flex items-center gap-4 text-xs">
                <Link href="/ask" className="text-zinc-700 underline underline-offset-4">
                  Ask Investigator
                </Link>
                <Link href="/graph" className="text-zinc-700 underline underline-offset-4">
                  Explore Graph
                </Link>
                <Link href="/impact" className="text-zinc-700 underline underline-offset-4">
                  Impact Analysis
                </Link>
              </div>
            </div>

            {overview.entry_points.length === 0 ? (
              <p className="mt-4 text-xs text-zinc-500">
                No CLI, route, or <span className="font-mono">__main__</span> entry points detected
                in this revision.
              </p>
            ) : (
              <div className="mt-4 overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-zinc-100 font-mono text-[11px] uppercase tracking-wider text-zinc-400">
                      <th className="pb-2 pr-4 font-normal">Kind</th>
                      <th className="pb-2 pr-4 font-normal">Symbol</th>
                      <th className="pb-2 pr-4 font-normal">Location</th>
                      <th className="pb-2 font-normal">Reason</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-100">
                    {overview.entry_points.slice(0, 20).map((ep) => (
                      <tr key={`${ep.kind}-${ep.path}-${ep.start_line}-${ep.qualified_name}`}>
                        <td className="py-2 pr-4 font-mono text-[11px] text-zinc-600">{ep.kind}</td>
                        <td className="py-2 pr-4 font-mono text-zinc-900">{ep.qualified_name}</td>
                        <td className="py-2 pr-4 font-mono text-zinc-500">
                          {ep.path}:{ep.start_line}-{ep.end_line}
                        </td>
                        <td className="py-2 text-zinc-600">{ep.reason}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      )}

      {demoOn && <DemoEvalPanel />}
    </div>
  );
}
