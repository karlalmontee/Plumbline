import type { components, paths } from "./api-types";

export type ApiSchemas = components["schemas"];
export type ApiPaths = paths;

export type HealthResponse = ApiSchemas["HealthResponse"];
export type ReadyResponse = ApiSchemas["ReadyResponse"];
export type RegisterRepositoryRequest = ApiSchemas["RegisterRepositoryRequest"];
export type RepositoryResponse = ApiSchemas["RepositoryResponse"];
export type StartIndexRequest = ApiSchemas["StartIndexRequest"];
export type StartIndexResponse = ApiSchemas["StartIndexResponse"];
export type JobStatusResponse = ApiSchemas["JobStatusResponse"];
export type RevisionOverviewResponse = ApiSchemas["RevisionOverviewResponse"];
export type RevisionGraphResponse = ApiSchemas["RevisionGraphResponse"];
export type GraphNodeResponse = ApiSchemas["GraphNodeResponse"];
export type GraphEdgeResponse = ApiSchemas["GraphEdgeResponse"];
export type RevisionHealthResponse = ApiSchemas["RevisionHealthResponse"];
export type ImportCycleResponse = ApiSchemas["ImportCycleResponse"];
export type ModuleCouplingResponse = ApiSchemas["ModuleCouplingResponse"];
export type PackageCouplingResponse = ApiSchemas["PackageCouplingResponse"];
export type StabilityViolationResponse = ApiSchemas["StabilityViolationResponse"];
export type EntryPointResponse = ApiSchemas["EntryPointResponse"];
export type AskRequest = ApiSchemas["AskRequest"];
export type AskResponse = ApiSchemas["AskResponse"];
export type VerifiedClaimResponse = ApiSchemas["VerifiedClaimResponse"];
export type VerifiedCitationResponse = ApiSchemas["VerifiedCitationResponse"];
export type VerifiedEdgeEvidenceResponse = ApiSchemas["VerifiedEdgeEvidenceResponse"];
export type ToolTraceStepResponse = ApiSchemas["ToolTraceStepResponse"];
export type FileLineResponse = ApiSchemas["FileLineResponse"];
export type FileSpanResponse = ApiSchemas["FileSpanResponse"];
export type ImpactRequest = ApiSchemas["ImpactRequest"];
export type ImpactResponse = ApiSchemas["ImpactResponse"];
export type ImpactTierBucketResponse = ApiSchemas["ImpactTierBucketResponse"];
export type ImpactItemResponse = ApiSchemas["ImpactItemResponse"];
export type ErrorResponse = ApiSchemas["ErrorResponse"];

export type GraphQueryParams =
  paths["/api/revisions/{revision_id}/graph"]["get"]["parameters"]["query"];

export type FileSpanQueryParams =
  paths["/api/revisions/{revision_id}/files/span"]["get"]["parameters"]["query"];

export class PlumblineApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId?: string;
  readonly details?: unknown;

  constructor(options: {
    status: number;
    code: string;
    message: string;
    requestId?: string;
    details?: unknown;
  }) {
    super(options.message);
    this.name = "PlumblineApiError";
    this.status = options.status;
    this.code = options.code;
    this.requestId = options.requestId;
    this.details = options.details;
  }
}

export interface ApiClientOptions {
  baseUrl?: string;
  fetchImpl?: typeof fetch;
}

const DEFAULT_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

function normalizeBaseUrl(raw: string): string {
  return raw.endsWith("/") ? raw.slice(0, -1) : raw;
}

function buildQueryString(params?: Record<string, string | number | boolean | null | undefined>): string {
  if (!params) {
    return "";
  }
  const sp = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null) {
      sp.set(key, String(value));
    }
  }
  const encoded = sp.toString();
  return encoded ? `?${encoded}` : "";
}

