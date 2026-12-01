import type { GraphEdgeResponse, GraphNodeResponse } from "./api-client";

export const HARD_NODE_CAP = 120;
export const DEFAULT_NODE_CAP = 60;

export type GraphLevel = "file" | "module" | "symbol";
export type EdgeTypeValue = GraphEdgeResponse["edge_type"];
export type EdgeOriginValue = GraphEdgeResponse["origin"];

export interface ExplorerNode extends GraphNodeResponse {
  directory: string;
  language: string;
  isCluster: boolean;
  memberCount: number;
  memberIds: string[];
}

export interface GraphFilters {
  language: string; // "all" or language name
  directory: string; // "all" or directory name
  kind: string; // "all" or kind name
  edgeTypes: EdgeTypeValue[]; // empty means all
  query: string;
}

export interface FilterOptions {
  languages: string[];
  directories: string[];
  kinds: string[];
  edgeTypes: EdgeTypeValue[];
}

export interface EdgeVisualStyle {
  stroke: string;
  strokeWidth: number;
  strokeDasharray?: string;
  opacity: number;
  typeLabel: string;
  originLabel: string;
}

const EDGE_TYPE_COLORS: Record<EdgeTypeValue, { stroke: string; label: string }> = {
  IMPORTS: { stroke: "#2c5282", label: "imports" },
  CALLS: { stroke: "#0f766e", label: "calls" },
  EXTENDS: { stroke: "#b84a27", label: "extends" },
  DEFINES: { stroke: "#a8a29e", label: "defines" },
  REFERENCES: { stroke: "#a39e93", label: "references" },
  ROUTES_TO: { stroke: "#4338ca", label: "routes_to" },
  CO_CHANGES_WITH: { stroke: "#7e22ce", label: "co_changes_with" },
};

const ORIGIN_STYLES: Record<
  EdgeOriginValue,
  { strokeWidth: number; strokeDasharray?: string; opacity: number; label: string }
> = {
  parser: { strokeWidth: 1.4, opacity: 0.65, label: "parser" },
  resolver: { strokeWidth: 1.75, opacity: 0.78, label: "resolver" },
  heuristic: { strokeWidth: 1.25, strokeDasharray: "5 4", opacity: 0.48, label: "heuristic" },
  history: { strokeWidth: 1.25, strokeDasharray: "2 4", opacity: 0.55, label: "history" },
};

export function getEdgeVisualStyle(
  edgeType: EdgeTypeValue,
  origin: EdgeOriginValue,
): EdgeVisualStyle {
  const typeMeta = EDGE_TYPE_COLORS[edgeType] ?? { stroke: "#52525b", label: edgeType };
  const originMeta = ORIGIN_STYLES[origin] ?? { strokeWidth: 1.5, opacity: 0.85, label: origin };
  return {
    stroke: typeMeta.stroke,
    strokeWidth: originMeta.strokeWidth,
    strokeDasharray: originMeta.strokeDasharray,
    opacity: originMeta.opacity,
    typeLabel: typeMeta.label,
    originLabel: originMeta.label,
  };
}

export function deriveNodeLanguage(path: string | null | undefined): string {
  if (!path) {
    return "unknown";
  }
  const lower = path.toLowerCase();
  if (lower.endsWith(".py") || lower.endsWith(".pyi")) return "python";
  if (lower.endsWith(".ts") || lower.endsWith(".tsx")) return "typescript";
  if (lower.endsWith(".js") || lower.endsWith(".jsx") || lower.endsWith(".mjs")) {
    return "javascript";
  }
  if (lower.endsWith(".go")) return "go";
  if (lower.endsWith(".rs")) return "rust";
  if (lower.endsWith(".java")) return "java";
  if (lower.endsWith(".json") || lower.endsWith(".toml") || lower.endsWith(".yaml") || lower.endsWith(".yml")) {
    return "config";
  }
  if (lower.endsWith(".md")) return "markdown";
  return "other";
}

export function deriveNodeDirectory(
  path: string | null | undefined,
  moduleName: string | null | undefined,
): string {
  if (path && path.includes("/")) {
    const parts = path.split("/");
    parts.pop();
    return parts.join("/") || "(root)";
  }
  if (moduleName && moduleName.includes(".")) {
    const parts = moduleName.split(".");
    parts.pop();
    return parts.join("/");
  }
  return "(root)";
}

