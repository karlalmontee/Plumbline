import type {
  AskResponse,
  ImpactResponse,
  ImpactTierBucketResponse,
  ModuleCouplingResponse,
  RevisionGraphResponse,
  RevisionHealthResponse,
} from "./api-client";

export interface ImpactTierSection {
  key:
    | "direct_reference"
    | "import_dependency"
    | "type_relation"
    | "heuristic_reference"
    | "historical_co_change";
  tierNumber: number;
  bucket: ImpactTierBucketResponse;
  category: "structural" | "heuristic" | "historical";
  categoryLabel: string;
  containerClass: string;
  badgeClass: string;
}

/**
 * Returns the 5 impact tiers in strict order without ever merging them.
 * Historical co-change is explicitly tagged as `historical` with distinct visual classes.
 */
export function getImpactTierSections(impact: ImpactResponse): ImpactTierSection[] {
  return [
    {
      key: "direct_reference",
      tierNumber: 1,
      bucket: impact.direct_reference,
      category: "structural",
      categoryLabel: "Structural · Direct",
      containerClass: "border-zinc-200 border-l-2 border-l-zinc-950 bg-white",
      badgeClass: "border-zinc-300 bg-zinc-100 text-zinc-900",
    },
    {
      key: "import_dependency",
      tierNumber: 2,
      bucket: impact.import_dependency,
      category: "structural",
      categoryLabel: "Structural · Import",
      containerClass: "border-zinc-200 border-l-2 border-l-zinc-700 bg-white",
      badgeClass: "border-zinc-200 bg-zinc-50 text-zinc-800",
    },
    {
      key: "type_relation",
      tierNumber: 3,
      bucket: impact.type_relation,
      category: "structural",
      categoryLabel: "Structural · Type",
      containerClass: "border-zinc-200 border-l-2 border-l-teal-700 bg-white",
      badgeClass: "border-teal-200 bg-teal-50 text-teal-900",
    },
    {
      key: "heuristic_reference",
      tierNumber: 4,
      bucket: impact.heuristic_reference,
      category: "heuristic",
      categoryLabel: "Heuristic · Unresolved",
      containerClass: "border-dashed border-amber-300 border-l-2 border-l-amber-600 bg-amber-50/20",
      badgeClass: "border-amber-300 bg-amber-50 text-amber-900",
    },
    {
      key: "historical_co_change",
      tierNumber: 5,
      bucket: impact.historical_co_change,
      category: "historical",
      categoryLabel: "Historical Signal · Non-Structural",
      containerClass:
        "border-dotted border-2 border-purple-300 bg-purple-50/30",
      badgeClass: "border-purple-300 bg-purple-100 text-purple-950",
    },
  ];
}

export interface HotspotModule {
  module_name: string;
  path: string;
  package: string;
  fan_in: number;
  fan_out: number;
  total_coupling: number;
  instability: number;
  share_of_max: number;
}

export function computeHotspotModules(
  modules: ModuleCouplingResponse[],
  limit = 10,
): HotspotModule[] {
  const ranked = [...modules]
    .map((m) => ({
      ...m,
      total_coupling: m.fan_in + m.fan_out,
    }))
    .filter((m) => m.total_coupling > 0)
    .sort(
      (a, b) =>
        b.total_coupling - a.total_coupling ||
        b.fan_in - a.fan_in ||
        a.module_name.localeCompare(b.module_name),
    )
    .slice(0, limit);

  const maxCoupling = ranked[0]?.total_coupling ?? 1;
  return ranked.map((m) => ({
    ...m,
    share_of_max: Math.round((m.total_coupling / maxCoupling) * 100),
  }));
}

export interface CoChangePair {
  source: string;
  target: string;
  confidence: number;
  evidence_path: string | null;
}

export function extractCoChangePairs(graph: RevisionGraphResponse | null): CoChangePair[] {
  if (!graph) {
    return [];
  }
  const labelById = new Map(graph.nodes.map((n) => [n.id, n.path ?? n.label]));
  return graph.edges
    .filter((e) => e.edge_type === "CO_CHANGES_WITH" || e.origin === "history")
    .map((e) => ({
      source: labelById.get(e.source) ?? e.source,
      target: labelById.get(e.target) ?? e.target,
      confidence: e.confidence,
      evidence_path: e.evidence_path,
    }))
    .sort((a, b) => b.confidence - a.confidence || a.source.localeCompare(b.source));
}

export interface SuggestedFollowUp {
  label: string;
  question: string;
  sourceSymbol: string;
}

