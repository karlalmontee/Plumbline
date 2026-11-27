import { describe, expect, it } from "vitest";
import {
  matchDemoAnswer,
  matchDemoImpact,
  repoIdForRevision,
  sliceDemoFileSpan,
  type DemoAnswerItem,
  type DemoFilesBundle,
  type DemoImpactItem,
} from "./demo-mode";

describe("demo-mode helpers", () => {
  it("slices pinned file spans with highlighted cited lines offline", () => {
    const bundle: DemoFilesBundle = {
      demo_label: "measured",
      revision_id: 1,
      commit_sha: "1".repeat(40),
      files: {
        "pkg/service.py": {
          language: "python",
          total_lines: 6,
          lines: ["line 1", "line 2", "line 3", "line 4", "line 5", "line 6"],
        },
      },
    };

    const span = sliceDemoFileSpan(bundle, "pkg/service.py", 3, 4, 1);
    expect(span).not.toBeNull();
    expect(span?.start_line).toBe(2);
    expect(span?.end_line).toBe(5);
    expect(span?.lines.filter((l) => l.highlighted).map((l) => l.line_number)).toEqual([3, 4]);
    expect(sliceDemoFileSpan(bundle, "pkg/missing.py", 1, 2)).toBeNull();
  });

  it("matches pre-verified demo answers and precomputed impacts cleanly", () => {
    const answers: DemoAnswerItem[] = [
      {
        demo_label: "illustrative",
        verifier_label: "measured",
        demo_note: "Illustrative example",
        response: {
          revision_id: 1,
          commit_sha: "1".repeat(40),
          question: "How does AuthService.login authenticate?",
          investigation_id: "demo-1",
          model: "mock",
          status: "completed",
          cached: true,
          answer_summary: "AuthService.login normalizes usernames.",
          claims: [],
          searched: ["AuthService.login"],
          status_counts: {},
          trace: [],
          tool_calls_used: 1,
          tokens_used: 50,
          missing_note: null,
        },
      },
    ];
    expect(matchDemoAnswer(answers, "How does login work?")?.demo_label).toBe("illustrative");
    expect(repoIdForRevision(1)).toBe("py_basic");
    expect(repoIdForRevision(2)).toBe("py_cycle");

    const impacts: DemoImpactItem[] = [
      {
        demo_label: "measured",
        data: {
          revision_id: 1,
          commit_sha: "1".repeat(40),
          target_type: "file",
          target: "pkg/service.py",
          target_symbol_ids: [1],
          target_paths: ["pkg/service.py"],
          max_depth: 2,
          cycles_encountered: false,
          tier_counts: {},
          direct_reference: { tier: "direct_reference", label: "Direct", description: "", items: [] },
          import_dependency: { tier: "import_dependency", label: "Import", description: "", items: [] },
          type_relation: { tier: "type_relation", label: "Type", description: "", items: [] },
          heuristic_reference: {
            tier: "heuristic_reference",
            label: "Heuristic",
            description: "",
            items: [],
          },
          historical_co_change: {
            tier: "historical_co_change",
            label: "Co-change",
            description: "",
            items: [],
          },
        },
      },
    ];
    expect(matchDemoImpact(impacts, { path: "pkg/service.py", depth: 2 })?.demo_label).toBe(
      "measured",
    );
  });
});
