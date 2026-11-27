import { describe, expect, it } from "vitest";
import type { RevisionOverviewResponse } from "./api-client";
import {
  computeLanguageBreakdown,
  computeStageSteps,
  extractUnparsedSummary,
  formatBytes,
  formatPercent,
  shortSha,
  validateGithubUrlInput,
} from "./workspace-helpers";

describe("workspace helpers", () => {
  it("validates public GitHub URLs strictly", () => {
    expect(validateGithubUrlInput("https://github.com/pallets/flask")).toBeNull();
    expect(validateGithubUrlInput("https://github.com/pallets/flask.git")).toBeNull();
    expect(validateGithubUrlInput("")).toMatch(/Enter a public GitHub/);
    expect(validateGithubUrlInput("http://github.com/pallets/flask")).toMatch(/https:\/\/github\.com/);
    expect(validateGithubUrlInput("https://gitlab.com/org/repo")).toMatch(/https:\/\/github\.com/);
  });

  it("maps indexing stages cleanly across running, succeeded, and failed jobs", () => {
    const running = computeStageSteps({ stage: "parsing", status: "running" });
    expect(running.find((s) => s.name === "scanning")?.state).toBe("done");
    expect(running.find((s) => s.name === "parsing")?.state).toBe("active");
    expect(running.find((s) => s.name === "persisting")?.state).toBe("pending");

    const done = computeStageSteps({ stage: "done", status: "succeeded" });
    expect(done.every((s) => s.state === "done")).toBe(true);

    const failed = computeStageSteps({ stage: "scanning", status: "failed" });
    expect(failed.find((s) => s.name === "fetching")?.state).toBe("done");
    expect(failed.find((s) => s.name === "scanning")?.state).toBe("failed");
    expect(failed.find((s) => s.name === "parsing")?.state).toBe("pending");
  });

  it("computes sorted language breakdown and extracts unparsed summary", () => {
    const langs = computeLanguageBreakdown({ markdown: 2, python: 8 });
    expect(langs).toEqual([
      { language: "python", files: 8, percent: 80 },
      { language: "markdown", files: 2, percent: 20 },
    ]);

    const overview: RevisionOverviewResponse = {
      revision_id: 1,
      repository_id: 1,
      commit_sha: "a".repeat(40),
      status: "ready",
      parser_coverage: {
        ok: { files: 7, lines: 500 },
        partial: { files: 1, lines: 40 },
        failed: { files: 1, lines: 20 },
        unsupported: { files: 2, lines: 60 },
        total_files: 11,
        total_lines: 620,
        unsupported_frameworks: ["django"],
      },
      file_count: 11,
      symbol_count: 42,
      edge_count: 30,
      languages: { python: 9, markdown: 2 },
      edge_counts_by_type: { CALLS: 12, IMPORTS: 18 },
      modules: [
        {
          module_name: "pkg.broken",
          path: "pkg/broken.py",
          package: "pkg",
          language: "python",
          parse_status: "failed",
          symbol_count: 0,
          class_count: 0,
          function_count: 0,
          method_count: 0,
          imports: [],
          imported_by: [],
          docstring: null,
        },
        {
          module_name: "pkg.partial_mod",
          path: "pkg/partial_mod.py",
          package: "pkg",
          language: "python",
          parse_status: "partial",
          symbol_count: 2,
          class_count: 0,
          function_count: 2,
          method_count: 0,
          imports: [],
          imported_by: [],
          docstring: null,
        },
      ],
      entry_points: [],
    };

    const unparsed = extractUnparsedSummary(overview);
    expect(unparsed.hasIssues).toBe(true);
    expect(unparsed.failedModules).toHaveLength(1);
    expect(unparsed.partialModules).toHaveLength(1);
    expect(unparsed.unsupportedFiles).toBe(2);
    expect(unparsed.unsupportedFrameworks).toEqual(["django"]);

    expect(shortSha("abcdef1234567890")).toBe("abcdef123456");
    expect(formatBytes(1536)).toBe("1.5 KB");
    expect(formatPercent(3, 12)).toBe("25.0%");
  });
});
