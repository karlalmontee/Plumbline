import { describe, expect, it } from "vitest";
import type { AskResponse, ImpactResponse, RevisionHealthResponse } from "./api-client";
import {
  buildFollowUpQuestionsFromAnswer,
  buildFollowUpQuestionsFromHealth,
  buildFollowUpQuestionsFromImpact,
  computeHotspotModules,
  getImpactTierSections,
} from "./impact-health-helpers";

function makeImpact(): ImpactResponse {
  return {
    revision_id: 1,
    commit_sha: "b".repeat(40),
    target_type: "symbol",
    target: "pkg.service.AuthService.login",
    target_symbol_ids: [10],
    target_paths: ["pkg/service.py"],
    max_depth: 2,
    cycles_encountered: false,
    tier_counts: {
      direct_reference: 1,
      import_dependency: 0,
      type_relation: 0,
      heuristic_reference: 0,
      historical_co_change: 1,
    },
    direct_reference: {
      tier: "direct_reference",
      label: "Direct references",
      description: "Direct call/reference edges",
      items: [
        {
          tier: "direct_reference",
          depth: 1,
          path: "pkg/routes.py",
          symbol: "pkg.routes.handle_login",
          symbol_id: 20,
          edge_type: "CALLS",
          origin: "resolver",
          resolution_method: "import_map",
          confidence: 0.92,
          via_symbol: "pkg.service.AuthService.login",
          evidence_path: "pkg/routes.py",
          evidence_start: 14,
          evidence_end: 16,
          note: null,
        },
      ],
    },
    import_dependency: {
      tier: "import_dependency",
      label: "Import dependencies",
      description: "Module import edges",
      items: [],
    },
    type_relation: {
      tier: "type_relation",
      label: "Type relations",
      description: "Inheritance/type edges",
      items: [],
    },
    heuristic_reference: {
      tier: "heuristic_reference",
      label: "Heuristic references",
      description: "Heuristic matches",
      items: [],
    },
    historical_co_change: {
      tier: "historical_co_change",
      label: "Historical co-change",
      description: "Git commit co-change pairs",
      items: [
        {
          tier: "historical_co_change",
          depth: 1,
          path: "pkg/audit.py",
          symbol: "pkg.audit",
          symbol_id: 30,
          edge_type: "CO_CHANGES_WITH",
          origin: "history",
          resolution_method: null,
          confidence: 0.65,
          via_symbol: "pkg.service",
          evidence_path: null,
          evidence_start: null,
          evidence_end: null,
          note: "Changed together in 4 commits",
        },
      ],
    },
  };
}

describe("impact-health-helpers", () => {
  it("keeps all 5 impact tiers strictly separate with historical co-change visually distinct", () => {
    const sections = getImpactTierSections(makeImpact());
    expect(sections).toHaveLength(5);
    expect(sections.map((s) => s.key)).toEqual([
      "direct_reference",
      "import_dependency",
      "type_relation",
      "heuristic_reference",
      "historical_co_change",
    ]);

    const direct = sections[0];
    const historical = sections[4];
    expect(direct.category).toBe("structural");
    expect(historical.category).toBe("historical");
    expect(historical.containerClass).not.toBe(direct.containerClass);
    expect(historical.badgeClass).not.toBe(direct.badgeClass);
  });

  it("ranks coupling hotspots deterministically and generates follow-up questions", () => {
    const hotspots = computeHotspotModules([
      {
        module_name: "pkg.low",
        path: "pkg/low.py",
        package: "pkg",
        fan_in: 1,
        fan_out: 0,
        instability: 0,
      },
      {
        module_name: "pkg.hub",
        path: "pkg/hub.py",
        package: "pkg",
        fan_in: 8,
        fan_out: 2,
        instability: 0.2,
      },
    ]);
    expect(hotspots[0].module_name).toBe("pkg.hub");
    expect(hotspots[0].share_of_max).toBe(100);
    expect(hotspots[1].share_of_max).toBe(10);

    const impactFollowUps = buildFollowUpQuestionsFromImpact(makeImpact());
    expect(impactFollowUps).toHaveLength(3);
    expect(impactFollowUps[1].sourceSymbol).toBe("pkg.routes.handle_login");

    const health: RevisionHealthResponse = {
      revision_id: 1,
      commit_sha: "b".repeat(40),
      module_count: 2,
      cycle_count: 1,
      cycles: [{ members: ["pkg.a", "pkg.b"], shortest_cycle: ["pkg.a", "pkg.b", "pkg.a"] }],
      modules: [
        {
          module_name: "pkg.a",
          path: "pkg/a.py",
          package: "pkg",
          fan_in: 3,
          fan_out: 2,
          instability: 0.4,
        },
      ],
      packages: [],
      stability_violations: [],
      entry_points: [
        {
          kind: "framework_app",
          module_name: "pkg.app",
          path: "pkg/app.py",
          symbol_id: 1,
          qualified_name: "pkg.app.create_app",
          start_line: 10,
          end_line: 25,
          reason: "FastAPI app factory",
        },
      ],
    };
    const healthFollowUps = buildFollowUpQuestionsFromHealth(health);
    expect(healthFollowUps).toHaveLength(3);
    expect(healthFollowUps[0].question).toContain("import cycle");
  });

  it("generates deduplicated follow-up questions from AskResponse retrieved symbols", () => {
    const answer: AskResponse = {
      revision_id: 1,
      commit_sha: "c".repeat(40),
      question: "How does login work?",
      investigation_id: "inv-1",
      model: "mock",
      status: "completed",
      cached: false,
      answer_summary: "Summary",
      claims: [
        {
          id: "c1",
          text: "Login calls normalize",
          kind: "fact",
          status: "verified",
          reason: "Verified",
          failures: [],
          citations: [
            {
              revision: "c".repeat(40),
              path: "pkg/service.py",
              start_line: 1,
              end_line: 5,
              symbol: "pkg.service.AuthService.login",
              valid: true,
              failures: [],
              excerpt: null,
              reason: null,
            },
          ],
          identifiers: ["AuthService.login", "normalize"],
          missing_identifiers: [],
          edge_evidence: [],
        },
      ],
      searched: ["AuthService.login"],
      status_counts: { verified: 1 },
      trace: [],
      tool_calls_used: 1,
      tokens_used: 100,
      missing_note: null,
    };

    const followUps = buildFollowUpQuestionsFromAnswer(answer);
    expect(followUps.length).toBeGreaterThanOrEqual(2);
    expect(followUps[0].sourceSymbol).toBe("pkg.service.AuthService.login");
  });
});
