import type {
  AskResponse,
  FileSpanResponse,
  ImpactRequest,
  ImpactResponse,
} from "./api-client";

export type DemoLabel = "measured" | "illustrative";

export interface DemoRepoManifestItem {
  id: string;
  revision_id: number;
  display_name: string;
  canonical_url: string;
  commit_sha: string;
  description: string;
  demo_label: DemoLabel;
  example_questions: string[];
  example_impact_targets: Array<{
    target_type: "symbol" | "file";
    target: string;
  }>;
}

export interface DemoManifest {
  version: string;
  generated_at: string;
  labels: Record<DemoLabel, string>;
  repos: DemoRepoManifestItem[];
}

export interface DemoFilesBundle {
  demo_label: DemoLabel;
  revision_id: number;
  commit_sha: string;
  files: Record<
    string,
    {
      language: string | null;
      total_lines: number;
      lines: string[];
    }
  >;
}

export interface DemoAnswerItem {
  demo_label: DemoLabel;
  verifier_label: DemoLabel;
  demo_note: string;
  response: AskResponse;
}

export interface DemoImpactItem {
  demo_label: DemoLabel;
  data: ImpactResponse;
}

export interface DemoEvalBundle {
  demo_label: DemoLabel;
  note: string;
  retrieval_ablation: {
    demo_label: DemoLabel;
    source: string;
    data: Record<string, unknown>;
  } | null;
  answer_eval: {
    demo_label: DemoLabel;
    source: string;
    is_mock_baseline: boolean;
    provider: string | null;
    question_count: number | null;
    metrics: Record<string, unknown> | null;
    human_review_status: string | null;
  } | null;
  impact_validation: {
    demo_label: DemoLabel;
    source: string;
    repo: string | null;
    commit_sha: string | null;
    evaluated_commits: number | null;
    caveat: string | null;
    tiers: Record<string, unknown> | null;
  } | null;
}

export const DEMO_MODE_STORAGE_KEY = "plumbline_demo_mode";
export const DEMO_REPO_STORAGE_KEY = "plumbline_demo_repo";
export const DEMO_CHANGE_EVENT = "plumbline-demo-change";

const REVISION_TO_DEMO_REPO: Record<number, string> = {
  1: "py_basic",
  2: "py_cycle",
};

export function repoIdForRevision(revisionId: number, fallbackRepo = "py_basic"): string {
  return REVISION_TO_DEMO_REPO[revisionId] ?? fallbackRepo;
}

export function revisionIdForDemoRepo(repoId: string): number {
  return repoId === "py_cycle" ? 2 : 1;
}

export function isDemoModeEnabled(): boolean {
  if (typeof window === "undefined") {
    return false;
  }
  const params = new URLSearchParams(window.location.search);
  const param = params.get("demo");
  if (param === "1" || param === "true") {
    return true;
  }
  if (param === "0" || param === "false") {
    return false;
  }
  return window.localStorage.getItem(DEMO_MODE_STORAGE_KEY) === "1";
}

export function setDemoModeEnabled(enabled: boolean): void {
  if (typeof window === "undefined") {
    return;
  }
  window.localStorage.setItem(DEMO_MODE_STORAGE_KEY, enabled ? "1" : "0");
  window.dispatchEvent(new Event(DEMO_CHANGE_EVENT));
}

export function getDemoRepoId(): string {
  if (typeof window === "undefined") {
    return "py_basic";
  }
  return window.localStorage.getItem(DEMO_REPO_STORAGE_KEY) ?? "py_basic";
}

export function setDemoRepoId(repoId: string): void {
  if (typeof window === "undefined") {
    return;
  }
  window.localStorage.setItem(DEMO_REPO_STORAGE_KEY, repoId);
  window.dispatchEvent(new Event(DEMO_CHANGE_EVENT));
}

export function sliceDemoFileSpan(
  bundle: DemoFilesBundle,
  path: string,
  startLine: number,
  endLine?: number | null,
  contextLines = 10,
): FileSpanResponse | null {
  const entry = bundle.files[path];
  if (!entry) {
    return null;
  }
  const totalLines = entry.total_lines;
  const effStart = Math.max(1, startLine);
  const effEnd = Math.max(effStart, endLine ?? effStart);

  if (totalLines === 0) {
    return {
      revision_id: bundle.revision_id,
      commit_sha: bundle.commit_sha,
      path,
      language: entry.language,
      start_line: effStart,
      end_line: effEnd,
      highlight_start: effStart,
      highlight_end: effEnd,
      total_lines: 0,
      source: "snapshot",
      lines: [],
    };
  }

  const windowStart = Math.max(1, effStart - contextLines);
  const windowEnd = Math.min(totalLines, effEnd + contextLines);
  const lines = [];
  for (let lineno = windowStart; lineno <= windowEnd; lineno += 1) {
    lines.push({
      line_number: lineno,
      text: entry.lines[lineno - 1] ?? "",
      highlighted: lineno >= effStart && lineno <= effEnd,
    });
  }

  return {
    revision_id: bundle.revision_id,
    commit_sha: bundle.commit_sha,
    path,
    language: entry.language,
    start_line: windowStart,
    end_line: windowEnd,
    highlight_start: effStart,
    highlight_end: Math.min(effEnd, totalLines),
    total_lines: totalLines,
    source: "snapshot",
    lines,
  };
}

export function matchDemoAnswer(
  items: DemoAnswerItem[],
  question: string,
): DemoAnswerItem | null {
  if (items.length === 0) {
    return null;
  }
  const norm = question.trim().toLowerCase();
  const exact = items.find((it) => it.response.question.trim().toLowerCase() === norm);
  if (exact) {
    return exact;
  }
  const tokens = norm.split(/\s+/).filter((t) => t.length >= 3);
  let best = items[0];
  let bestScore = -1;
  for (const item of items) {
    const hay = `${item.response.question} ${item.response.answer_summary}`.toLowerCase();
    const score = tokens.reduce((acc, tok) => acc + (hay.includes(tok) ? 1 : 0), 0);
    if (score > bestScore) {
      bestScore = score;
      best = item;
    }
  }
  return best;
}

export function matchDemoImpact(
  items: DemoImpactItem[],
  req: ImpactRequest,
): DemoImpactItem | null {
  if (items.length === 0) {
    return null;
  }
  const wanted = (req.symbol ?? req.path ?? "").trim().toLowerCase();
  if (wanted) {
    const exact = items.find(
      (it) =>
        it.data.target.toLowerCase() === wanted ||
        it.data.target_paths.some((p) => p.toLowerCase() === wanted),
    );
    if (exact) {
      return exact;
    }
    const partial = items.find(
      (it) =>
        it.data.target.toLowerCase().includes(wanted) ||
        it.data.target_paths.some((p) => p.toLowerCase().includes(wanted)),
    );
    if (partial) {
      return partial;
    }
  }
  return items[0];
}