export function createApiClient(options: ApiClientOptions = {}) {
  const baseUrl = normalizeBaseUrl(options.baseUrl ?? DEFAULT_BASE_URL);
  const fetchFn = options.fetchImpl ?? fetch;

  async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const headers = new Headers(init.headers);
    if (init.body !== undefined && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    headers.set("Accept", "application/json");

    const response = await fetchFn(`${baseUrl}${path}`, {
      ...init,
      headers,
    });

    const text = await response.text();
    let parsed: unknown = null;
    if (text) {
      try {
        parsed = JSON.parse(text) as unknown;
      } catch {
        parsed = null;
      }
    }

    if (!response.ok) {
      const errBody =
        parsed && typeof parsed === "object" && "error" in parsed
          ? (parsed as { error?: Record<string, unknown> }).error
          : undefined;

      const code =
        typeof errBody?.code === "string" ? errBody.code : `HTTP_${response.status}`;
      const message =
        typeof errBody?.message === "string"
          ? errBody.message
          : response.statusText || `Request failed with status ${response.status}`;
      const requestId =
        typeof errBody?.request_id === "string"
          ? errBody.request_id
          : (response.headers.get("x-request-id") ?? undefined);

      throw new PlumblineApiError({
        status: response.status,
        code,
        message,
        requestId,
        details: errBody?.details ?? parsed,
      });
    }

    return parsed as T;
  }

  return {
    baseUrl,

    getHealth(): Promise<HealthResponse> {
      return request<HealthResponse>("/health", { method: "GET" });
    },

    getReady(): Promise<ReadyResponse> {
      return request<ReadyResponse>("/ready", { method: "GET" });
    },

    registerRepository(body: RegisterRepositoryRequest): Promise<RepositoryResponse> {
      return request<RepositoryResponse>("/api/repositories", {
        method: "POST",
        body: JSON.stringify(body),
      });
    },

    startIndex(repositoryId: number, body: StartIndexRequest = {}): Promise<StartIndexResponse> {
      return request<StartIndexResponse>(`/api/repositories/${repositoryId}/index`, {
        method: "POST",
        body: JSON.stringify(body),
      });
    },

    getJob(jobId: number): Promise<JobStatusResponse> {
      return request<JobStatusResponse>(`/api/jobs/${jobId}`, {
        method: "GET",
      });
    },

    getRevisionOverview(revisionId: number): Promise<RevisionOverviewResponse> {
      return request<RevisionOverviewResponse>(`/api/revisions/${revisionId}/overview`, {
        method: "GET",
      });
    },

    getRevisionGraph(
      revisionId: number,
      params?: GraphQueryParams,
    ): Promise<RevisionGraphResponse> {
      const qs = buildQueryString(
        params as Record<string, string | number | boolean | null | undefined> | undefined,
      );
      return request<RevisionGraphResponse>(`/api/revisions/${revisionId}/graph${qs}`, {
        method: "GET",
      });
    },

    getRevisionHealth(revisionId: number): Promise<RevisionHealthResponse> {
      return request<RevisionHealthResponse>(`/api/revisions/${revisionId}/health`, {
        method: "GET",
      });
    },

    askRevision(revisionId: number, body: AskRequest): Promise<AskResponse> {
      return request<AskResponse>(`/api/revisions/${revisionId}/ask`, {
        method: "POST",
        body: JSON.stringify(body),
      });
    },

    getFileSpan(
      revisionId: number,
      params: FileSpanQueryParams,
    ): Promise<FileSpanResponse> {
      const qs = buildQueryString(
        params as Record<string, string | number | boolean | null | undefined>,
      );
      return request<FileSpanResponse>(`/api/revisions/${revisionId}/files/span${qs}`, {
        method: "GET",
      });
    },

    analyzeImpact(revisionId: number, body: ImpactRequest): Promise<ImpactResponse> {
      return request<ImpactResponse>(`/api/revisions/${revisionId}/impact`, {
        method: "POST",
        body: JSON.stringify(body),
      });
    },
  };
}

export type PlumblineApiClient = ReturnType<typeof createApiClient>;