export function toExplorerNode(node: GraphNodeResponse): ExplorerNode {
  return {
    ...node,
    directory: deriveNodeDirectory(node.path, node.module_name),
    language: deriveNodeLanguage(node.path),
    isCluster: false,
    memberCount: 1,
    memberIds: [node.id],
  };
}

export function extractFilterOptions(
  nodes: GraphNodeResponse[],
  edges: GraphEdgeResponse[],
): FilterOptions {
  const languages = new Set<string>();
  const directories = new Set<string>();
  const kinds = new Set<string>();
  const edgeTypes = new Set<EdgeTypeValue>();

  for (const n of nodes) {
    languages.add(deriveNodeLanguage(n.path));
    directories.add(deriveNodeDirectory(n.path, n.module_name));
    kinds.add(n.kind ?? n.level);
  }
  for (const e of edges) {
    edgeTypes.add(e.edge_type);
  }

  return {
    languages: Array.from(languages).sort(),
    directories: Array.from(directories).sort(),
    kinds: Array.from(kinds).sort(),
    edgeTypes: Array.from(edgeTypes).sort(),
  };
}

export interface ProcessedGraph {
  nodes: ExplorerNode[];
  edges: GraphEdgeResponse[];
  filteredTotalNodes: number;
  capped: boolean;
  effectiveCap: number;
}

/**
 * Applies filters, optional directory cluster collapse, and a strict hard node cap.
 * Guarantees `nodes.length <= Math.min(requestedCap, HARD_NODE_CAP)`.
 */
export function buildExplorerGraph(
  rawNodes: GraphNodeResponse[],
  rawEdges: GraphEdgeResponse[],
  filters: GraphFilters,
  collapsedDirs: ReadonlySet<string>,
  requestedCap: number,
): ProcessedGraph {
  const effectiveCap = Math.min(Math.max(1, Math.floor(requestedCap)), HARD_NODE_CAP);
  const queryNorm = filters.query.trim().toLowerCase();

  // 1. Filter nodes
  const matchedNodes: ExplorerNode[] = [];
  for (const raw of rawNodes) {
    const en = toExplorerNode(raw);
    if (filters.language !== "all" && en.language !== filters.language) continue;
    if (filters.directory !== "all" && en.directory !== filters.directory) continue;
    const effectiveKind = en.kind ?? en.level;
    if (filters.kind !== "all" && effectiveKind !== filters.kind) continue;
    if (
      queryNorm &&
      !en.label.toLowerCase().includes(queryNorm) &&
      !(en.path ?? "").toLowerCase().includes(queryNorm) &&
      !(en.module_name ?? "").toLowerCase().includes(queryNorm)
    ) {
      continue;
    }
    matchedNodes.push(en);
  }

  const matchedIds = new Set(matchedNodes.map((n) => n.id));
  const allowedEdgeTypes =
    filters.edgeTypes.length > 0 ? new Set<EdgeTypeValue>(filters.edgeTypes) : null;

  const matchedEdges = rawEdges.filter(
    (e) =>
      matchedIds.has(e.source) &&
      matchedIds.has(e.target) &&
      (allowedEdgeTypes === null || allowedEdgeTypes.has(e.edge_type)),
  );

  // 2. Cluster collapse by directory
  const idToRenderedId = new Map<string, string>();
  const clusterGroups = new Map<string, ExplorerNode[]>();
  const unclustered: ExplorerNode[] = [];

  for (const node of matchedNodes) {
    if (collapsedDirs.has(node.directory)) {
      const list = clusterGroups.get(node.directory) ?? [];
      list.push(node);
      clusterGroups.set(node.directory, list);
      idToRenderedId.set(node.id, `cluster:${node.directory}`);
    } else {
      unclustered.push(node);
      idToRenderedId.set(node.id, node.id);
    }
  }

  const combinedNodes: ExplorerNode[] = [...unclustered];
  for (const [dir, members] of clusterGroups.entries()) {
    const first = members[0];
    combinedNodes.push({
      id: `cluster:${dir}`,
      label: `${dir} (${members.length})`,
      level: first.level,
      path: dir === "(root)" ? null : dir,
      module_name: dir,
      kind: "cluster",
      start_line: null,
      end_line: null,
      fan_in: members.reduce((acc, m) => acc + m.fan_in, 0),
      fan_out: members.reduce((acc, m) => acc + m.fan_out, 0),
      directory: dir,
      language: first.language,
      isCluster: true,
      memberCount: members.length,
      memberIds: members.map((m) => m.id),
    });
  }

  // Rewire edges onto collapsed cluster IDs and deduplicate parallel edges
  const rewiredEdges: GraphEdgeResponse[] = [];
  const seenEdgeKey = new Set<string>();
  for (const edge of matchedEdges) {
    const src = idToRenderedId.get(edge.source);
    const dst = idToRenderedId.get(edge.target);
    if (!src || !dst || src === dst) continue;
    const key = `${src}|${dst}|${edge.edge_type}|${edge.origin}`;
    if (seenEdgeKey.has(key)) continue;
    seenEdgeKey.add(key);
    rewiredEdges.push({
      ...edge,
      source: src,
      target: dst,
    });
  }

  // 3. Enforce strict hard node cap deterministically (highest degree first, then label)
  const sortedNodes = [...combinedNodes].sort(
    (a, b) =>
      b.fan_in + b.fan_out - (a.fan_in + a.fan_out) || a.label.localeCompare(b.label),
  );
  const capped = sortedNodes.length > effectiveCap;
  const visibleNodes = sortedNodes.slice(0, effectiveCap);
  const visibleIds = new Set(visibleNodes.map((n) => n.id));
  const visibleEdges = rewiredEdges.filter(
    (e) => visibleIds.has(e.source) && visibleIds.has(e.target),
  );

  return {
    nodes: visibleNodes,
    edges: visibleEdges,
    filteredTotalNodes: combinedNodes.length,
    capped,
    effectiveCap,
  };
}

