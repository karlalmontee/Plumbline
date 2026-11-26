import { describe, expect, it } from "vitest";
import type { AskResponse, VerifiedClaimResponse } from "./api-client";
import {
  extractRetrievalDetails,
  formatCitationLabel,
  formatLatencyMs,
  getVerificationBadgeMeta,
  partitionClaims,
  summarizeTrace,
} from "./ask-helpers";

function makeClaim(
  id: string,
  status: VerifiedClaimResponse["status"],
  overrides: Partial<VerifiedClaimResponse> = {},
): VerifiedClaimResponse {
  return {
    id,
    text: `Claim ${id}`,
    kind: status === "inference" ? "inference" : "fact",
    status,
    reason: "reason",
    failures: [],
    citations: [],
    identifiers: [],
    missing_identifiers: [],
    edge_evidence: [],
    ...overrides,
  };
}

describe("ask-helpers", () => {
  it("partitions unverified claims separately so they stay collapsed by default", () => {
    const claims = [
      makeClaim("c1", "verified"),
      makeClaim("c2", "unverified"),
      makeClaim("c3", "partial"),
      makeClaim("c4", "inference"),
      makeClaim("c5", "unverified"),
    ];
    const result = partitionClaims(claims);
    expect(result.primary.map((c) => c.id)).toEqual(["c1", "c3", "c4"]);
    expect(result.unverified.map((c) => c.id)).toEqual(["c2", "c5"]);
    expect(result.counts).toEqual({
      verified: 1,
      partial: 1,
      inference: 1,
      unverified: 2,
      not_found: 0,
    });
  });

  it("formats single-line and multi-line citations and badge labels", () => {
    expect(formatCitationLabel({ path: "pkg/app.py", start_line: 12, end_line: 12 })).toBe(
      "pkg/app.py:12",
    );
    expect(formatCitationLabel({ path: "pkg/app.py", start_line: 12, end_line: 19 })).toBe(
      "pkg/app.py:12-19",
    );
    expect(getVerificationBadgeMeta("verified").label).toBe("Verified");
    expect(getVerificationBadgeMeta("unverified").label).toBe("Unverified");
    expect(formatLatencyMs(0.4)).toBe("<1 ms");
    expect(formatLatencyMs(142.3)).toBe("142 ms");
    expect(formatLatencyMs(1550)).toBe("1.55 s");
  });

  it("summarizes trace steps and extracts retrieval details without duplicating edges", () => {
    const answer: AskResponse = {
      revision_id: 1,
      commit_sha: "a".repeat(40),
      question: "How does login work?",
      investigation_id: "inv-1",
      model: "gemini-2.5-flash",
      status: "completed",
      cached: false,
      answer_summary: "AuthService.login calls normalize.",
      claims: [
        makeClaim("c1", "verified", {
          citations: [
            {
              revision: "a".repeat(40),
              path: "pkg/service.py",
              start_line: 12,
              end_line: 19,
              symbol: "pkg.service.AuthService.login",
              valid: true,
              failures: [],
              excerpt: "def login(self, username):",
              reason: null,
            },
          ],
          edge_evidence: [
            {
              source: "pkg.service.AuthService.login",
              target: "pkg.utils.normalize",
              edge_type: "CALLS",
              origin: "resolved",
              resolution_method: "imported_symbol",
              confidence: 0.9,
            },
          ],
        }),
        makeClaim("c2", "partial", {
          citations: [
            {
              revision: "a".repeat(40),
              path: "pkg/service.py",
              start_line: 999,
              end_line: 1005,
              symbol: null,
              valid: false,
              failures: ["span_out_of_bounds"],
              excerpt: null,
              reason: "Line out of range",
            },
          ],
          edge_evidence: [
            {
              source: "pkg.service.AuthService.login",
              target: "pkg.utils.normalize",
              edge_type: "CALLS",
              origin: "resolved",
              resolution_method: "imported_symbol",
              confidence: 0.9,
            },
          ],
        }),
      ],
      searched: ["AuthService.login", "normalize"],
      status_counts: { verified: 1, partial: 1 },
      trace: [
        {
          step_index: 1,
          tool_name: "search_symbol",
          arguments: { query: "AuthService.login" },
          summary: "search_symbol('AuthService.login') -> 3 hits",
          latency_ms: 14.5,
          ok: true,
        },
        {
          step_index: 2,
          tool_name: "read_span",
          arguments: { path: "pkg/service.py", start: 12, end: 19 },
          summary: "read_span(pkg/service.py:12-19) -> 8 lines",
          latency_ms: 2.1,
          ok: true,
        },
        {
          step_index: 3,
          tool_name: "get_callees",
          arguments: { symbol_id: 999 },
          summary: "symbol_id 999 not found",
          latency_ms: 1.0,
          ok: false,
        },
      ],
      tool_calls_used: 3,
      tokens_used: 410,
      missing_note: null,
    };

    const traceSummary = summarizeTrace(answer.trace);
    expect(traceSummary.totalSteps).toBe(3);
    expect(traceSummary.failedSteps).toBe(1);
    expect(traceSummary.totalLatencyMs).toBeCloseTo(17.6);

    const retrieval = extractRetrievalDetails(answer);
    expect(retrieval.searchedTerms).toEqual(["AuthService.login", "normalize"]);
    expect(retrieval.searchSteps).toHaveLength(1);
    expect(retrieval.readSpanSteps).toHaveLength(1);
    expect(retrieval.graphSteps).toHaveLength(1);
    expect(retrieval.citedFiles).toHaveLength(1);
    expect(retrieval.citedFiles[0].validCitations).toBe(1);
    expect(retrieval.citedFiles[0].invalidCitations).toBe(1);
    expect(retrieval.edgeEvidence).toHaveLength(1);
  });
});
