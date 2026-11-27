import { Suspense } from "react";
import { ImpactWorkspace } from "@/components/impact-workspace";

export default function ImpactPage() {
  return (
    <Suspense
      fallback={
        <div className="rounded-lg border border-zinc-200 bg-white p-8 font-mono text-xs text-zinc-400">
          Loading Impact Analysis...
        </div>
      }
    >
      <ImpactWorkspace />
    </Suspense>
  );
}
