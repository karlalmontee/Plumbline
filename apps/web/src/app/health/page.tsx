import { SectionShell } from "@/components/section-shell";

export default function HealthPage() {
  return (
    <SectionShell
      index="05 / Health"
      title="Architecture Health"
      description="Review import cycles, fan-in and fan-out coupling, instability flags, churn hotspots, and aggregate ownership concentration."
      statusNote="Connected to GET /api/revisions/{id}/overview via the typed API client. Full health dashboard arrives in Step 42."
    />
  );
}
