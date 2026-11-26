import { describe, expect, it, vi } from "vitest";
import { createApiClient, PlumblineApiError } from "./api-client";

function mockJsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "Content-Type": "application/json",
      ...headers,
    },
  });
}

describe("createApiClient", () => {
  it("fetches /health and returns typed HealthResponse", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(
      mockJsonResponse({ status: "ok", version: "0.1.0" }),
    );
    const client = createApiClient({ baseUrl: "http://api.test/", fetchImpl: fetchMock });

    const res = await client.getHealth();
    expect(res).toEqual({ status: "ok", version: "0.1.0" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0]?.[0]).toBe("http://api.test/health");
  });

  it("posts typed payloads to /api/revisions/{id}/impact", async () => {
    const impactPayload = {
      revision_id: 7,
      commit_sha: "a".repeat(40),
      target_type: "symbol",
      target: "pkg.billing.compute_total",
      target_symbol_ids: [10],
      target_paths: ["pkg/billing.py"],
      max_depth: 2,
      cycles_encountered: false,
      tier_counts: {
        direct_reference: 1,
        import_dependency: 0,
        type_relation: 0,
        heuristic_reference: 0,
        historical_co_change: 0,
      },
      direct_reference: {
        tier: "direct_reference",
        label: "Direct reference",
        description: "CALLS / ROUTES_TO edges",
        items: [],
      },
      import_dependency: {
        tier: "import_dependency",
        label: "Import dependency",
        description: "IMPORTS edges",
        items: [],
      },
      type_relation: {
        tier: "type_relation",
        label: "Type relation",
        description: "EXTENDS edges",
        items: [],
      },
      heuristic_reference: {
        tier: "heuristic_reference",
        label: "Heuristic reference",
        description: "REFERENCES edges",
        items: [],
      },
      historical_co_change: {
        tier: "historical_co_change",
        label: "Historical co-change",
        description: "CO_CHANGES_WITH edges",
        items: [],
      },
    };

    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(mockJsonResponse(impactPayload));
    const client = createApiClient({ baseUrl: "http://api.test", fetchImpl: fetchMock });

    const res = await client.analyzeImpact(7, {
      symbol: "pkg.billing.compute_total",
      depth: 2,
    });

    expect(res.revision_id).toBe(7);
    expect(res.tier_counts.direct_reference).toBe(1);
    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe("http://api.test/api/revisions/7/impact");
    expect(init?.method).toBe("POST");
    expect(init?.body).toBe(JSON.stringify({ symbol: "pkg.billing.compute_total", depth: 2 }));
  });

  it("throws structured PlumblineApiError on non-2xx responses", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(
      mockJsonResponse(
        {
          error: {
            code: "not_found",
            message: "Revision 999 not found.",
            request_id: "req-123",
          },
        },
        404,
      ),
    );
    const client = createApiClient({ baseUrl: "http://api.test", fetchImpl: fetchMock });

    await expect(client.getRevisionOverview(999)).rejects.toMatchObject({
      name: "PlumblineApiError",
      status: 404,
      code: "not_found",
      message: "Revision 999 not found.",
      requestId: "req-123",
    } satisfies Partial<PlumblineApiError>);
  });
});
