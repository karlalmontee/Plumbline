import { describe, expect, it } from "vitest";
import type { GraphEdgeResponse, GraphNodeResponse } from "./api-client";
import {
  buildDependencyList,
  buildExplorerGraph,
  computeDeterministicLayout,
  extractFilterOptions,
  getEdgeVisualStyle,
  HARD_NODE_CAP,
} from "./graph-helpers";

function makeNode(id: string, overrides: Partial<GraphNodeResponse> = {}): GraphNodeResponse {
  return {
    id,
    label: id,
    level: "module",
    path: `pkg/${id}.py`,
    module_name: `pkg.${id}`,
    kind: "module",
    start_line: 1,
    end_line: 20,
    fan_in: 1,
    fan_out: 1,
    ...overrides,
  };
}

function makeEdge(
  id: number,
  source: string,
  target: string,
  overrides: Partial<GraphEdgeResponse> = {},
): GraphEdgeResponse {
  return {
    id,
    source,
    target,
    edge_type: "IMPORTS",
    origin: "resolver",
    resolution_method: "import_map",
    confidence: 0.95,
    evidence_path: "pkg/a.py",
    evidence_start: 1,
    evidence_end: 1,
    ...overrides,
  };
}

describe("graph-helpers", () => {
  it("never renders more than HARD_NODE_CAP even if a larger cap is requested", () => {
    const manyNodes = Array.from({ length: 180 }, (_, idx) =>
      makeNode(`mod_${idx}`, { fan_in: idx % 7, fan_out: idx % 5 }),
    );
    const result = buildExplorerGraph(
      manyNodes,
      [],
      { language: "all", directory: "all", kind: "all", edgeTypes: [], query: "" },
      new Set(),
      500,
    );
    expect(result.nodes.length).toBe(HARD_NODE_CAP);
    expect(result.effectiveCap).toBe(HARD_NODE_CAP);
    expect(result.capped).toBe(true);
    expect(result.filteredTotalNodes).toBe(180);
  });

  it("filters by language, directory, kind, edge type and collapses directory clusters", () => {
    const nodes = [
      makeNode("a", { path: "core/a.py", kind: "function" }),
      makeNode("b", { path: "core/b.py", kind: "function" }),
      makeNode("c", { path: "web/c.ts", kind: "class" }),
    ];
    const edges = [
      makeEdge(1, "a", "b", { edge_type: "CALLS", origin: "resolver" }),
      makeEdge(2, "a", "c", { edge_type: "IMPORTS", origin: "heuristic" }),
    ];

    const opts = extractFilterOptions(nodes, edges);
    expect(opts.languages).toEqual(["python", "typescript"]);
    expect(opts.directories).toEqual(["core", "web"]);
    expect(opts.kinds).toEqual(["class", "function"]);
    expect(opts.edgeTypes).toEqual(["CALLS", "IMPORTS"]);

    // Collapse "core" directory -> a and b collapse into cluster:core; internal a->b disappears; a->c rewires
    const collapsed = buildExplorerGraph(
      nodes,
      edges,
      { language: "all", directory: "all", kind: "all", edgeTypes: [], query: "" },
      new Set(["core"]),
      60,
    );
    expect(collapsed.nodes.map((n) => n.id).sort()).toEqual(["c", "cluster:core"]);
    expect(collapsed.edges).toHaveLength(1);
    expect(collapsed.edges[0].source).toBe("cluster:core");
    expect(collapsed.edges[0].target).toBe("c");
  });

  it("provides distinct visual styles per edge type and origin and builds accessible dependency list", () => {
    const resolvedCall = getEdgeVisualStyle("CALLS", "resolver");
    const heuristicCall = getEdgeVisualStyle("CALLS", "heuristic");
    const importParsed = getEdgeVisualStyle("IMPORTS", "parser");
    const coChange = getEdgeVisualStyle("CO_CHANGES_WITH", "history");

    expect(resolvedCall.strokeDasharray).toBeUndefined();
    expect(heuristicCall.strokeDasharray).toBeDefined();
    expect(coChange.strokeDasharray).toBeDefined();
    expect(resolvedCall.stroke).not.toBe(importParsed.stroke);

    const nodes = [makeNode("a"), makeNode("b")];
    const edges = [makeEdge(1, "a", "b")];
    const built = buildExplorerGraph(
      nodes,
      edges,
      { language: "all", directory: "all", kind: "all", edgeTypes: [], query: "" },
      new Set(),
      60,
    );
    const positions = computeDeterministicLayout(built.nodes);
    expect(positions.a).toBeDefined();
    expect(positions.b).toBeDefined();

    const depList = buildDependencyList(built.nodes, built.edges);
    const entryA = depList.find((d) => d.node.id === "a");
    const entryB = depList.find((d) => d.node.id === "b");
    expect(entryA?.outgoing).toHaveLength(1);
    expect(entryB?.incoming).toHaveLength(1);
  });
});
