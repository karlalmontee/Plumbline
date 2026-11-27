import { Suspense } from "react";
import { HealthDashboard } from "@/components/health-dashboard";

export default function HealthPage() {
  return (
    <Suspense
      fallback={
        <div className="rounded-lg border border-zinc-200 bg-white p-8 font-mono text-xs text-zinc-400">
          Loading Architecture Health...
        </div>
      }
    >
      <HealthDashboard />
    </Suspense>
  );
}
