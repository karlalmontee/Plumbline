import type {
  AskResponse,
  ToolTraceStepResponse,
  VerifiedCitationResponse,
  VerifiedClaimResponse,
  VerifiedEdgeEvidenceResponse,
} from "./api-client";

export type VerificationStatus = VerifiedClaimResponse["status"];

export interface VerificationBadgeMeta {
  label: string;
  description: string;
  badgeClass: string;
  borderAccentClass: string;
}

const BADGE_META: Record<VerificationStatus, VerificationBadgeMeta> = {
  verified: {
    label: "Verified",
    description: "Every citation, identifier, and graph edge matched the pinned revision.",
    badgeClass: "border-emerald-300 bg-emerald-50 text-emerald-900",
    borderAccentClass: "border-l-emerald-600",
  },
  partial: {
    label: "Partial",
    description: "Some evidence was confirmed, while other citations or identifiers failed checks.",
    badgeClass: "border-amber-300 bg-amber-50 text-amber-900",
    borderAccentClass: "border-l-amber-500",
  },
  inference: {
    label: "Inference",
    description: "Architectural synthesis supported by valid cited evidence.",
    badgeClass: "border-zinc-300 bg-zinc-100 text-zinc-800",
    borderAccentClass: "border-l-zinc-500",
  },
  unverified: {
    label: "Unverified",
    description: "Claim lacked valid supporting citations or referenced unconfirmed identifiers.",
    badgeClass: "border-red-300 bg-red-50 text-red-900",
    borderAccentClass: "border-l-red-500",
  },
  not_found: {
    label: "Not Found",
    description: "Requested symbol or behavior was not found in the indexed revision.",
    badgeClass: "border-zinc-300 bg-zinc-50 text-zinc-700",
    borderAccentClass: "border-l-zinc-400",
  },
};

export function getVerificationBadgeMeta(status: VerificationStatus): VerificationBadgeMeta {
  return BADGE_META[status];
}

export interface PartitionedClaims {
  primary: VerifiedClaimResponse[];
  unverified: VerifiedClaimResponse[];
  counts: Record<VerificationStatus, number>;
}

/**
 * Splits claims into primary (verified / partial / inference) and unverified so the UI
 * renders unverified claims collapsed by default while keeping exact status totals.
 */
export function partitionClaims(claims: VerifiedClaimResponse[]): PartitionedClaims {
  const primary: VerifiedClaimResponse[] = [];
  const unverified: VerifiedClaimResponse[] = [];
  const counts: Record<VerificationStatus, number> = {
    verified: 0,
    partial: 0,
    inference: 0,
    unverified: 0,
    not_found: 0,
  };

  for (const claim of claims) {
    counts[claim.status] += 1;
    if (claim.status === "unverified") {
      unverified.push(claim);
    } else {
      primary.push(claim);
    }
  }

  return { primary, unverified, counts };
}

export function formatCitationLabel(citation: Pick<VerifiedCitationResponse, "path" | "start_line" | "end_line">): string {
  if (citation.start_line === citation.end_line) {
    return `${citation.path}:${citation.start_line}`;
  }
  return `${citation.path}:${citation.start_line}-${citation.end_line}`;
}

export function formatLatencyMs(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) {
    return "0 ms";
  }
  if (ms < 1) {
    return "<1 ms";
  }
  if (ms < 1000) {
    return `${Math.round(ms)} ms`;
  }
  return `${(ms / 1000).toFixed(2)} s`;
}

export interface TraceSummary {
  totalSteps: number;
  failedSteps: number;
  totalLatencyMs: number;
  toolCounts: Array<{ toolName: string; count: number }>;
}

export function summarizeTrace(trace: ToolTraceStepResponse[]): TraceSummary {
  const counts = new Map<string, number>();
  let failedSteps = 0;
  let totalLatencyMs = 0;

  for (const step of trace) {
    counts.set(step.tool_name, (counts.get(step.tool_name) ?? 0) + 1);
    if (!step.ok) {
      failedSteps += 1;
    }
    totalLatencyMs += step.latency_ms;
  }

  const toolCounts = Array.from(counts.entries())
    .map(([toolName, count]) => ({ toolName, count }))
    .sort((a, b) => b.count - a.count || a.toolName.localeCompare(b.toolName));

  return {
    totalSteps: trace.length,
    failedSteps,
    totalLatencyMs,
    toolCounts,
  };
}

export interface RetrievalFileRecord {
  path: string;
  validCitations: number;
  invalidCitations: number;
  spans: Array<{ startLine: number; endLine: number; valid: boolean }>;
}

export interface RetrievalDetails {
  searchedTerms: string[];
  searchSteps: ToolTraceStepResponse[];
  graphSteps: ToolTraceStepResponse[];
  readSpanSteps: ToolTraceStepResponse[];
  citedFiles: RetrievalFileRecord[];
  edgeEvidence: VerifiedEdgeEvidenceResponse[];
}

export function extractRetrievalDetails(answer: AskResponse): RetrievalDetails {
  const searchSteps: ToolTraceStepResponse[] = [];
  const graphSteps: ToolTraceStepResponse[] = [];
  const readSpanSteps: ToolTraceStepResponse[] = [];

  for (const step of answer.trace) {
    if (step.tool_name === "search_symbol") {
      searchSteps.push(step);
    } else if (step.tool_name === "read_span") {
      readSpanSteps.push(step);
    } else {
      graphSteps.push(step);
    }
  }

  const fileMap = new Map<string, RetrievalFileRecord>();
  const seenEdges = new Set<string>();
  const edgeEvidence: VerifiedEdgeEvidenceResponse[] = [];

  for (const claim of answer.claims) {
    for (const cit of claim.citations) {
      let rec = fileMap.get(cit.path);
      if (!rec) {
        rec = { path: cit.path, validCitations: 0, invalidCitations: 0, spans: [] };
        fileMap.set(cit.path, rec);
      }
      if (cit.valid) {
        rec.validCitations += 1;
      } else {
        rec.invalidCitations += 1;
      }
      rec.spans.push({
        startLine: cit.start_line,
        endLine: cit.end_line,
        valid: cit.valid,
      });
    }

    for (const ev of claim.edge_evidence) {
      const key = `${ev.source}|${ev.edge_type}|${ev.target}|${ev.origin ?? ""}`;
      if (!seenEdges.has(key)) {
        seenEdges.add(key);
        edgeEvidence.push(ev);
      }
    }
  }

  const citedFiles = Array.from(fileMap.values()).sort(
    (a, b) =>
      b.validCitations + b.invalidCitations - (a.validCitations + a.invalidCitations) ||
      a.path.localeCompare(b.path),
  );

  return {
    searchedTerms: answer.searched,
    searchSteps,
    graphSteps,
    readSpanSteps,
    citedFiles,
    edgeEvidence,
  };
}
