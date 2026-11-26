import { SectionShell } from "@/components/section-shell";

export default function ImpactPage() {
  return (
    <SectionShell
      index="04 / Impact"
      title="Tiered Impact Analysis"
      description="Trace reverse dependencies across direct references, imports, type relations, heuristics, and separate historical co-changes."
      statusNote="Connected to POST /api/revisions/{id}/impact via the typed API client. Interactive tiered view arrives in Step 41."
    />
  );
}
