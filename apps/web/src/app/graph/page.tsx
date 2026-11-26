import { SectionShell } from "@/components/section-shell";

export default function GraphPage() {
  return (
    <SectionShell
      index="03 / Graph"
      title="Dependency Graph"
      description="Inspect file-level and symbol-level dependencies with explicit edge types, resolution methods, and confidence scores."
      statusNote="Connected to GET /api/revisions/{id}/graph via the typed API client. Interactive graph explorer arrives in Step 39."
    />
  );
}