export interface NodePosition {
  x: number;
  y: number;
}

/**
 * Deterministic directory-grouped grid layout so nodes never overlap on the React Flow canvas.
 */
export function computeDeterministicLayout(nodes: ExplorerNode[]): Record<string, NodePosition> {
  const byDir = new Map<string, ExplorerNode[]>();
  for (const node of nodes) {
    const list = byDir.get(node.directory) ?? [];
    list.push(node);
    byDir.set(node.directory, list);
  }

  const sortedDirs = Array.from(byDir.keys()).sort();
  const positions: Record<string, NodePosition> = {};

  const COL_WIDTH = 290;
  const ROW_HEIGHT = 96;

  sortedDirs.forEach((dir, colIndex) => {
    const group = byDir.get(dir) ?? [];
    group.forEach((node, rowIndex) => {
      positions[node.id] = {
        x: colIndex * COL_WIDTH,
        y: rowIndex * ROW_HEIGHT,
      };
    });
  });

  return positions;
}

export interface DependencyListEntry {
  node: ExplorerNode;
  incoming: Array<{ edge: GraphEdgeResponse; peerLabel: string }>;
  outgoing: Array<{ edge: GraphEdgeResponse; peerLabel: string }>;
}

export function buildDependencyList(
  nodes: ExplorerNode[],
  edges: GraphEdgeResponse[],
): DependencyListEntry[] {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const incomingMap = new Map<string, Array<{ edge: GraphEdgeResponse; peerLabel: string }>>();
  const outgoingMap = new Map<string, Array<{ edge: GraphEdgeResponse; peerLabel: string }>>();

  for (const e of edges) {
    const srcNode = byId.get(e.source);
    const dstNode = byId.get(e.target);
    if (!srcNode || !dstNode) continue;

    const outList = outgoingMap.get(e.source) ?? [];
    outList.push({ edge: e, peerLabel: dstNode.label });
    outgoingMap.set(e.source, outList);

    const inList = incomingMap.get(e.target) ?? [];
    inList.push({ edge: e, peerLabel: srcNode.label });
    incomingMap.set(e.target, inList);
  }

  return nodes.map((node) => ({
    node,
    incoming: incomingMap.get(node.id) ?? [],
    outgoing: outgoingMap.get(node.id) ?? [],
  }));
}