/**
 * Generates deterministic follow-up questions from symbols retrieved/cited in an Ask response.
 */
export function buildFollowUpQuestionsFromAnswer(
  answer: AskResponse,
  maxCount = 4,
): SuggestedFollowUp[] {
  const symbols: string[] = [];
  const seen = new Set<string>();

  const pushSymbol = (raw: string | null | undefined) => {
    if (!raw) return;
    const cleaned = raw.trim();
    if (!cleaned || seen.has(cleaned)) return;
    seen.add(cleaned);
    symbols.push(cleaned);
  };

  for (const claim of answer.claims) {
    for (const cit of claim.citations) {
      pushSymbol(cit.symbol);
    }
    for (const ev of claim.edge_evidence) {
      pushSymbol(ev.target);
      pushSymbol(ev.source);
    }
    for (const ident of claim.identifiers) {
      pushSymbol(ident);
    }
  }
  for (const term of answer.searched) {
    pushSymbol(term);
  }

  const out: SuggestedFollowUp[] = [];
  const templates: Array<(sym: string) => { label: string; question: string }> = [
    (sym) => ({
      label: `Callers of ${sym}`,
      question: `Which callers depend on ${sym} and what would break if its signature changed?`,
    }),
    (sym) => ({
      label: `Dependencies of ${sym}`,
      question: `What internal and external dependencies does ${sym} call or import?`,
    }),
    (sym) => ({
      label: `Error handling in ${sym}`,
      question: `How does ${sym} handle invalid inputs, edge cases, or failures?`,
    }),
    (sym) => ({
      label: `Role of ${sym}`,
      question: `What is the architectural responsibility of ${sym} within its module?`,
    }),
  ];

  for (let i = 0; i < Math.min(symbols.length, maxCount); i += 1) {
    const sym = symbols[i];
    const built = templates[i % templates.length](sym);
    out.push({
      label: built.label,
      question: built.question,
      sourceSymbol: sym,
    });
  }

  return out;
}

export function buildFollowUpQuestionsFromImpact(
  impact: ImpactResponse,
  maxCount = 3,
): SuggestedFollowUp[] {
  const out: SuggestedFollowUp[] = [
    {
      label: `Safe refactor plan for ${impact.target}`,
      question: `What callers and tests should be checked before changing ${impact.target}?`,
      sourceSymbol: impact.target,
    },
  ];

  const firstDirect = impact.direct_reference.items[0];
  if (firstDirect && out.length < maxCount) {
    out.push({
      label: `Inspect ${firstDirect.symbol}`,
      question: `How does ${firstDirect.symbol} interact with ${impact.target}?`,
      sourceSymbol: firstDirect.symbol,
    });
  }

  const firstCoChange = impact.historical_co_change.items[0];
  if (firstCoChange && out.length < maxCount) {
    out.push({
      label: `Co-change with ${firstCoChange.path}`,
      question: `Why does ${firstCoChange.path} historically change alongside ${impact.target}?`,
      sourceSymbol: firstCoChange.path,
    });
  }

  return out.slice(0, maxCount);
}

export function buildFollowUpQuestionsFromHealth(
  health: RevisionHealthResponse,
  maxCount = 3,
): SuggestedFollowUp[] {
  const out: SuggestedFollowUp[] = [];

  const firstCycle = health.cycles[0];
  if (firstCycle && firstCycle.shortest_cycle.length >= 2) {
    const cycleLabel = firstCycle.shortest_cycle.slice(0, 3).join(" -> ");
    out.push({
      label: `Break cycle: ${cycleLabel}`,
      question: `Why do ${firstCycle.members.join(", ")} form an import cycle and how can it be decoupled?`,
      sourceSymbol: firstCycle.members[0],
    });
  }

  const topHotspot = computeHotspotModules(health.modules, 1)[0];
  if (topHotspot && out.length < maxCount) {
    out.push({
      label: `Coupling in ${topHotspot.module_name}`,
      question: `Why is ${topHotspot.module_name} so heavily coupled (fan-in ${topHotspot.fan_in}, fan-out ${topHotspot.fan_out})?`,
      sourceSymbol: topHotspot.module_name,
    });
  }

  const firstEntry = health.entry_points[0];
  if (firstEntry && out.length < maxCount) {
    out.push({
      label: `Trace ${firstEntry.qualified_name}`,
      question: `Trace the execution path starting from entry point ${firstEntry.qualified_name}.`,
      sourceSymbol: firstEntry.qualified_name,
    });
  }

  return out.slice(0, maxCount);
}
