import { Suspense } from "react";
import { GraphExplorer } from "@/components/graph-explorer";

export default function GraphPage() {
  return (
    <Suspense
      fallback={
        <div className="rounded-lg border border-zinc-200 bg-white p-8 font-mono text-xs text-zinc-400">
          Loading Dependency Explorer...
        </div>
      }
    >
      <GraphExplorer />
    </Suspense>
  );
}
