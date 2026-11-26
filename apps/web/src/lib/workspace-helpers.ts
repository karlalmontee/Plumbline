import type {
  JobStatusResponse,
  RevisionOverviewResponse,
} from "./api-client";

export const INDEX_STAGES = [
  "queued",
  "fetching",
  "scanning",
  "parsing",
  "persisting",
  "done",
] as const;

export type IndexStage = (typeof INDEX_STAGES)[number];

export interface StageStep {
  name: IndexStage;
  state: "done" | "active" | "pending" | "failed";
}

export interface LanguageBar {
  language: string;
  files: number;
  percent: number;
}

export interface UnparsedSummary {
  failedModules: Array<{ path: string; moduleName: string }>;
  partialModules: Array<{ path: string; moduleName: string }>;
  unsupportedFiles: number;
  unsupportedLines: number;
  unsupportedFrameworks: string[];
  hasIssues: boolean;
}

const GITHUB_URL_RE = /^https:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+(?:\.git)?\/?$/;

export function validateGithubUrlInput(raw: string): string | null {
  const trimmed = raw.trim();
  if (!trimmed) {
    return "Enter a public GitHub repository URL.";
  }
  if (!GITHUB_URL_RE.test(trimmed)) {
    return "URL must be a public https://github.com/<owner>/<repo> repository.";
  }
  return null;
}

export function shortSha(sha: string): string {
  return sha.length >= 12 ? sha.slice(0, 12) : sha;
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function formatPercent(part: number, total: number): string {
  if (total <= 0) {
    return "0.0%";
  }
  return `${((part / total) * 100).toFixed(1)}%`;
}

export function formatTimestamp(iso?: string | null): string {
  if (!iso) {
    return "—";
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return date.toISOString().replace("T", " ").slice(0, 19) + " UTC";
}

export function computeStageSteps(job: Pick<JobStatusResponse, "stage" | "status">): StageStep[] {
  const currentIdx = INDEX_STAGES.indexOf(job.stage as IndexStage);
  return INDEX_STAGES.map((name, idx) => {
    if (job.status === "succeeded") {
      return { name, state: "done" };
    }
    if (job.status === "failed") {
      if (currentIdx >= 0 && idx < currentIdx) {
        return { name, state: "done" };
      }
      if (currentIdx >= 0 && idx === currentIdx) {
        return { name, state: "failed" };
      }
      return { name, state: "pending" };
    }
    if (currentIdx < 0) {
      return { name, state: idx === 0 ? "active" : "pending" };
    }
    if (idx < currentIdx) {
      return { name, state: "done" };
    }
    if (idx === currentIdx) {
      return { name, state: "active" };
    }
    return { name, state: "pending" };
  });
}

export function computeLanguageBreakdown(languages: Record<string, number>): LanguageBar[] {
  const entries = Object.entries(languages).filter(([, count]) => count > 0);
  const total = entries.reduce((sum, [, count]) => sum + count, 0);
  if (total === 0) {
    return [];
  }
  return entries
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .map(([language, files]) => ({
      language,
      files,
      percent: Number(((files / total) * 100).toFixed(1)),
    }));
}

export function extractUnparsedSummary(overview: RevisionOverviewResponse): UnparsedSummary {
  const failedModules = overview.modules
    .filter((m) => m.parse_status === "failed")
    .map((m) => ({ path: m.path, moduleName: m.module_name }));

  const partialModules = overview.modules
    .filter((m) => m.parse_status === "partial")
    .map((m) => ({ path: m.path, moduleName: m.module_name }));

  const unsupportedFiles = overview.parser_coverage?.unsupported?.files ?? 0;
  const unsupportedLines = overview.parser_coverage?.unsupported?.lines ?? 0;
  const unsupportedFrameworks = overview.parser_coverage?.unsupported_frameworks ?? [];

  const hasIssues =
    failedModules.length > 0 ||
    partialModules.length > 0 ||
    unsupportedFiles > 0 ||
    unsupportedFrameworks.length > 0;

  return {
    failedModules,
    partialModules,
    unsupportedFiles,
    unsupportedLines,
    unsupportedFrameworks,
    hasIssues,
  };
}
